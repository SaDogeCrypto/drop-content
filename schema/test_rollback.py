#!/usr/bin/env python3
"""Tests for rollback.py. Run: python schema/test_rollback.py"""
import contextlib, copy, io, json, os, shutil, subprocess, tempfile, unittest

import rollback as rb
import validate_feed as vf

NOW = vf.ts("2027-01-13T09:30:45Z")


def drop(i, start, **extra):
    return dict({"id": i, "dropName": i, "startsAt": start, "duration": 604800,
                 "shotIDs": ["front_neutral", "head_tilt"], "outputTemplateID": "freeze-frame",
                 "music": {"title": "t", "artistName": "a", "duration": "0:17", "searchQuery": "q",
                           "suggestedCaption": "c", "bpm": 75}}, **extra)


def feed(*drops, **extra):
    return dict({"version": 1, "generatedAt": "2027-01-01T00:00:00Z", "drops": list(drops)}, **extra)


W1, W2 = drop("w1", "2026-12-28T00:00:00Z"), drop("w2", "2027-01-04T00:00:00Z")
W3, W4 = drop("w3", "2027-01-11T00:00:00Z"), drop("w4", "2027-01-18T00:00:00Z")
POSE = {"name": "P", "cue": "Hold it there", "text": "Hold", "framing": "close_up",
        "imageURL": "https://example.com/p.jpg"}


class RollBackTests(unittest.TestCase):
    past = [feed(W3), feed(W2), feed(W1)]

    def assertValid(self, f, now=NOW):
        errors, _ = vf.check(f, rb.load("feed.schema.json"), set(rb.load("builtin-shots.json")),
                             rb.load("outputs.json"), now)
        self.assertEqual(errors, [])

    def test_restores_last_week_for_the_rest_of_this_one(self):
        current = feed(W3, W4, minAppVersion="1.1")
        before = copy.deepcopy(current)
        new, bad, old = rb.roll_back(current, self.past, NOW)
        self.assertEqual((bad, old), ("w3", "w2"))
        d = new["drops"][0]
        self.assertEqual((d["id"], d["startsAt"]), ("w2-rb202701130930", "2027-01-13T09:30:00Z"))
        self.assertEqual(vf.drop_end(d), vf.ts(W4["startsAt"]))
        self.assertEqual(new["drops"][1], W4)
        self.assertEqual((new["killDropIDs"], new["minAppVersion"]), (["w3"], "1.1"))
        self.assertEqual(current, before)
        self.assertValid(new)

    def test_rolling_back_twice_goes_further_back(self):
        once, _, _ = rb.roll_back(feed(W3), self.past, NOW)
        later = NOW + rb.datetime.timedelta(hours=1)
        new, _, old = rb.roll_back(once, [once] + self.past, later)
        self.assertEqual(old, "w1")
        self.assertEqual(new["killDropIDs"], ["w3", "w2-rb202701130930", "w2"])
        self.assertValid(new, later)

    def test_previous_week_still_listed_in_the_feed(self):
        new, _, old = rb.roll_back(feed(W2, W3), [], NOW)
        self.assertEqual((old, len(new["drops"])), ("w2", 1))

    def test_expired_drop_gets_a_week_or_until_the_next_one(self):
        late = vf.ts("2027-01-20T00:00:00Z")
        new, _, _ = rb.roll_back(feed(W3), self.past, late)
        self.assertEqual(new["drops"][0]["duration"], 604800)
        nxt = drop("w5", "2027-01-22T00:00:00Z")
        new, _, _ = rb.roll_back(feed(W3, nxt), self.past, late)
        self.assertEqual(new["drops"][0]["duration"], 2 * 86400)

    def test_choose_a_drop(self):
        self.assertEqual(rb.roll_back(feed(W3), self.past, NOW, "w1")[2], "w1")
        with self.assertRaisesRegex(rb.RollbackError, "Available: w1, w2"):
            rb.roll_back(feed(W3), self.past, NOW, "nope")

    def test_nothing_to_go_back_to(self):
        with self.assertRaisesRegex(rb.RollbackError, "no earlier drop"):
            rb.roll_back(feed(W3), [feed(W3)], NOW)
        with self.assertRaisesRegex(rb.RollbackError, "nothing to roll back"):
            rb.roll_back(feed(W4), self.past, NOW)

    def test_blocked_drops_are_never_restored(self):
        self.assertEqual(rb.roll_back(feed(W3, killDropIDs=["w2"]), self.past, NOW)[2], "w1")

    def test_poses_come_back_with_their_drop(self):
        old = feed(drop("w2", W2["startsAt"], shotIDs=["front_neutral", "p"]), shots={"p": POSE})
        new, _, _ = rb.roll_back(feed(W3, shots={"unused": POSE}), [old], NOW)
        self.assertEqual(new["shots"], {"p": POSE})
        self.assertValid(new)
        nxt = drop("w4", W4["startsAt"], shotIDs=["front_neutral", "p"])
        with self.assertRaisesRegex(rb.RollbackError, "has changed since"):
            rb.roll_back(feed(W3, nxt, shots={"p": dict(POSE, cue="Other")}), [old], NOW)


