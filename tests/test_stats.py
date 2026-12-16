import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, bundled_stats
from stubs import StubHttp

from bingobot.scraping.http import HttpError
from bingobot.stats import GameMasterError, StatsProvider, cp_for_level, parse_game_master
from bingobot.stats.gamemaster import validate

FIXTURE = ROOT / "tests/fixtures/game_master_template_shape.json"
SNAPSHOT = ROOT / "bingobot/stats/snapshot.json"

# Max-IV CP per level printed on the Gible card (hand-made template in the Clembot repo).
GIBLE_CARD_TABLE = {
    1: 15, 2: 49, 3: 82, 4: 116, 5: 150, 6: 183, 7: 217, 8: 250, 9: 284, 10: 318,
    11: 349, 12: 381, 13: 413, 14: 445, 15: 477, 16: 508, 17: 540, 18: 572, 19: 604, 20: 635,
    21: 667, 22: 699, 23: 731, 24: 763, 25: 794, 26: 826, 27: 858, 28: 890, 29: 922, 30: 954,
    31: 969, 32: 985, 33: 1001, 34: 1017, 35: 1033,
}


class ParseTests(unittest.TestCase):
    def test_template_shape(self):
        data = parse_game_master(json.loads(FIXTURE.read_text()))
        self.assertIn("VULPIX_ALOLA", data.species)
        self.assertEqual(data.species["SEEDOT"].dex, 273)
        self.assertEqual(data.species["VULPIX_ALOLA"].male, 0.25)
        self.assertTrue(data.species["BELDUM"].genderless)
        self.assertEqual(len(data.cp_multipliers), 45)
        self.assertEqual(data.timestamp_ms, 1594339847014)

    def test_item_templates_shape_with_pokemon_settings(self):
        raw = {"itemTemplates": [
            {"templateId": "V0001_POKEMON_BULBASAUR",
             "pokemonSettings": {"pokemonId": "BULBASAUR", "stats": {"baseAttack": 118, "baseDefense": 111, "baseStamina": 128}}},
        ]}
        data = parse_game_master(raw)
        self.assertEqual(data.species["BULBASAUR"].attack, 118)

    def test_bare_list_shape_with_data_wrapper(self):
        raw = [{"templateId": "V0001_POKEMON_BULBASAUR", "data": {"pokemonSettings": {
            "pokemonId": "BULBASAUR", "stats": {"baseAttack": 118, "baseDefense": 111, "baseStamina": 128}}}}]
        self.assertIn("BULBASAUR", parse_game_master(raw).species)

    def test_rejects_unknown_structure(self):
        with self.assertRaises(GameMasterError):
            parse_game_master({"nope": 1})

    def test_validation(self):
        data = bundled_stats()
        validate(data, 400)
        with self.assertRaises(GameMasterError):
            validate(data, 5000)
        broken = parse_game_master(json.loads(FIXTURE.read_text()))
        with self.assertRaises(GameMasterError):
            validate(broken, 400)  # too few species


class TypeTests(unittest.TestCase):
    def test_types_are_numeric_ids_from_the_masterfile(self):
        stats = bundled_stats()
        self.assertEqual(stats.species["SANDSHREW"].types, (5,))  # ground
        self.assertEqual(set(stats.species["SANDSHREW_ALOLA"].types), {15, 9})  # ice + steel (the masterfile sorts dual types by id)
        self.assertTrue(all(s.types for s in stats.species.values()))

    def test_icon_numbering_matches_the_supplied_set(self):
        from bingobot.stats.models import type_icon_id
        order = ["normal", "fighting", "flying", "poison", "ground", "rock", "bug", "ghost", "steel",
                 "fire", "water", "grass", "electric", "psychic", "ice", "dragon", "dark", "fairy"]
        self.assertEqual([type_icon_id(f"POKEMON_TYPE_{name.upper()}") for name in order], list(range(1, 19)))
        self.assertEqual([type_icon_id(i) for i in range(1, 19)], list(range(1, 19)))  # ids pass straight through
        self.assertIsNone(type_icon_id("POKEMON_TYPE_NONE"))
        self.assertIsNone(type_icon_id(0))
        self.assertIsNone(type_icon_id(19))

    def test_legacy_game_master_type_fields_become_ids(self):
        raw = [{"templateId": "V0001_POKEMON_BULBASAUR", "data": {"pokemonSettings": {
            "pokemonId": "BULBASAUR", "type": "POKEMON_TYPE_GRASS", "type2": "POKEMON_TYPE_POISON",
            "stats": {"baseAttack": 118, "baseDefense": 111, "baseStamina": 128}}}}]
        self.assertEqual(parse_game_master(raw).species["BULBASAUR"].types, (12, 4))

    def test_old_caches_with_type_names_or_without_types_still_load(self):
        from bingobot.stats import StatsData
        data = bundled_stats().to_json()
        for entry in data["species"]:
            entry["types"] = ["POKEMON_TYPE_GRASS", "POKEMON_TYPE_POISON"]  # written by an older version
        self.assertEqual(StatsData.from_json(data).species["SEEDOT"].types, (12, 4))
        for entry in data["species"]:
            entry.pop("types")
            entry.pop("evolutions", None)
        self.assertEqual(StatsData.from_json(data).species["SEEDOT"].types, ())


