#!/usr/bin/env python3
"""validate.py - check every package and sample video, and the lists that say when they run.

  python schema/validate.py                       everything in this repo
  python schema/validate.py --since origin/main   also refuse changes to published packages

Exit 0 = safe to publish. Exit 1 = do not publish. Warnings do not fail the run.
The recipe rules are in check.py. This file adds what a phone needs: every file present and
intact, and a list that points at the right packages.
"""
import argparse, datetime, glob, hashlib, json, os, re, subprocess, sys, zoneinfo

import check

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SITE = "https://sadogecrypto.github.io/drop-content/"  # where GitHub Pages serves this repo
LIVE = "shoots.json"
# The app refuses more than this (PackageStore.swift).
MAX_RECIPE, MAX_PACKAGE = 1_000_000, 80_000_000
MAX_SAMPLE = 5_000_000  # it plays the moment someone swipes to it
AT_ONCE, AHEAD = 5, 2   # shoots people can choose from, and shoots listed before they start
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")  # the only form the app reads
STARTS = {
    "jpg": lambda b: b[:3] == b"\xff\xd8\xff",
    "png": lambda b: b[:8] == b"\x89PNG\r\n\x1a\n",
    "m4a": lambda b: b[4:8] == b"ftyp",
    "mp4": lambda b: b[4:8] == b"ftyp",
    "mp3": lambda b: b[:3] == b"ID3" or (b[:1] == b"\xff" and b[1:2] >= b"\xe0"),
}

# Editing tools hide names, account ids and places in these parts of a picture or video.
HIDDEN = {
    "jpg": (b"Exif\0\0", b"http://ns.adobe.com/xap/", b"Photoshop 3.0\0"),
    "png": (b"tEXt", b"zTXt", b"iTXt", b"eXIf"),
    "mp4": (b"\xa9xyz", b"\xa9nam", b"\xa9ART", b"\xa9too", b"\xa9mak", b"com.apple.quicktime", b"c2pa", b"http://ns.adobe.com/xap/"),
}


def ts(s):
    if not DATE.fullmatch(s):
        raise ValueError("%r must look like 2027-01-08T00:00:00Z" % s)
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def read_json(data):
    """Strict: a repeated key or NaN means different things to different readers."""
    def pairs(items):
        d = dict(items)
        if len(d) != len(items):
            raise ValueError("a key is repeated")
        return d

    def constant(name):
        raise ValueError("%s is not a number" % name)
    return json.loads(data, object_pairs_hook=pairs, parse_constant=constant)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def address(shoot_id):
    return "%sshoots/%s/package.json" % (SITE, shoot_id)


def sample_address(shoot_id, song):
    return "%ssamples/%s/%s.mp4" % (SITE, shoot_id, song)


def entry_for(root, shoot_id, starts, ends, needs_app="1.0"):
    """The list entry for a package and its samples, exactly as the files are now."""
    data = read(os.path.join(root, "shoots", shoot_id, "package.json"))
    package, samples = read_json(data), {}
    for song in ("main", "backup"):
        path = os.path.join(root, "samples", shoot_id, song + ".mp4")
        if os.path.isfile(path):
            video = read(path)
            samples[song] = {"url": sample_address(shoot_id, song), "sha256": hashlib.sha256(video).hexdigest(), "bytes": len(video)}
    entry = {"id": shoot_id, "name": package["name"], "tagline": package.get("tagline"), "startsAt": starts, "endsAt": ends,
             "package": address(shoot_id), "sha256": hashlib.sha256(data).hexdigest(), "samples": samples, "needsApp": needs_app}
    return {k: x for k, x in entry.items() if x is not None}


def check_samples(folder):
    """Return (errors, warnings) for one folder in samples/."""
    errors, names = [], sorted(os.listdir(folder))
    for name in names:
        path = os.path.join(folder, name)
        if name not in ("main.mp4", "backup.mp4") or os.path.islink(path) or not os.path.isfile(path):
            errors.append("%s does not belong here. Only main.mp4 and backup.mp4 do" % name)
            continue
        data = read(path)
        if not STARTS["mp4"](data):
            errors.append("%s is not really a mp4 file" % name)
        if re.search(rb"hdlr.{8}soun", data, re.S):
            errors.append("%s has sound. This repo is public, so the song can't be in it" % name)
        if any(mark in data for mark in HIDDEN["mp4"]):
            errors.append("%s has hidden details in it, such as who made it. Remove them first" % name)
        if len(data) > MAX_SAMPLE:
            errors.append("%s is over 5 MB" % name)
    if "main.mp4" not in names:
        errors.append("main.mp4 is missing")
    return errors, []


