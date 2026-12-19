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
from bingobot.verify.screens import FEMALE, MALE, ScreenReader, parse_appraisal, parse_group, read_cp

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
        ImageDraw.Draw(im).rectangle((110, 753, 380, 963), fill=im.getpixel((435, 858)))  # paint out row 0 / col 0's halo with the page colour from the gap beside it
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


@unittest.skipUnless(tesseract_available(), "Tesseract is not installed")
class OtherPhonesAndLayoutsTests(unittest.TestCase):
    """The same nine Frigibax screenshotted on other phones, plus a genderless species, a traded Pokémon and a same-day group."""

    @classmethod
    def setUpClass(cls):
        cls.ocr = TesseractOcr()
        cls.bingo4 = parse_appraisal(shot("iphone7_bingo4_male"), cls.ocr)
        cls.bingo1 = parse_appraisal(shot("iphone7_bingo1_female"), cls.ocr)
        cls.klink = parse_appraisal(shot("klink_genderless"), cls.ocr)
        cls.kecleon = parse_appraisal(shot("kecleon_traded"), cls.ocr)
        cls.iphone7 = parse_group(shot("iphone7_group"), cls.ocr)
        cls.iphone14 = parse_group(shot("iphone14_group"), cls.ocr)
        cls.same_day = parse_group(shot("group_same_day"), cls.ocr)

    def test_iphone_7_page_is_read_even_though_its_layout_is_shorter(self):
        self.assertEqual((self.bingo4.cp.best, self.bingo4.cp.confident), (270, True))
        self.assertEqual(self.bingo4.gender, MALE)  # the icon search is placed by width, so a short screen no longer misses it
        self.assertEqual(self.bingo4.caught_on, [date(2026, 12, 13)])
        self.assertEqual(self.bingo4.species_hints["caught_line"], "FRIGIBAX")

    def test_female_icon_is_recognised(self):
        self.assertEqual((self.bingo1.cp.best, self.bingo1.gender), (163, FEMALE))

    def test_a_day_above_12_settles_the_date_format(self):
        self.assertEqual(self.bingo4.date_order, "dmy")  # 13/12 can only be day-first
        self.assertEqual(self.klink.date_order, "dmy")

    def test_genderless_species_shows_no_icon_and_is_not_misread_as_one(self):
        self.assertIsNone(self.klink.gender)
        self.assertEqual((self.klink.cp.best, self.klink.species_hints["caught_line"]), (11, "KLINK"))
        self.assertEqual(self.klink.caught_on, [date(2026, 11, 14)])  # the symbols-and-digits nickname and league pills don't confuse it

    def test_a_page_with_no_location_line_still_reads(self):
        self.assertEqual((self.kecleon.cp.best, self.kecleon.cp.confident), (1599, True))  # four digits on a pale background
        self.assertEqual(self.kecleon.caught_on, [date(2026, 7, 19)])
        self.assertEqual(self.kecleon.species_hints["caught_line"], "KECLEON")

    def test_group_grids_read_on_other_phones(self):
        truth = [894, 685, 585, 463, 270, 239, 163, 78, 15]
        for group in (self.iphone7, self.iphone14):
            self.assertEqual([c.cp for c in group.cells], truth)  # exactly nine cells: the sort button below the list is not one
            self.assertTrue(all(c.cp_confident for c in group.cells))

    def test_shiny_cells_are_flagged_and_never_count_as_glowing(self):
        for group in (self.iphone7, self.iphone14):
            self.assertEqual(sorted(c.cp for c in group.cells if c.shiny), [15, 463])
            self.assertFalse(any(c.glow for c in group.cells))  # caught days earlier, and a cyan shiny sprite is not a glow

    def test_names_under_the_sprites_are_read_on_the_same_day_grid(self):
        self.assertEqual([c.name for c in self.same_day.cells], ["Gastly", "Dratini", "Dratini", "Duskull", "Frillish", "Honedge", "Honedge", "Honedge", "Honedge"])

    def test_same_day_glow_is_found_on_every_cell_including_dark_sprites(self):
        self.assertEqual([c.cp for c in self.same_day.cells], [678, 545, 537, 444, 709, 781, 763, 762, 762])
        self.assertTrue(all(c.glow for c in self.same_day.cells))  # Gastly and Duskull too: the halo is measured around the sprite
        self.assertFalse(any(c.shiny for c in self.same_day.cells))


