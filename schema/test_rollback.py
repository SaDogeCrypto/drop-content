#!/usr/bin/env python3
"""Tests for rollback.py. Run: python schema/test_rollback.py"""
import contextlib, copy, io, json, os, shutil, subprocess, tempfile, unittest

import fixtures as fx
import rollback as rb
import validate as v

NOW = v.ts("2027-01-13T09:30:00Z")
DATES = {"w1": ("2026-12-28", "2027-01-04"), "w2": ("2027-01-04", "2027-01-11"),
         "w3": ("2027-01-11", "2027-01-18"), "w4": ("2027-01-18", "2027-01-25")}


class RollBackTests(unittest.TestCase):
    def setUp(self):
        self.w1, self.w2, self.w3, self.w4 = (fx.entry("/nowhere", i, *DATES[i]) for i in ("w1", "w2", "w3", "w4"))

    def test_last_week_takes_over_this_weeks_dates(self):
        index = fx.listing(self.w2, self.w3, self.w4, minAppVersion="1.0")
        before = copy.deepcopy(index)
        new, bad, entry = rb.roll_back(index, [], NOW)
        self.assertEqual((bad, entry["id"]), ("w3", "w2"))
        self.assertEqual(new["shoots"], [self.w2, dict(self.w2, startsAt=self.w3["startsAt"], endsAt=self.w3["endsAt"]), self.w4])
        self.assertEqual((new["blocked"], new["minAppVersion"], new["updatedAt"]), (["w3"], "1.0", "2027-01-13T09:30:00Z"))
        self.assertEqual(index, before)

    def test_twice_goes_further_back(self):
        once, _, _ = rb.roll_back(fx.listing(self.w1, self.w2, self.w3), [], NOW)
        new, bad, entry = rb.roll_back(once, [], NOW)
        self.assertEqual((bad, entry["id"], new["blocked"]), ("w2", "w1", ["w3", "w2"]))
        self.assertEqual([x["id"] for x in new["shoots"]], ["w1", "w1"])

    def test_earlier_lists_are_searched(self):
        self.assertEqual(rb.roll_back(fx.listing(self.w3), [fx.listing(self.w2), fx.listing(self.w1)], NOW)[2]["id"], "w2")

    def test_when_this_week_is_already_over(self):
        late = v.ts("2027-01-20T00:00:00Z")
        entry = rb.roll_back(fx.listing(self.w2, self.w3), [], late)[2]
        self.assertEqual((entry["startsAt"], entry["endsAt"]), ("2027-01-20T00:00:00Z", "2027-01-27T00:00:00Z"))
        w5 = fx.entry("/nowhere", "w5", "2027-01-22", "2027-01-29")
        self.assertEqual(rb.roll_back(fx.listing(self.w2, self.w3, w5), [], late)[2]["endsAt"], w5["startsAt"])

    def test_choose_a_shoot(self):
        index = fx.listing(self.w1, self.w2, self.w3, self.w4)
        self.assertEqual(rb.roll_back(index, [], NOW, "w1")[2]["id"], "w1")
        with self.assertRaisesRegex(rb.RollbackError, "Available: w1, w2$"):
            rb.roll_back(index, [], NOW, "w4")

    def test_nothing_to_go_back_to(self):
        with self.assertRaisesRegex(rb.RollbackError, "no earlier shoot"):
            rb.roll_back(fx.listing(self.w3), [], NOW)
        with self.assertRaisesRegex(rb.RollbackError, "nothing to roll back"):
            rb.roll_back(fx.listing(self.w4), [], NOW)

    def test_blocked_shoots_are_never_restored(self):
        self.assertEqual(rb.roll_back(fx.listing(self.w1, self.w2, self.w3, blocked=["w2"]), [], NOW)[2]["id"], "w1")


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
        for i in ("w2", "w3"):
            fx.add_package(self.root, i)
        self.w2, self.w3 = (fx.entry(self.root, i, *DATES[i]) for i in ("w2", "w3"))
        self.publish(fx.listing(self.w2, self.w3))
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
        self.assertEqual(v.check_list(v.read(os.path.join(self.root, v.LIVE)), NOW, self.root), ([], []))

    def test_pr_pushes_a_branch_and_leaves_main_alone(self):
        code, out = self.command("--pr")
        self.assertEqual(code, 0, out)
        self.assertIn("https://example.com/pr", out)
        self.assertEqual((self.blocked("origin/rollback-202701130930"), self.blocked("origin/main")), (["w3"], []))

    def test_works_when_this_weeks_package_is_broken(self):
        self.publish(fx.listing(self.w2, dict(self.w3, sha256="0" * 64)))
        shutil.rmtree(os.path.join(self.root, "shoots", "w3"))
        self.git("commit", "-qam", "gone"), self.git("push", "-q", "origin", "main")
        self.assertEqual(self.command()[0], 0)

    def test_a_broken_earlier_package_changes_nothing(self):
        fx.write(os.path.join(self.root, "shoots", "w2", "poses", "a.jpg"), b"broken")
        self.git("commit", "-qam", "oops"), self.git("push", "-q", "origin", "main")
        code, out = self.command("--pr")
        self.assertEqual(code, 1)
        self.assertIn("nothing changed", out)
        self.assertEqual((self.git("branch", "--show-current"), self.git("status", "--porcelain")), ("main", ""))

    def test_an_unreadable_earlier_list_is_skipped(self):
        self.publish("not json")
        self.assertIn("cannot be read", self.command()[1])
        self.publish(fx.listing(self.w3))
        self.assertEqual(self.command()[0], 0)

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
