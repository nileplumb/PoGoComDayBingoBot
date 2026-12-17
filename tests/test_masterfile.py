"""The WatWowMap raw masterfile, tested on the real file (tests/fixtures/master-latest-raw.json.gz, a copy of the attached
master-latest-raw.json)."""

import copy
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT
from stubs import StubHttp

from bingobot.stats import StatsData, StatsProvider
from bingobot.stats.gamemaster import GameMasterError, validate
from bingobot.stats.masterfile import MasterfileError, is_masterfile, parse_masterfile
from bingobot.stats.supplementary import Supplementary, apply

RAW = json.loads(gzip.open(ROOT / "tests/fixtures/master-latest-raw.json.gz", "rt").read())
SUPP = Supplementary.load(ROOT / "bingobot/stats/supplementary.json")
SNAPSHOT = ROOT / "bingobot/stats/snapshot.json"
URL = "https://raw.githubusercontent.com/WatWowMap/Masterfile-Generator/refs/heads/master/master-latest-raw.json"
DATA = apply(parse_masterfile(RAW, "watwowmap"), SUPP)


class ParseTests(unittest.TestCase):
    def test_the_real_file_parses(self):
        self.assertTrue(is_masterfile(RAW))
        self.assertEqual(len({s.dex for s in DATA.species.values()}), 1025)
        self.assertGreater(len(DATA.species), 1300)  # species plus their alternative forms
        self.assertEqual(len(DATA.moves), 555)
        self.assertEqual(DATA.type_names[17], "Dark")
        self.assertEqual(DATA.type_names[15], "Ice")

    def test_species_and_forms_are_distinct_entries(self):
        vulpix, alolan = DATA.species["VULPIX"], DATA.species["VULPIX_ALOLA"]
        self.assertEqual((vulpix.dex, alolan.dex), (37, 37))  # same Pokédex number...
        self.assertEqual((vulpix.form_id, alolan.form_id), (55, 56))  # ...different forms
        self.assertEqual((vulpix.species, alolan.species), ("VULPIX", "VULPIX"))
        self.assertTrue(vulpix.default_form)
        self.assertFalse(alolan.default_form)

    def test_typing_is_per_form(self):
        self.assertEqual(DATA.species["VULPIX"].types, (10,))  # Fire
        self.assertEqual(DATA.species["VULPIX_ALOLA"].types, (15,))  # Ice
        self.assertEqual(DATA.species["NINETALES"].types, (10,))
        self.assertEqual(set(DATA.species["NINETALES_ALOLA"].types), {15, 18})  # Ice + Fairy
        self.assertNotEqual(DATA.species["ZORUA"].types, DATA.species["ZORUA_HISUIAN"].types)

    def test_forms_inherit_what_they_do_not_override(self):
        base = DATA.species["VULPIX"]
        alolan = DATA.species["VULPIX_ALOLA"]
        self.assertEqual((alolan.attack, alolan.defense, alolan.stamina), (base.attack, base.defense, base.stamina))
        zorua, hisuian = DATA.species["ZORUA"], DATA.species["ZORUA_HISUIAN"]
        self.assertNotEqual((zorua.attack, zorua.defense, zorua.stamina), (hisuian.attack, hisuian.defense, hisuian.stamina))
        self.assertEqual((hisuian.attack, hisuian.defense, hisuian.stamina), (RAW["forms"]["2796"]["attack"], RAW["forms"]["2796"]["defense"], RAW["forms"]["2796"]["stamina"]))

    def test_default_forms_and_hisuian_zorua(self):
        self.assertEqual(DATA.default_key(570), "ZORUA")
        self.assertEqual(DATA.species["ZORUA"].form_id, 2108)  # the normal form, not 2796 (Hisuian)
        self.assertEqual(DATA.form_key(570, 2796), "ZORUA_HISUIAN")
        self.assertIsNone(DATA.form_key(570, 99999))

    def test_costume_forms_are_not_separate_entries(self):
        costume_ids = {int(i) for i, f in RAW["forms"].items() if f.get("isCostume")}
        self.assertTrue(costume_ids)
        self.assertTrue(all(s.form_id not in costume_ids for s in DATA.species.values()))

    def test_awkward_names_get_clean_keys(self):
        for key in ("MR_MIME", "FARFETCHD", "HO_OH", "NIDORAN_FEMALE", "NIDORAN_MALE", "PORYGON_Z", "MIME_JR"):
            self.assertIn(key, DATA.species)

    def test_every_species_has_a_default_form_and_sane_stats(self):
        for dex in {s.dex for s in DATA.species.values()}:
            self.assertIsNotNone(DATA.default_key(dex), dex)
        self.assertTrue(all(1 <= s.attack <= 1000 and s.types for s in DATA.species.values()))

    def test_json_round_trip_keeps_forms_moves_and_evolutions(self):
        again = StatsData.from_json(json.loads(json.dumps(DATA.to_json())))
        self.assertEqual(again.species["VULPIX_ALOLA"], DATA.species["VULPIX_ALOLA"])
        self.assertEqual(again.moves[615], DATA.moves[615])
        self.assertEqual(again.evolution_line("PAWNIARD"), ["BISHARP", "KINGAMBIT"])

    def test_garbage_is_rejected(self):
        for bad in ({}, [], {"pokemon": {}, "forms": {}}, {"template": []}):
            with self.assertRaises(MasterfileError):
                parse_masterfile(bad)
        self.assertFalse(is_masterfile({"template": []}))


