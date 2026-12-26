#!/usr/bin/env python3
"""Tests for rollback.py. Run: python schema/test_rollback.py"""
import contextlib, copy, io, json, os, shutil, subprocess, tempfile, unittest

import fixtures as fx
import rollback as rb
import validate as v

NOW = v.ts("2027-01-13T09:30:00Z")
# w1 has left, w2 and w3 are live, w4 is still to come. s1 and s2 are spares.
DATES = {"w1": ("2026-12-15", "2027-01-01"), "w2": ("2026-12-29", "2027-01-15"),
         "w3": ("2027-01-12", "2027-01-29"), "w4": ("2027-01-15", "2027-02-02")}


class RollBackTests(unittest.TestCase):
    def setUp(self):
        self.w1, self.w2, self.w3, self.w4 = self.all = [fx.entry("/nowhere", i, *DATES[i]) for i in DATES]

    def pull(self, index, bad=None, use=None):
        return rb.roll_back(index, NOW, lambda i, a, z: dict(fx.entry("/nowhere", i, "x", "x"), startsAt=a, endsAt=z), bad, use)

    def test_a_spare_takes_the_newest_live_shoots_place(self):
        index = fx.listing(*self.all, spares=["s1", "s2"], minAppVersion="1.0")
        before = copy.deepcopy(index)
        new, bad, entry = self.pull(index)
        self.assertEqual((bad, entry["id"], entry["startsAt"], entry["endsAt"]), ("w3", "s1", self.w3["startsAt"], self.w3["endsAt"]))
        self.assertEqual(new["shoots"], [self.w1, self.w2, entry, self.w4])
        self.assertEqual((new["blocked"], new["spares"], new["minAppVersion"], new["schedule"]), (["w3"], ["s2"], "1.0", fx.SCHEDULE))
        self.assertEqual((new["updatedAt"], index), ("2027-01-13T09:30:00Z", before))

    def test_pull_one_by_name(self):
        for i in ("w2", "w4"):
            new, bad, entry = self.pull(fx.listing(*self.all, spares=["s1"]), i)
            self.assertEqual((bad, entry["startsAt"], len(new["shoots"])), (i, DATES[i][0] + "T00:00:00Z", 4))

    def test_twice_uses_the_next_spare(self):
        once = self.pull(fx.listing(*self.all, spares=["s1", "s2"]))[0]
        new, bad, entry = self.pull(once)
        self.assertEqual((bad, entry["id"], new["blocked"], new["spares"]), ("s1", "s2", ["w3", "s1"], []))

    def test_without_a_spare_the_place_stays_empty(self):
        for extra in ({}, {"spares": []}, {"spares": ["w3"]}, {"spares": ["w4"]}):  # w4 already holds a place
            new, _, entry = self.pull(fx.listing(*self.all, **extra))
            self.assertEqual((entry, [x["id"] for x in new["shoots"]], new["blocked"]), (None, ["w1", "w2", "w4"], ["w3"]))

    def test_choose_the_replacement(self):
        new, _, entry = self.pull(fx.listing(*self.all, spares=["s1"]), use="w1")
        self.assertEqual((entry["id"], new["spares"], [x["id"] for x in new["shoots"]]), ("w1", ["s1"], ["w1", "w2", "w1", "w4"]))

    def test_refusals(self):
        for want, index, bad, use in (("w1 is not live or coming up. Available: w2, w3, w4$", fx.listing(*self.all), "w1", None),
                                      ("w2 is already in the list", fx.listing(*self.all), None, "w2"),
                                      ("s1 is blocked", fx.listing(*self.all, blocked=["s1"]), None, "s1"),
                                      ("nothing to pull", fx.listing(self.w1, self.w4), None, None)):
            with self.subTest(want), self.assertRaisesRegex(rb.RollbackError, want):
                self.pull(index, bad, use)


