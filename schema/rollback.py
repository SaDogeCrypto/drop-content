#!/usr/bin/env python3
"""rollback.py - replace the shoot that is live now with the one before it.

  python schema/rollback.py             change shoots.json here, publish nothing
  python schema/rollback.py --pr        also open a pull request; merging it publishes
  python schema/rollback.py --to ID     bring back this shoot instead of the previous one

Packages never change, so the earlier shoot comes back as it was, on the bad one's dates. The
bad shoot goes into "blocked", so phones stop showing their saved copy too. Shoots that have
not started yet, and minAppVersion, stay as they are.
"""
import argparse, copy, datetime, json, os, subprocess, sys

import validate as v

WEEK = datetime.timedelta(days=7)


class RollbackError(Exception):
    pass


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def roll_back(index, past, now, to=None):
    """Return (new list, bad id, restored entry). `past` holds earlier versions of the list."""
    now = now.replace(second=0, microsecond=0)
    blocked = list(index["blocked"])
    started = [x for x in index["shoots"] if v.ts(x["startsAt"]) <= now and x["id"] not in blocked]
    if not started:
        raise RollbackError("no shoot in the list has started, so there is nothing to roll back")
    bad = max(started, key=lambda x: v.ts(x["startsAt"]))

    found = {}  # id -> its latest run
    for source in [index] + past:
        for x in source["shoots"]:
            if x["id"] in blocked or x["id"] == bad["id"] or v.ts(x["startsAt"]) > now:
                continue
            if x["id"] not in found or v.ts(x["startsAt"]) > v.ts(found[x["id"]]["startsAt"]):
                found[x["id"]] = x
    if to and to not in found:
        raise RollbackError("cannot bring back %r. Available: %s" % (to, ", ".join(sorted(found)) or "none"))
    if not found:
        raise RollbackError("there is no earlier shoot to go back to")
    old = found[to] if to else max(found.values(), key=lambda x: v.ts(x["startsAt"]))

    keep = [x for x in index["shoots"] if x["id"] != bad["id"]]
    entry = dict(old, startsAt=bad["startsAt"], endsAt=bad["endsAt"])
    if v.ts(bad["endsAt"]) <= now:
        later = [v.ts(x["startsAt"]) for x in keep if v.ts(x["startsAt"]) > now]
        entry.update(startsAt=iso(now), endsAt=iso(min([now + WEEK] + later)))
    new = copy.deepcopy(index)
    new.update(updatedAt=iso(now), blocked=blocked + [bad["id"]],
               shoots=sorted(keep + [entry], key=lambda x: v.ts(x["startsAt"])))
    return new, bad["id"], entry


def run(root, *cmd):
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise RollbackError("%s failed: %s" % (" ".join(cmd[:3]), (r.stderr or r.stdout).strip()))
    return r.stdout.strip()


def read_past(root):
    if run(root, "git", "rev-parse", "--is-shallow-repository") == "true":
        raise RollbackError("this copy has no full history. Run: git fetch --unshallow")
    past = []
    for c in run(root, "git", "log", "--diff-filter=AM", "--format=%H", "--", v.LIVE).split():
        try:
            index = v.read_json(run(root, "git", "show", "%s:%s" % (c, v.LIVE)))
            [(x["id"], x["package"], x["sha256"], v.ts(x["startsAt"])) for x in index["shoots"]]
            past.append(index)
        except (ValueError, KeyError, TypeError):
            print("warn : skipped an earlier list that cannot be read")
    return past


def main(argv=None, root=v.ROOT, now=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pr", action="store_true")
    ap.add_argument("--to", metavar="ID")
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
        new, bad, entry = roll_back(index, read_past(root), now, a.to)
        old, text = entry["id"], json.dumps(new, indent=2, ensure_ascii=False) + "\n"
        errors, warns = v.check_list(text, now, root)
        if not errors:
            errors, _ = v.check_package(os.path.join(root, "shoots", old))
        for w in warns:
            print("warn :", w)
        if errors:
            raise RollbackError("%s cannot be used any more, nothing changed:\n  %s" % (old, "\n  ".join(errors)))
        branch = "rollback-" + now.strftime("%Y%m%d%H%M")
        if a.pr:
            run(root, "git", "switch", "-q", "-c", branch)
        with open(path, "w") as f:
            f.write(text)
        title = "Roll back %s to %s" % (bad, old)
        print("%s, until %s" % (title, entry["endsAt"]))
        if not a.pr:
            print("Changed %s here only. Commit and merge it to publish, or undo with: git checkout %s" % (v.LIVE, v.LIVE))
            return 0
        run(root, "git", "commit", "-q", "-m", title, "--", v.LIVE)
        run(root, "git", "push", "-q", "-u", "origin", branch)
        print(run(root, "gh", "pr", "create", "--base", "main", "--head", branch, "--title", title,
                  "--body", "Replaces the live shoot with an earlier one and blocks the bad one. Merging publishes it."))
        print("Not live yet. Merge the pull request to publish.")
        return 0
    except RollbackError as e:
        print("ERROR:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
