#!/usr/bin/env python3
"""validate_feed.py - check a Drop weekly feed before it goes live.

  python validate_feed.py feed.json [--builtin-shots builtin-shots.json] [--outputs outputs.json]
                                    [--now 2026-12-20T12:00:00Z]

Mirrors WeeklyDropAssembler.resolveFeed in the app. That function rejects the WHOLE feed
when any one drop has a problem, so anything printed as ERROR here would blank the app.
Exit 0 = safe to publish. Exit 1 = do not publish. Warnings do not fail the run.
"""
import argparse, datetime, json, os, sys
from urllib.parse import unquote
from jsonschema import Draft202012Validator, FormatChecker

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SITE = "https://sadogecrypto.github.io/drop-content/"  # where GitHub Pages serves this repo


def ts(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def secs(mmss):
    m, s = mmss.split(":")
    return int(m) * 60 + int(s)


def drop_end(d):
    if d.get("duration"):
        return ts(d["startsAt"]) + datetime.timedelta(seconds=d["duration"])
    return ts(d["endsAt"])


def check_shots(feed, builtin, root):
    """Rules for feed-defined poses that the schema cannot express."""
    errors, warns = [], []
    used = {s for d in feed["drops"] for s in d["shotIDs"]}
    for sid, shot in feed.get("shots", {}).items():
        w = "shots/" + sid
        if sid in builtin:
            errors.append("%s: id is already a built-in shot, pick another" % w)
        if sid not in used:
            warns.append("%s: no drop uses this pose" % w)
        for key, limit in (("cue", 8), ("text", 4)):
            if not shot[key].strip():
                errors.append("%s: %s is blank" % (w, key))
            elif len(shot[key].split()) >= limit:
                warns.append("%s: %s should be under %d words" % (w, key, limit))
        for key in ("imageURL", "audioURL"):
            url = shot.get(key)
            if not url:
                continue
            if not url.startswith(SITE):
                warns.append("%s: %s is hosted outside this repo, so it is not checked" % (w, key))
                continue
            path = unquote(url[len(SITE):])
            full = os.path.realpath(os.path.join(root, path))
            if not full.startswith(os.path.join(os.path.realpath(root), "shots") + os.sep):
                errors.append("%s: %s must point into shots/" % (w, key))
            elif not os.path.isfile(full):
                errors.append("%s: %s file is missing: %s" % (w, key, path))
            elif os.path.getsize(full) == 0:
                errors.append("%s: %s file is empty: %s" % (w, key, path))
    return errors, warns


def check(feed, schema, builtin, outputs, now=None, root=ROOT):
    errors, warns = [], []
    v = Draft202012Validator(schema, format_checker=FormatChecker())
    for e in sorted(v.iter_errors(feed), key=lambda e: [str(p) for p in e.path]):
        errors.append("%s: %s" % ("/".join(str(p) for p in e.path) or "(root)", e.message[:160]))
    if errors:
        return errors, warns
    ids = [d["id"] for d in feed["drops"]]
    if len(set(ids)) != len(ids):
        errors.append("duplicate drop ids")
    for d in feed["drops"]:
        if not d.get("duration") and not d.get("endsAt"):
            errors.append("%s: needs duration or endsAt" % d["id"])
    if errors:
        return errors, warns
    killed = set(feed.get("killDropIDs", []))
    live = [d for d in feed["drops"] if d["id"] not in killed]
    for i in sorted(killed & set(ids)):
        warns.append("%s: blocked by killDropIDs, the app will not show it" % i)
    if not live:
        warns.append("every drop is blocked: the app shows its bundled drop, or No Active Drop")
    if feed.get("minAppVersion"):
        warns.append("minAppVersion %s: older apps are locked until they update. Check that this version is live in the App Store" % feed["minAppVersion"])
    drops = sorted(live, key=lambda d: (ts(d["startsAt"]), d["id"]))
    for a, b in zip(drops, drops[1:]):
        gap = (ts(b["startsAt"]) - drop_end(a)).total_seconds()
        if gap < 0:
            errors.append("%s overlaps %s by %d s" % (a["id"], b["id"], -gap))
        elif gap > 0:
            warns.append("gap of %d s between %s and %s: the app shows no active drop" % (gap, a["id"], b["id"]))
    e, w = check_shots(feed, builtin, root)
    errors += e
    warns += w
    known = set(builtin) | set(feed.get("shots", {}))
    for d in feed["drops"]:
        w, m = d["id"], d["music"]
        tpl = d["outputTemplateID"]
        if tpl not in outputs:
            errors.append("%s: unknown outputTemplateID %r" % (w, tpl))
            need = None
        else:
            need = outputs[tpl]
        for s in d["shotIDs"]:
            if s not in known:
                errors.append("%s: unknown shot %r (not built in, and not defined in shots)" % (w, s))
        if any(s in known and s not in builtin for s in d["shotIDs"]):
            warns.append("%s: uses feed poses; app builds that cannot read them skip this drop" % w)
        if len(set(d["shotIDs"])) != len(d["shotIDs"]):
            warns.append("%s: a shot appears twice" % w)
        beats = m.get("beats")
        if need is not None and (len(beats or []) < need):
            errors.append("%s: %s needs at least %d beats, has %d" % (w, tpl, need, len(beats or [])))
        if beats:
            if any(b <= a for a, b in zip(beats, beats[1:])):
                errors.append("%s: beats must increase" % w)
            if tpl == "freeze-frame":
                warns.append("%s: freeze-frame ignores beats; use freeze-frame-beats" % w)
            elif len(beats) < len(d["shotIDs"]):
                warns.append("%s: %d beats for %d shots; the app falls back to even bpm spacing" % (w, len(beats), len(d["shotIDs"])))
            if m.get("duration") and beats[-1] > secs(m["duration"]):
                errors.append("%s: last beat %.2f s is past the sound length %s" % (w, beats[-1], m["duration"]))
        elif tpl != "freeze-frame":
            pass
        else:
            warns.append("%s: no beats, shots are spaced evenly from bpm" % w)
        if not m.get("soundURL"):  # null and empty both mean "search by text"
            warns.append("%s: no soundURL, users must search by text" % w)
        if now and drop_end(d) < now:
            warns.append("%s: already ended" % w)
    if now and not any(ts(d["startsAt"]) <= now < drop_end(d) for d in live):
        warns.append("no drop is active at %s: the app shows noActiveDrop" % now.isoformat())
    return errors, warns


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("feed")
    ap.add_argument("--schema", default=os.path.join(HERE, "feed.schema.json"))
    ap.add_argument("--builtin-shots", default=os.path.join(HERE, "builtin-shots.json"))
    ap.add_argument("--outputs", default=os.path.join(HERE, "outputs.json"))
    ap.add_argument("--now")
    a = ap.parse_args()
    feed = json.load(open(a.feed))
    schema = json.load(open(a.schema))
    builtin = set(json.load(open(a.builtin_shots)))
    outputs = json.load(open(a.outputs))
    now = ts(a.now) if a.now else None
    errors, warns = check(feed, schema, builtin, outputs, now)
    for w in warns:
        print("warn :", w)
    for e in errors:
        print("ERROR:", e)
    print("%d error(s), %d warning(s)" % (len(errors), len(warns)))
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
