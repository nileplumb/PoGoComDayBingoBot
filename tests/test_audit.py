"""Targeted regression tests for the audit: move lookup (Chilling Water), date-based event selection with the January 2027 posts,
branching/time-windowed attack parsing, stat-profile CP columns with configurable differentiation, and independent type icons.
The masterfile is the real one (tests/fixtures/master-latest-raw.json.gz)."""

import datetime as dt
import gzip
import json
import unittest
from pathlib import Path

import yaml
from PIL import Image

from helpers import ROOT, bundled_stats
from stubs import StubHttp
from test_service import RULES, ServiceCase, StubScraper

from bingobot.scraping.pogo_news import PogoNewsScraper, discover_links, parse_page, slug_month
from bingobot.stats.masterfile import parse_masterfile
from bingobot.stats.profiles import plan_extended

FIX = ROOT / "tests/fixtures"
RAW = json.loads(gzip.open(FIX / "master-latest-raw.json.gz", "rt").read())
DATA = parse_masterfile(RAW)
TREECKO_URL = "https://pokemongo.com/en/news/communitydayclassic-treecko-jan-2027"
CHARCADET_URL = "https://pokemongo.com/en/news/communityday-january-2027-charcadet"
INDEX_URL = "https://pokemongo.com/en/news"


class ChillingWaterTests(unittest.TestCase):
    def test_form_58_is_alolan_ninetales_with_its_elite_move(self):
        form = DATA.species["NINETALES_ALOLA"]
        self.assertEqual((form.form_id, form.types, form.elite_charged_moves), (58, (15, 18), (488,)))
        self.assertEqual(form.knows_move(488), "elite charged")

    def test_name_lookup_keeps_chilling_water_apart_from_the_mega_move(self):
        self.assertEqual(DATA.move_named("Chilling Water").id, 488)
        self.assertEqual(DATA.move_named("Chilling Water+").id, 509)

    def test_shared_names_pick_the_right_category_and_the_form_that_knows_it(self):
        self.assertEqual(DATA.move_named("Scratch", fast=True).id, 220)
        self.assertTrue(DATA.move_named("Scratch").fast)  # prefers the typed move
        known = DATA.move_named("Chilling Water", fast=False, known_by=DATA.species["NINETALES_ALOLA"])
        self.assertEqual(known.id, 488)

    def test_the_form_id_survives_name_resolution(self):
        from bingobot.scraping.names import NameResolver

        ref = NameResolver(DATA).resolve("Alolan Ninetales")
        self.assertEqual((ref.key, ref.form_id), ("NINETALES_ALOLA", 58))

    def test_sparse_form_inherits_and_empty_arrays_stay_empty(self):
        raw = json.loads(json.dumps({k: RAW[k] for k in ("pokemon", "forms", "moves", "types") if k in RAW}))
        for k in RAW:
            raw.setdefault(k, RAW[k])
        forms = raw["forms"]
        forms["58"].pop("chargedMoves", None)  # sparse: must inherit the base species' charged moves
        forms["58"]["eliteQuickMoves"] = []  # explicit empty: must stay empty (base Ninetales has an elite fast move)
        data = parse_masterfile(raw)
        alola = data.species["NINETALES_ALOLA"]
        self.assertEqual(alola.charged_moves, data.species["NINETALES"].charged_moves)
        self.assertEqual(alola.elite_quick_moves, ())
        self.assertEqual(alola.elite_charged_moves, (488,))  # still its own


