#!/usr/bin/env python3
"""Tests for validate.py. Run: python schema/test_validate.py"""
import contextlib, hashlib, io, json, os, shutil, subprocess, tempfile, unittest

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

    def test_clips(self):
        def clip(data, name="poses/a.mp4", size=None):
            def edit(p):
                p["poses"][0]["clip"] = name
                p["files"][name] = {"bytes": size or len(data), "sha256": hashlib.sha256(data).hexdigest()}
            return self.errors(edit, lambda d: fx.write(os.path.join(d, name), data))
        mp4 = b"\0\0\0\x18ftypisom" + b"moving"
        for want, args in (("", (mp4,)), ("not really a mp4", (b"moving pictures",)), ("hidden details", (mp4 + b"\xa9xyz+51.5-0.1/",)),
                           ("clip must be an mp4", (fx.JPG, "poses/z.jpg")), ("over 3 MB", (mp4, "poses/a.mp4", 3_000_001))):
            with self.subTest(want):
                self.assertEqual(clip(*args), "") if not want else self.assertIn(want, clip(*args))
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


class Samples(Base):
    def test_samples(self):
        folder = os.path.join(self.root, "samples", "w1")
        fx.add_package(self.root, "w1")
        self.assertEqual(v.check_samples(folder), ([], []))
        sound = fx.MP4 + b"hdlr" + b"\0" * 8 + b"soun"
        for want, name, data in (("has sound", "main.mp4", sound), ("not really", "main.mp4", b"nope"), ("over 5 MB", "main.mp4", fx.MP4 + b"0" * 5_000_000),
                                 ("hidden details", "backup.mp4", fx.MP4 + b"\xa9too"), ("does not belong", "notes.txt", b"x")):
            with self.subTest(want):
                fx.add_package(self.root, "w1")
                fx.write(os.path.join(folder, name), data)
                self.assertIn(want, "\n".join(v.check_samples(folder)[0]))
                os.remove(os.path.join(folder, name))
        fx.add_package(self.root, "w1")
        os.rename(os.path.join(folder, "main.mp4"), os.path.join(folder, "backup.mp4"))
        self.assertIn("main.mp4 is missing", v.check_samples(folder)[0])