def check_package(folder):
    """Return (errors, warnings) for one folder in shoots/."""
    name = os.path.basename(folder)
    recipe = os.path.join(folder, "package.json")
    if not os.path.isfile(recipe):
        return ["package.json is missing"], []
    data = read(recipe)
    if len(data) > MAX_RECIPE:
        return ["package.json is over 1 MB"], []
    try:
        package = read_json(data)
    except ValueError as e:
        return ["package.json cannot be read: %s" % e], []
    errors, warns, _ = check.check(package)
    if not isinstance(package, dict) or not isinstance(package.get("files"), dict):
        return errors, warns
    if package.get("id") != name:
        errors.append("the folder is %r but the package says %r" % (name, package.get("id")))

    found = set()
    for base, _, names in os.walk(folder):
        found |= {os.path.relpath(os.path.join(base, n), folder).replace(os.sep, "/") for n in names}
    for extra in sorted(found - set(package["files"]) - {"package.json"}):
        errors.append("%s is in the folder but not listed in files" % extra)
    total = 0
    for file, info in sorted(package["files"].items()):
        if file not in found:
            errors.append("%s is missing" % file)
            continue
        path = os.path.join(folder, file)
        if os.path.islink(path):
            errors.append("%s is a link, not a file" % file)
            continue
        data = read(path)
        total += len(data)
        if not isinstance(info, dict) or info.get("bytes") != len(data) or info.get("sha256") != hashlib.sha256(data).hexdigest():
            errors.append("%s does not match its size and fingerprint" % file)
        ending = file.rsplit(".", 1)[-1]
        if ending in STARTS and not STARTS[ending](data):
            errors.append("%s is not really a %s file" % (file, ending))
        if any(mark in data for mark in HIDDEN.get(ending, ())):
            errors.append("%s has hidden details in it, such as who made it. Remove them first" % file)
    if total > MAX_PACKAGE:
        errors.append("the package is over 80 MB")
    return errors, warns


def check_list(data, now, root):
    """Return (errors, warnings) for shoots.json, or a test list in staging/."""
    try:
        index = read_json(data)
    except ValueError as e:
        return ["cannot be read: %s" % e], []
    errors = []
    try:
        for s in [index["updatedAt"]] + [x[k] for x in index["shoots"] for k in ("startsAt", "endsAt")]:
            ts(s)
    except ValueError as e:
        errors.append(str(e))
    except (KeyError, TypeError):
        pass  # check_index says what is missing
    errors += check.check_index(index)
    if errors:
        return errors, []

    warns, shoots = [], sorted(index["shoots"], key=lambda x: ts(x["startsAt"]))
    for x in shoots:
        if x["package"] != address(x["id"]):
            errors.append("%s: package must be %s" % (x["id"], address(x["id"])))
            continue
        if not os.path.isfile(os.path.join(root, "shoots", x["id"], "package.json")):
            errors.append("%s: there is no shoots/%s" % (x["id"], x["id"]))
            continue
        if not os.path.isfile(os.path.join(root, "samples", x["id"], "main.mp4")):
            errors.append("%s: there is no samples/%s/main.mp4" % (x["id"], x["id"]))
            continue
        try:
            right = entry_for(root, x["id"], x["startsAt"], x["endsAt"], x["needsApp"])
        except (ValueError, KeyError, TypeError, AttributeError):
            errors.append("%s: its package cannot be read" % x["id"])
            continue
        for k in ("sha256", "name", "tagline", "samples"):
            if x.get(k) != right.get(k):
                errors.append("%s: %s must be %s" % (x["id"], k, json.dumps(right[k], ensure_ascii=False) if k in right else "left out"))
        if x["id"] in index["blocked"] and ts(x["endsAt"]) > now:
            warns.append("%s is blocked, so there is one shoot less on its dates" % x["id"])
    for i in index.get("spares", []):
        if i in index["blocked"]:
            errors.append("spares: %s is blocked" % i)
        elif not all(os.path.isfile(os.path.join(root, p)) for p in ("shoots/%s/package.json" % i, "samples/%s/main.mp4" % i)):
            errors.append("spares: %s needs a package and a main.mp4 sample" % i)
    if errors:
        return errors, warns
    return errors, warns + timing(index, now)