class JanuaryEventTests(ServiceCase):
    def pages(self):
        return {
            INDEX_URL: (FIX / "news_index_january_2027.html").read_text(),
            "https://pokemongo.com/news/communitydayclassic-treecko-jan-2027": (FIX / "treecko_classic_january.html").read_text(),
            "https://pokemongo.com/news/communityday-january-2027-charcadet": (FIX / "charcadet_january.html").read_text(),
        }

    def refreshed(self, today):
        cfg = {"base_urls": ["https://pokemongo.com"], "news_index_urls": [INDEX_URL], "year_end_markers": []}
        scraper = PogoNewsScraper(StubHttp(self.pages()), cfg, today=lambda: today)
        return self.make(scraper, today=today).refresh_theme().theme

    def test_slugs_with_full_or_abbreviated_months(self):
        self.assertEqual(slug_month("communitydayclassic-treecko-jan-2027"), (2027, 1))
        self.assertEqual(slug_month("communityday-january-2027-charcadet"), (2027, 1))
        self.assertEqual(slug_month("community-day-december-2026"), (2026, 12))
        self.assertIsNone(slug_month("monthly-content-update-jan2027"))

    def test_index_discovery_finds_both_the_classic_and_the_community_day(self):
        found = discover_links((FIX / "news_index_january_2027.html").read_text(), INDEX_URL)
        names = {u.rsplit("/", 1)[1] for u, *_ in found}
        self.assertIn("communitydayclassic-treecko-jan-2027", names)
        self.assertIn("communityday-january-2027-charcadet", names)
        self.assertNotIn("monthly-content-update-jan2027", names)

    def test_treecko_classic_page(self):
        event = parse_page((FIX / "treecko_classic_january.html").read_text(), TREECKO_URL, [])
        self.assertEqual((event.variant, event.year, event.month, event.dates), ("classic", 2027, 1, [dt.date(2027, 1, 2)]))
        self.assertEqual([p.name for p in event.pokemon], ["Treecko"])
        self.assertEqual([(a.from_name, a.to_name, a.category, a.move) for a in event.attacks],
                         [("Grovyle", "Sceptile", "charged", "Frenzy Plant")])
        self.assertEqual(event.attacks[0].parent_name, "Treecko")

    def test_charcadet_page_has_a_branching_evolution(self):
        event = parse_page((FIX / "charcadet_january.html").read_text(), CHARCADET_URL, [])
        self.assertEqual((event.variant, event.dates), ("community_day", [dt.date(2027, 1, 16)]))
        self.assertEqual([p.name for p in event.pokemon], ["Charcadet"])
        self.assertEqual([(a.from_name, a.to_name, a.move) for a in event.attacks],
                         [("Charcadet", "Armarouge", "Armor Cannon"), ("Charcadet", "Ceruledge", "Bitter Blade")])

    def test_selection_follows_the_event_date_and_advances_on_the_3rd(self):
        expect = {dt.date(2026, 12, 16): "Treecko", dt.date(2027, 1, 1): "Treecko", dt.date(2027, 1, 2): "Treecko",
                  dt.date(2027, 1, 3): "Charcadet", dt.date(2027, 1, 16): "Charcadet"}
        for today, name in expect.items():
            theme = self.refreshed(today)
            self.assertEqual([p.name for p in theme.pokemon], [name], today)
        self.assertEqual(self.refreshed(dt.date(2026, 12, 16)).event_type, "classic")
        self.assertEqual(self.refreshed(dt.date(2027, 1, 3)).event_type, "community_day")

    def test_treecko_attack_resolves_with_its_masterfile_type(self):
        attack = self.refreshed(dt.date(2026, 12, 16)).attacks[0]
        self.assertEqual((attack.evolution.name, attack.move, attack.move_type_id), ("Sceptile", "Frenzy Plant", 12))

    def test_charcadet_branches_are_both_kept_and_untyped_moves_degrade_gracefully(self):
        attacks = self.refreshed(dt.date(2027, 1, 3)).attacks
        self.assertEqual([a.evolution.name for a in attacks], ["Armarouge", "Ceruledge"])
        self.assertTrue(all(a.move_type_id is None for a in attacks))  # this masterfile has no type for them yet


class StatProfileTests(unittest.TestCase):
    def plan(self, keys, **kw):
        return plan_extended(DATA, keys, **kw)

    def test_identical_stats_share_one_column_without_icons(self):
        plan = self.plan(["VULPIX", "VULPIX_ALOLA"])
        self.assertEqual((len(plan.profiles), plan.marker, plan.layout), (1, "none", "table"))

    def test_different_stats_and_typings_use_type_icons_for_the_difference_only(self):
        plan = self.plan(["DIGLETT", "DIGLETT_ALOLA"])
        self.assertEqual((len(plan.profiles), plan.marker), (2, "type"))
        self.assertEqual(DATA.species["DIGLETT_ALOLA"].types, (5, 9))  # Ground / Steel
        self.assertEqual(plan.types, ((5,), (9,)))  # Diglett: Ground; Alolan Diglett: just the Steel it adds

    def test_a_single_pokemon_gets_no_icons(self):
        for keys in (["TREECKO"], ["GIBLE"], ["CHARCADET"]):
            plan = self.plan(keys)
            self.assertEqual((len(plan.profiles), plan.marker, plan.types), (1, "none", ()), keys)

    def test_slowpoke_forms_share_stats_here_so_share_a_column(self):
        self.assertEqual(len(self.plan(["SLOWPOKE", "SLOWPOKE_GALARIAN"]).profiles), 1)

    def test_slowpoke_would_be_identified_by_water_and_psychic_if_its_stats_differed(self):
        import copy
        from dataclasses import replace

        data = copy.copy(DATA)
        data.species = dict(DATA.species)
        data.species["SLOWPOKE_GALARIAN"] = replace(DATA.species["SLOWPOKE_GALARIAN"], stamina=150)
        plan = plan_extended(data, ["SLOWPOKE", "SLOWPOKE_GALARIAN"])
        self.assertEqual((len(plan.profiles), plan.marker, plan.types), (2, "type", ((11,), (14,))))  # Water; Psychic

    def test_gender_distinguishes_indeedee(self):
        plan = self.plan(["INDEEDEE"])  # the plainly named species brings its other gender
        self.assertEqual((len(plan.profiles), plan.marker, sorted(plan.genders)), (2, "gender", ["\u2640", "\u2642"]))

    def test_same_typing_different_stats_use_pokemon_art(self):
        plan = self.plan(["DEOXYS", "DEOXYS_ATTACK"])
        self.assertEqual((len(plan.profiles), plan.marker), (2, "pokemon"))

    def test_too_many_profiles_fall_back_to_a_lineup(self):
        plan = self.plan(["PUMPKABOO"])
        self.assertEqual((len(plan.profiles), plan.layout), (4, "lineup"))

    def test_regional_forms_are_never_implied(self):
        self.assertEqual(len(self.plan(["DIGLETT"]).profiles), 1)

    def test_configurable_differentiation(self):
        self.assertEqual(self.plan(["DIGLETT", "DIGLETT_ALOLA"], method="pokemon").marker, "pokemon")
        self.assertEqual(self.plan(["INDEEDEE"], method="type").marker, "type")
        self.assertEqual(self.plan(["INDEEDEE"], method="gender").marker, "gender")
        self.assertEqual(self.plan(["DIGLETT", "DIGLETT_ALOLA"], method="gender").marker, "type")  # not applicable: as auto
        self.assertEqual(self.plan(["PUMPKABOO"], max_columns=1).layout, "lineup")
        with self.assertRaises(ValueError):
            self.plan(["DIGLETT"], method="nonsense")


class ExtendedRenderingTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.service = self.make()

    def render(self, names, **extended_cfg):
        self.service.rules = {**RULES, "extended": {**RULES["extended"], **extended_cfg}}
        self.service.set_manual_theme(1, names, None, "monthly")
        self.service.join(1, 7)
        return self.service.render_card(1, 7, extended=True)

    def png_ok(self, result):
        image = Image.open(__import__("io").BytesIO(result.png))
        self.assertEqual(image.width, 514)
        return image

    def test_each_layout_renders(self):
        for names in (["Vulpix", "Alolan Vulpix"], ["Diglett", "Alolan Diglett"], ["Indeedee"], ["Deoxys", "Attack Deoxys"], ["Pumpkaboo"]):
            result = self.render(names)
            self.png_ok(result)
        self.assertIsNotNone(self.render(["Pumpkaboo"]).notice)
        self.assertIsNone(self.render(["Diglett", "Alolan Diglett"]).notice)

    def test_assets_follow_the_plan(self):
        for names, marker, columns in ((["Vulpix", "Alolan Vulpix"], "none", 1), (["Diglett", "Alolan Diglett"], "type", 2),
                                       (["Indeedee"], "gender", 2)):
            self.service.set_manual_theme(1, names, None, "monthly")
            theme = self.service.theme_for(1)
            gen = self.service._generator()
            assets = self.service._assets_for("b", theme, gen.generate(theme, 1, 1, "s"), gen, True)
            self.assertEqual((assets.marker, len(assets.cp_tables)), (marker, columns), names)
        # Diglett's columns carry only what differs: Ground, and Steel
        self.service.set_manual_theme(1, ["Diglett", "Alolan Diglett"], None, "monthly")
        theme = self.service.theme_for(1)
        gen = self.service._generator()
        assets = self.service._assets_for("b", theme, gen.generate(theme, 1, 1, "s"), gen, True)
        self.assertEqual([len(i) for i in assets.type_icons], [1, 1])  # Ground; and only the Steel that Alolan Diglett adds

    def test_pumpkaboo_lineup_has_one_row_per_profile(self):
        self.service.set_manual_theme(1, ["Pumpkaboo"], None, "monthly")
        theme = self.service.theme_for(1)
        gen = self.service._generator()
        assets = self.service._assets_for("b", theme, gen.generate(theme, 1, 1, "s"), gen, True)
        self.assertEqual((len(assets.lineup), assets.cp_tables), (4, []))
        self.assertEqual(len({tuple(r.cps.values()) for r in assets.lineup}), 4)  # four different stat profiles


