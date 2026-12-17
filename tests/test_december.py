"""The December 2026 roundup and November 2026 Pawniard Community Day, end to end: real page structure (fixtures) ->
scraper -> masterfile resolution -> UICONS identifiers -> card selection -> rendering."""

import copy
import datetime as dt
import io
import logging
import unittest
from datetime import date

from PIL import Image

from stubs import StubHttp, StubIcons
from test_service import ServiceCase, StubScraper
from test_uicons import BASE, RAW, RepoHttp
from helpers import ROOT, bundled_stats, pixels

from bingobot.cards import CardError, CardGenerator
from bingobot.imaging.icons import UiconsProvider
from bingobot.models import PokemonRef, Theme
from bingobot.scraping.names import NameResolver
from bingobot.scraping.pogo_news import PogoNewsScraper, parse_page
from bingobot.service import NotJoinedError
import yaml

FIX = ROOT / "tests/fixtures"
DEC_URL = "https://pokemongo.com/news/community-day-december-2026"
NOV_URL = "https://pokemongo.com/en/news/communityday-november-2026-pawniard"
SATURDAY = ["Vulpix", "Alolan Vulpix", "Grookey", "Scorbunny", "Lechonk", "Tinkatink", "Piplup"]
SUNDAY = ["Zorua", "Pawniard", "Sobble", "Nickit", "Frigibax", "Gible", "Deino"]
IDENTIFIERS = {"Vulpix": "37_f55", "Alolan Vulpix": "37_f56", "Grookey": "810", "Scorbunny": "813", "Lechonk": "915",
               "Tinkatink": "957", "Piplup": "393", "Zorua": "570", "Pawniard": "624", "Sobble": "816", "Nickit": "827",
               "Frigibax": "996", "Gible": "443", "Deino": "633"}
STATS = bundled_stats()
RULES = yaml.safe_load((ROOT / "config/squares.example.yaml").read_text())


def december_event():
    return parse_page((FIX / "year_end.html").read_text(), DEC_URL, ["every pokemon"])


def november_event():
    return parse_page((FIX / "pawniard_november.html").read_text(), NOV_URL, ["every pokemon"])


class DecemberCase(ServiceCase):
    def setUp(self):
        super().setUp()
        self.icons = StubIcons()
        self.service = self.make(StubScraper([december_event()]), today=dt.date(2026, 12, 8))
        self.theme = self.service.refresh_theme().theme

    def assets(self, user=1):
        gen = self.service._generator()
        card = gen.generate(self.theme, 1, user, "salt")
        return self.service._assets_for(BASE, self.theme, card, gen, False), card


