"""Real OCR on the supplied screenshots. Skipped automatically where Tesseract isn't installed."""

import os
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw

from helpers import ROOT

from bingobot.verify.ocr import TesseractOcr, sweep_temp, tesseract_available
from bingobot.verify.screens import MALE, parse_appraisal, parse_group, read_cp

SHOTS = ROOT / "tests/fixtures/screens"
GROUP_TRUTH = [775, 775, 758, 746, 745, 745, 738, 738, 572]


def shot(name, width=None):
    im = Image.open(SHOTS / f"{name}.jpg").convert("RGB")
    return im if width is None else im.resize((width, int(im.height * width / im.width)), Image.LANCZOS)


@unittest.skipUnless(tesseract_available(), "Tesseract is not installed")
class RealScreenshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ocr = TesseractOcr()
        cls.nickit = parse_appraisal(shot("nickit"), cls.ocr)
        cls.inteleon = parse_appraisal(shot("inteleon"), cls.ocr)
        cls.lechonk = parse_appraisal(shot("lechonk"), cls.ocr)
        cls.group = parse_group(shot("group"), cls.ocr)

    def test_cp_is_read_and_trusted_on_all_three_pages(self):
        for parsed, truth in ((self.nickit, 535), (self.inteleon, 1526), (self.lechonk, 176)):
            self.assertEqual(parsed.cp.best, truth)
            self.assertTrue(parsed.cp.confident)

    def test_appraisal_page_species_date_and_gender(self):
        self.assertEqual(self.nickit.species_hints["caught_line"], "NICKIT")
        self.assertEqual(self.nickit.caught_raw, "04/12/2026")
        self.assertEqual(set(self.nickit.caught_on), {date(2026, 12, 4), date(2026, 4, 12)})  # day-first and month-first
        self.assertEqual(self.nickit.gender, MALE)
        self.assertTrue(self.nickit.tag_checked)
        self.assertIsNone(self.nickit.tag)  # no size badge on this one

    def test_xxl_badges_are_read(self):
        for parsed in (self.inteleon, self.lechonk):
            self.assertEqual((parsed.tag, parsed.tag_checked), ("XXL", True))  # gold pill and teal pill alike

    def test_candy_label_gives_the_family_even_when_the_pokemon_is_renamed(self):
        self.assertEqual(self.inteleon.species_hints["candy"], "SOBBLE")  # an Inteleon nicknamed "Xxl"
        self.assertEqual(self.lechonk.species_hints["candy"], "LECHONK")

    def test_group_image_cps_and_glow(self):
        self.assertEqual([c.cp for c in self.group.cells], GROUP_TRUTH)
        self.assertEqual([(c.row, c.col) for c in self.group.cells], [(r, c) for r in range(3) for c in range(3)])
        self.assertTrue(all(c.cp_confident and c.glow for c in self.group.cells))

    def test_a_pokemon_without_the_blue_glow_is_detected(self):
        im = shot("group")
        ImageDraw.Draw(im).rectangle((110, 753, 380, 963), fill=im.getpixel((600, 2100)))  # paint out row 0 / col 0's halo
        cells = parse_group(im, self.ocr).cells
        self.assertEqual([c.glow for c in cells], [False] + [True] * 8)

    def test_group_image_survives_smaller_phones(self):
        for width in (1080, 750):
            self.assertEqual([c.cp for c in parse_group(shot("group", width), self.ocr).cells], GROUP_TRUTH, width)

    def test_size_tag_is_never_confidently_wrong_at_other_resolutions(self):
        """At other widths a read may be 'unsure' (staff decide) but must never be a confident wrong answer."""
        for name in ("inteleon", "lechonk"):
            for width in (1080, 900, 750):
                parsed = parse_appraisal(shot(name, width), self.ocr)
                if parsed.tag_checked:
                    self.assertEqual(parsed.tag, "XXL", f"{name}@{width}")
        for width in (900, 750):
            parsed = parse_appraisal(shot("nickit", width), self.ocr)
            self.assertEqual((parsed.cp.best, parsed.tag, parsed.gender), (535, None, MALE))

    def test_an_unreadable_cp_is_never_reported_as_confident(self):
        blank = Image.new("RGB", (400, 80), "white")
        reading = read_cp(blank, self.ocr)
        self.assertFalse(reading.confident)
        self.assertIsNone(reading.best)

    def test_a_non_screenshot_yields_nothing_usable(self):
        parsed = parse_appraisal(Image.new("RGB", (1206, 2622), (30, 60, 90)), self.ocr)
        self.assertIsNone(parsed.cp.best)
        self.assertEqual((parsed.species_hints, parsed.caught_on, parsed.tag, parsed.gender), ({}, [], None, None))
        self.assertEqual(parse_group(Image.new("RGB", (1206, 2622), (30, 60, 90)), self.ocr).cells, [])


@unittest.skipUnless(tesseract_available(), "Tesseract is not installed")
class TempFileTests(unittest.TestCase):
    def test_reading_a_screenshot_leaves_no_files_behind(self):
        with tempfile.TemporaryDirectory() as scratch:
            previous, tempfile.tempdir = tempfile.tempdir, scratch
            try:
                parse_appraisal(shot("nickit"), TesseractOcr())
                parse_group(shot("group"), TesseractOcr())
                self.assertEqual(os.listdir(scratch), [])
            finally:
                tempfile.tempdir = previous


class SweepTests(unittest.TestCase):
    def test_only_stale_files_are_removed(self):
        with tempfile.TemporaryDirectory() as scratch:
            old, fresh = Path(scratch, "old.png"), Path(scratch, "fresh.png")
            old.write_bytes(b"x")
            fresh.write_bytes(b"x")
            os.utime(old, (time.time() - 3600, time.time() - 3600))
            Path(scratch, "olddir").mkdir()
            os.utime(Path(scratch, "olddir"), (time.time() - 3600, time.time() - 3600))
            self.assertEqual(sweep_temp(Path(scratch), max_age_s=600), 2)
            self.assertEqual(sorted(os.listdir(scratch)), ["fresh.png"])

    def test_missing_folder_is_fine(self):
        self.assertEqual(sweep_temp(Path("/no/such/folder")), 0)


if __name__ == "__main__":
    unittest.main()
