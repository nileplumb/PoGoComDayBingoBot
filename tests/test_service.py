import asyncio
import datetime as dt
import io
import tempfile
import unittest
from pathlib import Path

import yaml
from PIL import Image

from helpers import ROOT
from stubs import StubHttp, StubIcons

from bingobot.imaging import PillowImageGenerator
from bingobot.jobs import JobRunner
from bingobot.scraping.base import ScrapedEvent, ScrapedPokemon
from bingobot.service import BingoService, ServiceError
from bingobot.stats import StatsProvider
from bingobot.store import JsonStore

RULES = yaml.safe_load((ROOT / "config/squares.yaml").read_text())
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
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.icons = StubIcons()

    def make(self, scraper=None, today=dt.date(2026, 12, 4)):
        data = Path(self.tmp.name)
        self.store = JsonStore(data / "state.json")
        stats = StatsProvider([], data, StubHttp(), ROOT / "bingobot/stats/snapshot.json")
        return BingoService(self.store, stats, scraper or StubScraper(), self.icons, PillowImageGenerator(), RULES,
                            UICONS, "salt", messages={}, form_ids={}, today=lambda: today)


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
        service = self.make(StubScraper([monthly_event("Frigibax")]))
        result = service.refresh_theme()
        self.assertIn("Frigibax", result.message)
        with self.assertRaises(ServiceError):
            service.render_card(1, 1)  # no stats for it yet: clear message, no crash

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
        rendered = service.render_card(1, 99)
        self.assertEqual(Image.open(io.BytesIO(rendered.png)).size, (514, 816))
        self.assertEqual({r[1:] for r in self.icons.requests}, {("Gible", False), ("Gible", True)})
        self.assertTrue(all(r[0] == UICONS for r in self.icons.requests))
        self.assertEqual(service.render_card(1, 99).png, rendered.png)  # deterministic

    def test_year_end_card_fetches_one_icon_per_distinct_pokemon(self):
        service = self.make(StubScraper([year_event()]))
        service.refresh_theme()
        rendered = service.render_card(1, 5)
        self.assertEqual(rendered.card.layout, "year_end")
        names = [r[1] for r in self.icons.requests]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(rendered.card.cells), 12)

    def test_reroll_gives_new_card_for_that_user_only(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        before_a, before_b = service.render_card(1, 1).card, service.render_card(1, 2).card
        service.reroll(1, 1)
        self.assertNotEqual(service.render_card(1, 1).card, before_a)
        self.assertEqual(service.render_card(1, 2).card, before_b)

    def test_guild_uicons_override_and_validation(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        base = service.set_uicons(1, "https://github.com/someone/icons/tree/main/UICONS")
        self.assertEqual(base, "https://raw.githubusercontent.com/someone/icons/main/UICONS")
        service.render_card(1, 1)
        self.assertEqual(self.icons.requests[-1][0], base)
        self.icons.get = lambda *a, **k: None  # repo without pokemon/25.png
        with self.assertRaises(ServiceError):
            service.set_uicons(1, "https://example.test/not-uicons")
        with self.assertRaises(ServiceError):
            service.set_uicons(1, "ftp://nope")

    def test_card_still_renders_when_icons_are_missing(self):
        service = self.make(StubScraper([monthly_event()]), today=dt.date(2027, 1, 3))
        service.refresh_theme()
        self.icons.get = lambda *a, **k: None
        self.assertEqual(Image.open(io.BytesIO(service.render_card(1, 1).png)).size, (514, 816))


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

    def test_stats_job_with_no_sources_is_a_noop(self):
        self.run_job(self.make(), {"name": "s", "kind": "refresh_stats"})


if __name__ == "__main__":
    unittest.main()