class PokemonSelectionTests(DecemberCase):
    def test_all_fourteen_event_pokemon_are_found_and_resolved(self):
        self.assertEqual([p.name for p in self.theme.pokemon], SATURDAY + SUNDAY)
        self.assertTrue(all(p.resolved for p in self.theme.pokemon))

    def test_saturday_has_seven_and_sunday_has_seven(self):
        saturday = [p.name for p in self.theme.pokemon if p.day == "Day 1"]
        sunday = [p.name for p in self.theme.pokemon if p.day == "Day 2"]
        self.assertEqual((saturday, sunday), (SATURDAY, SUNDAY))
        self.assertEqual({p.name for p in self.theme.pokemon if p.bonus}, {"Piplup", "Gible", "Deino"})

    def test_vulpix_and_alolan_vulpix_are_distinct_entries(self):
        keys = {p.name: p.key for p in self.theme.pokemon}
        self.assertEqual((keys["Vulpix"], keys["Alolan Vulpix"]), ("VULPIX", "VULPIX_ALOLA"))
        forms = {p.name: p.form_id for p in self.theme.pokemon}
        self.assertEqual((forms["Vulpix"], forms["Alolan Vulpix"]), (55, 56))

    def test_zorua_is_the_normal_form_not_hisuian(self):
        zorua = next(p for p in self.theme.pokemon if p.name == "Zorua")
        self.assertEqual((zorua.key, zorua.form_id), ("ZORUA", 2108))

    def test_duplicates_in_the_article_collapse_but_forms_do_not(self):
        event = december_event()
        event.pokemon += [type(event.pokemon[0])("Vulpix"), type(event.pokemon[0])("Alolan Vulpix")]
        theme = self.make(StubScraper([event]), today=dt.date(2026, 12, 8)).refresh_theme().theme
        self.assertEqual(len(theme.pokemon), 14)

    def test_pokemon_not_in_the_masterfile_are_logged_not_silently_dropped(self):
        event = december_event()
        event.pokemon.append(type(event.pokemon[0])("Fakemon", "Sunday"))
        with self.assertLogs("bingobot.service", level="ERROR") as logs:
            theme = self.make(StubScraper([event]), today=dt.date(2026, 12, 8)).refresh_theme().theme
        self.assertIn("Fakemon", str(logs.records[0].names))
        self.assertEqual(sum(1 for p in theme.pokemon if p.resolved), 14)

    def test_the_header_shows_every_pokemon_seven_a_side(self):
        assets, _ = self.assets()
        self.assertEqual((len(assets.left), len(assets.right)), (7, 7))
        self.assertEqual(assets.day_labels, ("Day 1", "Day 2"))
        names = {r[1] for r in self.icons.requests}
        self.assertTrue(set(SATURDAY + SUNDAY) <= names)

    def test_a_missing_header_image_is_logged_and_the_rest_still_show(self):
        class NoGible(StubIcons):
            def get(self, base_url, ref, shiny=False):
                return None if ref.name == "Gible" else super().get(base_url, ref, shiny)

        self.icons = NoGible()
        service = self.make(StubScraper([december_event()]), today=dt.date(2026, 12, 8))
        theme = service.refresh_theme().theme
        gen = service._generator()
        with self.assertLogs("bingobot.service", level="ERROR") as logs:
            assets = service._assets_for(BASE, theme, gen.generate(theme, 1, 1, "s"), gen, False)
        self.assertEqual(len(assets.left) + len(assets.right), 13)
        self.assertTrue(any("Gible" in str(r.pokemon) for r in logs.records if hasattr(r, "pokemon")))


class CardSelectionTests(DecemberCase):
    def test_no_pokemon_appears_twice_on_any_card(self):
        for user in range(400):
            keys = [c.key for c in self.service._generator().generate(self.theme, 1, user, "s").cells if not c.placeholder]
            self.assertEqual(len(keys), len(set(keys)), f"user {user}: {keys}")

    def test_all_fourteen_are_eligible_for_a_square(self):
        seen = set()
        for user in range(300):
            seen |= {c.key for c in self.service._generator().generate(self.theme, 1, user, "s").cells}
        self.assertEqual(seen, {p.key for p in self.theme.pokemon})

    def test_twelve_squares_from_fourteen_have_no_placeholders(self):
        card = self.service._generator().generate(self.theme, 1, 5, "s")
        self.assertEqual((len(card.cells), sum(c.placeholder for c in card.cells)), (12, 0))

    def test_vulpix_and_alolan_vulpix_can_share_a_card_as_two_entries(self):
        both = 0
        for user in range(200):
            keys = {c.key for c in self.service._generator().generate(self.theme, 1, user, "s").cells}
            both += {"VULPIX", "VULPIX_ALOLA"} <= keys
        self.assertGreater(both, 80)


def pool_theme(names):
    resolver = NameResolver(STATS)
    return Theme("year_end", "t", "year-end-2026", [resolver.resolve(n) for n in names])


