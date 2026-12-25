#!/usr/bin/env python3
"""rollback.py - replace the drop that is live now with the one before it.

  python schema/rollback.py             change weekly-drop-feed.json here, publish nothing
  python schema/rollback.py --pr        also open a pull request; merging it publishes
  python schema/rollback.py --to ID     bring back this drop instead of the previous one

Earlier drops come from archive/ and from the git history of weekly-drop-feed.json.
The old drop's dates have passed, so it returns under a new id, starting now and ending
when the bad drop would have. The bad drop goes into killDropIDs, so phones stop showing
their saved copy too. Drops that have not started yet, and minAppVersion, stay as they are.
"""
import argparse, copy, datetime, glob, json, os, re, subprocess, sys

import validate_feed as vf

FEED = "weekly-drop-feed.json"
WEEK = datetime.timedelta(days=7)
MARK = re.compile(r"-rb\d{12}$")  # added to the id of a drop that was brought back


class RollbackError(Exception):
    pass


def origin(drop_id):
    return MARK.sub("", drop_id)


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def roll_back(feed, past_feeds, now, to=None):
    """Return (new feed, bad drop id, restored drop's original id). past_feeds is newest first."""
    now = now.replace(second=0, microsecond=0)
    killed = list(feed.get("killDropIDs", []))
    started = [d for d in feed["drops"] if vf.ts(d["startsAt"]) <= now and d["id"] not in killed]
    if not started:
        raise RollbackError("no drop in the feed has started, so there is nothing to roll back")
    bad = max(started, key=lambda d: vf.ts(d["startsAt"]))
    upcoming = [d for d in feed["drops"] if vf.ts(d["startsAt"]) > now]
    skip = set(killed) | {bad["id"], origin(bad["id"])} | {d["id"] for d in upcoming}

    found = {}  # id -> (drop, the feed it came from); the newest version of each drop wins
    for source in [feed] + past_feeds:
        for d in source.get("drops", []):
            if d["id"] not in skip and not MARK.search(d["id"]) and vf.ts(d["startsAt"]) <= now:
                found.setdefault(d["id"], (d, source))
    if to:
        if to not in found:
            raise RollbackError("cannot bring back %r. Available: %s" % (to, ", ".join(sorted(found)) or "none"))
        old, source = found[to]
    elif found:
        old, source = max(found.values(), key=lambda x: vf.ts(x[0]["startsAt"]))
    else:
        raise RollbackError("there is no earlier drop to go back to")

    end = vf.drop_end(bad)
    if end <= now:
        end = min([now + WEEK] + [vf.ts(d["startsAt"]) for d in upcoming])
    drop = copy.deepcopy(old)
    drop["id"] = "%s-rb%s" % (old["id"], now.strftime("%Y%m%d%H%M"))
    drop["startsAt"] = iso(now)
    drop.pop("endsAt", None)
    drop["duration"] = int((end - now).total_seconds())

    new = copy.deepcopy(feed)
    new["generatedAt"] = iso(now)
    new["drops"] = [drop] + copy.deepcopy(upcoming)
    new["killDropIDs"] = killed + [i for i in dict.fromkeys([bad["id"], origin(bad["id"])]) if i not in killed]

    shots, old_shots = feed.get("shots", {}), source.get("shots", {})
    keep = {s: shots[s] for d in upcoming for s in d["shotIDs"] if s in shots}
    for s in drop["shotIDs"]:
        if s in old_shots:
            if s in keep and keep[s] != old_shots[s]:
                raise RollbackError("pose %r has changed since, and an upcoming drop uses the new version" % s)
            keep[s] = old_shots[s]
    new.pop("shots", None)
    if keep:
        new["shots"] = keep
    return new, bad["id"], old["id"]


def run(root, *cmd):
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise RollbackError("%s failed: %s" % (" ".join(cmd[:3]), (r.stderr or r.stdout).strip()))
    return r.stdout.strip()


def read_past(root):
    if run(root, "git", "rev-parse", "--is-shallow-repository") == "true":
        raise RollbackError("this copy has no full history. Run: git fetch --unshallow")
    texts = [run(root, "git", "show", "%s:%s" % (c, FEED))
             for c in run(root, "git", "log", "--diff-filter=AM", "--format=%H", "--", FEED).split()]
    for path in sorted(glob.glob(os.path.join(root, "archive", "*.json")), reverse=True):
        with open(path) as f:
            texts.append(f.read())
    feeds = []
    for t in texts:
        try:
            f = json.loads(t)
            [(d["id"], d["shotIDs"], vf.ts(d["startsAt"])) for d in f["drops"]]
            feeds.append(f)
        except (ValueError, KeyError, TypeError, AttributeError):
            print("warn : skipped a past feed that cannot be read")
    return feeds


def load(name):
    with open(os.path.join(vf.HERE, name)) as f:
        return json.load(f)


def main(argv=None, root=vf.ROOT, now=None):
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
            raise RollbackError("this copy is behind the live feed. Run: git pull")
        if a.pr and run(root, "git", "rev-list", "--count", "origin/main..HEAD") != "0":
            raise RollbackError("this branch has other work on it. Run: git switch main")
        path = os.path.join(root, FEED)
        with open(path) as f:
            feed = json.load(f)
        new, bad, old = roll_back(feed, read_past(root), now, a.to)
        errors, warns = vf.check(new, load("feed.schema.json"), set(load("builtin-shots.json")),
                                 load("outputs.json"), now, root)
        for w in warns:
            print("warn :", w)
        if errors:
            raise RollbackError("the older drop is not valid any more, nothing changed:\n  " + "\n  ".join(errors))
        branch = "rollback-" + now.strftime("%Y%m%d%H%M")
        if a.pr:
            run(root, "git", "switch", "-q", "-c", branch)
        with open(path, "w") as f:
            f.write(json.dumps(new, indent=2, ensure_ascii=False) + "\n")
        title = "Roll back %s to %s" % (bad, old)
        print("%s, until %s" % (title, iso(vf.drop_end(new["drops"][0]))))
        if not a.pr:
            print("Changed %s here only. Commit and merge it to publish, or undo with: git checkout %s" % (FEED, FEED))
            return 0
        run(root, "git", "commit", "-q", "-m", title, "--", FEED)
        run(root, "git", "push", "-q", "-u", "origin", branch)
        print(run(root, "gh", "pr", "create", "--base", "main", "--head", branch, "--title", title,
                  "--body", "Replaces the live drop with an earlier one and blocks the bad one. Merging publishes it."))
        print("Not live yet. Merge the pull request to publish.")
        return 0
    except RollbackError as e:
        print("ERROR:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