class EvolutionTests(unittest.TestCase):
    def test_pawniard_line(self):
        self.assertEqual(DATA.evolution_line("PAWNIARD"), ["BISHARP", "KINGAMBIT"])
        self.assertEqual(DATA.evolution_targets("BISHARP"), ["KINGAMBIT"])
        self.assertTrue(DATA.evolves_into("PAWNIARD", "KINGAMBIT"))
        self.assertFalse(DATA.evolves_into("KINGAMBIT", "PAWNIARD"))

    def test_vulpix_forms_have_separate_evolutions(self):
        self.assertEqual(DATA.evolution_targets("VULPIX"), ["NINETALES"])
        self.assertEqual(DATA.evolution_targets("VULPIX_ALOLA"), ["NINETALES_ALOLA"])  # not the same evolution
        self.assertFalse(DATA.evolves_into("VULPIX", "NINETALES_ALOLA"))
        self.assertFalse(DATA.evolves_into("VULPIX_ALOLA", "NINETALES"))

    def test_zorua_normal_and_hisuian_evolve_separately(self):
        self.assertEqual(DATA.evolution_targets("ZORUA"), ["ZOROARK"])
        self.assertEqual(DATA.evolution_targets("ZORUA_HISUIAN"), ["ZOROARK_HISUIAN"])

    def test_branching_and_long_lines(self):
        self.assertEqual(set(DATA.evolution_targets("EEVEE")) >= {"VAPOREON", "JOLTEON", "FLAREON"}, True)
        self.assertEqual(DATA.evolution_line("PIPLUP"), ["PRINPLUP", "EMPOLEON"])
        self.assertEqual(DATA.evolution_line("GIBLE"), ["GABITE", "GARCHOMP"])

    def test_no_evolution_and_no_endless_loops(self):
        self.assertEqual(DATA.evolution_line("KINGAMBIT"), [])
        for key in list(DATA.species)[:400]:
            self.assertLess(len(DATA.evolution_line(key)), 12)


class MoveTests(unittest.TestCase):
    def test_kowtow_cleave(self):
        move = DATA.move_named("Kowtow Cleave")
        self.assertEqual((move.id, move.type_id, move.fast), (615, 17, False))
        self.assertEqual(DATA.type_name(move.type_id), "Dark")

    def test_names_match_loosely_but_not_wrongly(self):
        self.assertEqual(DATA.move_named("kowtow  cleave").id, 615)
        self.assertEqual(DATA.move_named("Sucker Punch").fast, True)  # a fast attack
        self.assertIsNone(DATA.move_named("Not A Real Move"))

    def test_the_move_type_is_the_moves_own_not_the_pokemons(self):
        kingambit = DATA.species["KINGAMBIT"]
        self.assertEqual(set(kingambit.types), {17, 9})  # Dark / Steel
        self.assertEqual(DATA.move_named("Kowtow Cleave").type_id, 17)
        self.assertEqual(DATA.move_named("Hydro Cannon").type_id, 11)  # Water, for Empoleon (Water/Steel) and Inteleon (Water)
        thievul = DATA.species["THIEVUL"]
        self.assertEqual(thievul.types, (17,))  # a Dark Pokémon...
        self.assertEqual(DATA.move_named("Icy Wind").type_id, 15)  # ...whose featured attack is Ice: the two must not be confused

    def test_availability_checks_elite_lists_too(self):
        self.assertEqual(DATA.species["KINGAMBIT"].knows_move(615), "elite charged")
        self.assertIsNone(DATA.species["PAWNIARD"].knows_move(615))
        self.assertIsNotNone(DATA.species["KINGAMBIT"].knows_move(DATA.species["KINGAMBIT"].charged_moves[0]))


