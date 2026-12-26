#!/usr/bin/env python3
"""rollback.py - take a bad shoot out of the list and put a spare in its place.

  python schema/rollback.py                 pull the newest live shoot, here only, publish nothing
  python schema/rollback.py ID              pull this one instead, live or still to come
  python schema/rollback.py ID --with ID2   fill its place with this shoot instead of a spare
  python schema/rollback.py ID --pr         also open a pull request; merging it publishes

The replacement takes over the bad shoot's dates. The bad shoot goes into "blocked", so phones
stop offering their saved copy too. Every other shoot stays as it is. Without a spare the place
stays empty: people still have the other shoots.
"""
import argparse, copy, datetime, json, os, subprocess, sys

import validate as v


class RollbackError(Exception):
    pass


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def roll_back(index, now, make, bad=None, use=None):
    """Return (new list, bad id, replacement or None). `make(id, starts, ends)` builds a list entry."""
    current = [x for x in index["shoots"] if v.ts(x["endsAt"]) > now and x["id"] not in index["blocked"]]
    if bad:
        runs = [x for x in current if x["id"] == bad]
        if not runs:
            raise RollbackError("%s is not live or coming up. Available: %s" % (bad, ", ".join(sorted({x["id"] for x in current})) or "none"))
        pulled = min(runs, key=lambda x: v.ts(x["startsAt"]))
    else:
        live = [x for x in current if v.ts(x["startsAt"]) <= now]
        if not live:
            raise RollbackError("no shoot is live, so there is nothing to pull. Name one that is coming up")
        pulled = max(live, key=lambda x: v.ts(x["startsAt"]))
    bad, listed = pulled["id"], {x["id"] for x in current}
    if use and (use in listed or use in index["blocked"]):
        raise RollbackError("%s is already in the list" % use if use in listed else "%s is blocked" % use)
    spares = [i for i in index.get("spares", []) if i != bad]
    use = use or next((i for i in spares if i not in listed), None)
    entry = make(use, pulled["startsAt"], pulled["endsAt"]) if use else None

    new = copy.deepcopy(index)
    new.update(updatedAt=iso(now), blocked=index["blocked"] + [bad],
               shoots=sorted([x for x in new["shoots"] if x["id"] != bad] + ([entry] if entry else []), key=lambda x: v.ts(x["startsAt"])))
    if "spares" in index:
        new["spares"] = [i for i in spares if i != use]
    return new, bad, entry


def run(root, *cmd):
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise RollbackError("%s failed: %s" % (" ".join(cmd[:3]), (r.stderr or r.stdout).strip()))
    return r.stdout.strip()


def main(argv=None, root=v.ROOT, now=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bad", nargs="?", metavar="ID")
    ap.add_argument("--with", dest="use", metavar="ID2")
    ap.add_argument("--pr", action="store_true")
    a = ap.parse_args(argv)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    try:
        if run(root, "git", "status", "--porcelain", "--untracked-files=no"):
            raise RollbackError("there are uncommitted changes here. Commit or undo them first")
        run(root, "git", "fetch", "-q", "origin", "main")
        behind = run(root, "git", "rev-list", "--count", "HEAD..origin/main")
        if behind != "0":
            raise RollbackError("this copy is behind the live list. Run: git pull")
        if a.pr and run(root, "git", "rev-list", "--count", "origin/main..HEAD") != "0":
            raise RollbackError("this branch has other work on it. Run: git switch main")
        path = os.path.join(root, v.LIVE)
        if not os.path.isfile(path):
            raise RollbackError("there is no %s, so nothing is live" % v.LIVE)
        # Only the shape has to be right: a broken package may be the very reason for this.
        try:
            index = v.read_json(v.read(path))
            problems = v.check.check_index(index)
            for x in [] if problems else index["shoots"]:
                v.ts(x["startsAt"]), v.ts(x["endsAt"])
        except ValueError as e:
            problems = [str(e)]
        if problems:
            raise RollbackError("%s cannot be read:\n  %s" % (v.LIVE, "\n  ".join(problems)))
        def make(i, starts, ends):
            folders = [os.path.join(root, kind, i) for kind in ("shoots", "samples")]
            missing = [os.path.relpath(f, root) for f in folders if not os.path.isdir(f)]
            broken = ["there is no " + f for f in missing] or v.check_package(folders[0])[0] + v.check_samples(folders[1])[0]
            if broken:
                raise RollbackError("%s cannot be used, nothing changed:\n  %s" % (i, "\n  ".join(broken)))
            # The replacement is for the same app versions, so an older app doesn't suddenly show it.
            needs = next((x["needsApp"] for x in index["shoots"] if x["startsAt"] == starts), "1.0")
            return v.entry_for(root, i, starts, ends, needs)
        new, bad, entry = roll_back(index, now, make, a.bad, a.use)
        text = json.dumps(new, indent=2, ensure_ascii=False) + "\n"
        errors, warns = v.check_list(text, now, root)
        for w in warns:
            print("warn :", w)
        if errors:
            raise RollbackError("the new list has problems, nothing changed:\n  %s" % "\n  ".join(errors))
        branch = "rollback-" + now.strftime("%Y%m%d%H%M")
        if a.pr:
            run(root, "git", "switch", "-q", "-c", branch)
        with open(path, "w") as f:
            f.write(text)
        title = "Replace %s with %s" % (bad, entry["id"]) if entry else "Pull %s" % bad
        print("%s, until %s" % (title, entry["endsAt"]) if entry else title + ". There was no spare to take its place")
        if not a.pr:
            print("Changed %s here only. Commit and merge it to publish, or undo with: git checkout %s" % (v.LIVE, v.LIVE))
            return 0
        run(root, "git", "commit", "-q", "-m", title, "--", v.LIVE)
        run(root, "git", "push", "-q", "-u", "origin", branch)
        print(run(root, "gh", "pr", "create", "--base", "main", "--head", branch, "--title", title,
                  "--body", "Takes a bad shoot out of the list and blocks it. Merging publishes this."))
        print("Not live yet. Merge the pull request to publish.")
        return 0
    except RollbackError as e:
        print("ERROR:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
