"""Scraper for the official Pokémon GO news pages (pokemongo.com / pokemongolive.com).

Reads, from a Community Day post: the event's title, header image, dates, the featured Pokémon (a bullet list on roundup
pages, a sentence on a normal month's page), and the Featured Attack(s): "Evolve X to get a Y that knows the Charged Attack Z".
Posts are discovered from the news index, because their URLs are not predictable ("community-day-december-2026" but
"communityday-november-2026-pawniard").
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import unicodedata
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .base import ScrapedAttack, ScrapedEvent, ScrapedPokemon
from .http import HttpClient, HttpError, NotFoundError, RobotsDisallowed

log = logging.getLogger(__name__)

MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_NAME = re.compile(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ’'.\-: ♀♂]{0,30}\*?$")
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4}
_MONTH_ALT = "|".join(MONTHS)
_MONTH_ABBR = [m[:3] for m in MONTHS]
# Every Community Day post slug starts "communityday" / "community-day" (optionally "...classic"), and carries the month and year
# somewhere in it: "community-day-december-2026", "communityday-january-2027-charcadet", "communitydayclassic-treecko-jan-2027".
_EVENT_LINK = re.compile(r"/news/(community-?day[a-z0-9-]*)(?=[/?#]|$)", re.I)
_SLUG_DATE = re.compile(rf"(?:^|-)({_MONTH_ALT}|sept|{'|'.join(_MONTH_ABBR)})-(\d{{4}})(?:-|$)", re.I)


def slug_month(slug: str) -> tuple[int, int] | None:
    """(year, month) from a post slug, accepting full and abbreviated month names; None if the slug carries no date."""
    m = _SLUG_DATE.search(slug)
    if not m:
        return None
    word = m.group(1).lower()[:3]
    return int(m.group(2)), _MONTH_ABBR.index(word) + 1


def is_classic(slug_or_title: str) -> bool:
    return bool(re.search(r"community-?day-?classic", slug_or_title, re.I))


_NAME_CHARS = r"[A-Za-zÀ-ÿ’'.\-: ♀♂]+?"
# "Evolve X (Y's Evolution) [time window] to get a Z that knows the Charged Attack W."  The time window varies between posts
# ("during the event or up to four hours afterwards", "from the beginning of the event until January 2, 2027, at 9:00 p.m.
# local time"), and a branching evolution lists several results: "to get either an A that knows ... or a B that knows ...".
_EVOLVE = re.compile(
    rf"Evolve\s+(?P<from>{_NAME_CHARS})(?:\s*\((?P<note>[^)]*)\))?\s+"
    rf"(?:(?:during|from|until|before|by|up\s+to|within|between|after)\b.{{0,200}}?\s+)?"
    rf"to\s+(?:get|receive|obtain)\s+(?P<rest>.+)",
    re.I,
)
_RESULT = re.compile(
    rf"(?:\beither\s+|\bor\s+|\band\s+)?(?:an?|the)\s+(?P<to>{_NAME_CHARS})\s+that\s+knows\s+the\s+"
    rf"(?P<category>Fast|Charged)\s+Attack\s+(?P<move>[A-Za-zÀ-ÿ’'.\- ]+?)(?=\s+(?:or|and)\s+(?:an?|the)\b|[.!,;]|\s*$)",
    re.I,
)
_PARENT = re.compile(r"^(?P<parent>.+?)[’']s\s+Evolution$", re.I)
_PROSE = re.compile(r"^(?P<names>.+?)\s+will\s+appear\b", re.I)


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


_DATE_TEXT = re.compile(rf"\b({'|'.join(m.title() for m in MONTHS)})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s*(\d{{4}}))?", re.I)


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
    return [p.strip() for p in re.split(r",|\band\b|&", text) if p.strip()]


def _is_heading(tag, prefix: str) -> bool:
    return tag.name in _HEADINGS and _fold(tag.get_text(" ", strip=True)).startswith(prefix)


def parse_attacks(soup: BeautifulSoup) -> list[ScrapedAttack]:
    """The Featured Attack(s) section: every 'Evolve X to get a Y that knows the Fast/Charged Attack Z'."""
    heading = soup.find(lambda t: _is_heading(t, "featured attack"))
    if heading is None:
        return []
    level = _HEADINGS[heading.name]
    attacks: list[ScrapedAttack] = []
    for tag in heading.find_all_next(["h1", "h2", "h3", "h4", "p", "li"]):
        if tag.name in _HEADINGS:
            if _HEADINGS[tag.name] <= level:
                break
            continue
        if tag.name == "p" and tag.find_parent("li"):
            continue
        text = " ".join(tag.get_text(" ", strip=True).split())
        for sentence in re.split(r"(?<=[.!])\s+(?=Evolve\b)", text):
            m = _EVOLVE.search(sentence)
            if not m:
                continue
            note = (m.group("note") or "").strip()
            parent = _PARENT.match(note)
            for result in _RESULT.finditer(m.group("rest")):
                attacks.append(ScrapedAttack(
                    from_name=m.group("from").strip(), to_name=result.group("to").strip(),
                    category=result.group("category").lower(), move=result.group("move").strip(),
                    parent_name=parent.group("parent").strip() if parent else None,
                ))
    return attacks


def parse_page(
    html: str,
    url: str,
    year_end_markers: list[str] | None = None,
    year_end_min_species: int = 8,
) -> ScrapedEvent | None:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find(lambda tag: _is_heading(tag, "featured pokemon"))
    if heading is None:
        log.info("no 'Featured Pokémon' section", extra={"url": url})
        return None
    level = _HEADINGS[heading.name]
    year_in_url = re.search(r"-(\d{4})(?:[-/?#]|$)", url)
    page_year = int(year_in_url.group(1)) if year_in_url else None

    found: list[ScrapedPokemon] = []
    prose: list[ScrapedPokemon] = []
    day: str | None = None
    bonus_list = False
    stop = None
    for tag in heading.find_all_next(["h1", "h2", "h3", "h4", "p", "li"]):
        if tag.name in _HEADINGS:
            if _HEADINGS[tag.name] <= level:
                stop = tag
                break
            continue
        if tag.name == "p" and tag.find_parent("li"):
            continue
        text = tag.get_text(" ", strip=True)
        folded = _fold(text)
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
            elif not prose:  # a normal month: "Pawniard will appear more frequently in the wild."
                m = _PROSE.match(text)
                if m and not re.match(r"(the|all|any|these|those)\b", m.group("names"), re.I):
                    for raw in _split_names(m.group("names")):
                        if _NAME.match(raw):
                            prose.append(ScrapedPokemon(raw.rstrip("*").strip(), None, False, raw.endswith("*")))
            continue
        if _NAME.match(text):  # <li>
            found.append(ScrapedPokemon(text.rstrip("*").strip(), day, bonus_list, text.endswith("*")))

    unique: dict[str, ScrapedPokemon] = {}
    for item in found or prose:
        unique.setdefault(item.name.lower(), item)
    pokemon = list(unique.values())
    if not pokemon:
        log.info("featured section had no Pokémon", extra={"url": url})
        return None

    # event days: any date in the article from the top down to the end of the featured section
    dates: list[dt.date] = []
    for tag in soup.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
        if stop is not None and tag is stop:
            break
        if tag.name in ("p", "li"):
            dates.extend(find_dates(tag.get_text(" ", strip=True), page_year))

    title = _title(soup)
    markers = [_fold(m) for m in (year_end_markers or [])]
    is_year_end = any(m in _fold(title) for m in markers) or len(pokemon) >= year_end_min_species
    dated = slug_month(urlsplit(url).path.rsplit("/", 1)[-1])
    event_dates = sorted(set(dates))
    if dated is None and event_dates:  # the slug carries no month: use the event's own date
        dated = (event_dates[0].year, event_dates[0].month)
    classic = is_classic(url) or bool(re.search(r"community\s+day\s+classic", title, re.I))
    return ScrapedEvent(
        title=title,
        url=url,
        kind="year_end" if is_year_end else "monthly",
        pokemon=pokemon,
        year=dated[0] if dated else None,
        month=dated[1] if dated else None,
        hero_url=_hero_url(soup, url),
        attacks=parse_attacks(soup),
        dates=event_dates,
        variant="classic" if classic else "community_day",
    )


def discover_links(html: str, page_url: str) -> list[tuple[str, int, int]]:
    """Community Day and Community Day Classic posts linked from a news index page: [(url, year, month)]."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, tuple[str, int, int]] = {}
    for a in soup.find_all("a", href=True):
        m = _EVENT_LINK.search(a["href"])
        if not m:
            continue
        slug = m.group(1).lower()
        when = slug_month(slug)
        if when is None:
            continue
        url = urljoin(page_url, "/news/" + slug if a["href"].startswith("/") and "/en/" not in a["href"] else a["href"])
        found.setdefault(slug, (url, when[0], when[1]))
    return list(found.values())


