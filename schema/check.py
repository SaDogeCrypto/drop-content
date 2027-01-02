#!/usr/bin/env python3
"""Checks a weekly package and works out exactly what is on screen when.

  python check.py examples/sugar-rush.json [--timeline]

It turns the recipe into a full timeline. Anything it would have to guess is an error.
"""
import argparse, bisect, json, os, sys, zoneinfo
from jsonschema import Draft202012Validator
H = os.path.dirname(os.path.abspath(__file__))
# The app's own numbers: seconds per move, and whether the move starts on the cue or lands on it.
IN = {"cut": (0, "start"), "fade": (.3, "start"), "slide": (.25, "start"), "streak": (.12, "start"), "reveal": (.3, "start"), "drop": (.12, "land"), "pop": (.12, "land")}
OUT = {"cut": 0, "fade": .3, "slide": .25, "streak": .12}
FADE_COLOR = .3
MAX_CLIP_BYTES = 3_000_000       # one demonstration clip; every phone downloads them all
CUTOUTS, CLIPS = ("cutout", "live_cutout"), ("clip", "live_cutout")
MIN_VIDEO, MAX_VIDEO, MIN_ON_SCREEN, MAX_EMPTY, MAX_CLIPS = 3.2, 30, .12, 1.0, 4
PARTS = {0: 0, .25: .25, .33: 1/3, .5: .5, .67: 2/3, .75: .75}
EPS = 1e-6

class Recipe(Exception): pass

def rules(name):
    with open(os.path.join(H, name + ".schema.json")) as f: return json.load(f)

def clock(beats):
    """Beat number -> seconds. Beat 0 is the start of the video; parts of a beat sit between its neighbours."""
    marks = [0.0] + beats
    def t(b):
        n, part = int(b + EPS), round(b - int(b + EPS), 2)
        if part not in PARTS: raise Recipe("beat %s: only .25 .33 .5 .67 .75 are allowed" % b)
        if n >= len(marks) or (part and n + 1 >= len(marks)): raise Recipe("beat %s is past the last beat (%d)" % (b, len(beats)))
        return marks[n] + (PARTS[part] * (marks[n + 1] - marks[n]) if part else 0)
    return t

