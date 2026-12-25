#!/usr/bin/env python3
"""validate.py - check every weekly package and the lists that say when they run.

  python schema/validate.py                       everything in this repo
  python schema/validate.py --since origin/main   also refuse changes to published packages

Exit 0 = safe to publish. Exit 1 = do not publish. Warnings do not fail the run.
The recipe rules are in check.py. This file adds what a phone needs: every file present and
intact, and a list that points at the right packages.
"""
import argparse, datetime, glob, hashlib, json, os, re, subprocess, sys

import check

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SITE = "https://sadogecrypto.github.io/drop-content/"  # where GitHub Pages serves this repo
LIVE = "shoots.json"
# The app refuses more than this (PackageStore.swift).
MAX_RECIPE, MAX_PACKAGE = 1_000_000, 80_000_000
DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")  # the only form the app reads
STARTS = {
    "jpg": lambda b: b[:3] == b"\xff\xd8\xff",
    "png": lambda b: b[:8] == b"\x89PNG\r\n\x1a\n",
    "m4a": lambda b: b[4:8] == b"ftyp",
    "mp3": lambda b: b[:3] == b"ID3" or (b[:1] == b"\xff" and b[1:2] >= b"\xe0"),
}

# Editing tools hide names, account ids and places in these parts of a picture.
HIDDEN = {
    "jpg": (b"Exif\0\0", b"http://ns.adobe.com/xap/", b"Photoshop 3.0\0"),
    "png": (b"tEXt", b"zTXt", b"iTXt", b"eXIf"),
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
        path = os.path.join(root, "shoots", x["id"], "package.json")
        if not os.path.isfile(path):
            errors.append("%s: there is no shoots/%s" % (x["id"], x["id"]))
        elif hashlib.sha256(read(path)).hexdigest() != x["sha256"]:
            errors.append("%s: sha256 must be %s" % (x["id"], hashlib.sha256(read(path)).hexdigest()))
        if x["id"] in index["blocked"] and ts(x["endsAt"]) > now:
            warns.append("%s is blocked, so people get an earlier shoot on its dates" % x["id"])

    covered = now
    for x in shoots:
        if ts(x["endsAt"]) <= now:
            continue
        if ts(x["startsAt"]) > covered:
            warns.append("no shoot from %s to %s" % (covered.strftime("%Y-%m-%d %H:%M"), x["startsAt"]))
        covered = ts(x["endsAt"])
    if covered == now:
        warns.append("every shoot has ended")
    return errors, warns


def changed_packages(root, since):
    """Packages that differ from `since` and still exist. Phones may already have them."""
    r = subprocess.run(["git", "diff", "--name-only", "--no-renames", "--diff-filter=MDT", since + "...HEAD", "--", "shoots/"],
                       cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("ERROR: cannot compare with %s: %s" % (since, r.stderr.strip()))
    folders = {line.split("/")[1] for line in r.stdout.splitlines()}
    return sorted(f for f in folders if os.path.isdir(os.path.join(root, "shoots", f)))


def validate(root, now, since=None):
    """Check the whole repo. Yields (name, errors, warnings)."""
    changed = changed_packages(root, since) if since else []
    for folder in sorted(glob.glob(os.path.join(root, "shoots", "*"))):
        name = os.path.basename(folder)
        errors, warns = check_package(folder)
        if name in changed:
            errors.append("a published package never changes. Give the new version a new id")
        yield "shoots/" + name, errors, warns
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