class SupplementaryTests(unittest.TestCase):
    def test_cp_multipliers_and_gender_are_filled_in(self):
        self.assertEqual(len(DATA.cp_multipliers), 45)
        self.assertEqual((DATA.species["SEEDOT"].male, DATA.species["SEEDOT"].female), (0.5, 0.5))
        self.assertTrue(DATA.species["BELDUM"].genderless)
        self.assertEqual(DATA.species["VULPIX_ALOLA"].female, 0.75)

    def test_newer_pokemon_have_no_gender_data_and_the_rules_fall_back(self):
        self.assertIsNone(DATA.species["LECHONK"].male)  # not in the bundled Game Master
        from bingobot.cards import CardGenerator
        import yaml
        gen = CardGenerator(DATA, yaml.safe_load((ROOT / "config/squares.example.yaml").read_text()))
        self.assertIn(gen._gender("LECHONK", __import__("random").Random(1)), ("\u2642", "\u2640"))

    def test_the_source_never_loses_to_the_supplement(self):
        data = parse_masterfile(RAW)
        data.species["SEEDOT"] = data.species["SEEDOT"].__class__(**{**data.species["SEEDOT"].__dict__, "male": 1.0, "female": 0.0})
        apply(data, SUPP)
        self.assertEqual(data.species["SEEDOT"].male, 1.0)


