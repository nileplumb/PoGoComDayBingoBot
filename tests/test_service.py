import asyncio
import datetime as dt
import io
import tempfile
import unittest
from pathlib import Path

import yaml
from PIL import Image

from helpers import ROOT, fake_sprite, load_hero
from stubs import StubHttp, StubIcons

from bingobot.imaging import PillowImageGenerator
from bingobot.jobs import JobRunner
from bingobot.scraping.base import ScrapedEvent, ScrapedPokemon
from bingobot.service import BingoService, ServiceError
from bingobot.stats import StatsProvider
from bingobot.store import JsonStore

RULES = yaml.safe_load((ROOT / "config/squares.example.yaml").read_text())
UICONS = "https://example.test/UICONS"


class StubScraper:
    def __init__(self, events=None, error=None):
        self.events, self.error = events or [], error

    def fetch(self):
        if self.error:
            raise self.error
        return self.events


def monthly_event(name="Gible", year=2027, month=1):
    return ScrapedEvent(f"{name} Community Day", "https://x/news", "monthly", [ScrapedPokemon(name)], year, month)


def year_event():
    names = ["Seedot", "Rhyhorn", "Abra", "Piplup", "Charmander", "Gastly", "Porygon", "Weedle", "Magikarp", "Alolan Vulpix", "Gible", "Deino"]
    return ScrapedEvent("Roundup", "https://x/news", "year_end", [ScrapedPokemon(n) for n in names], 2026, 12)


class ServiceCase(unittest.TestCase):
    def card(self, service, user, guild=1, **kw):
        """Join (opt in) and render: cards only exist for members who opted in to the active event."""
        service.join(guild, user)
        return service.render_card(guild, user, **kw)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.icons = StubIcons()

    def make(self, scraper=None, today=dt.date(2026, 12, 4)):
        data = Path(self.tmp.name)
        self.store = JsonStore(data / "state.json")
        stats = StatsProvider([], data, StubHttp(), ROOT / "bingobot/stats/snapshot.json")
        return BingoService(self.store, stats, scraper or StubScraper(), self.icons, PillowImageGenerator(), RULES,
                            UICONS, "salt", messages={}, today=lambda: today)


class ThemeTests(ServiceCase):
    def test_no_theme_gives_friendly_error(self):
        with self.assertRaises(ServiceError):
            self.make().render_card(1, 1)

    def test_refresh_picks_current_month_event_and_flags_change(self):
        service = self.make(StubScraper([monthly_event("Gible", 2027, 1), year_event()]))
        result = service.refresh_theme()
        self.assertTrue(result.changed)
        self.assertEqual(result.theme.kind, "year_end")  # December is the current month
        self.assertEqual(result.theme.event_key, "year-end-2026")
        self.assertFalse(service.refresh_theme().changed)  # same page again: nothing new

    def test_after_the_event_month_moves_on_to_next_event(self):
        service = self.make(StubScraper([year_event(), monthly_event()]), today=dt.date(2027, 1, 3))
        self.assertEqual(service.refresh_theme().theme.kind, "monthly")

    def test_unresolved_pokemon_are_reported_not_fatal(self):
        service = self.make(StubScraper([monthly_event("Fakemon")]))
        result = service.refresh_theme()
        self.assertIn("Fakemon", result.message)
        with self.assertRaises(ServiceError):
            self.card(service, 1)  # no stats for it yet: clear message, no crash

    def test_manual_override_is_per_guild(self):
        service = self.make(StubScraper([monthly_event("Gible")]))
        service.refresh_theme()
        service.set_manual_theme(10, ["Seedot"], None, "monthly")
        self.assertEqual(service.theme_for(10).pokemon[0].name, "Seedot")
        self.assertEqual(service.theme_for(20).pokemon[0].name, "Gible")
        service.clear_manual_theme(10)
        self.assertEqual(service.theme_for(10).pokemon[0].name, "Gible")

    def test_manual_theme_rejects_unknown_names(self):
        with self.assertRaises(ServiceError):
            self.make().set_manual_theme(1, ["Notapokemon"], None, "monthly")

    def test_theme_survives_restart(self):
        self.make(StubScraper([monthly_event()])).refresh_theme()
        reloaded = self.make()
        self.assertEqual(reloaded.theme_for(1).pokemon[0].name, "Gible")


