"""Offline tests: caption templates and dropped-link resolution. No GTK window, no network.

    python3 -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from uploads import caption, links  # noqa: E402


class Clip:
    def __init__(self, people, handles, tags, section="Top 8 Popping", recorded="2026-03-14T19:05:00-0500"):
        self.people, self.handles, self.recorded = people, handles, recorded
        self.rec = {"time_tags": tags}
        self._section = section

    def section_label(self, labels=None):
        return self._section


CLIP = Clip(["Nova", "Juno"], {"Nova": "nova.dance"}, {"Round": "top 8", "Style": "popping"})
TOKENS = caption.default_tokens("Demo Jam 2026") + [{"name": "vs", "kind": "count", "format": "{n}v{n}"}]


class Captions(unittest.TestCase):
    def test_fill(self):
        t = "@event · @round @style @vs\n@instagram_users\n#demojam #@style #@round"
        out = caption.fill(t, TOKENS, CLIP, labels={"Round": {"top 8": "Top 8"}})
        self.assertEqual(out, "Demo Jam 2026 · Top 8 popping 2v2\n@nova.dance\n#demojam #popping #Top8")

    def test_dancer_without_handle_falls_back_to_name(self):
        self.assertEqual(caption.fill("@instagram_user_2", TOKENS, CLIP), "Juno")
        self.assertEqual(caption.fill("@name", TOKENS, CLIP), "Nova & Juno")

    def test_real_mentions_and_missing_tags_stay(self):
        c = Clip(["Nova"], {}, {})
        self.assertEqual(caption.fill("@venue @round x", TOKENS, c), "@venue x")

    def test_limits(self):
        bad, counts = caption.check("#a " * 31)
        self.assertEqual(counts["hashtags"], 31)
        self.assertTrue(any("hashtags" in b for b in bad))
        bad, _ = caption.check("left @round here", TOKENS)
        self.assertIn("unfilled: @round", bad)

    def test_date_and_bad_formats(self):
        self.assertEqual(caption.value({"kind": "date", "format": "%d/%m/%Y"}, CLIP), "14/03/2026")
        self.assertEqual(caption.value({"kind": "count", "format": "{oops}"}, CLIP), "2")


class Links(unittest.TestCase):
    def test_stem_in_text_or_url(self):
        self.assertEqual(links.clip_stem("look at C20260314_1405.MP4"), "C20260314_1405")
        self.assertEqual(links.clip_stem("file:///videos/C20260314_1405.MP4"), "C20260314_1405")
        self.assertIsNone(links.clip_stem(""))

    def test_people_link_resolves_to_its_target(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "MyJam2026"
            (root / "Files").mkdir(parents=True)
            (root / "People" / "nova").mkdir(parents=True)
            (root / "Files" / "C20260314_1400.MP4").write_bytes(b"")
            os.symlink("../../Files/C20260314_1400.MP4", root / "People" / "nova" / "01 - top 8 popping.MP4")
            url = "https://media.example.com/#/MyJam2026/People/nova/01%20-%20top%208%20popping.MP4"
            self.assertEqual(links.clip_stem(url, export_root=root), "C20260314_1400")
            self.assertIsNone(links.clip_stem("https://media.example.com/#/MyJam2026/People/x/none.MP4", export_root=root))


if __name__ == "__main__":
    unittest.main()