class CommandTests(unittest.TestCase):
    """The whole command, against a throwaway repo and a stand-in for gh."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = os.path.join(self.tmp, "repo")
        self.git("init", "-q", "--bare", "-b", "main", os.path.join(self.tmp, "remote"), cwd=self.tmp)
        self.git("init", "-q", "-b", "main", self.root, cwd=self.tmp)
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "commit.gpgsign", "false")
        self.git("remote", "add", "origin", os.path.join(self.tmp, "remote"))
        for f in (feed(W2), feed(W3)):
            self.publish(json.dumps(f))
        bin_dir = os.path.join(self.tmp, "bin")
        os.mkdir(bin_dir)
        with open(os.path.join(bin_dir, "gh"), "w") as f:
            f.write("#!/bin/sh\necho https://example.com/pr\n")
        os.chmod(f.name, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = bin_dir + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)

    def git(self, *args, cwd=None):
        return subprocess.run(("git",) + args, cwd=cwd or self.root, check=True,
                              capture_output=True, text=True).stdout.strip()

    def path(self):
        return os.path.join(self.root, rb.FEED)

    def publish(self, text):
        with open(self.path(), "w") as f:
            f.write(text)
        self.git("add", rb.FEED)
        self.git("commit", "-qm", "feed")
        self.git("push", "-q", "origin", "main")

    def command(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rb.main(list(args), self.root, NOW)
        return code, out.getvalue()

    def live_id(self, ref=None):
        if ref:
            text = self.git("show", "%s:%s" % (ref, rb.FEED))
        else:
            with open(self.path()) as f:
                text = f.read()
        return json.loads(text)["drops"][0]["id"]

    def test_default_changes_only_the_local_file(self):
        code, out = self.command()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.live_id(), "w2-rb202701130930")
        self.assertEqual(self.live_id("origin/main"), "w3")
        self.assertEqual(self.git("branch", "--show-current"), "main")

    def test_pr_pushes_a_branch_and_leaves_main_alone(self):
        code, out = self.command("--pr")
        self.assertEqual(code, 0, out)
        self.assertIn("https://example.com/pr", out)
        self.assertEqual(self.live_id("origin/rollback-202701130930"), "w2-rb202701130930")
        self.assertEqual(self.live_id("origin/main"), "w3")

    def test_an_unreadable_past_feed_is_skipped(self):
        self.publish("not json")
        self.publish(json.dumps(feed(W3)))
        self.assertEqual(self.command()[0], 0)

    def test_an_archived_drop_can_be_restored(self):
        os.mkdir(os.path.join(self.root, "archive"))
        with open(os.path.join(self.root, "archive", "w1.json"), "w") as f:
            json.dump(feed(W1), f)
        self.assertEqual(self.command("--to", "w1")[0], 0)

    def test_an_invalid_old_drop_changes_nothing(self):
        self.publish(json.dumps(feed(drop("w2", W2["startsAt"], shotIDs=["front_neutral", "gone"]))))
        self.publish(json.dumps(feed(W3)))
        code, out = self.command("--pr")
        self.assertEqual(code, 1)
        self.assertIn("unknown shot 'gone'", out)
        self.assertEqual((self.live_id(), self.git("branch", "--show-current")), ("w3", "main"))

    def test_refuses_with_uncommitted_changes(self):
        with open(self.path(), "a") as f:
            f.write("\n")
        self.assertIn("uncommitted", self.command()[1])

    def test_refuses_when_behind_the_live_feed(self):
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.assertIn("behind", self.command()[1])


if __name__ == "__main__":
    unittest.main()