def timing(index, now):
    """Warnings about what people will see, and when."""
    warns, day = [], lambda t: t.strftime("%Y-%m-%d %H:%M")
    runs = sorted((ts(x["startsAt"]), ts(x["endsAt"]), x["id"]) for x in index["shoots"] if x["id"] not in index["blocked"])
    ahead = [r for r in runs if r[0] > now]
    if not any(z > now for _, z, _ in runs):
        return ["every shoot has ended"]
    # Later than the last start the list isn't finished yet, so fewer shoots there is normal.
    last = max([now] + [a for a, _, _ in ahead])
    for t in sorted({now} | {t for r in runs for t in r[:2] if now < t <= last}):
        live = sum(a <= t < z for a, z, _ in runs)
        if live < AT_ONCE:
            warns.append("%s from %s" % ("no shoot" if not live else "only %d of %d shoots" % (live, AT_ONCE), day(t)))
            break
    if len(ahead) < AHEAD:
        warns.append("only %d of the next %d shoots are listed" % (len(ahead), AHEAD))
    warns += ["%s and %s start together" % (x[2], y[2]) for x, y in zip(runs, runs[1:]) if x[0] == y[0] and y[1] > now]
    plan = index["schedule"]
    for a, _, i in ahead:
        local = a.astimezone(zoneinfo.ZoneInfo(plan["timeZone"]))
        if DAYS[local.weekday()] not in plan["days"] or local.strftime("%H:%M:%S") != plan["time"] + ":00":
            warns.append("%s starts on %s at %s, which is not on the schedule" % (i, DAYS[local.weekday()], local.strftime("%H:%M")))
    spares, listed = index.get("spares", []), {i for _, z, i in runs if z > now}
    warns += ["%s is a spare holding a place in the list" % i for i in spares if i in listed]
    if not set(spares) - listed:
        warns.append("there is no spare shoot left")
    return warns


def changed_packages(root, since):
    """Packages and samples that differ from `since` and still exist. Phones may already have them."""
    r = subprocess.run(["git", "diff", "--name-only", "--no-renames", "--diff-filter=MDT", since + "...HEAD", "--", "shoots/", "samples/"],
                       cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("ERROR: cannot compare with %s: %s" % (since, r.stderr.strip()))
    folders = {"/".join(line.split("/")[:2]) for line in r.stdout.splitlines()}
    return sorted(f for f in folders if os.path.isdir(os.path.join(root, f)))


def refreshed(root):
    """What was swapped on purpose: "id" -> fingerprint of the exact new package.json, "samples/id" -> of the exact new videos."""
    path = os.path.join(root, "schema", "refreshed.json")
    return read_json(read(path)) if os.path.isfile(path) else {}


def videos_mark(folder):
    """One fingerprint for all the videos in a samples folder."""
    return hashlib.sha256("".join("%s %s\n" % (n, hashlib.sha256(read(os.path.join(folder, n))).hexdigest()) for n in sorted(os.listdir(folder))).encode()).hexdigest()


def validate(root, now, since=None):
    """Check the whole repo. Yields (name, errors, warnings)."""
    changed = changed_packages(root, since) if since else []
    meant = refreshed(root)
    for kind, look in (("shoots", check_package), ("samples", check_samples)):
        for folder in sorted(p for p in glob.glob(os.path.join(root, kind, "*")) if os.path.isdir(p)):
            name = "%s/%s" % (kind, os.path.basename(folder))
            errors, warns = look(folder)
            recipe = os.path.join(folder, "package.json")
            if kind == "shoots":
                on_purpose = os.path.isfile(recipe) and meant.get(os.path.basename(folder)) == hashlib.sha256(read(recipe)).hexdigest()
            else:
                on_purpose = not errors and meant.get(name) == videos_mark(folder)
            if name in changed and not on_purpose:
                errors.append("what is published never changes. Give the new version a new id")
            yield name, errors, warns
    lists = [LIVE] + sorted(os.path.relpath(p, root) for p in glob.glob(os.path.join(root, "staging", "*.json")))
    for name in lists:
        path = os.path.join(root, name)
        if os.path.isfile(path):
            yield (name,) + check_list(read(path), now, root)


def main(argv=None, root=ROOT, now=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", metavar="REF")
    a = ap.parse_args(argv)
    bad = False
    for name, errors, warns in validate(root, now or datetime.datetime.now(datetime.timezone.utc), a.since):
        print("%-6s %s" % ("ERROR" if errors else "ok", name))
        for w in warns:
            print("  warn :", w)
        for e in errors:
            print("  ERROR:", e)
        bad |= bool(errors)
    if not os.path.isfile(os.path.join(root, LIVE)):
        print("There is no %s yet, so the app offers the shoot that comes with it." % LIVE)
    return int(bad)


if __name__ == "__main__":
    sys.exit(main())