class IndependentIconSourceTests(ServiceCase):
    def test_type_icons_use_their_own_source(self):
        from bingobot.imaging.icons import UiconsProvider

        class Spy(StubHttp):
            def get_bytes(self, url, **kw):
                self.calls.append(url)
                raise __import__("bingobot.scraping.http", fromlist=["NotFoundError"]).NotFoundError(url)

        http = Spy()
        provider = UiconsProvider(http)
        self.assertIsNotNone(provider.type_icon(None, "fire"))  # bundled, no network
        self.assertEqual(http.calls, [])
        provider.type_icon("https://type.example/U", "fire")
        provider.type_icon("https://type.example/U", "fire")  # its own cache: the miss is remembered
        self.assertTrue(all(c.startswith("https://type.example/U") for c in http.calls))
        provider.get("https://art.example/U", __import__("bingobot.models", fromlist=["PokemonRef"]).PokemonRef("x", "K", 4))
        self.assertTrue(any(c.startswith("https://art.example/U") for c in http.calls))
        self.assertFalse(any("art.example" in c and "/type/" in c for c in http.calls))

    def test_changing_one_source_leaves_the_other(self):
        service = self.make()
        service.default_type_uicons_url = None
        service.store.set("guilds", "1", "uicons_url", "https://art.example/U")
        self.assertIsNone(service.type_uicons_for(1))
        service.store.set("guilds", "1", "type_uicons_url", "https://type.example/U")
        self.assertEqual(service.type_uicons_for(1), "https://type.example/U")
        self.assertEqual(service.uicons_for(1), "https://art.example/U")


if __name__ == "__main__":
    unittest.main()


class CommandLayoutTests(unittest.TestCase):
    def tree(self):
        import discord
        from discord import app_commands
        from bingobot.bot.client import register

        class Bot:
            announce_channel_id = None

        tree = app_commands.CommandTree.__new__(app_commands.CommandTree)
        tree._global_commands, tree._guild_commands, tree._context_menus = {}, {}, {}
        register(tree, object(), Bot())
        return tree._global_commands

    def names(self, group):
        out = set()
        for c in group.commands:
            out |= {f"{c.name} {s.name}" for s in c.commands} if hasattr(c, "commands") else {c.name}
        return out

    def test_admin_commands_are_a_separate_hidden_top_level_group(self):
        top = self.tree()
        self.assertEqual(set(top), {"bingo", "bingoadmin"})
        self.assertTrue(top["bingoadmin"].default_permissions.manage_guild)
        self.assertIsNone(top["bingo"].default_permissions)
        self.assertEqual(self.names(top["bingoadmin"]), {"theme set", "theme clear", "theme refresh", "staff add", "staff remove", "staff list", "square",
                                                         "uicons", "typeicons", "reroll", "stats-refresh"})
        member = self.names(top["bingo"])
        self.assertEqual(member, {"info", "join", "card", "submit", "results"})  # the whole player-facing surface: five commands


class UserConfigTests(unittest.TestCase):
    def test_first_run_creates_every_live_file_from_its_example(self):
        import tempfile
        from bingobot.config_files import ensure_user_configs

        with tempfile.TemporaryDirectory() as tmp:
            made = ensure_user_configs(Path(tmp) / "config")
            self.assertEqual(sorted(made), ["community.yaml", "jobs.yaml", "messages.yaml", "sources.yaml", "squares.yaml"])
            for name in made:
                self.assertEqual((Path(tmp) / "config" / name).read_text(), (ROOT / "config" / name.replace(".yaml", ".example.yaml")).read_text())

    def test_existing_files_are_never_overwritten_and_missing_options_are_reported(self):
        import tempfile
        from bingobot.config_files import ensure_user_configs

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)
            ensure_user_configs(config)
            (config / "community.yaml").write_text("staff_role_ids: [336112085752741888]\n")  # an edited, older file
            with self.assertLogs("bingobot.config_files", level="WARNING") as logs:
                self.assertEqual(ensure_user_configs(config), [])
            self.assertEqual((config / "community.yaml").read_text(), "staff_role_ids: [336112085752741888]\n")
            self.assertIn("lacks options", logs.output[0])
            self.assertIn("retention_days", " ".join(r.options for r in logs.records if hasattr(r, "options")))

    def test_live_files_are_ignored_by_git_and_examples_are_not(self):
        ignore = (ROOT / ".gitignore").read_text().split()
        self.assertIn("config/*.yaml", ignore)
        self.assertIn("!config/*.example.yaml", ignore)

    def test_the_howto_text_describes_the_one_submit_command(self):
        text = yaml.safe_load((ROOT / "config/messages.example.yaml").read_text())["info_howto"]
        self.assertNotIn("collage", text.lower())
        for command in ("/bingo join", "/bingo submit", "/bingo results"):
            self.assertIn(command, text)
        for gone in ("submit pokemon", "submit group", "/bingo win", "/bingo progress"):
            self.assertNotIn(gone, text)


class SampleCardTests(ServiceCase):
    def test_a_sample_card_renders_without_joining(self):
        service = self.make(StubScraper([__import__("test_service").monthly_event("Gible", 2026, 12)]), today=dt.date(2026, 12, 4))
        theme = service.refresh_theme().theme
        png = service.render_sample(1, theme)
        self.assertEqual(Image.open(__import__("io").BytesIO(png)).width, 514)
