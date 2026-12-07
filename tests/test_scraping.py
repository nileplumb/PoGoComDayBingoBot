import datetime as dt
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT
from stubs import StubHttp

from bingobot.scraping.http import HttpClient, HttpError, NotFoundError, RobotsDisallowed
from bingobot.scraping.names import NameResolver, normalise
from bingobot.scraping.pogo_news import PogoNewsScraper, parse_page
from helpers import bundled_stats

FIX = ROOT / "tests/fixtures"
MARKERS = ["every pokemon", "previous community days"]


class ParseTests(unittest.TestCase):
    def test_year_end_page(self):
        event = parse_page((FIX / "year_end.html").read_text(), "https://pokemongo.com/news/community-day-december-2026", MARKERS)
        self.assertEqual(event.kind, "year_end")
        self.assertEqual((event.year, event.month), (2026, 12))
        names = [p.name for p in event.pokemon]
        self.assertEqual(len(names), 14)
        self.assertEqual(names[:2], ["Vulpix", "Alolan Vulpix"])
        self.assertEqual({p.name for p in event.pokemon if p.bonus}, {"Piplup", "Gible", "Deino"})
        self.assertEqual({p.day for p in event.pokemon if p.name in ("Vulpix", "Piplup")}, {"Saturday"})
        self.assertEqual({p.day for p in event.pokemon if p.name in ("Zorua", "Gible")}, {"Sunday"})
        self.assertTrue(all(p.shiny for p in event.pokemon))
        self.assertNotIn("Ninetales", names)  # Featured Attacks section is out of scope

    def test_monthly_page(self):
        event = parse_page((FIX / "monthly.html").read_text(), "https://pokemongo.com/news/community-day-january-2027", MARKERS)
        self.assertEqual(event.kind, "monthly")
        self.assertEqual([p.name for p in event.pokemon], ["Seedot"])
        self.assertEqual(event.title, "Seedot Community Day")
        self.assertEqual((event.year, event.month), (2027, 1))

    def test_hero_image_url_is_taken_from_og_image_and_made_absolute(self):
        year = parse_page((FIX / "year_end.html").read_text(), "https://pokemongo.com/news/community-day-december-2026", MARKERS)
        monthly = parse_page((FIX / "monthly.html").read_text(), "https://pokemongo.com/news/community-day-january-2027", MARKERS)
        self.assertEqual(year.hero_url, "https://pokemongo.com/img/roundup.jpg")
        self.assertEqual(monthly.hero_url, "https://pokemongo.com/img/seedot.jpg")
        html = "<h2>Featured Pokémon</h2><ul><li>Gible*</li></ul>"
        self.assertIsNone(parse_page(html, "https://x", []).hero_url)  # fine without one

    def test_unrecognised_page_returns_none(self):
        self.assertIsNone(parse_page("<html><body><h2>Other</h2></body></html>", "https://x", MARKERS))

    def test_bonuses_text_is_not_mistaken_for_pokemon(self):
        html = "<h2>Featured Pokémon</h2><ul><li>Gible*</li><li>Triple Catch XP and a very long bonus description here</li></ul>"
        event = parse_page(html, "https://x", [])
        self.assertEqual([p.name for p in event.pokemon], ["Gible"])


class ScraperTests(unittest.TestCase):
    def scraper(self, pages):
        config = {"base_urls": ["https://pokemongo.com", "https://pokemongolive.com"], "year_end_markers": MARKERS}
        return PogoNewsScraper(StubHttp(pages), config, today=lambda: dt.date(2026, 12, 4))

    def test_checks_this_and_next_month_and_tolerates_missing_pages(self):
        pages = {"https://pokemongo.com/news/community-day-december-2026": (FIX / "year_end.html").read_text()}
        scraper = self.scraper(pages)
        events = scraper.fetch()
        self.assertEqual([e.kind for e in events], ["year_end"])
        self.assertIn("https://pokemongo.com/news/community-day-january-2027", scraper.http.calls)

    def test_falls_back_to_alternate_domain(self):
        pages = {"https://pokemongolive.com/news/community-day-january-2027": (FIX / "monthly.html").read_text()}
        events = self.scraper(pages).fetch()
        self.assertEqual([e.pokemon[0].name for e in events], ["Seedot"])

    def test_robots_refusal_propagates(self):
        scraper = self.scraper({"https://pokemongo.com/news/community-day-december-2026": RobotsDisallowed("no")})
        with self.assertRaises(RobotsDisallowed):
            scraper.fetch()

    def test_transient_error_skips_page(self):
        scraper = self.scraper({"https://pokemongo.com/news/community-day-december-2026": HttpError("boom")})
        self.assertEqual(scraper.fetch(), [])