def older_pages(html: str, page_url: str) -> list[str]:
    """Links to further index pages ('?no=30&nr=30' style), nearest first."""
    soup = BeautifulSoup(html, "html.parser")
    base = urlsplit(page_url)
    pages: dict[int, str] = {}
    for a in soup.find_all("a", href=True):
        link = urlsplit(urljoin(page_url, a["href"]))
        m = re.search(r"(?:^|&)no=(\d+)", link.query)
        if m and link.path == base.path and int(m.group(1)) > 0:
            pages.setdefault(int(m.group(1)), urljoin(page_url, a["href"]))
    return [pages[k] for k in sorted(pages)]


class PogoNewsScraper:
    def __init__(self, http: HttpClient, config: dict, today=dt.date.today) -> None:
        self.http = http
        self.base_urls = config.get("base_urls", ["https://pokemongo.com"])
        self.templates = config.get("url_templates", ["/news/community-day-{month}-{year}"])
        self.explicit_urls = config.get("urls", [])
        self.index_urls = config.get("news_index_urls", ["https://pokemongo.com/en/news"])
        self.index_pages = int(config.get("index_pages", 3))
        self.months_ahead = int(config.get("months_ahead", 1))
        self.markers = config.get("year_end_markers", [])
        self.min_species = int(config.get("year_end_min_species", 8))
        self._today = today

    def _window(self) -> list[tuple[int, int]]:
        today = self._today()
        out = []
        for offset in range(self.months_ahead + 1):
            month_index = today.month - 1 + offset
            out.append((today.year + month_index // 12, month_index % 12 + 1))
        return out

    def _candidate_paths(self) -> list[str]:
        return [t.format(month=MONTHS[m - 1], year=y) for y, m in self._window() for t in self.templates]

    def discover(self) -> list[str]:
        """URLs of this window's Community Day posts, read from the news index (a few pages back)."""
        window, found = set(self._window()), []
        for index_url in self.index_urls:
            pages, seen = [index_url], set()
            while pages and len(seen) < self.index_pages:
                page = pages.pop(0)
                if page in seen:
                    continue
                seen.add(page)
                try:
                    html = self.http.get_text(page)
                except RobotsDisallowed:
                    log.error("robots.txt forbids reading the news index; stopping", extra={"url": page})
                    raise
                except HttpError as error:
                    log.warning("news index unavailable", extra={"url": page, "error": str(error)})
                    break
                found += [u for u, y, m in discover_links(html, page) if (y, m) in window and u not in found]
                pages += older_pages(html, page)
        return found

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
        done: set[str] = set()
        for url in self.explicit_urls + self.discover():
            if url in done:
                continue
            done.add(url)
            event = self._try([url])
            if event:
                events.append(event)
        if not events:  # nothing discovered: fall back to guessing predictable URLs
            for path in self._candidate_paths():
                event = self._try([f"{base.rstrip('/')}{path}" for base in self.base_urls])
                if event:
                    events.append(event)
        return events