def masterfile_bytes(mutate=None) -> bytes:
    raw = copy.deepcopy(RAW)
    if mutate:
        mutate(raw)
    return json.dumps(raw).encode()


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def provider(self, pages, sources=None, **kw):
        sources = sources or [{"name": "watwowmap", "url": URL}]
        return StatsProvider(sources, Path(self.tmp.name), StubHttp(pages), SNAPSHOT, min_species=400, **kw)

    def test_the_bundled_snapshot_is_the_masterfile_so_offline_installs_have_current_data(self):
        data = self.provider({}).get()
        self.assertEqual(data.species["LECHONK"].dex, 915)
        self.assertEqual(data.species["VULPIX_ALOLA"].types, (15,))
        self.assertEqual(len(data.cp_multipliers), 45)
        self.assertTrue(data.moves)

    def test_an_old_format_cache_from_before_the_upgrade_is_ignored_until_a_download_replaces_it(self):
        old = {"timestamp_ms": 1594339847014, "source": "pokeminers", "cp_multipliers": SUPP.cp_multipliers,
               "species": [{"key": "SEEDOT", "dex": 273, "species": "SEEDOT", "attack": 71, "defense": 77, "stamina": 120,
                            "male": 0.5, "female": 0.5, "types": ["POKEMON_TYPE_GRASS"]}]}  # what the previous version wrote
        (Path(self.tmp.name) / "stats_cache.json").write_text(json.dumps(old))
        data = self.provider({}).get()
        self.assertEqual(data.species["LECHONK"].dex, 915)  # the bundled masterfile snapshot, not the 2020 cache
        self.assertTrue(data.moves)

    def test_a_current_format_cache_is_preferred_over_the_snapshot(self):
        provider = self.provider({URL: masterfile_bytes(lambda raw: raw["pokemon"]["1"].update(pokemonName="Bulbasaurx"))})
        provider.refresh()
        self.assertIn("BULBASAURX", self.provider({}).get().species)

    def test_download_parses_validates_and_caches(self):
        provider = self.provider({URL: masterfile_bytes()})
        self.assertTrue(provider.refresh())
        self.assertEqual(provider.get().source, "watwowmap")
        self.assertEqual(provider.get().move_named("Kowtow Cleave").id, 615)
        reloaded = self.provider({})  # a restart with no network: the cache
        self.assertEqual(reloaded.get().source, "watwowmap")
        self.assertEqual(len(reloaded.get().cp_multipliers), 45)

    def test_a_network_error_keeps_the_last_good_data(self):
        from bingobot.scraping.http import HttpError
        provider = self.provider({URL: masterfile_bytes()})
        provider.refresh()
        provider.http.pages[URL] = HttpError("GitHub is down")
        before = provider.get()
        self.assertFalse(provider.refresh())
        self.assertIs(provider.get(), before)
        self.assertEqual(self.provider({}).get().source, "watwowmap")  # and the cache on disk is intact

    def test_an_html_error_page_does_not_replace_good_data(self):
        provider = self.provider({URL: masterfile_bytes()})
        provider.refresh()
        provider.http.pages[URL] = b"<html><body>429 Too Many Requests</body></html>"
        self.assertFalse(provider.refresh())
        self.assertEqual(provider.get().source, "watwowmap")

    def test_a_truncated_masterfile_is_rejected(self):
        provider = self.provider({URL: masterfile_bytes()})
        provider.refresh()

        def truncate(raw):
            for dex in list(raw["pokemon"])[500:]:
                del raw["pokemon"][dex]

        provider.http.pages[URL] = masterfile_bytes(truncate)
        self.assertFalse(provider.refresh())  # half the species: suspicious, so the full copy stays
        self.assertEqual(len({s.dex for s in provider.get().species.values()}), 1025)

    def test_a_masterfile_without_moves_or_types_is_rejected(self):
        for mutate in (lambda raw: raw.update(moves={}), lambda raw: [p.update(types=[]) for p in raw["pokemon"].values()] and [f.pop("types", None) for f in raw["forms"].values()]):
            provider = self.provider({URL: masterfile_bytes(mutate)})
            self.assertFalse(provider.refresh())

    def test_absurd_base_stats_are_rejected(self):
        provider = self.provider({URL: masterfile_bytes(lambda raw: raw["pokemon"]["1"].update(attack=99999))})
        self.assertFalse(provider.refresh())

    def test_unchanged_download_is_a_noop(self):
        provider = self.provider({URL: masterfile_bytes()})
        provider.refresh()
        provider.http.pages[URL] = None  # StubHttp: a 304 Not Modified
        self.assertFalse(provider.refresh())

    def test_falls_back_to_a_game_master_if_the_masterfile_is_down(self):
        from bingobot.scraping.http import HttpError
        from test_stats import make_sources_game_master
        sources = [{"name": "watwowmap", "url": URL}, {"name": "backup", "url": "https://b.example/gm.json"}]
        provider = self.provider({URL: HttpError("down"), "https://b.example/gm.json": make_sources_game_master(2_000_000_000_000)}, sources)
        self.assertTrue(provider.refresh())
        self.assertEqual(provider.get().source, "backup")  # the format is detected, so either kind works as a source

    def test_supplementary_game_master_refreshes_gender_for_newer_species(self):
        from test_stats import make_sources_game_master
        gm = json.loads(make_sources_game_master(2_000_000_000_000, species=1))
        gm["template"].insert(0, {"templateId": "V0915_POKEMON_LECHONK", "data": {"pokemon": {"uniqueId": "LECHONK", "stats": {"baseAttack": 105, "baseDefense": 75, "baseStamina": 170}}}})
        gm["template"].insert(0, {"templateId": "SPAWN_V0915_POKEMON_LECHONK", "data": {"genderSettings": {"pokemon": "LECHONK", "gender": {"malePercent": 0.5, "femalePercent": 0.5}}}})
        provider = self.provider({URL: masterfile_bytes(), "https://gm.example/gm.json": json.dumps(gm).encode()},
                                 supplementary_sources=[{"name": "gm", "url": "https://gm.example/gm.json"}])
        self.assertIsNone(provider.get().species["LECHONK"].male)
        provider.refresh()
        self.assertEqual(provider.get().species["LECHONK"].male, 0.5)

    def test_a_failing_supplementary_source_is_harmless(self):
        from bingobot.scraping.http import HttpError
        provider = self.provider({URL: masterfile_bytes(), "https://gm.example/gm.json": HttpError("nope")},
                                 supplementary_sources=[{"name": "gm", "url": "https://gm.example/gm.json"}])
        self.assertTrue(provider.refresh())
        self.assertEqual(len(provider.get().cp_multipliers), 45)

    def test_validate_requires_moves_for_a_masterfile(self):
        data = apply(parse_masterfile(RAW), SUPP)
        validate(data, 400, require_moves=True)
        data.moves = {}
        with self.assertRaises(GameMasterError):
            validate(data, 400, require_moves=True)

    def test_default_config_points_at_watwowmap(self):
        import yaml
        sources = yaml.safe_load((ROOT / "config/sources.example.yaml").read_text())["stats_sources"]
        self.assertEqual(sources[0]["url"], URL)
        self.assertEqual(sources[0]["name"], "watwowmap")


if __name__ == "__main__":
    unittest.main()