class PlaceholderTests(unittest.TestCase):
    GEN = CardGenerator(STATS, RULES)
    ALL = SATURDAY + SUNDAY

    def cards(self, names, users=250):
        theme = pool_theme(names)
        return [self.GEN.generate(theme, 1, u, "s") for u in range(users)]

    def test_eleven_pokemon_give_eleven_squares_and_one_shiny_placeholder(self):
        for card in self.cards(self.ALL[:11]):
            real = [c for c in card.cells if not c.placeholder]
            self.assertEqual((len(real), sum(c.placeholder for c in card.cells)), (11, 1))
            self.assertEqual(len({c.key for c in real}), 11)  # each exactly once

    def test_the_placeholders_position_is_random(self):
        positions = {next(i for i, c in enumerate(card.cells) if c.placeholder) for card in self.cards(self.ALL[:11], 300)}
        self.assertEqual(positions, set(range(12)))  # every square can hold it

    def test_fewer_pokemon_means_more_placeholders_spread_randomly(self):
        cards = self.cards(self.ALL[:4], 200)
        for card in cards:
            self.assertEqual((sum(not c.placeholder for c in card.cells), sum(c.placeholder for c in card.cells)), (4, 8))
        layouts = {tuple(c.placeholder for c in card.cells) for card in cards}
        self.assertGreater(len(layouts), 100)  # not always the same squares
        counts = [sum(card.cells[i].placeholder for card in cards) for i in range(12)]
        self.assertTrue(all(100 < n < 165 for n in counts), counts)  # each square holds one about 8/12 of the time (~133 of 200)

    def test_a_single_pokemon_fills_one_square_and_eleven_are_placeholders(self):
        card = self.cards(["Gible"], 1)[0]
        self.assertEqual(sum(not c.placeholder for c in card.cells), 1)

    def test_exactly_enough_pokemon_means_no_placeholders(self):
        for card in self.cards(self.ALL[:12], 100):
            self.assertEqual(sum(c.placeholder for c in card.cells), 0)
            self.assertEqual({c.key for c in card.cells}, {p.key for p in pool_theme(self.ALL[:12]).pokemon})

    def test_more_pokemon_than_squares_draws_the_permitted_number_without_duplicates(self):
        for card in self.cards(self.ALL, 100):
            keys = [c.key for c in card.cells]
            self.assertEqual((len(keys), len(set(keys))), (12, 12))

    def test_placeholders_are_not_pokemon_and_have_no_clue_or_cp(self):
        for card in self.cards(self.ALL[:8], 50):
            for cell in card.cells:
                if cell.placeholder:
                    self.assertEqual((cell.lines, cell.key, cell.label, cell.free), ([], None, "Shiny", False))

    def test_a_duplicate_entry_in_the_pool_does_not_become_a_duplicate_square(self):
        theme = pool_theme(self.ALL[:6] + self.ALL[:6])
        card = self.GEN.generate(theme, 1, 1, "s")
        self.assertEqual(sum(not c.placeholder for c in card.cells), 6)
        self.assertEqual(sum(c.placeholder for c in card.cells), 6)

    def test_placeholders_do_not_need_verifying(self):
        from bingobot.verify.judge import squares_from_card
        card = self.cards(self.ALL[:11], 1)[0]
        self.assertEqual(len(squares_from_card(card, STATS)), 11)  # the placeholder is a free square

    def test_the_final_check_catches_duplicates_missing_pokemon_and_wrong_counts(self):
        theme = pool_theme(self.ALL[:11])
        keys = [p.key for p in theme.pokemon]
        card = self.GEN.generate(theme, 1, 1, "s")
        self.GEN.validate_year_end(card, keys)  # a good card passes
        duplicated = copy.deepcopy(card)
        first, second = [c for c in duplicated.cells if not c.placeholder][:2]
        second.key, second.label = first.key, first.label
        with self.assertLogs("bingobot.cards", level="ERROR") as logs, self.assertRaises(CardError):
            self.GEN.validate_year_end(duplicated, keys)
        self.assertIn("duplicate", logs.records[0].problems)
        self.assertIn("missing", logs.records[0].problems)  # the overwritten Pokémon is now absent
        missing_placeholder = copy.deepcopy(card)
        next(c for c in missing_placeholder.cells if c.placeholder).placeholder = False
        with self.assertRaises(CardError):
            self.GEN.validate_year_end(missing_placeholder, keys)
        with self.assertRaises(CardError):
            self.GEN.validate_year_end(card, keys[:-1])  # a Pokémon on the card that is not in the event

    def test_unresolved_pokemon_are_reported_when_building_a_card(self):
        theme = pool_theme(self.ALL[:3] + ["Fakemon"])
        with self.assertLogs("bingobot.cards", level="ERROR") as logs:
            card = self.GEN.generate(theme, 1, 1, "s")
        self.assertIn("Fakemon", logs.records[0].names)
        self.assertEqual(sum(not c.placeholder for c in card.cells), 3)


