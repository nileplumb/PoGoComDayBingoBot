"""Scraper for the official Pokémon GO news pages (pokemongo.com / pokemongolive.com)."""

from __future__ import annotations

import datetime as dt
import logging
import re
import unicodedata

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .base import ScrapedEvent, ScrapedPokemon
from .http import HttpClient, HttpError, NotFoundError, RobotsDisallowed

log = logging.getLogger(__name__)

MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_NAME = re.compile(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ’'.\-: ♀♂]{0,30}\*?$")
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _clean_title(title: str) -> str:
    return re.sub(r"\s*[—–-]\s*Pok[ée]mon GO\s*$", "", title).strip()


def _title(soup: BeautifulSoup) -> str:
    meta = soup.find("meta", attrs={"property": "og:title"})
    if meta and meta.get("content"):
        return _clean_title(meta["content"])
    h1 = soup.find("h1")
    if h1:
        return _clean_title(h1.get_text(" ", strip=True))
    return _clean_title(soup.title.get_text(strip=True)) if soup.title else ""


def _hero_url(soup: BeautifulSoup, page_url: str) -> str | None:
    for attrs in ({"property": "og:image"}, {"name": "twitter:image"}):
        meta = soup.find("meta", attrs=attrs)
        if meta and meta.get("content"):
            return urljoin(page_url, meta["content"])
    return None


_DATE_TEXT = re.compile(
    r"\b(" + "|".join(m.title() for m in MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?", re.I
)


def find_dates(text: str, default_year: int | None) -> list[dt.date]:
    """'Saturday, December 12, and Sunday, December 13, 2026' -> [2026-12-12, 2026-12-13]. A missing year uses the page's."""
    found = []
    for month, day, year in _DATE_TEXT.findall(text):
        y = int(year) if year else default_year
        if y is None:
            continue
        try:
            found.append(dt.date(y, MONTHS.index(month.lower()) + 1, int(day)))
        except ValueError:
            continue
    return found


def _split_names(text: str) -> list[str]:
    parts = re.split(r",|\band\b|&", text)
    return [p.strip() for p in parts if p.strip()]


def parse_page(
    html: str,
    url: str,
    year_end_markers: list[str] | None = None,
    year_end_min_species: int = 8,
) -> ScrapedEvent | None:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find(
        lambda tag: tag.name in _HEADINGS and _fold(tag.get_text(" ", strip=True)).startswith("featured pokemon")
    )
    if heading is None:
        log.info("no 'Featured Pokémon' section", extra={"url": url})
        return None
    level = _HEADINGS[heading.name]

    found: list[ScrapedPokemon] = []
    slug_year = re.search(r"-(\d{4})(?:/|$|\?)", url)
    page_year = int(slug_year.group(1)) if slug_year else None
    dates: list[dt.date] = []
    day: str | None = None
    bonus_list = False
    for tag in heading.find_all_next(["h1", "h2", "h3", "h4", "p", "li"]):
        if tag.name in _HEADINGS:
            if _HEADINGS[tag.name] <= level:
                break
            continue
        if tag.name == "p" and tag.find_parent("li"):
            continue
        text = tag.get_text(" ", strip=True)
        folded = _fold(text)
        dates.extend(find_dates(text, page_year))
        if tag.name == "p":
            if text.startswith("*"):
                continue
            days = {d for d in WEEKDAYS if d in folded}
            if len(days) == 1:
                day = days.pop().title()
                bonus_list = False
            elif len(days) > 1:
                day, bonus_list = None, False
            if "might even encounter" in folded:
                inline = re.search(r"might even encounter\s+(.+?)\s*[!.]?\s*$", text, re.I)
                if inline and not inline.group(1).lower().startswith("the following"):
                    for raw in _split_names(inline.group(1)):
                        if _NAME.match(raw):
                            found.append(ScrapedPokemon(raw.rstrip("*").strip(), day, True, raw.endswith("*")))
                    bonus_list = False
                else:
                    bonus_list = True
            continue
        # <li>
        if _NAME.match(text):
            found.append(ScrapedPokemon(text.rstrip("*").strip(), day, bonus_list, text.endswith("*")))

    unique: dict[str, ScrapedPokemon] = {}
    for item in found:
        unique.setdefault(item.name.lower(), item)
    pokemon = list(unique.values())
    if not pokemon:
        log.info("featured section had no Pokémon", extra={"url": url})
        return None

    title = _title(soup)
    markers = [_fold(m) for m in (year_end_markers or [])]
    is_year_end = any(m in _fold(title) for m in markers) or len(pokemon) >= year_end_min_species
    slug = re.search(r"-(" + "|".join(MONTHS) + r")-(\d{4})", url)
    return ScrapedEvent(
        title=title,
        url=url,
        kind="year_end" if is_year_end else "monthly",
        pokemon=pokemon,
        year=int(slug.group(2)) if slug else None,
        month=MONTHS.index(slug.group(1)) + 1 if slug else None,
        hero_url=_hero_url(soup, url),
        dates=sorted(set(dates)),
    )


class PogoNewsScraper:
    def __init__(self, http: HttpClient, config: dict, today=dt.date.today) -> None:
        self.http = http
        self.base_urls = config.get("base_urls", ["https://pokemongo.com"])
        self.templates = config.get("url_templates", ["/news/community-day-{month}-{year}"])
        self.explicit_urls = config.get("urls", [])
        self.months_ahead = int(config.get("months_ahead", 1))
        self.markers = config.get("year_end_markers", [])
        self.min_species = int(config.get("year_end_min_species", 8))
        self._today = today

    def _candidate_paths(self) -> list[str]:
        today = self._today()
        paths: list[str] = []
        for offset in range(self.months_ahead + 1):
            month_index = today.month - 1 + offset
            year, month = today.year + month_index // 12, month_index % 12
            for template in self.templates:
                paths.append(template.format(month=MONTHS[month], year=year))
        return paths

    def fetch_url(self, url: str) -> ScrapedEvent | None:
        html = self.http.get_text(url)
        return parse_page(html, url, self.markers, self.min_species)

    def _try(self, urls: list[str]) -> ScrapedEvent | None:
        """Try URLs in order (alternate domains for one page); first page that parses wins."""
        for url in urls:
            try:
                event = self.fetch_url(url)
            except NotFoundError:
                log.info("news page not found (not published yet?)", extra={"url": url})
                continue
            except RobotsDisallowed:
                log.error("robots.txt forbids scraping; stopping", extra={"url": url})
                raise
            except HttpError as error:
                log.warning("news fetch failed", extra={"url": url, "error": str(error)})
                continue
            if event:
                return event
        return None

    def fetch(self) -> list[ScrapedEvent]:
        events: list[ScrapedEvent] = []
        for url in self.explicit_urls:
            event = self._try([url])
            if event:
                events.append(event)
        for path in self._candidate_paths():
            event = self._try([f"{base.rstrip('/')}{path}" for base in self.base_urls])
            if event:
                events.append(event)
        return events