class Lists(Base):
    # Mondays and Thursdays, 7 pm in New York, which is midnight in UTC during winter.
    STARTS = ["2026-12-29", "2027-01-01", "2027-01-05", "2027-01-08", "2027-01-12", "2027-01-15", "2027-01-19", "2027-01-22", "2027-01-26", "2027-01-29", "2027-02-02", "2027-02-05"]

    def setUp(self):
        super().setUp()
        for i in range(1, 9):
            fx.add_package(self.root, "w%d" % i)
        self.all = [fx.entry(self.root, "w%d" % (i + 1), self.STARTS[i], self.STARTS[i + 5]) for i in range(7)]
        self.w1, self.w2 = self.all[:2]

    def run_list(self, *shoots, **extra):
        errors, warns = v.check_list(json.dumps(fx.listing(*shoots, **{"spares": ["w8"], **extra})), NOW, self.root)
        return "\n".join(errors), "\n".join(warns)

    def test_five_at_once(self):
        self.assertEqual(self.run_list(*self.all), ("", ""))

    def test_the_same_shoot_can_come_back(self):
        again = dict(self.w1, startsAt="2027-02-05T00:00:00Z", endsAt="2027-02-23T00:00:00Z")
        self.assertEqual(self.run_list(*self.all, again)[0], "")
        self.assertIn("listed twice", self.run_list(self.w1, dict(self.w1, startsAt="2027-01-05T00:00:00Z"))[0])

    def test_errors(self):
        x = self.w2
        cases = [("ends before", [dict(x, endsAt="2026-01-01T00:00:00Z")], {}),
                 ("must look like", [dict(x, startsAt="2027-01-01T00:00:00.5Z")], {}),
                 ("month", [dict(x, endsAt="2027-13-01T00:00:00Z")], {}),
                 ("package must be", [dict(x, package="https://example.com/package.json")], {}),
                 ("sha256 must be", [dict(x, sha256="0" * 64)], {}),
                 ('name must be "W2"', [dict(x, name="Other")], {}),
                 ("tagline must be left out", [dict(x, tagline="Hi")], {}),
                 ("samples must be", [dict(x, samples={"main": dict(x["samples"]["main"], bytes=3)})], {}),
                 ("there is no shoots/", [fx.entry(self.root, "w9", "2027-01-12", "2027-01-29")], {}),
                 ("'needsApp' is a required", [{k: y for k, y in x.items() if k != "needsApp"}], {}),
                 ("no time zone", [x], {"schedule": dict(fx.SCHEDULE, timeZone="Mars/Base")}),
                 ("w9 needs a package", [x], {"spares": ["w9"]}),
                 ("w8 is blocked", [x], {"blocked": ["w8"]})]
        for want, shoots, extra in cases:
            with self.subTest(want):
                self.assertIn(want, self.run_list(*shoots, **extra)[0])
        os.remove(os.path.join(self.root, "samples", "w2", "main.mp4"))
        self.assertIn("there is no samples/w2/main.mp4", self.run_list(x)[0])
        self.assertIn("Expecting", v.check_list("{not json", NOW, self.root)[0][0])

    def test_warnings(self):
        a = self.all
        cases = [("only 4 of 5 shoots from 2027-01-13", a[1:], {}),
                 ("only 4 of 5 shoots from 2027-01-15", a[:5] + a[6:], {}),
                 ("only 1 of the next 2", a[:6], {}),
                 ("only 0 of the next 2", a[:5], {}),
                 ("every shoot has ended", [dict(a[0], endsAt="2027-01-02T00:00:00Z")], {}),
                 ("no shoot from 2027-01-13", a[5:], {}),
                 ("w5 is blocked, so there is one shoot less", a, {"blocked": ["w5"]}),
                 ("w6 and w7 start together", a[:6] + [dict(a[6], startsAt=a[5]["startsAt"])], {}),
                 ("w7 starts on wed at 19:00", a[:6] + [dict(a[6], startsAt="2027-01-21T00:00:00Z")], {}),
                 ("w7 is a spare holding a place", a, {"spares": ["w7", "w8"]}),
                 ("no spare shoot left", a, {"spares": ["w7"]})]
        for want, shoots, extra in cases:
            with self.subTest(want):
                errors, warns = self.run_list(*shoots, **extra)
                self.assertEqual(errors, "")
                self.assertIn(want, warns)

    def test_summer_time(self):
        """In summer 7 pm in New York is 11 pm in UTC, on the same day."""
        summer = dict(self.all[6], startsAt="2027-07-01T23:00:00Z", endsAt="2027-07-20T00:00:00Z")
        self.assertNotIn("schedule", self.run_list(*self.all[:6], summer)[1])
        self.assertIn("thu at 20:00", self.run_list(*self.all[:6], dict(summer, startsAt="2027-07-02T00:00:00Z"))[1])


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
        # a refresh has to name the exact new version
        fx.write(os.path.join(self.root, "schema", "refreshed.json"), b'{"w1": "%s"}' % (b"0" * 64))
        self.assertEqual(self.main("--since", "base")[0], 1)
        with open(os.path.join(self.root, "shoots", "w1", "package.json"), "rb") as f:
            mark = hashlib.sha256(f.read()).hexdigest()
        fx.write(os.path.join(self.root, "schema", "refreshed.json"), json.dumps({"w1": mark}).encode())
        self.assertEqual(self.main("--since", "base")[0], 0)
        shutil.rmtree(os.path.join(self.root, "shoots", "w1"))
        git("commit", "-qam", "four")
        self.assertEqual(self.main("--since", "base")[0], 0)
        fx.write(os.path.join(self.root, "samples", "w1", "main.mp4"), fx.MP4 + b"new")
        git("commit", "-qam", "five")
        self.assertEqual(self.main("--since", "base")[0], 1)
        # so do new sample videos
        listed = os.path.join(self.root, "schema", "refreshed.json")
        fx.write(listed, b'{"samples/w1": "%s"}' % (b"0" * 64))
        self.assertEqual(self.main("--since", "base")[0], 1)
        fx.write(listed, json.dumps({"samples/w1": v.videos_mark(os.path.join(self.root, "samples", "w1"))}).encode())
        self.assertEqual(self.main("--since", "base")[0], 0)


if __name__ == "__main__":
    unittest.main()