class NameTests(unittest.TestCase):
    def setUp(self):
        self.resolver = NameResolver(bundled_stats(), {"VULPIX_ALOLA": 61})

    def test_plain_and_regional(self):
        plain = self.resolver.resolve("Vulpix*")
        regional = self.resolver.resolve("Alolan Vulpix")
        self.assertEqual((plain.key, plain.dex), ("VULPIX", 37))
        self.assertEqual((regional.key, regional.dex, regional.form_id), ("VULPIX_ALOLA", 37, 61))

    def test_unknown_is_kept_unresolved(self):
        ref = self.resolver.resolve("Frigibax")  # newer than the bundled 2020 snapshot
        self.assertFalse(ref.resolved)
        self.assertEqual(ref.name, "Frigibax")

    def test_punctuation(self):
        self.assertEqual(normalise("Mr. Mime"), "MR_MIME")
        self.assertEqual(normalise("Farfetch’d"), "FARFETCHD")
        self.assertEqual(self.resolver.resolve("Farfetch'd").key, "FARFETCHD")
        self.assertEqual(self.resolver.resolve("Mr. Mime").key, "MR_MIME")


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self.headers, self._body = status, headers or {}, body

    def iter_content(self, chunk_size=0):
        yield self._body


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, headers=None, timeout=None, stream=False):
        self.calls.append(url)
        queue = self.routes.get(url, [FakeResponse(404)])
        return queue.pop(0) if len(queue) > 1 else queue[0]


class HttpTests(unittest.TestCase):
    def client(self, routes, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sleeps, self.clock = [], [1000.0]
        self.session = FakeSession(routes)
        return HttpClient("TestAgent/1", Path(tmp.name), session=self.session, sleep=self.sleeps.append,
                          now=lambda: self.clock[0], **kw)

    def test_robots_disallow_blocks_fetch(self):
        client = self.client({
            "https://x.test/robots.txt": [FakeResponse(200, b"User-agent: *\nDisallow: /news/")],
            "https://x.test/news/a": [FakeResponse(200, b"hi")],
        })
        with self.assertRaises(RobotsDisallowed):
            client.get_text("https://x.test/news/a")
        self.assertNotIn("https://x.test/news/a", self.session.calls)

    def test_robots_allow_and_cache(self):
        client = self.client({
            "https://x.test/robots.txt": [FakeResponse(404)],
            "https://x.test/p": [FakeResponse(200, b"page")],
        })
        self.assertEqual(client.get_text("https://x.test/p"), "page")
        client.get_text("https://x.test/p")
        self.assertEqual(self.session.calls.count("https://x.test/p"), 1)  # second read from cache

    def test_cache_expires(self):
        client = self.client({"https://x.test/p": [FakeResponse(200, b"v1"), FakeResponse(200, b"v2")]}, ttl_s=100)
        self.assertEqual(client.get_text("https://x.test/p", respect_robots=False), "v1")
        self.clock[0] += 101
        self.assertEqual(client.get_text("https://x.test/p", respect_robots=False), "v2")

    def test_retries_with_backoff_then_succeeds(self):
        client = self.client({"https://x.test/p": [FakeResponse(503), FakeResponse(503), FakeResponse(200, b"ok")]},
                             min_interval_s=0, backoff_s=2)
        self.assertEqual(client.get_text("https://x.test/p", respect_robots=False), "ok")
        self.assertEqual([s for s in self.sleeps if s >= 2], [2, 4])

    def test_gives_up_after_retries(self):
        client = self.client({"https://x.test/p": [FakeResponse(500)]}, retries=2, min_interval_s=0)
        with self.assertRaises(HttpError):
            client.get_text("https://x.test/p", respect_robots=False)
        self.assertEqual(self.session.calls.count("https://x.test/p"), 3)

    def test_404_is_cached_negatively(self):
        client = self.client({"https://x.test/p": [FakeResponse(404)]})
        for _ in range(2):
            with self.assertRaises(NotFoundError):
                client.get_text("https://x.test/p", respect_robots=False)
        self.assertEqual(self.session.calls.count("https://x.test/p"), 1)

    def test_unreachable_robots_is_conservative(self):
        client = self.client({"https://x.test/robots.txt": [FakeResponse(503)]}, retries=0)
        with self.assertRaises(RobotsDisallowed):
            client.get_text("https://x.test/p")

    def test_size_cap(self):
        client = self.client({"https://x.test/big": [FakeResponse(200, b"x" * 100)]})
        with self.assertRaises(HttpError):
            client.get_bytes("https://x.test/big", max_bytes=10, respect_robots=False)

    def test_rate_limit_spacing(self):
        client = self.client({"https://x.test/a": [FakeResponse(200, b"a")], "https://x.test/b": [FakeResponse(200, b"b")]},
                             min_interval_s=2)
        client.get_text("https://x.test/a", respect_robots=False)
        client.get_text("https://x.test/b", respect_robots=False)
        self.assertTrue(any(s > 0 for s in self.sleeps))

    def test_conditional_get_returns_none_on_304(self):
        client = self.client({"https://x.test/gm": [FakeResponse(304)]})
        self.assertIsNone(client.get_bytes("https://x.test/gm", cache=False, respect_robots=False, validators={"etag": "abc"}))


if __name__ == "__main__":
    unittest.main()
