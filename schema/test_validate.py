#!/usr/bin/env python3
"""Tests for validate.py. Run: python schema/test_validate.py"""
import contextlib, io, json, os, shutil, subprocess, tempfile, unittest

import fixtures as fx
import validate as v

NOW = v.ts("2027-01-13T09:30:00Z")


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)


class Packages(Base):
    def errors(self, edit=None, after=None):
        folder = fx.add_package(self.root, "w1", edit)
        if after:
            after(folder)
        return "\n".join(v.check_package(folder)[0])

    def test_good(self):
        self.assertEqual(v.check_package(fx.add_package(self.root, "w1")), ([], []))

    def test_files(self):
        jpg = lambda d: os.path.join(d, "poses", "a.jpg")
        cases = [("does not match", lambda d: fx.write(jpg(d), fx.JPG + b"other")),
                 ("is missing", lambda d: os.remove(jpg(d))),
                 ("not listed in files", lambda d: fx.write(os.path.join(d, ".DS_Store"), b"x")),
                 ("not really a jpg", lambda d: fx.write(jpg(d), b"<html>")),
                 ("hidden details", lambda d: fx.write(jpg(d), fx.JPG + b"Exif\0\0")),
                 ("package.json is missing", lambda d: os.remove(os.path.join(d, "package.json"))),
                 ("cannot be read", lambda d: fx.write(os.path.join(d, "package.json"), b'{"id":"w1","id":"w1"}'))]
        for want, after in cases:
            with self.subTest(want):
                self.assertIn(want, self.errors(after=after))
                shutil.rmtree(os.path.join(self.root, "shoots"))

    def test_recipe(self):
        cases = [("sparkle", lambda p: p["style"].update(sparkle=True)),
                 ("the folder is", lambda p: p.update(id="w2")),
                 ("unknown pose", lambda p: p["style"]["sections"][0]["cues"][0].update(pose="zz")),
                 ("never shown", lambda p: p["style"]["sections"][0]["cues"].pop())]
        for want, edit in cases:
            with self.subTest(want):
                self.assertIn(want, self.errors(edit))

    def test_not_an_object(self):
        self.assertTrue(self.errors(after=lambda d: fx.write(os.path.join(d, "package.json"), b"[]")))


class Lists(Base):
    def setUp(self):
        super().setUp()
        for i in ("w1", "w2"):
            fx.add_package(self.root, i)
        self.w1 = fx.entry(self.root, "w1", "2027-01-04", "2027-01-11")
        self.w2 = fx.entry(self.root, "w2", "2027-01-11", "2027-01-18")

    def run_list(self, *shoots, **extra):
        errors, warns = v.check_list(json.dumps(fx.listing(*shoots, **extra)), NOW, self.root)
        return "\n".join(errors), "\n".join(warns)

    def test_good(self):
        self.assertEqual(self.run_list(self.w1, self.w2), ("", ""))

    def test_the_same_shoot_can_run_twice(self):
        self.assertEqual(self.run_list(self.w1, dict(self.w1, startsAt=self.w2["startsAt"], endsAt=self.w2["endsAt"])), ("", ""))

    def test_errors(self):
        cases = [("overlaps", [self.w1, dict(self.w2, startsAt="2027-01-10T00:00:00Z")]),
                 ("ends before", [dict(self.w2, endsAt="2027-01-01T00:00:00Z")]),
                 ("must look like", [dict(self.w2, startsAt="2027-01-11T00:00:00.5Z")]),
                 ("month", [dict(self.w2, endsAt="2027-13-01T00:00:00Z")]),
                 ("package must be", [dict(self.w2, package="https://example.com/package.json")]),
                 ("sha256 must be", [dict(self.w2, sha256="0" * 64)]),
                 ("there is no shoots/", [fx.entry(self.root, "w9", "2027-01-11", "2027-01-18")]),
                 ("'needsApp' is a required", [{k: x for k, x in self.w2.items() if k != "needsApp"}])]
        for want, shoots in cases:
            with self.subTest(want):
                self.assertIn(want, self.run_list(*shoots)[0])
        self.assertIn("Expecting", v.check_list("{not json", NOW, self.root)[0][0])

    def test_warnings(self):
        later = fx.entry(self.root, "w1", "2027-01-20", "2027-01-27")
        self.assertIn("no shoot from 2027-01-18 00:00 to 2027-01-20", self.run_list(self.w2, later)[1])
        self.assertIn("no shoot from 2027-01-13", self.run_list(later)[1])
        self.assertIn("every shoot has ended", self.run_list(self.w1)[1])
        self.assertIn("w2 is blocked", self.run_list(self.w2, blocked=["w2"])[1])


class Repo(Base):
    def main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = v.main(list(args), self.root, NOW)
        return code, out.getvalue()

    def test_whole_repo(self):
        self.assertEqual(self.main()[0], 0)
        fx.add_package(self.root, "w2")
        good = json.dumps(fx.listing(fx.entry(self.root, "w2", "2027-01-11", "2027-01-18"))).encode()
        fx.write(os.path.join(self.root, "shoots.json"), good)
        self.assertEqual(self.main()[0], 0)
        fx.write(os.path.join(self.root, "staging", "shoots.json"), b"{}")
        self.assertEqual(self.main()[0], 1)

    def test_published_packages_never_change(self):
        git = lambda *a: subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false") + a,
                                        cwd=self.root, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        fx.add_package(self.root, "w1")
        git("add", "."), git("commit", "-qm", "one"), git("branch", "base")
        fx.add_package(self.root, "w2")
        git("add", "."), git("commit", "-qm", "two")
        self.assertEqual(self.main("--since", "base")[0], 0)
        fx.add_package(self.root, "w1", lambda p: p.update(name="Changed"))
        git("commit", "-qam", "three")
        code, out = self.main("--since", "base")
        self.assertEqual(code, 1)
        self.assertIn("never changes", out)
        shutil.rmtree(os.path.join(self.root, "shoots", "w1"))
        git("commit", "-qam", "four")
        self.assertEqual(self.main("--since", "base")[0], 0)


if __name__ == "__main__":
    unittest.main()
