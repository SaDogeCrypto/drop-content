#!/usr/bin/env python3
"""Tests for the feed-defined pose rules. Run: python schema/test_validate_feed.py"""
import json, os, tempfile, unittest

import validate_feed as vf


def load(name):
    with open(os.path.join(vf.HERE, name)) as f:
        return json.load(f)


SCHEMA, BUILTIN, OUTPUTS = load("feed.schema.json"), set(load("builtin-shots.json")), load("outputs.json")


class PoseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        os.mkdir(os.path.join(self.root, "shots"))
        for name in ("power_stance.jpg", "power_stance.mp3"):
            with open(os.path.join(self.root, "shots", name), "wb") as f:
                f.write(b"x")
        self.pose = {
            "name": "Power Stance",
            "cue": "Feet apart, hands on hips",
            "text": "Power stance",
            "imageURL": vf.SITE + "shots/power_stance.jpg",
            "audioURL": vf.SITE + "shots/power_stance.mp3",
            "framing": "full_body",
        }
        self.feed = {
            "version": 1,
            "generatedAt": "2026-12-24T00:00:00Z",
            "drops": [{
                "id": "d1", "dropName": "D1", "startsAt": "2026-12-21T00:00:00Z", "duration": 604800,
                "shotIDs": ["front_neutral", "power_stance"], "outputTemplateID": "freeze-frame",
                "music": {"title": "t", "artistName": "a", "duration": "0:17", "searchQuery": "q",
                          "suggestedCaption": "c", "bpm": 75},
            }],
            "shots": {"power_stance": self.pose},
        }

    def run_check(self):
        return vf.check(self.feed, SCHEMA, BUILTIN, OUTPUTS, root=self.root)

    def assertRejected(self, text):
        errors, _ = self.run_check()
        self.assertTrue(any(text in e for e in errors), errors)

    def assertAccepted(self):
        errors, warns = self.run_check()
        self.assertEqual(errors, [])
        return warns

    def test_full_pose_mixed_with_builtin(self):
        self.assertTrue(any("uses feed poses" in w for w in self.assertAccepted()))

    def test_audio_is_optional(self):
        del self.pose["audioURL"]
        self.assertAccepted()

    def test_close_up(self):
        self.pose["framing"] = "close_up"
        self.assertAccepted()

    def test_feed_without_shots(self):
        del self.feed["shots"]
        self.feed["drops"][0]["shotIDs"] = ["front_neutral"]
        self.assertFalse(any("feed poses" in w for w in self.assertAccepted()))

    def test_required_fields(self):
        for key in ("name", "cue", "text", "imageURL", "framing"):
            with self.subTest(key):
                value = self.pose.pop(key)
                self.assertRejected("%r is a required property" % key)
                self.pose[key] = value

    def test_bad_values(self):
        for key, value in (("framing", "half_body"), ("imageURL", "http://x.com/a.jpg"),
                           ("imageURL", "https://x.com/a.gif"), ("audioURL", "https://x.com/a.wav"),
                           ("audioURL", "")):
            with self.subTest(key=key, value=value):
                old = self.pose[key]
                self.pose[key] = value
                self.assertRejected("shots/power_stance/" + key)
                self.pose[key] = old

    def test_misspelled_field(self):
        self.pose["audioUrl"] = self.pose.pop("audioURL")
        self.assertRejected("audioUrl")

    def test_blank_cue(self):
        self.pose["cue"] = "  "
        self.assertRejected("cue is blank")

    def test_unknown_shot(self):
        self.feed["drops"][0]["shotIDs"].append("nope")
        self.assertRejected("unknown shot 'nope'")

    def test_builtin_id_clash(self):
        self.feed["shots"]["front_neutral"] = dict(self.pose)
        self.assertRejected("already a built-in shot")

    def test_bad_id(self):
        self.feed["shots"]["Power-Stance"] = dict(self.pose)
        self.assertRejected("Power-Stance")

    def test_missing_and_empty_files(self):
        os.remove(os.path.join(self.root, "shots", "power_stance.mp3"))
        self.assertRejected("audioURL file is missing")
        open(os.path.join(self.root, "shots", "power_stance.jpg"), "wb").close()
        self.assertRejected("imageURL file is empty")

    def test_file_outside_shots(self):
        self.pose["imageURL"] = vf.SITE + "shots/../staging/a.jpg"
        self.assertRejected("must point into shots/")

    def test_warnings(self):
        self.pose["imageURL"] = "https://example.com/a.jpg"
        self.pose["text"] = "one two three four"
        self.feed["drops"][0]["shotIDs"] = ["front_neutral"]
        warns = " ".join(self.assertAccepted())
        for text in ("outside this repo", "under 4 words", "no drop uses"):
            self.assertIn(text, warns)

    def test_blocked_drop_may_overlap_its_replacement(self):
        new = dict(self.feed["drops"][0], id="d2")
        self.feed["drops"].append(new)
        self.assertRejected("overlaps")
        self.feed["killDropIDs"] = ["d1"]
        self.assertTrue(any("d1: blocked" in w for w in self.assertAccepted()))

    def test_all_drops_blocked(self):
        self.feed["killDropIDs"] = ["d1"]
        self.assertTrue(any("every drop is blocked" in w for w in self.assertAccepted()))

    def test_min_app_version(self):
        for good in ("1", "1.2", "1.2.3"):
            self.feed["minAppVersion"] = good
            self.assertTrue(any("minAppVersion" in w for w in self.assertAccepted()))
        for bad in ("", "v1.2", "1.2.3.4", "1.x", 2):
            with self.subTest(bad):
                self.feed["minAppVersion"] = bad
                self.assertRejected("minAppVersion")


if __name__ == "__main__":
    unittest.main()