class CpGoldenTests(unittest.TestCase):
    def test_gible_matches_card_table(self):
        stats = bundled_stats()
        gible = stats.species["GIBLE"]
        for level, expected in GIBLE_CARD_TABLE.items():
            self.assertEqual(cp_for_level(gible, stats.cp_multipliers, level), expected, f"level {level}")

    def test_seedot_matches_legacy_sample_board(self):
        stats = bundled_stats()
        seedot = stats.species["SEEDOT"]
        got = [cp_for_level(seedot, stats.cp_multipliers, lv) for lv in (1, 15, 30)]
        self.assertEqual(got, [10, 256, 513])

    def test_half_levels_lie_between_whole_levels(self):
        stats = bundled_stats()
        gible = stats.species["GIBLE"]
        half = cp_for_level(gible, stats.cp_multipliers, 20.5)
        self.assertTrue(635 < half < 667)


def make_sources_game_master(timestamp: int, species: int = 1030) -> bytes:
    templates = [
        {"templateId": f"V{n:04d}_POKEMON_MON{n}", "data": {"pokemon": {"uniqueId": f"MON{n}",
         "stats": {"baseAttack": 100, "baseDefense": 100, "baseStamina": 100}}}}
        for n in range(1, species + 1)
    ]
    mult = [0.094 + i * 0.01 for i in range(45)]
    templates.append({"templateId": "PLAYER_LEVEL_SETTINGS", "data": {"playerLevel": {"cpMultiplier": mult}}})
    return json.dumps({"template": templates, "batchId": timestamp}).encode()


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def provider(self, pages, sources=None):
        sources = sources or [{"name": "a", "url": "https://a.example/gm.json"}, {"name": "b", "url": "https://b.example/gm.json"}]
        return StatsProvider(sources, Path(self.tmp.name), StubHttp(pages), SNAPSHOT, min_species=400)

    def test_uses_bundled_snapshot_offline(self):
        provider = self.provider({})
        self.assertGreater(len(provider.get().species), 1000)

    def test_falls_through_bad_sources_to_a_good_one(self):
        pages = {
            "https://a.example/gm.json": b"<html>rate limited</html>",
            "https://b.example/gm.json": make_sources_game_master(1_700_000_000_000 * 2),
        }
        provider = self.provider(pages)
        self.assertTrue(provider.refresh())
        self.assertEqual(provider.get().source, "b")
        self.assertTrue((Path(self.tmp.name) / "stats_cache.json").exists())
        # a fresh provider now loads the cache rather than the snapshot
        self.assertEqual(self.provider({}).get().source, "b")

    def test_older_source_never_replaces_newer_data(self):
        pages = {"https://a.example/gm.json": make_sources_game_master(2_000_000_000_000),
                 "https://b.example/gm.json": make_sources_game_master(1000)}
        provider = self.provider(pages, sources=[{"name": "a", "url": "https://a.example/gm.json"}])
        self.assertTrue(provider.refresh())
        stale = StatsProvider([{"name": "b", "url": "https://b.example/gm.json"}], Path(self.tmp.name), StubHttp(pages), SNAPSHOT, min_species=400)
        self.assertFalse(stale.refresh())  # a Game Master from 1970 does not replace the newer cached one
        self.assertEqual(stale.get().timestamp_ms, 2_000_000_000_000)

    def test_implausible_download_rejected(self):
        pages = {"https://a.example/gm.json": make_sources_game_master(2_000_000_000_000, species=10)}  # truncated
        provider = self.provider(pages, sources=[{"name": "a", "url": "https://a.example/gm.json"}])
        self.assertFalse(provider.refresh())

    def test_http_failure_keeps_existing_data(self):
        pages = {"https://a.example/gm.json": HttpError("boom"), "https://b.example/gm.json": HttpError("boom")}
        provider = self.provider(pages)
        before = len(provider.get().species)
        self.assertFalse(provider.refresh())
        self.assertEqual(len(provider.get().species), before)

    def test_non_http_sources_ignored(self):
        provider = self.provider({}, sources=[{"name": "x", "url": "file:///etc/passwd"}])
        self.assertFalse(provider.refresh())


if __name__ == "__main__":
    unittest.main()
