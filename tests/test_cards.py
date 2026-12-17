import unittest

import yaml

from helpers import ROOT, bundled_stats

from bingobot.cards import CardError, CardGenerator, MALE, FEMALE
from bingobot.models import PokemonRef, Theme

RULES = yaml.safe_load((ROOT / "config/squares.example.yaml").read_text())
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
        self.assertIn(card.cells[1].lines[1], ("XL", "XS"))  # weight slot: plain tags only
        self.assertIn(card.cells[7].lines[1], ("XL", "XS", "XXL", "XXS"))  # height slot may roll a chase tag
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


def dual_theme(a="SANDSHREW", b="SANDSHREW_ALOLA"):
    return Theme("monthly", "t", "dual", [PokemonRef(a.title(), a, STATS.species[a].dex), PokemonRef(b.title(), b, STATS.species[b].dex)])


class MultiFeaturedTests(unittest.TestCase):
    """A form and its original (e.g. Sandshrew + Alolan Sandshrew) share one card."""

    def test_squares_alternate_between_the_featured_pokemon(self):
        card = GEN.generate(dual_theme(), 1, 7, "s")
        self.assertEqual(card.keys, ["SANDSHREW", "SANDSHREW_ALOLA"])
        self.assertEqual([c.key for c in card.cells], ["SANDSHREW", "SANDSHREW_ALOLA"] * 4 + ["SANDSHREW"])
        self.assertTrue(card.cells[4].free)

    def test_each_square_uses_its_own_pokemons_floor_and_range(self):
        for user in range(120):
            card = GEN.generate(dual_theme(), 3, user, "s")
            for cell in card.cells:
                if cell.free:
                    continue
                low, high = cp_bounds(cell.lines[0])
                self.assertGreaterEqual(low, GEN.floor(cell.key), f"{cell.key} {cell.lines}")
                self.assertLessEqual(high, GEN.level_max(cell.key, 35))

    def test_gender_clue_belongs_to_the_squares_species(self):
        # Sandshrew is 50/50, Alolan Sandshrew is 50/50 too, so pair it with an all-male-or-genderless contrast.
        theme = dual_theme("BELDUM", "SEEDOT")  # genderless + 50/50
        for user in range(20):
            card = GEN.generate(theme, 1, user, "s")
            self.assertEqual(len(card.cells[3].lines), 2)  # odd square = Seedot: has a gender clue
            self.assertEqual(len(card.cells[5].lines), 2)

    def test_featured_count_is_capped_and_bonus_species_are_excluded(self):
        keys = ["SEEDOT", "ABRA", "GIBLE", "WEEDLE", "GASTLY", "DEINO"]
        theme = Theme("monthly", "t", "many", [PokemonRef(k.title(), k, STATS.species[k].dex) for k in keys])
        self.assertEqual(len(GEN.generate(theme, 1, 1, "s").keys), 4)
        theme.pokemon[0].bonus = True
        self.assertNotIn("SEEDOT", GEN.generate(theme, 1, 1, "s").keys)

    def test_single_featured_is_unchanged(self):
        self.assertEqual(GEN.generate(monthly_theme(), 1, 1, "s").keys, ["GIBLE"])


class SizeClueTests(unittest.TestCase):
    """Clues are bare tags (no "Height ="/"Weight =" wording); only the height clue can be XXL/XXS."""

    @staticmethod
    def slots(generator, users=600):
        weight, height = [], []
        for user in range(users):
            card = generator.generate(monthly_theme(), 1, user, "s")
            weight.append(card.cells[1].lines[1])
            height.append(card.cells[7].lines[1])
        return weight, height

    def test_clues_are_bare_tags(self):
        weight, height = self.slots(GEN, 100)
        for line in weight + height:
            self.assertIn(line, ("XL", "XS", "XXL", "XXS"))
            self.assertNotIn("=", line)

    def test_weight_never_chase_height_sometimes(self):
        weight, height = self.slots(GEN)
        self.assertEqual({"XL", "XS"}, set(weight))
        self.assertTrue({"XL", "XS", "XXL", "XXS"} <= set(height))
        chase = sum(1 for t in height if t in ("XXL", "XXS")) / len(height)
        self.assertAlmostEqual(chase, 0.10, delta=0.04)

    def test_weights_are_configurable(self):
        only_plain = CardGenerator(STATS, {**RULES, "size_weights": {"XL": 1, "XS": 1, "XXL": 0, "XXS": 0}})
        weight, height = self.slots(only_plain, 100)
        self.assertEqual(set(weight + height), {"XL", "XS"})
        all_chase = CardGenerator(STATS, {**RULES, "size_weights": {"XXL": 1}})
        weight, height = self.slots(all_chase, 30)
        self.assertEqual(set(height), {"XXL"})
        self.assertTrue(set(weight) <= {"XL", "XS"})  # falls back rather than showing a chase tag

    def test_invalid_weights_rejected(self):
        with self.assertRaises(ValueError):
            CardGenerator(STATS, {**RULES, "size_weights": {"XL": 0}})


class YearEndTests(unittest.TestCase):
    def test_layout_is_three_across_four_down(self):
        card = GEN.generate(year_theme(), 1, 5, "s")
        self.assertEqual((card.columns, len(card.cells)), (3, 12))
        self.assertFalse(any(c.free for c in card.cells))
        labels = [c.label for c in card.cells]
        self.assertEqual(len(set(labels)), 12)

    def test_clue_squares(self):
        card = GEN.generate(year_theme(), 1, 5, "s")
        tags = [c.lines[1] for c in card.cells if len(c.lines) > 1]
        self.assertEqual(len(tags), 4)
        self.assertTrue(all(t in ("XL", "XS", "XXL", "XXS") for t in tags))

    def test_year_end_chase_tags_limited_to_height_squares(self):
        seen, worst = set(), 0
        for user in range(300):
            tags = [c.lines[1] for c in GEN.generate(year_theme(), 1, user, "s").cells if len(c.lines) > 1]
            seen.update(tags)
            worst = max(worst, sum(1 for t in tags if t in ("XXL", "XXS")))
        self.assertTrue({"XXL", "XXS"} <= seen)
        self.assertLessEqual(worst, 2)  # only the two height squares can be chase tags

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