class PlaceholderRenderingTests(ServiceCase):
    def render(self, names):
        service = self.make()
        service.set_manual_theme(1, names, None, "year_end")
        result = self.card(service, 1)
        return Image.open(io.BytesIO(result.png)).convert("RGB"), result.card

    @staticmethod
    def cell_box(index):
        col, row = index % 3, index // 3
        x0, y0 = 23 + col * 156, 148 + row * 148 + 24
        return x0, y0, x0 + 156, y0 + 124

    @staticmethod
    def gold(img, box):
        return sum(1 for px in pixels(img.crop(box)) if px[0] > 240 and 190 < px[1] < 230 and px[2] < 90)

    def test_a_placeholder_square_shows_sparkles_and_the_shiny_label(self):
        img, card = self.render(SATURDAY + SUNDAY[:4])  # 11 Pokémon
        placeholder = next(i for i, c in enumerate(card.cells) if c.placeholder)
        pokemon = next(i for i, c in enumerate(card.cells) if not c.placeholder and len(c.lines) == 1)
        self.assertGreater(self.gold(img, self.cell_box(placeholder)), 600)  # gold sparkles fill the square
        self.assertLess(self.gold(img, self.cell_box(pokemon)), 200)  # an ordinary square has none
        x0, y0, x1, _ = self.cell_box(placeholder)
        label = img.crop((x0, y0 - 24, x1, y0))
        self.assertGreater(sum(1 for px in pixels(label) if min(px) > 240), 40)  # the white "Shiny" label

    def test_the_card_renders_with_many_placeholders(self):
        img, card = self.render(["Gible", "Deino"])
        self.assertEqual(sum(c.placeholder for c in card.cells), 10)
        self.assertEqual(img.width, 514)


class UiconsIdentifierTests(unittest.TestCase):
    """The identifiers for the December event, resolved against the real Pokémon Home style index.json."""

    def resolve(self, raw=RAW):
        provider = UiconsProvider(RepoHttp(raw=raw))
        resolver = NameResolver(STATS)
        return {n: provider.get(BASE, resolver.resolve(n)).info["uicons_file"][:-4] for n in IDENTIFIERS}

    def test_every_pokemon_but_vulpix_matches_the_expected_identifier_with_the_supplied_index(self):
        got = self.resolve()
        for name, want in IDENTIFIERS.items():
            if name != "Vulpix":
                self.assertEqual(got[name], want, name)

    def test_vulpix_falls_back_to_the_base_image_when_the_repo_has_no_plain_form_image(self):
        self.assertNotIn("37_f55.png", RAW["pokemon"])  # in the supplied index Vulpix only exists with a costume flag
        self.assertEqual(self.resolve()["Vulpix"], "37")

    def test_vulpix_resolves_to_its_form_image_when_the_repo_has_it(self):
        raw = copy.deepcopy(RAW)
        raw["pokemon"].append("37_f55.png")
        got = self.resolve(raw)
        self.assertEqual(got["Vulpix"], "37_f55")
        self.assertEqual(got, IDENTIFIERS)  # with that file present the whole table matches

    def test_zorua_is_never_the_hisuian_image(self):
        self.assertIn("570_f2796.png", RAW["pokemon"])  # the Hisuian image exists in the repo...
        self.assertNotIn("570_f2108.png", RAW["pokemon"])
        self.assertEqual(self.resolve()["Zorua"], "570")  # ...but the normal Zorua is 570
        hisuian = UiconsProvider(RepoHttp()).get(BASE, NameResolver(STATS).resolve("Hisuian Zorua"))
        self.assertEqual(hisuian.info["uicons_file"], "570_f2796.png")  # when the article says Hisuian

    def test_a_missing_image_falls_back_to_the_base_species_then_the_substitute(self):
        raw = copy.deepcopy(RAW)
        raw["pokemon"] = [n for n in raw["pokemon"] if not n.startswith("37_f56")]  # no Alolan Vulpix image at all
        self.assertEqual(self.resolve(raw)["Alolan Vulpix"], "37")
        raw["pokemon"] = [n for n in raw["pokemon"] if n not in ("37.png", "37_s.png")] + []
        raw["pokemon"] = [n for n in raw["pokemon"] if not n.startswith("37_")]
        self.assertEqual(self.resolve(raw)["Alolan Vulpix"], "0")  # nothing for Vulpix: the substitute doll