def resolve(p):
    """Returns (pictures, accents, end). Raises Recipe on the first thing that is wrong or unclear."""
    t = clock(p["sound"]["beats"]); poses = {x["id"] for x in p["poses"]}
    pics, accents, sections = [], [], p["style"]["sections"]
    def need(ok, msg):
        if not ok: raise Recipe(msg)
    need(sections[0]["from"] == 0, "the first section must start at beat 0, the start of the video")
    live, grid = [], None
    for i, s in enumerate(sections):
        w = "section %d" % (i + 1); L = s["layout"]; kindof = L["type"]; a, z = t(s["from"]), t(s["to"])
        need(z > a, "%s: to must be after from" % w)
        if i: need(s["from"] == sections[i-1]["to"], "%s: must start where section %d ends" % (w, i))
        if s["opens"] == "clear":
            live = []
        else:
            need(i > 0, "%s: nothing to keep in the first section" % w)
            for q in live: q["end"] = z          # kept pictures stay unless they are replaced
        need((s["look"]["border"] != "none") == ("borderColor" in s["look"]), "%s: borderColor goes with a border" % w)
        bg = s.get("background", {})
        need(bg.get("type") != "pose" or bg["pose"] in poses, "%s: unknown background pose" % w)
        this_grid = (L["columns"], L["rows"]) if kindof == "grid" else None
        need(s["cues"] or s["opens"] == "keep", "%s: nothing to show" % w)
        ats = [c["at"] for c in s["cues"]]; need(ats == sorted(ats), "%s: cues must be in time order" % w)
        new, seen = [], set()
        for n, c in enumerate(s["cues"]):
            cw = "%s, cue %d" % (w, n + 1); at = t(c["at"])
            need(s["from"] <= c["at"] < s["to"], "%s: beat %s is outside the section" % (cw, c["at"]))
            need(c["pose"] in poses, "%s: unknown pose %r" % (cw, c["pose"]))
            need(("box" in c) == (kindof == "grid"), "%s: %s" % (cw, "a grid photo needs a box" if kindof == "grid" else "box is only for grids"))
            need(c["crop"] != "slice" or kindof == "grid", "%s: slice is only for grids" % cw)
            need(c["show"] not in CUTOUTS or s["look"]["border"] == "none", "%s: a cutout has no edges for a border" % cw)
            need("until" not in c or kindof != "strip", "%s: photos in a strip leave when the section ends" % cw)
            if kindof == "grid": need(c["box"] <= L["columns"] * L["rows"], "%s: box %d does not exist" % (cw, c["box"]))
            spot = (c["at"], c.get("box") if kindof == "grid" else None)
            need(kindof == "pile" or spot not in seen, "%s: two photos in the same place at once" % cw); seen.add(spot)
            q = dict(section=i + 1, pose=c["pose"], show=c["show"], crop=c["crop"], box=c.get("box"), grid=this_grid, color=[(at, s["look"]["color"])], start=at, end=z, layout=kindof)
            if kindof == "strip": q["centre"], q["start"] = at, a
            # who does this photo replace?
            olds = new if kindof in ("full", "card") else [o for o in (live + new if s["opens"] == "keep" and grid == this_grid else new) if o["box"] == c["box"]] if kindof == "grid" else []
            replaced = False
            for o in olds:
                if o["end"] > at: o["end"] = at; replaced = True
            if "until" in c:
                need(c["at"] < c["until"] <= s["to"], "%s: until must be later, inside the section" % cw); q["end"] = t(c["until"])
            if "freezeAt" in c:
                need(c["at"] < c["freezeAt"], "%s: freezeAt must come after at" % cw); q["freeze"] = t(c["freezeAt"])
                if "resumeAt" in c: need(c["freezeAt"] < c["resumeAt"], "%s: resumeAt must come after freezeAt" % cw); q["resume"] = t(c["resumeAt"])
                if s["look"]["whenFrozen"] == "bw": q["bw_from"] = q["freeze"]
            m = s["in"]["move"]; gap = at - (t(ats[n-1]) if n and ats[n-1] < c["at"] else (t(sections[i-1]["from"]) if i else 0))
            if IN[m][1] == "land" and kindof != "strip":
                need(at > 0, "%s: %s lands on its beat, so it cannot be at the very start" % (cw, m))
                # A new scene's first photo cuts in with the scene, or it would show over the old one.
                # A cutout does the same when it takes someone's place, or two faces would show at once.
                early = 0 if s["opens"] == "clear" and c["at"] == s["from"] and (kindof != "full" or c["show"] in CUTOUTS) or c["show"] in CUTOUTS and replaced else min(IN[m][0], .4 * gap)
                q["in"] = (m, at - early, at)
            else: q["in_move"] = m
            new.append(q)
        for q in new:
            on = q["end"] - q["start"]
            need(on >= MIN_ON_SCREEN - EPS or q["start"] == 0,  # the lead-in before beat 1 can be very short
                 "%s: %s is on screen for only %.2f s" % (w, q["pose"], on))
            for k in ("freeze", "resume"): need(q.get(k, 0) < q["end"] + EPS, "%s: %s is replaced before its %s" % (w, q["pose"], k))
            if "in" not in q: q["in"] = (q["in_move"], q["start"], q["start"] + min(IN[q["in_move"]][0], .4 * on))
            q.pop("in_move", None); q["out_move"] = s["out"]["move"]
        for c in s["changes"]:
            at = t(c["at"]); need(s["from"] <= c["at"] < s["to"], "%s: change at beat %s is outside the section" % (w, c["at"]))
            hit = [q for q in live + new if q["start"] <= at + EPS < q["end"]]
            if "boxes" in c:
                need(kindof == "grid", "%s: boxes is only for grids" % w)
                for b in c["boxes"]: need(any(q["box"] == b for q in hit), "%s: box %d is empty at beat %s" % (w, b, c["at"]))
                hit = [q for q in hit if q["box"] in c["boxes"]]
            need(hit, "%s: nothing on screen to change at beat %s" % (w, c["at"]))
            for q in hit:
                need(q["color"][-1][1] != c["color"], "%s: %s is already %s at beat %s" % (w, q["pose"], c["color"], c["at"]))
                q["color"].append((at, c["color"], at + (FADE_COLOR if c["how"] == "fade" else 0)))
        for c in s["accents"]:
            need(s["from"] <= c["at"] < s["to"], "%s: accent at beat %s is outside the section" % (w, c["at"])); accents.append((t(c["at"]), c["type"]))
        pics += new; live = [q for q in live + new if q["end"] >= z - EPS]; grid = this_grid if this_grid else (grid if s["opens"] == "keep" else None)
    end = t(sections[-1]["to"])
    for q in pics:
        m = q.pop("out_move"); q["out"] = (m, q["end"] - min(OUT[m], .4 * (q["end"] - q["start"])), q["end"])
    # After "cut", the old picture waits underneath until the new one has fully arrived.
    # After any other out, it is gone by the beat and the new one arrives over the background.
    # Across sections that only works when the new picture covers the whole screen.
    covers = lambda r: r["layout"] == "full" and r["show"] not in CUTOUTS
    for q in pics:
        if q["out"][0] == "cut" and q["end"] < end - EPS:
            heirs = [r for r in pics if abs((r["in"][2] if IN[r["in"][0]][1] == "land" else r["start"]) - q["end"]) < EPS and r is not q
                     and (r["box"] == q["box"] if r["section"] == q["section"] else covers(r) or (r["box"] and r["box"] == q["box"] and sections[r["section"] - 1]["opens"] == "keep"))]
            until = max([r["in"][2] for r in heirs], default=0)
            if until > q["end"] + EPS: q["under_until"] = until
    for n, o in enumerate(p["style"]["overlays"]): need(t(o["from"]) < t(o["to"]) <= end + EPS, "overlay %d: bad from/to" % (n + 1))
    return pics, sorted(accents), end

