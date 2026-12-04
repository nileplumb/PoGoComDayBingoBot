import unittest

import yaml

from helpers import ROOT, bundled_stats

from bingobot.cards import CardError, CardGenerator, MALE, FEMALE
from bingobot.models import PokemonRef, Theme

RULES = yaml.safe_load((ROOT / "config/squares.yaml").read_text())
STATS = bundled_stats()
GEN = CardGenerator(STATS, RULES)


def monthly_theme(key="GIBLE", name="Gible"):
    return Theme("monthly", f"{name} Community Day", f"2027-01-{name.lower()}", [PokemonRef(name, key, STATS.species[key].dex)])


def year_theme(n=14):
    keys = ["SEEDOT", "RHYHORN", "ABRA", "PIPLUP", "CHARMANDER", "GASTLY", "PORYGON", "WEEDLE", "MAGIKARP",
            "VULPIX_ALOLA", "GIBLE", "DEINO", "ELECTABUZZ", "MAGMAR"][:n]
    return Theme("year_end", "Roundup", "year-end-2026", [PokemonRef(k.title(), k, STATS.species[k].dex) for k in keys])


def cp_bounds(line):
    low, high = line.replace("CP:", "").strip().split("-")
    return int(low), int(high)


class DeterminismTests(unittest.TestCase):
    def test_same_user_same_card(self):
        a = GEN.generate(monthly_theme(), 1, 42, "s")
        b = GEN.generate(monthly_theme(), 1, 42, "s")
        self.assertEqual(a, b)

    def test_users_and_events_differ(self):
        cards = {tuple(tuple(c.lines) for c in GEN.generate(monthly_theme(), 1, u, "s").cells) for u in range(30)}
        self.assertGreater(len(cards), 25)
        other_event = GEN.generate(monthly_theme("SEEDOT", "Seedot"), 1, 42, "s")
        self.assertNotEqual(other_event, GEN.generate(monthly_theme(), 1, 42, "s"))

    def test_reroll_changes_card(self):
        self.assertNotEqual(GEN.generate(monthly_theme(), 1, 42, "s", 0), GEN.generate(monthly_theme(), 1, 42, "s", 1))

    def test_json_round_trip(self):
        card = GEN.generate(year_theme(), 1, 9, "s")
        from bingobot.cards import Card
        self.assertEqual(Card.from_dict(card.to_dict()), card)


class MinimumCpTests(unittest.TestCase):
    """The weather-boost rule: nothing below a level-6 Pokémon's CP, ever."""

    def check(self, theme, key_for_cell):
        for user in range(150):
            card = GEN.generate(theme, 7, user, "s")
            for cell in card.cells:
                if cell.free:
                    continue
                floor = GEN.floor(key_for_cell(cell))
                low, high = cp_bounds(cell.lines[0])
                self.assertGreaterEqual(low, floor, f"user {user}: {cell.lines}")
                self.assertGreaterEqual(high, low)

    def test_monthly_never_below_level_6(self):
        for key, name in (("GIBLE", "Gible"), ("MAGIKARP", "Magikarp"), ("MEWTWO", "Mewtwo"), ("SEEDOT", "Seedot")):
            self.check(monthly_theme(key, name), lambda c, k=key: k)

    def test_year_end_never_below_level_6(self):
        self.check(year_theme(), lambda c: c.key)

    def test_floor_is_level_6_at_zero_ivs(self):
        self.assertEqual(GEN.floor("GIBLE"), GEN.cp("GIBLE", 6, 0))
        self.assertLess(GEN.floor("GIBLE"), 183)  # below the 15/15/15 level-6 CP

    def test_window_clamps_to_floor(self):
        low, high = CardGenerator.window(100, 60, 50, 400, floor=120)
        self.assertGreaterEqual(low, 120)


class MonthlyStructureTests(unittest.TestCase):
    def test_layout(self):
        card = GEN.generate(monthly_theme(), 1, 5, "s")
        self.assertEqual(len(card.cells), 9)
        self.assertTrue(card.cells[4].free)
        self.assertTrue(card.cells[1].lines[1].startswith("Weight = "))
        self.assertTrue(card.cells[7].lines[1].startswith("Height = "))
        for index in (3, 5):
            self.assertIn(card.cells[index].lines[1], (MALE, FEMALE))

    def test_genderless_species_get_no_gender_line(self):
        card = GEN.generate(monthly_theme("BELDUM", "Beldum"), 1, 5, "s")
        self.assertEqual(len(card.cells[3].lines), 1)
        self.assertEqual(len(card.cells[5].lines), 1)

    def test_gender_follows_game_master_ratio(self):
        # Vulpix (Alola) is 25% male in the Game Master.
        theme = monthly_theme("VULPIX_ALOLA", "Alolan Vulpix")
        symbols = [GEN.generate(theme, 1, u, "s").cells[3].lines[1] for u in range(400)]
        male_share = symbols.count(MALE) / len(symbols)
        self.assertAlmostEqual(male_share, 0.25, delta=0.08)


class YearEndTests(unittest.TestCase):
    def test_layout_is_three_across_four_down(self):
        card = GEN.generate(year_theme(), 1, 5, "s")
        self.assertEqual((card.columns, len(card.cells)), (3, 12))
        self.assertFalse(any(c.free for c in card.cells))
        labels = [c.label for c in card.cells]
        self.assertEqual(len(set(labels)), 12)

    def test_clue_squares(self):
        card = GEN.generate(year_theme(), 1, 5, "s")
        kinds = [c.lines[1].split(" = ")[0] for c in card.cells if len(c.lines) > 1]
        self.assertEqual(sorted(kinds), ["Height", "Height", "Weight", "Weight"])

    def test_pool_is_sampled_per_user(self):
        sets = {frozenset(c.label for c in GEN.generate(year_theme(), 1, u, "s").cells) for u in range(20)}
        self.assertGreater(len(sets), 5)

    def test_small_pool_fills_grid(self):
        card = GEN.generate(year_theme(4), 1, 5, "s")
        self.assertEqual(len(card.cells), 12)

    def test_unknown_stats_raise(self):
        theme = Theme("monthly", "x", "x", [PokemonRef("Newmon")])
        with self.assertRaises(CardError):
            GEN.generate(theme, 1, 1, "s")

    def test_bonus_species_never_primary_for_monthly(self):
        theme = Theme("monthly", "x", "x", [
            PokemonRef("Piplup", "PIPLUP", 393, bonus=True), PokemonRef("Gible", "GIBLE", 443)])
        card = GEN.generate(theme, 1, 1, "s")
        self.assertEqual({c.key for c in card.cells}, {"GIBLE"})


if __name__ == "__main__":
    unittest.main()