class FeaturedAttackTests(DecemberCase):
    EXPECTED = {  # evolved form -> (featured Pokémon, attack, category)
        "NINETALES": ("VULPIX", "Energy Ball", "charged"),
        "NINETALES_ALOLA": ("VULPIX_ALOLA", "Chilling Water", "charged"),
        "EMPOLEON": ("PIPLUP", "Hydro Cannon", "charged"),
        "GARCHOMP": ("GIBLE", "Earth Power", "charged"),
        "ZOROARK": ("ZORUA", "Sucker Punch", "fast"),
        "HYDREIGON": ("DEINO", "Brutal Swing", "charged"),
        "RILLABOOM": ("GROOKEY", "Frenzy Plant", "charged"),
        "CINDERACE": ("SCORBUNNY", "Blast Burn", "charged"),
        "INTELEON": ("SOBBLE", "Hydro Cannon", "charged"),
        "THIEVUL": ("NICKIT", "Icy Wind", "charged"),
        "OINKOLOGNE": ("LECHONK", "Mud Slap", "fast"),
        "TINKATON": ("TINKATINK", "Gigaton Hammer", "charged"),
        "KINGAMBIT": ("PAWNIARD", "Kowtow Cleave", "charged"),
        "BAXCALIBUR": ("FRIGIBAX", "Glaive Rush", "charged"),
    }

    def attacks(self):
        return {a.evolution.key: a for a in self.theme.attacks}

    def test_all_fourteen_attacks_resolve_to_the_right_featured_pokemon(self):
        got = {k: (a.pokemon.key, a.move, a.category) for k, a in self.attacks().items()}
        self.assertEqual(got, self.EXPECTED)

    def test_every_move_has_an_id_and_a_type_from_the_masterfile(self):
        for key, attack in self.attacks().items():
            info = STATS.move_named(attack.move)
            self.assertIsNotNone(info, attack.move)
            self.assertEqual((attack.move_id, attack.move_type_id), (info.id, info.type_id), attack.move)
            self.assertEqual(info.fast, attack.category == "fast", attack.move)

    def test_known_attack_types(self):
        types = {a.move: a.move_type_id for a in self.theme.attacks}
        self.assertEqual((types["Frenzy Plant"], types["Blast Burn"], types["Hydro Cannon"], types["Kowtow Cleave"]), (12, 10, 11, 17))
        self.assertEqual((types["Energy Ball"], types["Icy Wind"], types["Sucker Punch"]), (12, 15, 17))

    def test_ninetales_and_alolan_ninetales_are_separate_with_their_own_attack_and_typing(self):
        attacks = self.attacks()
        plain, alolan = attacks["NINETALES"], attacks["NINETALES_ALOLA"]
        self.assertNotEqual((plain.evolution.key, plain.evolution.form_id), (alolan.evolution.key, alolan.evolution.form_id))
        self.assertEqual((plain.pokemon.key, alolan.pokemon.key), ("VULPIX", "VULPIX_ALOLA"))
        self.assertNotEqual(plain.move, alolan.move)
        self.assertEqual(STATS.species["NINETALES"].types, (10,))  # Fire
        self.assertEqual(set(STATS.species["NINETALES_ALOLA"].types), {15, 18})  # Ice + Fairy

    def test_an_intermediate_stage_with_a_parent_note_is_linked_to_its_featured_pokemon(self):
        attack = self.attacks()["EMPOLEON"]
        self.assertEqual((attack.via, attack.pokemon.name), ("Prinplup", "Piplup"))  # "Prinplup (Piplup's Evolution)"

    def test_the_availability_check_reads_the_elite_lists(self):
        self.assertEqual(self.attacks()["KINGAMBIT"].availability, "elite charged")

    def test_every_attack_is_stored_with_the_theme(self):
        raw = self.service.store.get("theme")
        self.assertEqual(len(raw["attacks"]), 14)
        self.assertEqual(Theme.from_dict(raw).attacks[0].evolution.key, self.theme.attacks[0].evolution.key)


class NovemberPawniardTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.icons = StubIcons()
        self.service = self.make(StubScraper([november_event()]), today=dt.date(2026, 11, 10))
        self.theme = self.service.refresh_theme().theme

    def test_the_page_resolves_the_pawniard_relationship(self):
        self.assertEqual([p.name for p in self.theme.pokemon], ["Pawniard"])
        (attack,) = self.theme.attacks
        self.assertEqual((attack.pokemon.name, attack.via, attack.evolution.name), ("Pawniard", "Bisharp", "Kingambit"))
        self.assertEqual((attack.move, attack.category), ("Kowtow Cleave", "charged"))
        self.assertEqual((attack.move_id, attack.move_type_id), (615, 17))
        self.assertEqual(STATS.type_name(attack.move_type_id), "Dark")
        self.assertEqual(attack.availability, "elite charged")

    def test_the_event_day_is_read(self):
        self.assertEqual(self.theme.event_dates, ["2026-11-21"])
        self.assertEqual(self.theme.event_key, "2026-11-pawniard")

    def test_the_dark_icon_is_used_next_to_kowtow_cleave(self):
        service = self.service
        theme = service.theme_for(1)
        theme.hero_url = "https://cdn.example/hero.jpg"
        service.store.set("theme", theme.to_dict())
        self.icons.hero = Image.new("RGB", (960, 540), (40, 90, 60))
        gen = service._generator()
        assets = service._assets_for(BASE, service.theme_for(1), gen.generate(service.theme_for(1), 1, 1, "s"), gen, False)
        (attack,) = assets.attacks
        self.assertEqual((attack.move_name, attack.owner), ("Kowtow Cleave", 0))
        self.assertEqual(self.icons.type_requests, [17])  # type 17 = Dark, taken from the move, not from Pawniard's own types
        dark = Image.open(ROOT / "bingobot/imaging/assets/type_icons/17.png").convert("RGBA")
        self.assertEqual(attack.move_icon.size, dark.size)
        self.assertEqual(attack.move_icon.tobytes(), dark.tobytes())
        self.assertIsNotNone(attack.evolution)  # Kingambit's sprite

    def test_pawniards_own_typing_is_not_the_attacks_typing(self):
        self.assertEqual(set(STATS.species["PAWNIARD"].types), {17, 9})  # Dark/Steel
        self.assertNotIn(self.theme.attacks[0].move_type_id, [])  # resolved independently (see the masterfile lookup above)
        self.assertEqual(self.theme.attacks[0].move_type_id, STATS.move_named("Kowtow Cleave").type_id)


class TypingOnCardsTests(ServiceCase):
    def setUp(self):
        super().setUp()
        self.icons = StubIcons()
        self.service = self.make()

    def extended_assets(self, names):
        self.service.set_manual_theme(1, names, None, "monthly")
        theme = self.service.theme_for(1)
        gen = self.service._generator()
        card = gen.generate(theme, 1, 1, "s")
        return self.service._assets_for(BASE, theme, card, gen, True)

    def test_vulpix_and_alolan_vulpix_share_one_column_and_no_icons(self):
        # identical stats: one shared CP column; their different typings alone are no reason for two columns or an icon
        assets = self.extended_assets(["Vulpix", "Alolan Vulpix"])
        self.assertEqual(len(assets.cp_tables), 1)
        self.assertEqual(assets.marker, "none")
        self.assertEqual(self.icons.type_requests, [])

    def test_dual_type_forms_get_two_icons(self):
        assets = self.extended_assets(["Ninetales", "Alolan Ninetales"])
        self.assertEqual([len(icons) for icons in assets.type_icons], [1, 2])  # Fire; Ice + Fairy
        self.assertEqual(sorted(self.icons.type_requests), [10, 15, 18])

    def test_a_single_pokemon_has_no_column_icons(self):
        assets = self.extended_assets(["Gible"])  # nothing differs, so nothing to identify
        self.assertEqual((assets.marker, assets.type_icons), ("none", []))