def backgrounds(p):
    """What is behind the pictures, section by section, with palette names turned into colors. Raises Recipe on anything unclear."""
    t = clock(p["sound"]["beats"]); palette = p["style"].get("palette", []); out, grid = [], None
    def hexes(c, w):
        if c[0] == "#": return c
        if int(c[1:]) > len(palette): raise Recipe("%s: %s is not in the palette" % (w, c))
        return palette[int(c[1:]) - 1]
    def plain(b, w):
        if b["type"] == "color": return {"type": "color", "colors": [hexes(b["color"], w)]}
        if b["type"] == "gradient": return {"type": "gradient", "colors": [hexes(c, w) for c in b["colors"]], "direction": b["direction"]}
        return {k: b[k] for k in ("type", "pose", "darken", "blur")}
    for i, s in enumerate(p["style"]["sections"]):
        w = "section %d" % (i + 1); L = s["layout"]; a, z = t(s["from"]), t(s["to"]); g = (L["columns"], L["rows"]) if L["type"] == "grid" else None
        shades = [(a, a, plain(s["background"], w) if s["opens"] == "clear" else out[-1]["shades"][-1][2])]; cs = s.get("backgroundChanges", [])
        for n, c in enumerate(cs):
            if not s["from"] < c["at"] < s["to"]: raise Recipe("%s: background change at beat %s must be inside the section, after its first beat" % (w, c["at"]))
            at, b = t(c["at"]), plain(c, w); stop = t(cs[n + 1]["at"]) if n + 1 < len(cs) else z
            if at <= shades[-1][0]: raise Recipe("%s: background changes must be in time order" % w)
            if b == shades[-1][2]: raise Recipe("%s: the background is already like that at beat %s" % (w, c["at"]))
            shades.append((at, min(at + FADE_COLOR, stop) if c["how"] == "fade" else at, b))
        boxes = [hexes(c, w) for c in s["boxColors"]] if "boxColors" in s else out[-1]["boxes"] if s["opens"] == "keep" and g and g == grid else None
        if "boxColors" in s and not g: raise Recipe("%s: boxColors is only for grids" % w)
        if g and boxes and len(boxes) != g[0] * g[1]: raise Recipe("%s: boxColors needs one color for each of the %d boxes" % (w, g[0] * g[1]))
        out.append({"start": a, "end": z, "shades": shades, "boxes": boxes}); grid = g or (grid if s["opens"] == "keep" else None)
        for c in [s["look"].get("borderColor")] + [x.get("color") for x in s["accents"]]:
            if c: hexes(c, w)
    return out