class CardTests(ServiceCase):
    def test_monthly_card_end_to_end(self):
        service = self.make(StubScraper([monthly_event("Gible")]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        rendered = self.card(service, 99)
        self.assertEqual(Image.open(io.BytesIO(rendered.png)).size, (514, 482))
        self.assertEqual({r[1:] for r in self.icons.requests}, {("Gible", False), ("Gible", True)})
        self.assertTrue(all(r[0] == UICONS for r in self.icons.requests))
        self.assertEqual(self.card(service, 99).png, rendered.png)  # deterministic

    def test_year_end_card_fetches_icons_for_the_squares_and_the_header_line_up(self):
        service = self.make(StubScraper([year_event()]))
        service.refresh_theme()
        rendered = self.card(service, 5)
        self.assertEqual(rendered.card.layout, "year_end")
        self.assertEqual(len(rendered.card.cells), 12)
        names = {r[1] for r in self.icons.requests}
        self.assertTrue({c.label for c in rendered.card.cells} <= names)
        self.assertEqual(names, {"Seedot", "Rhyhorn", "Abra", "Piplup", "Charmander", "Gastly", "Porygon", "Weedle",
                                 "Magikarp", "Alolan Vulpix", "Gible", "Deino"})  # whole line-up, not just the user's 12

    def test_reroll_gives_new_card_for_that_user_only(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        before_a, before_b = self.card(service, 1).card, self.card(service, 2).card
        service.reroll(1, 1)
        self.assertNotEqual(self.card(service, 1).card, before_a)
        self.assertEqual(self.card(service, 2).card, before_b)

    def test_guild_uicons_override_and_validation(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        result = service.set_uicons(1, "https://github.com/someone/icons/tree/main/UICONS")
        self.assertEqual(result.base, "https://raw.githubusercontent.com/someone/icons/main/UICONS")
        self.assertIn("1,000 Pokémon icons", result.summary)
        self.card(service, 1)
        self.assertEqual(self.icons.requests[-1][0], result.base)
        from bingobot.imaging.icons import RepoReport
        self.icons.inspect = lambda base: RepoReport(False, 0, 0, False, 0, False)  # neither an index nor pokemon/25.png
        with self.assertRaises(ServiceError):
            service.set_uicons(1, "https://example.test/not-uicons")
        with self.assertRaises(ServiceError):
            service.set_uicons(1, "ftp://nope")

    def test_the_link_to_index_json_is_accepted_as_the_pointer(self):
        service = self.make()
        link = "https://raw.githubusercontent.com/nileplumb/PkmnHomeIcons/master/UICONS/index.json"
        self.assertEqual(service.set_uicons(1, link).base, "https://raw.githubusercontent.com/nileplumb/PkmnHomeIcons/master/UICONS")

    def test_card_still_renders_when_icons_are_missing(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        self.icons.get = lambda *a, **k: None
        self.assertEqual(Image.open(io.BytesIO(self.card(service, 1).png)).size, (514, 482))
        self.assertEqual(Image.open(io.BytesIO(self.card(service, 1, extended=True).png)).size, (514, 816))


def dated_year_event():
    """A year-end page where each name carries its weekday, as the scraper reports them."""
    saturday = ["Seedot", "Rhyhorn", "Abra", "Piplup", "Charmander", "Gastly"]
    sunday = ["Porygon", "Weedle", "Magikarp", "Alolan Vulpix", "Gible", "Deino"]
    pokemon = [ScrapedPokemon(n, "Saturday") for n in saturday] + [ScrapedPokemon(n, "Sunday") for n in sunday]
    return ScrapedEvent("Roundup", "https://x/news", "year_end", pokemon, 2026, 12)


class DesignFeatureTests(ServiceCase):
    def assets(self, service, extended=False, user=1):
        theme = service.theme_for(1)
        gen = service._generator()
        card = gen.generate(theme, 1, user, "salt")
        return service._assets_for(UICONS, theme, card, gen, extended), card

    def test_extended_is_opt_in(self):
        service = self.make(StubScraper([monthly_event("Gible")]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        compact = Image.open(io.BytesIO(self.card(service, 1).png))
        extended = Image.open(io.BytesIO(self.card(service, 1, extended=True).png))
        self.assertEqual((compact.size, extended.size), ((514, 482), (514, 816)))
        assets, _ = self.assets(service)
        self.assertEqual(assets.cp_tables, [])  # no table work unless asked

    def test_single_pokemon_uses_shiny_and_normal_colours(self):
        service = self.make(StubScraper([monthly_event("Gible")]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        assets, card = self.assets(service)
        self.assertEqual(len(assets.colours), 2)
        self.assertNotEqual(assets.colours[0], assets.colours[1])  # shiny stub is gold, normal is blue
        self.assertEqual((len(assets.left), len(assets.right), len(assets.centre)), (1, 1, 1))
        self.assertEqual([("Gible", False), ("Gible", True)], [r[1:] for r in self.icons.requests][:2])

    def test_dual_featured_day(self):
        service = self.make()
        service.set_manual_theme(1, ["Sandshrew", "Alolan Sandshrew"], None, "monthly")
        assets, card = self.assets(service, extended=True)
        self.assertEqual(card.keys, ["SANDSHREW", "SANDSHREW_ALOLA"])
        self.assertEqual([c.key for c in card.cells[:4]], ["SANDSHREW", "SANDSHREW_ALOLA", "SANDSHREW", "SANDSHREW_ALOLA"])
        self.assertEqual((len(assets.left), len(assets.right), len(assets.centre)), (1, 1, 2))
        self.assertEqual(len(assets.cp_tables), 2)
        self.assertEqual(len(assets.type_icons), 2)
        self.assertTrue(all(icon is not None for icon in assets.type_icons))  # ground / ice
        self.assertIsNone(assets.hero)  # no header artwork on multi-Pokémon days
        self.assertEqual(Image.open(io.BytesIO(self.card(service, 3, extended=True).png)).size, (514, 816))

    def test_three_featured_pokemon_split_across_the_header(self):
        service = self.make()
        service.set_manual_theme(1, ["Seedot", "Abra", "Gible"], None, "monthly")
        assets, card = self.assets(service)
        self.assertEqual((len(assets.left), len(assets.right)), (2, 1))

    def test_hero_is_fetched_for_a_single_pokemon_and_failure_falls_back(self):
        hero = load_hero()
        self.icons = StubIcons(hero)
        service = self.make()
        service.set_manual_theme(1, ["Gible"], None, "monthly", hero_url="https://cdn.example/hero.jpg")
        assets, _ = self.assets(service)
        self.assertIs(assets.hero, hero)
        self.assertEqual(self.icons.hero_requests, ["https://cdn.example/hero.jpg"])
        self.icons.hero = None  # download failed: plain background, card still renders
        assets, _ = self.assets(service)
        self.assertIsNone(assets.hero)
        self.assertEqual(Image.open(io.BytesIO(self.card(service, 1).png)).size, (514, 482))

    def test_hero_is_ignored_on_dual_days_but_used_for_the_roundup(self):
        self.icons = StubIcons(load_hero())
        service = self.make()
        service.set_manual_theme(1, ["Sandshrew", "Alolan Sandshrew"], None, "monthly", hero_url="https://cdn.example/h.jpg")
        self.assertIsNone(self.assets(service)[0].hero)
        self.assertEqual(self.icons.hero_requests, [])  # not even downloaded for a dual day
        service.set_manual_theme(1, ["Seedot", "Rhyhorn", "Abra", "Piplup", "Weedle", "Gastly", "Porygon", "Magikarp",
                                     "Gible", "Deino", "Magmar", "Charmander"], None, "year_end", hero_url="https://cdn.example/h.jpg")
        assets, card = self.assets(service)
        self.assertIsNotNone(assets.hero)  # the blog header is shown at the top of the end-of-year card too
        self.assertEqual(self.icons.hero_requests, ["https://cdn.example/h.jpg"])
        with_hero = Image.open(io.BytesIO(self.card(service, 1).png))
        self.assertEqual(with_hero.size, (514, 289 + 142 + 4 + 4 * 148 + 6))  # whole 16:9 image, then the strip, then the grid
        self.icons.hero = None
        self.assertIsNone(self.assets(service)[0].hero)  # failed download: gradient, card still renders
        self.assertEqual(Image.open(io.BytesIO(self.card(service, 1).png)).size, (514, 746))

    def test_manual_attack_gets_its_type_from_the_masterfile_move_definition(self):
        self.icons = StubIcons(load_hero())
        service = self.make()
        service.set_manual_theme(1, ["Pawniard"], None, "monthly", evolution="Kingambit", move="Kowtow Cleave",
                                 move_type="fairy", hero_url="https://cdn.example/hero.jpg")  # a wrong override is ignored
        attack = service.theme_for(1).attacks[0]
        self.assertEqual((attack.pokemon.name, attack.evolution.name, attack.move), ("Pawniard", "Kingambit", "Kowtow Cleave"))
        self.assertEqual((attack.move_id, attack.move_type_id, attack.availability), (615, 17, "elite charged"))
        assets, _ = self.assets(service)
        self.assertEqual([(a.move_name, a.owner) for a in assets.attacks], [("Kowtow Cleave", 0)])
        self.assertIsNotNone(assets.attacks[0].evolution)
        self.assertIsNotNone(assets.attacks[0].move_icon)
        self.assertEqual(self.icons.type_requests[-1], 17)  # the Dark icon

    def test_manual_attack_for_an_unknown_move_needs_a_type(self):
        service = self.make()
        with self.assertRaises(ServiceError):
            service.set_manual_theme(1, ["Pawniard"], None, "monthly", evolution="Kingambit", move="Made Up Move")
        theme = service.set_manual_theme(1, ["Pawniard"], None, "monthly", evolution="Kingambit", move="Made Up Move", move_type="dark")
        self.assertEqual(theme.attacks[0].move_type_id, 17)

    def test_older_manual_themes_with_the_old_fields_still_load(self):
        from bingobot.models import Theme
        service = self.make()
        raw = service.set_manual_theme(1, ["Seedot"], None, "monthly").to_dict()
        raw.update(attacks=[], evolution={"name": "Nuzleaf", "key": "NUZLEAF", "dex": 274, "form_id": 1}, move="Leaf Blade", move_type="grass")
        theme = Theme.from_dict(raw)
        self.assertEqual((theme.attacks[0].evolution.name, theme.attacks[0].move, theme.attacks[0].move_type_id), ("Nuzleaf", "Leaf Blade", 12))

    def test_evolution_and_move_validation(self):
        service = self.make()
        with self.assertRaises(ServiceError):
            service.set_manual_theme(1, ["Gible"], None, "monthly", move="Outrage", move_type="sparkly")  # no evolution given
        with self.assertRaises(ServiceError):
            service.set_manual_theme(1, ["Gible"], None, "monthly", evolution="Notamon")
        with self.assertRaises(ServiceError):
            service.set_manual_theme(1, ["Gible"], None, "monthly", hero_url="http://insecure.example/h.jpg")
        with self.assertRaises(ServiceError):
            service.set_manual_theme(1, ["Gible"], None, "monthly", evolution="Garchomp", move="Outrage", move_type="sparkly")

    def test_year_end_header_groups_by_day(self):
        service = self.make(StubScraper([dated_year_event()]))
        service.refresh_theme()
        theme = service.theme_for(1)
        self.assertEqual({p.day for p in theme.pokemon[:6]}, {"Day 1"})
        self.assertEqual({p.day for p in theme.pokemon[6:]}, {"Day 2"})
        assets, _ = self.assets(service)
        self.assertEqual(assets.day_labels, ("Day 1", "Day 2"))
        self.assertEqual((len(assets.left), len(assets.right)), (6, 6))

    def test_year_end_without_days_splits_the_line_up_in_half(self):
        service = self.make(StubScraper([year_event()]))
        service.refresh_theme()
        assets, _ = self.assets(service)
        self.assertIsNone(assets.day_labels)
        self.assertEqual((len(assets.left), len(assets.right)), (6, 6))


class IconFallbackColourTests(ServiceCase):
    def test_a_missing_shiny_keeps_a_two_tone_checker_with_the_standard_icon_on_both_sides(self):
        self.icons = StubIcons(shiny_missing=True)
        service = self.make(StubScraper([monthly_event("Gible")]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        theme, gen = service.theme_for(1), service._generator()
        assets = service._assets_for(UICONS, theme, gen.generate(theme, 1, 1, "salt"), gen, False)
        first, second = assets.colours
        self.assertNotEqual(first, second)
        self.assertTrue(all(b < a for a, b in zip(first, second)))  # darker second tint
        self.assertEqual(len(assets.left), 1)
        self.assertEqual(len(assets.right), 1)

    def test_a_real_shiny_keeps_the_shiny_colour(self):
        service = self.make(StubScraper([monthly_event("Gible")]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        theme, gen = service.theme_for(1), service._generator()
        assets = service._assets_for(UICONS, theme, gen.generate(theme, 1, 1, "salt"), gen, False)
        self.assertGreater(assets.colours[0][0], assets.colours[1][0])  # gold shiny stub vs blue normal stub


class JobTests(ServiceCase):
    def run_job(self, service, job, announce=None):
        runner = JobRunner(service, [job], announce)
        asyncio.run(runner.run_once(job))

    def test_failing_job_never_raises(self):
        service = self.make(StubScraper(error=RuntimeError("site exploded")))
        with self.assertLogs("bingobot.jobs.runner", level="ERROR"):
            self.run_job(service, {"name": "t", "kind": "refresh_theme"})

    def test_unknown_job_kind_is_logged_not_raised(self):
        with self.assertLogs("bingobot.jobs.runner", level="ERROR"):
            self.run_job(self.make(), {"name": "t", "kind": "bogus"})

    def test_announce_only_when_theme_changed_and_channel_set(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        sent = []

        async def announce(channel_id, theme):
            sent.append((channel_id, theme.title))

        job = {"name": "t", "kind": "refresh_theme", "announce_channel_id": 555}
        self.run_job(service, job, announce)
        self.run_job(service, job, announce)  # unchanged the second time
        self.assertEqual(sent, [(555, "Gible Community Day")])

    def test_announce_failure_is_contained(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))

        async def announce(channel_id, theme):
            raise RuntimeError("channel deleted")

        with self.assertLogs("bingobot.jobs.runner", level="ERROR"):
            self.run_job(service, {"name": "t", "kind": "refresh_theme", "announce_channel_id": 1}, announce)

    def test_cleanup_deletes_due_messages_and_forgets_them(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.retention.track(1, 44, 555, dt.date(2020, 1, 1))
        service.retention.track(1, 44, 556, dt.date(2099, 1, 1))  # not due
        deleted = []

        async def delete_message(channel_id, message_id):
            deleted.append((channel_id, message_id))
            return True

        runner = JobRunner(service, [], delete_message=delete_message)
        asyncio.run(runner.run_once({"name": "c", "kind": "cleanup"}))
        self.assertEqual(deleted, [(44, 555)])
        self.assertEqual([m for _, _, m in service.retention.due(dt.date(2100, 1, 1))], [556])

    def test_cleanup_keeps_messages_it_could_not_delete_and_carries_on(self):
        service = self.make()
        for mid in (1, 2, 3):
            service.retention.track(1, 44, mid, dt.date(2020, 1, 1))
        calls = []

        async def delete_message(channel_id, message_id):
            calls.append(message_id)
            if message_id == 1:
                raise RuntimeError("discord is down")
            return message_id != 2  # 2 is refused (e.g. missing permission), 3 succeeds

        runner = JobRunner(service, [], delete_message=delete_message)
        with self.assertLogs("bingobot.jobs.runner", level="ERROR"):
            asyncio.run(runner.run_once({"name": "c", "kind": "cleanup"}))
        self.assertEqual(calls, [1, 2, 3])  # the failure did not stop the rest
        self.assertEqual(sorted(m for _, _, m in service.retention.due(dt.date(2100, 1, 1))), [1, 2])  # retried next time

    def test_cleanup_sweeps_stray_temp_files(self):
        import os, time, pathlib
        service = self.make()
        temp = pathlib.Path(self.tmp.name) / "tmp"
        temp.mkdir()
        stale = temp / "leftover.png"
        stale.write_bytes(b"x")
        os.utime(stale, (time.time() - 7200, time.time() - 7200))
        asyncio.run(JobRunner(service, [], temp_dir=temp).run_once({"name": "c", "kind": "cleanup"}))
        self.assertFalse(stale.exists())

    def test_stats_job_with_no_sources_is_a_noop(self):
        self.run_job(self.make(), {"name": "s", "kind": "refresh_stats"})


if __name__ == "__main__":
    unittest.main()