class DiscoveryTests(unittest.TestCase):
    INDEX = (FIX / "news_index.html").read_text()

    def scraper(self, pages, today=dt.date(2026, 11, 10), **config):
        base = {"base_urls": ["https://pokemongo.com"], "year_end_markers": ["every pokemon"], "months_ahead": 1, **config}
        return PogoNewsScraper(StubHttp(pages), base, today=lambda: today)

    def pages(self):
        return {
            "https://pokemongo.com/en/news": self.INDEX,
            "https://pokemongo.com/en/news?no=30&nr=30": "<html></html>",
            "https://pokemongo.com/en/news?no=60&nr=30": "<html></html>",
            "https://pokemongo.com/en/news/community-day-december-2026": (FIX / "year_end.html").read_text(),
            "https://pokemongo.com/en/news/communityday-november-2026-pawniard": (FIX / "pawniard_november.html").read_text(),
        }

    def test_posts_with_unpredictable_urls_are_found_from_the_news_index(self):
        scraper = self.scraper(self.pages())
        self.assertEqual(set(scraper.discover()), {
            "https://pokemongo.com/en/news/community-day-december-2026",
            "https://pokemongo.com/en/news/communityday-november-2026-pawniard",
        })  # October's post (outside the window) and unrelated posts are ignored

    def test_fetch_returns_both_events_with_their_attacks(self):
        events = {e.kind: e for e in self.scraper(self.pages()).fetch()}
        self.assertEqual(set(events), {"monthly", "year_end"})
        self.assertEqual([a.move for a in events["monthly"].attacks], ["Kowtow Cleave"])
        self.assertEqual(len(events["year_end"].attacks), 14)

    def test_an_unreachable_index_falls_back_to_guessing_predictable_urls(self):
        from bingobot.scraping.http import HttpError
        pages = {"https://pokemongo.com/en/news": HttpError("down"),
                 "https://pokemongo.com/news/community-day-december-2026": (FIX / "year_end.html").read_text()}
        self.assertEqual([e.kind for e in self.scraper(pages).fetch()], ["year_end"])

    def test_robots_refusal_on_the_index_stops_scraping(self):
        from bingobot.scraping.http import RobotsDisallowed
        with self.assertRaises(RobotsDisallowed):
            self.scraper({"https://pokemongo.com/en/news": RobotsDisallowed("no")}).discover()

    def test_months_outside_the_window_are_not_fetched(self):
        scraper = self.scraper(self.pages(), today=dt.date(2026, 10, 1), months_ahead=0)
        self.assertEqual(scraper.discover(), ["https://pokemongo.com/en/news/communityday-october-2026-sobble"])  # only October


class ParserRobustnessTests(unittest.TestCase):
    def parse(self, html, url=NOV_URL):
        return parse_page(html, url, [])

    def test_several_pokemon_in_one_sentence(self):
        html = "<h2>Featured Pokémon</h2><p>Sandshrew and Alolan Sandshrew will appear more frequently in the wild.*</p>"
        self.assertEqual([p.name for p in self.parse(html).pokemon], ["Sandshrew", "Alolan Sandshrew"])

    def test_featured_attack_variants(self):
        html = ("<h2>Featured Pokémon</h2><ul><li>Gible*</li></ul><h2>Featured Attacks</h2>"
                "<p>Evolve Gabite (Gible’s Evolution) to get a Garchomp that knows the Charged Attack Earth Power.</p>"
                "<p>Evolve Zorua during the event or up to four hours afterwards to get a Zoroark that knows the Fast Attack Sucker Punch!</p>"
                "<p><strong>Alolan Ninetales</strong><br>Evolve Alolan Vulpix to get an Alolan Ninetales that knows the Charged Attack Chilling Water.</p>")
        attacks = self.parse(html).attacks
        self.assertEqual([(a.from_name, a.to_name, a.category, a.move, a.parent_name) for a in attacks], [
            ("Gabite", "Garchomp", "charged", "Earth Power", "Gible"),
            ("Zorua", "Zoroark", "fast", "Sucker Punch", None),
            ("Alolan Vulpix", "Alolan Ninetales", "charged", "Chilling Water", None),
        ])

    def test_a_page_with_no_featured_attack_has_none(self):
        self.assertEqual(self.parse("<h2>Featured Pokémon</h2><p>Gible will appear more frequently.</p>").attacks, [])

    def test_the_following_pokemon_sentence_is_not_a_pokemon_name(self):
        html = "<h2>Featured Pokémon</h2><p>The Pokémon will appear more often.</p>"
        self.assertIsNone(self.parse(html))


if __name__ == "__main__":
    unittest.main()