def far_apart(a, b):
    """How different two backgrounds look: 0 is the same, under 20 is hard to see as a flip."""
    def lab(x):
        c = [sum(int(h[k:k + 2], 16) for h in x["colors"]) / len(x["colors"]) / 255 for k in (1, 3, 5)]; r, g, b = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in c]
        f = [v ** (1 / 3) if v > .008856 else 7.787 * v + 16 / 116 for v in ((.4124 * r + .3576 * g + .1805 * b) / .9505, .2126 * r + .7152 * g + .0722 * b, (.0193 * r + .1192 * g + .9505 * b) / 1.089)]
        return 116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])
    return sum((x - y) ** 2 for x, y in zip(lab(a), lab(b))) ** .5

def check(p):
    schema = rules("package")
    errs = ["%s: %s" % ("/".join(map(str, e.path)) or "package", e.message[:140]) for e in Draft202012Validator(schema).iter_errors(p)]
    if errs: return errs, [], None
    warns, b = [], p["sound"]["beats"]
    ids = [x["id"] for x in p["poses"]]
    if len(set(ids)) != len(ids): errs.append("two poses share an id")
    if any(y <= x for x, y in zip(b, b[1:])): return errs + ["beats must increase"], [], None
    try: (pics, accents, end), behind = resolve(p), backgrounds(p)
    except Recipe as e: return errs + [str(e)], [], None
    if not MIN_VIDEO <= end <= MAX_VIDEO: errs.append("the video is %.1f s; it must be %.1f to %d" % (end, MIN_VIDEO, MAX_VIDEO))
    if end > p["sound"]["length"]: errs.append("the video is longer than the sound")
    for x in ids:
        if not any(q["pose"] == x for q in pics): errs.append("pose %s is shot but never shown" % x)
    edges = sorted({0, end, *(q["start"] for q in pics), *(q["end"] for q in pics)})
    empty = 0
    for x, y in zip(edges, edges[1:]):
        on = [q for q in pics if q["start"] <= x + EPS < q["end"]]
        empty = 0 if on else empty + y - x
        if empty > MAX_EMPTY: errs.append("nothing on screen for %.1f s before %.2f s" % (empty, y)); break
        if len({q["pose"] for q in on if q["show"] in CLIPS}) > MAX_CLIPS: errs.append("more than %d different clips at once at %.2f s" % (MAX_CLIPS, x)); break
        if len({q["pose"] for q in on if q["show"] == "live_cutout"}) > 1: errs.append("more than one live cutout at once at %.2f s" % x); break
    flips, last, L = [], None, p["style"]["sections"]
    for n, (s, b) in enumerate(zip(L, behind)):
        w = "section %d" % (n + 1); mine = [q for q in pics if q["section"] == n + 1]
        hidden = s["opens"] == "clear" and s["layout"]["type"] == "full" and all(q["show"] not in CUTOUTS for q in mine); walls = b["boxes"] and s["layout"].get("gap") == "none"
        if "backgroundChanges" in s and (hidden or walls): warns.append("%s: nobody will see the background change behind %s" % (w, "the box colors" if walls else "full-screen photos; use cutouts"))
        if "boxColors" in s and all(q["show"] not in CUTOUTS for q in mine): warns.append("%s: photos fill their boxes, so the box colors will not show; use cutouts" % w)
        for k, (at, done, look) in enumerate(b["shades"]):
            if last and look != last and "colors" in look and "colors" in last and not hidden and not walls:
                if done == at: flips.append(at)
                if far_apart(look, last) < 20: warns.append("%s: the background barely changes at %.2f s" % (w, at))
            last = look
    fl = sorted([x for x, k in accents if k == "flash"] + flips)
    if any(fl[i + 3] - fl[i] < 1 for i in range(len(fl) - 3)): errs.append("more than 3 flashes or color flips in one second")
    text = json.dumps(L)
    for n in range(len(p["style"].get("palette", []))):
        if '"p%d"' % (n + 1) not in text: warns.append("p%d is in the palette but never used" % (n + 1))
    seq = [q for q in pics if q["layout"] == "full"]
    for x, y in zip(seq, seq[1:]):
        if (x["pose"], x["crop"], x["show"]) == (y["pose"], y["crop"], y["show"]): warns.append("%s repeats with the same crop at %.2f s" % (y["pose"], y["start"]))
    used = {x[k] for x in p["poses"] for k in ("image", "voice", "clip") if k in x} | {o["image"] for o in p["style"]["overlays"]} | ({p["sound"]["thumbnail"]} if "thumbnail" in p["sound"] else set()) | {p[k][f] for k in ("opening", "closing") for f in ("voice", "image") if f in p.get(k, {})} | {r["voice"] for r in p.get("reactions", []) if "voice" in r}
    there = [x["pose"] for x in p.get("reactions", [])]
    if set(there) - {x["id"] for x in p["poses"]}: errs.append("reactions: there is no pose %s" % ", ".join(sorted(set(there) - {x["id"] for x in p["poses"]})))
    if len(set(there)) < len(there): errs.append("reactions: a pose has more than one")
    if any(not r.get("voice", ".m4a").endswith((".m4a", ".mp3")) for r in p.get("reactions", [])): errs.append("reactions: voice must be an m4a or mp3")
    for k in ("opening", "closing"):
        if not p.get(k, {}).get("voice", ".m4a").endswith((".m4a", ".mp3")): errs.append("%s: voice must be an m4a or mp3" % k)
    if not p.get("opening", {}).get("image", ".jpg").endswith((".jpg", ".png")): errs.append("opening: image must be a jpg or png")
    for x in p["poses"]:
        if not x["image"].endswith((".jpg", ".png")): errs.append("%s: image must be a jpg or png" % x["id"])
        if "clip" in x and not x["clip"].endswith(".mp4"): errs.append("%s: clip must be an mp4" % x["id"])
        if "clip" in x and p["files"].get(x["clip"], {}).get("bytes", 0) > MAX_CLIP_BYTES: errs.append("%s: the clip is over %d MB" % (x["id"], MAX_CLIP_BYTES // 1_000_000))
    for f in sorted(used - set(p["files"])): errs.append("%s is not listed in files" % f)
    for f in sorted(set(p["files"]) - used): warns.append("%s is listed but not used" % f)
    return errs, warns, (pics, accents, end)

def check_index(ix):
    schema = rules("index")
    errs = [e.message[:140] for e in Draft202012Validator(schema).iter_errors(ix)]
    if errs: return errs
    s = sorted(ix["shoots"], key=lambda x: x["startsAt"])
    errs += ["%s ends before it starts" % x["id"] for x in s if x["endsAt"] <= x["startsAt"]]
    # Several shoots run at once, but never the same one twice at the same time.
    errs += ["%s is listed twice for the same time" % x["id"] for i, x in enumerate(s) for y in s[i+1:] if x["id"] == y["id"] and y["startsAt"] < x["endsAt"]]
    try: zoneinfo.ZoneInfo(ix["schedule"]["timeZone"])
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError): errs.append("schedule: there is no time zone %r" % ix["schedule"]["timeZone"])
    return errs

def report(pics):
    """The same facts the Swift player reports, so the two can be compared."""
    out = []
    for q in pics:
        d = {"pose": q["pose"], "show": q["show"], "crop": q["crop"], "start": q["start"], "end": q["end"], "in": list(q["in"][1:]), "out": list(q["out"][1:]),
             "tones": [[c[0], c[1], c[2] if len(c) > 2 else c[0]] for c in q["color"]]}
        for a, b in (("box", "box"), ("freeze", "freeze"), ("resume", "resume"), ("under_until", "under"), ("centre", "centre")):
            if q.get(a) is not None: d[b] = q[a]
        out.append(d)
    return out

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("package", nargs="+"); ap.add_argument("--timeline", action="store_true"); ap.add_argument("--json", action="store_true"); a = ap.parse_args(); bad = 0
    for f in a.package:
        errs, warns, r = check(json.load(open(f))); bad |= bool(errs)
        if a.json: print(json.dumps({"errors": errs, "warnings": warns, "pictures": report(r[0]) if r else [], "accents": r[1] if r else [], "backgrounds": backgrounds(json.load(open(f))) if r else [], "duration": r[2] if r else 0})); continue
        print("%-28s %s" % (os.path.basename(f), "%d error(s)" % len(errs) if errs else "ok, %.1f s, %d pictures" % (r[2], len(r[0]))))
        for x in errs: print("  ERROR:", x)
        for x in warns: print("  warn :", x)
        if a.timeline and r:
            for q in r[0]: print("  %5.2f-%5.2f  %-12s %-6s %-6s %s%s" % (q["start"], q["end"], q["pose"], q["show"], q["crop"], "box %d " % q["box"] if q["box"] else "", "freeze %.2f" % q["freeze"] if "freeze" in q else ""))
    sys.exit(bad)
if __name__ == "__main__": main()