@unittest.skipUnless(tesseract_available(), "Tesseract is not installed")
class AndroidAndSizeBadgeTests(unittest.TestCase):
    """A Xiaomi (Android, 1280x2772): size pills in teal and in the gold personal-record style, the pill dimmed by the appraisal overlay,
    a lightning effect across the CP, a traded Pokémon from abroad and a long scrolled list."""

    @classmethod
    def setUpClass(cls):
        cls.ocr = TesseractOcr()
        cls.xxl_record = parse_appraisal(shot("android_xxl_record"), cls.ocr)
        cls.xxs_teal = parse_appraisal(shot("android_xxs_teal"), cls.ocr)
        cls.xs_overlay = parse_appraisal(shot("android_xs_overlay_charmander"), cls.ocr)
        cls.lightning = parse_appraisal(shot("android_mareep_lightning"), cls.ocr)
        cls.traded = parse_appraisal(shot("android_traded_charizard_singapore"), cls.ocr)
        cls.mareeps = parse_group(shot("android_group_mareep"), cls.ocr)

    def test_gold_xxl_personal_record_badge_is_read_and_flagged(self):
        self.assertEqual((self.xxl_record.tag, self.xxl_record.tag_checked, self.xxl_record.tag_record), ("XXL", True, True))
        self.assertEqual(self.xxl_record.cp.best, 90)

    def test_a_nickname_of_xxl_is_never_the_species(self):
        # the Rattata here is nicknamed "xxl" and carries a tag called Xxl; only the candy line names the species
        self.assertEqual(self.xxl_record.species_hints["candy"], "RATTATA")

    def test_teal_xxs_badge_is_read_and_not_flagged_as_a_record(self):
        self.assertEqual((self.xxs_teal.tag, self.xxs_teal.tag_checked, self.xxs_teal.tag_record), ("XXS", True, False))

    def test_the_candy_line_is_found_even_when_the_whole_page_pass_misses_it(self):
        self.assertEqual(self.xxs_teal.species_hints.get("candy"), "MANKEY")

    def test_a_dimmed_xs_badge_under_the_appraisal_overlay_is_read(self):
        self.assertEqual((self.xs_overlay.tag, self.xs_overlay.tag_checked), ("XS", True))
        self.assertEqual(self.xs_overlay.caught_on, [date(2026, 12, 14)])

    def test_a_badge_that_cannot_be_read_is_unknown_never_a_wrong_tag_or_a_false_none(self):
        a = self.traded  # dimmed XS with a broken S
        self.assertTrue(a.tag == "XS" or (a.tag is None and not a.tag_checked))

    def test_no_pill_means_no_tag_and_a_trustworthy_none(self):
        a = parse_appraisal(shot("nickit"), self.ocr)
        self.assertEqual((a.tag, a.tag_checked), (None, True))

    def test_lightning_across_the_cp_does_not_fool_it(self):
        self.assertEqual((self.lightning.cp.best, self.lightning.cp.confident, self.lightning.gender), (480, True, MALE))

    def test_a_traded_pokemons_foreign_place_and_ambiguous_date_are_handled(self):
        # "around Singapore" is ignored; 08/11/2026 can't prove its format, so both readings are offered
        self.assertEqual(self.traded.caught_on, [date(2026, 11, 8), date(2026, 8, 11)])
        self.assertIsNone(self.traded.date_order)
        self.assertEqual(self.traded.species_hints["caught_line"], "CHARIZARD")

    def test_names_under_the_sprites_are_read_for_the_group_only_check(self):
        self.assertTrue(all(c.name == "Mareep" for c in self.mareeps.cells[:-1]))
        self.assertIsNone(self.mareeps.cells[-1].name)  # the half-hidden last cell has no name to read, so it can't confirm anything

    def test_a_halo_is_found_on_a_long_list_and_a_cut_off_row_is_left_undecided(self):
        glowing = [c for c in self.mareeps.cells if c.glow]
        self.assertGreaterEqual(len(glowing), 12)  # every visible Mareep has the halo
        self.assertFalse(self.mareeps.cells[-1].glow)  # the half-hidden bottom row has no plain page to compare with, so it isn't claimed

    def test_a_long_scrolled_list_reads_every_visible_row(self):
        self.assertEqual([c.cp for c in self.mareeps.cells], [303, 324, 480, 69, 40, 581, 716, 204, 65, 243, 36, 438, 298])
        self.assertTrue(all(c.cp_confident for c in self.mareeps.cells))


@unittest.skipUnless(tesseract_available(), "Tesseract is not installed")
class ScreenKindTests(unittest.TestCase):
    """/bingo submit accepts either screenshot, so the bot must tell a Pokémon list from a Pokémon's page."""

    def test_lists_and_pages_are_told_apart_on_every_phone(self):
        reader = ScreenReader(TesseractOcr())
        for name in ("group", "iphone7_group", "iphone14_group", "group_same_day", "android_group_mareep"):
            self.assertEqual(reader.kind(shot(name)), "group", name)
        for name in ("nickit", "lechonk", "iphone7_bingo4_male", "klink_genderless", "kecleon_traded", "android_xxl_record", "android_mareep_lightning"):
            self.assertEqual(reader.kind(shot(name)), "pokemon", name)