class CommandTests(unittest.TestCase):
    """The whole command, against a throwaway repo and a stand-in for gh."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = os.path.join(self.tmp, "repo")
        self.git("init", "-q", "--bare", "-b", "main", os.path.join(self.tmp, "remote"), cwd=self.tmp)
        self.git("init", "-q", "-b", "main", self.root, cwd=self.tmp)
        for k, x in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
            self.git("config", k, x)
        self.git("remote", "add", "origin", os.path.join(self.tmp, "remote"))
        for i in ("w2", "w3", "s1"):
            fx.add_package(self.root, i)
        self.w2, self.w3 = (fx.entry(self.root, i, *DATES[i]) for i in ("w2", "w3"))
        self.publish(fx.listing(self.w2, self.w3, spares=["s1"]))
        bin_dir = os.path.join(self.tmp, "bin")
        os.mkdir(bin_dir)
        with open(os.path.join(bin_dir, "gh"), "w") as f:
            f.write("#!/bin/sh\necho https://example.com/pr\n")
        os.chmod(f.name, 0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = bin_dir + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)

    def git(self, *args, cwd=None):
        return subprocess.run(("git",) + args, cwd=cwd or self.root, check=True, capture_output=True, text=True).stdout.strip()

    def publish(self, index):
        text = index if isinstance(index, str) else json.dumps(index)
        fx.write(os.path.join(self.root, v.LIVE), text.encode())
        self.git("add", "."), self.git("commit", "-qm", "list"), self.git("push", "-q", "origin", "main")

    def command(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = rb.main(list(args), self.root, NOW)
        return code, out.getvalue()

    def blocked(self, ref="HEAD"):
        return json.loads(self.git("show", "%s:%s" % (ref, v.LIVE)))["blocked"]

    def test_default_changes_only_the_local_file(self):
        code, out = self.command()
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(v.read(os.path.join(self.root, v.LIVE)))["blocked"], ["w3"])
        self.assertEqual((self.blocked("origin/main"), self.git("branch", "--show-current")), ([], "main"))
        self.assertEqual(v.check_list(v.read(os.path.join(self.root, v.LIVE)), NOW, self.root)[0], [])
        self.assertIn("Replace w3 with s1, until 2027-01-29", out)

    def test_the_replacement_is_for_the_same_app_versions(self):
        self.publish(fx.listing(self.w2, dict(self.w3, needsApp="1.1"), spares=["s1"]))
        code, out = self.command()
        self.assertEqual(code, 0, out)
        shoots = json.loads(v.read(os.path.join(self.root, v.LIVE)))["shoots"]
        self.assertEqual({x["id"]: x["needsApp"] for x in shoots}["s1"], "1.1")

    def test_pr_pushes_a_branch_and_leaves_main_alone(self):
        code, out = self.command("--pr")
        self.assertEqual(code, 0, out)
        self.assertIn("https://example.com/pr", out)
        self.assertEqual((self.blocked("origin/rollback-202701130930"), self.blocked("origin/main")), (["w3"], []))

    def test_works_when_the_bad_package_is_broken(self):
        self.publish(fx.listing(self.w2, dict(self.w3, sha256="0" * 64), spares=["s1"]))
        shutil.rmtree(os.path.join(self.root, "shoots", "w3"))
        self.git("commit", "-qam", "gone"), self.git("push", "-q", "origin", "main")
        self.assertEqual(self.command()[0], 0)

    def test_no_spare_left(self):
        self.publish(fx.listing(self.w2, self.w3))
        code, out = self.command("w2", "--pr")
        self.assertEqual(code, 0, out)
        self.assertIn("no spare", out)
        self.assertEqual(self.blocked("origin/rollback-202701130930"), ["w2"])

    def test_a_broken_spare_changes_nothing(self):
        fx.write(os.path.join(self.root, "shoots", "s1", "poses", "a.jpg"), b"broken")
        self.git("commit", "-qam", "oops"), self.git("push", "-q", "origin", "main")
        code, out = self.command("--pr")
        self.assertEqual(code, 1)
        self.assertIn("nothing changed", out)
        self.assertIn("there is no shoots/zz", self.command("--with", "zz")[1])
        self.assertEqual((self.git("branch", "--show-current"), self.git("status", "--porcelain")), ("main", ""))

    def test_an_unreadable_list(self):
        self.publish("not json")
        self.assertIn("cannot be read", self.command()[1])

    def test_nothing_is_live(self):
        self.git("rm", "-q", v.LIVE), self.git("commit", "-qm", "x"), self.git("push", "-q", "origin", "main")
        self.assertIn("nothing is live", self.command()[1])

    def test_refuses_with_uncommitted_changes(self):
        with open(os.path.join(self.root, v.LIVE), "a") as f:
            f.write("\n")
        self.assertIn("uncommitted", self.command()[1])

    def test_refuses_when_behind_the_live_list(self):
        self.publish(fx.listing(self.w2, self.w3, minAppVersion="1.0"))
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.assertIn("behind", self.command()[1])


if __name__ == "__main__":
    unittest.main()
