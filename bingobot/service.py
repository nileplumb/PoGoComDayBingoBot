"""Application service: the only place that wires stats, scraping, icons, cards and imaging.

Everything here is synchronous so it can be tested without Discord; the bot calls it
through asyncio.to_thread.
"""

from __future__ import annotations

import calendar
import datetime as dt
import io
import json
import secrets
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from PIL import Image

from .cards import Card, CardError, CardGenerator
from .imaging.base import AttackAsset, ImageGenerator, LineupRow, RenderAssets
from .imaging.colours import DEFAULT_COLOURS, dominant_colour, shade
from .imaging.icons import IconProvider, normalise_uicons_base, type_icon
from .models import FeaturedAttack, PokemonRef, Theme
from .scraping.base import ScrapedAttack, ScrapedEvent, Scraper
from .scraping.names import NameResolver
from .scraping.http import HttpError, NotFoundError
from .entries import PENDING_GROUP, REVIEW, VERIFIED, EntryBook, Placement, format_results, medal_for_rank, format_time
from .retention import Retention, purge_date
from .staff import StaffRegistry
from .stats.gamemaster import StatsProvider
from .stats.models import type_icon_id
from .stats.profiles import DEFAULT_MAX_COLUMNS, DEFAULT_REGIONAL, plan_extended
from .verify.judge import GroupResult, PendingSquare, SquareSpec, Verdict, judge_group, group_only_matches, judge_pokemon, squares_from_card
from .verify.screens import ScreenReader
from .store import JsonStore

log = logging.getLogger(__name__)


MAX_HEADER_SPRITES = 10


class ServiceError(Exception):
    """A problem worth telling the user about in plain words."""


DEFAULT_HOWTO = (
    ":one: `/bingo join` gets your card. :two: Catch the event Pokémon. "
    ":three: `/bingo submit` with your screenshots: each Pokémon's page (tap *Appraise* so the caught date shows) and your Pokémon list "
    "showing all your bingo Pokémon together. The bot tells you what's still needed. :four: Complete the card to win; `/bingo results` shows the standings."
)


class NotJoinedError(ServiceError):
    """The member hasn't opted in to the active event."""


@dataclass
class JoinResult:
    theme: Theme
    newly_joined: bool


@dataclass
class Completion:
    user_id: int
    rank: int
    medal: str
    complete_at: int
    draw: bool


@dataclass
class ReviewRequest:
    review_id: str
    user_id: int
    stage: str  # "pokemon" | "group"
    square_label: str
    reason: str


@dataclass
class Outcome:
    kind: str  # rejected | unclear | pending | review | verified | waiting
    message: str
    review: ReviewRequest | None = None
    reviews: list[ReviewRequest] | None = None
    completed: Completion | None = None


@dataclass
class DecisionOutcome:
    user_id: int
    approved: bool
    message: str
    completed: Completion | None = None


@dataclass
class ProgressRow:
    index: int
    label: str
    status: str  # open | pending_group | review | verified
    note: str = ""


@dataclass
class Progress:
    theme: Theme
    rows: list[ProgressRow]
    complete_at: int | None


@dataclass
class PurgeResult:
    messages: list[tuple[int, int, int]]  # (guild, channel, message) to delete
    events_removed: list[tuple[int, str]]


@dataclass
class UiconsResult:
    base: str
    summary: str


@dataclass
class RenderedCard:
    png: bytes
    card: Card
    theme: Theme
    notice: str | None = None  # shown beside the card (e.g. extended mode fell back to a line-up)


@dataclass
class RefreshResult:
    changed: bool
    theme: Theme | None
    message: str


def load_yaml(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text()) or {}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


class BingoService:
    def __init__(
        self,
        store: JsonStore,
        stats: StatsProvider,
        scraper: Scraper,
        icons: IconProvider,
        renderer: ImageGenerator,
        rules: dict,
        default_uicons_url: str | None,
        seed_salt: str,
        messages: dict | None = None,
        today=dt.date.today,
        ocr=None,
        community: dict | None = None,
        default_type_uicons_url: str | None = None,
    ) -> None:
        self.store = store
        self.stats = stats
        self.scraper = scraper
        self.icons = icons
        self.renderer = renderer
        self.rules = rules
        self.default_uicons_url = default_uicons_url
        self.default_type_uicons_url = default_type_uicons_url  # type icons have their own source; None means the bundled set
        self.seed_salt = seed_salt
        self.messages = messages or {}
        self._today = today
        community = community or {}
        self.entries = EntryBook(store)
        self.staff = StaffRegistry(store, community)
        self.retention = Retention(store, int(community.get("retention_days", 7)))
        self.screens = ScreenReader(ocr)
        self._tz = self._community_timezone(community.get("timezone"))

    # ---- helpers ----------------------------------------------------------

    @staticmethod
    def _community_timezone(name) -> "ZoneInfo | None":
        """The community's own timezone (an IANA name such as Europe/London), or None to use the host's local time. Nothing is
        hard-wired, so each admin running their own community gets their own local end-of-day."""
        if not name:
            return None
        try:
            return ZoneInfo(str(name))
        except (ZoneInfoNotFoundError, ValueError):
            log.warning("unknown timezone in the community config; using the host's local time", extra={"timezone": str(name)})
            return None

    def _late_reason(self, theme: Theme, submitted_ms: int) -> str | None:
        """Entries stay open until the end of the event's last listed day (local time). A later submission is never auto-rejected:
        it goes to staff, who know the community and can allow it."""
        ends = theme.ends_on
        if not ends:
            return None
        when = dt.datetime.fromtimestamp(submitted_ms / 1000, self._tz)
        if when.date() <= ends:
            return None
        zone = f" {when.tzname()}" if when.tzname() else ""
        return f"Submitted after the event closed (the last day was {ends.isoformat()}; sent {when:%Y-%m-%d %H:%M}{zone})."
    def _generator(self) -> CardGenerator:
        return CardGenerator(self.stats.get(), self.rules)

    def _resolver(self) -> NameResolver:
        return NameResolver(self.stats.get())

    def uicons_for(self, guild_id: int) -> str:
        url = self.store.get("guilds", str(guild_id), "uicons_url") or self.default_uicons_url
        if not url:
            raise ServiceError("No UICONS repository is configured. An admin can set one with /bingoadmin uicons.")
        return url

    def type_uicons_for(self, guild_id: int) -> str | None:
        """Where type icons come from: its own setting, independent of the Pokémon artwork repo. None = the bundled icons."""
        return self.store.get("guilds", str(guild_id), "type_uicons_url") or self.default_type_uicons_url or None

    def theme_for(self, guild_id: int) -> Theme | None:
        override = self.store.get("guilds", str(guild_id), "theme")
        if override:
            return Theme.from_dict(override)
        raw = self.store.get("theme")
        return Theme.from_dict(raw) if raw else None

    # ---- theme ------------------------------------------------------------
    @staticmethod
    def _event_span(event: ScrapedEvent) -> tuple[dt.date, dt.date] | None:
        """First and last day of the event itself (never the announcement's publication date). A page with no readable event
        date falls back to its slug's month."""
        if event.dates:
            return min(event.dates), max(event.dates)
        if event.year and event.month:
            return dt.date(event.year, event.month, 1), dt.date(event.year, event.month, calendar.monthrange(event.year, event.month)[1])
        return None

    def _pick_event(self, events: list[ScrapedEvent]) -> ScrapedEvent | None:
        """The next upcoming event by its actual date. An event stays selected through its own last day, and the next one takes
        over the day after, so two events in one month (a Classic on the 2nd, a Community Day on the 16th) are told apart.
        If every event has passed, the most recent one is kept so the bot never loses its theme."""
        if not events:
            return None
        today = self._today()
        spans = [(e, self._event_span(e)) for e in events]
        upcoming = [(e, sp) for e, sp in spans if sp and sp[1] >= today]
        if upcoming:
            return min(upcoming, key=lambda item: item[1])[0]
        past = [(e, sp) for e, sp in spans if sp]
        if past:
            return max(past, key=lambda item: item[1][1])[0]
        return events[0]

    def _unique_pokemon(self, scraped, resolver) -> list[PokemonRef]:
        """One entry per distinct Pokémon *form* (Vulpix and Alolan Vulpix stay separate). Duplicates in the article, or the
        same Pokémon reached by two names, collapse into one."""
        refs: dict[object, PokemonRef] = {}
        for item in scraped:
            ref = resolver.resolve(item.name, item.bonus)
            ref_key = ref.key or f"?{ref.name.lower()}"
            if ref_key in refs:
                refs[ref_key].bonus = refs[ref_key].bonus and ref.bonus  # listed as a main Pokémon anywhere -> main
                log.info("duplicate event Pokémon ignored", extra={"pokemon": ref.name})
                continue
            refs[ref_key] = ref
        unresolved = [r.name for r in refs.values() if not r.resolved]
        if unresolved:
            log.error("event Pokémon not found in the masterfile (they cannot get a card square)", extra={"names": unresolved})
        return list(refs.values())

    def _resolve_attacks(self, scraped: list[ScrapedAttack], featured: list[PokemonRef], resolver) -> list[FeaturedAttack]:
        """Link each 'Evolve X to get a Y that knows the ... Attack Z' to the featured Pokémon whose evolution line contains Y,
        and take Z's type from its move definition in the masterfile (never from the Pokémon's own typing)."""
        stats = self.stats.get()
        out: list[FeaturedAttack] = []
        for a in scraped:
            evolved = resolver.resolve(a.to_name)
            if not evolved.resolved:
                log.error("featured attack: evolved Pokémon not found", extra={"pokemon": a.to_name, "move": a.move})
                continue
            owners = [f for f in featured if f.resolved and f.key != evolved.key and stats.evolves_into(f.key, evolved.key)]
            if not owners and a.parent_name:
                parent = resolver.resolve(a.parent_name)
                owners = [f for f in featured if f.key == parent.key] or ([parent] if parent.resolved else [])
            if not owners:
                via = resolver.resolve(a.from_name)
                owners = [f for f in featured if f.resolved and via.resolved and (f.key == via.key or stats.evolves_into(f.key, via.key))]
            if not owners:
                log.warning("featured attack does not belong to any featured Pokémon", extra={"evolution": a.to_name, "move": a.move})
                continue
            info = stats.move_named(a.move, fast=(a.category == "fast"), known_by=stats.species[evolved.key])
            availability = None
            if info is None:
                log.error("featured attack not found in the masterfile (no type icon)", extra={"move": a.move})
            else:
                if info.fast != (a.category == "fast"):
                    log.warning("article and masterfile disagree about fast/charged", extra={"move": a.move, "article": a.category})
                availability = stats.species[evolved.key].knows_move(info.id)
                if availability is None:
                    log.warning("masterfile does not list this attack for that Pokémon", extra={"move": a.move, "pokemon": a.to_name})
            attack = FeaturedAttack(
                pokemon=owners[0], evolution=evolved, move=a.move, category=a.category,
                move_id=info.id if info else None, move_type_id=info.type_id if info else None,
                availability=availability, via=a.from_name,
            )
            if not any(x.pokemon.key == attack.pokemon.key and x.evolution.key == attack.evolution.key and x.move == attack.move for x in out):
                out.append(attack)
        return out

    def _theme_from_event(self, event: ScrapedEvent) -> Theme:
        resolver = self._resolver()
        pokemon = self._unique_pokemon(event.pokemon, resolver)
        # Weekday names on the news page become "Day 1" / "Day 2" in order of first appearance.
        days: list[str] = []
        day_of = {p.name.lower(): p.day for p in event.pokemon}
        for ref in pokemon:
            weekday = day_of.get(ref.name.lower())
            if weekday:
                if weekday not in days:
                    days.append(weekday)
                ref.day = f"Day {days.index(weekday) + 1}"
        if event.kind == "year_end":
            key = f"year-end-{event.year or self._today().year}"
        else:
            first = next((p for p in pokemon if not p.bonus), pokemon[0] if pokemon else None)
            stamp = f"{event.year}-{event.month:02d}" if event.year and event.month else self._today().strftime("%Y-%m")
            key = f"{stamp}-{_slug(first.name if first else 'event')}"
        return Theme(
            kind=event.kind,
            event_type=event.variant,
            title=event.title or key,
            event_key=key,
            pokemon=pokemon,
            source_url=event.url,
            updated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            hero_url=event.hero_url,
            event_dates=[d.isoformat() for d in event.dates],
            attacks=self._resolve_attacks(event.attacks, pokemon, resolver),
        )

    def refresh_theme(self) -> RefreshResult:
        events = self.scraper.fetch()
        event = self._pick_event(events)
        if event is None:
            return RefreshResult(False, self.store.get("theme") and Theme.from_dict(self.store.get("theme")), "No upcoming event found on the news pages.")
        theme = self._theme_from_event(event)
        previous = self.store.get("theme")
        changed = not previous or previous.get("event_key") != theme.event_key or [
            p["name"] for p in previous.get("pokemon", [])
        ] != [p.name for p in theme.pokemon]
        self.store.set("theme", theme.to_dict())
        if previous and previous.get("event_key") != theme.event_key:
            self._archive_everywhere(previous["event_key"])
        unresolved = [p.name for p in theme.pokemon if not p.resolved]
        message = f"Theme: {theme.title} ({len(theme.pokemon)} Pokémon)."
        if unresolved:
            message += f" No stats yet for: {', '.join(unresolved)}."
            log.warning("unresolved Pokémon", extra={"names": unresolved})
        return RefreshResult(changed, theme, message)

    def set_manual_theme(
        self,
        guild_id: int,
        names: list[str],
        title: str | None,
        kind: str,
        evolution: str | None = None,
        move: str | None = None,
        move_type: str | None = None,
        hero_url: str | None = None,
    ) -> Theme:
        resolver = self._resolver()
        refs = [resolver.resolve(n) for n in names if n.strip()]
        if not refs:
            raise ServiceError("Give at least one Pokémon name.")
        missing = [r.name for r in refs if not r.resolved]
        if missing:
            raise ServiceError(f"I don't have stats for: {', '.join(missing)}. Check the spelling, or refresh stats.")
        attacks: list[FeaturedAttack] = []
        if move and not evolution:
            raise ServiceError("To show a featured attack, give the evolved Pokémon too (the 'evolution' option).")
        if evolution:
            evo = resolver.resolve(evolution)
            if not evo.resolved:
                raise ServiceError(f"I don't recognise the evolution '{evolution}'.")
            if move:
                info = self.stats.get().move_named(move, known_by=self.stats.get().species[evo.key])
                type_id = info.type_id if info else type_icon_id(move_type)  # the move's own definition wins
                if type_id is None:
                    raise ServiceError(f"I don't know the attack '{move}'. Give its type with the 'move_type' option.")
                availability = self.stats.get().species[evo.key].knows_move(info.id) if info else None
                attacks.append(FeaturedAttack(refs[0], evo, info.name if info else move, "fast" if info and info.fast else "charged",
                                              info.id if info else None, type_id, availability, None))
        if move_type and type_icon_id(move_type) is None:
            raise ServiceError(f"'{move_type}' is not a Pokémon type.")
        if hero_url and not hero_url.startswith("https://"):
            raise ServiceError("The header image URL must start with https://")
        stamp = self._today().strftime("%Y-%m")
        theme = Theme(
            kind=kind,
            title=title or (f"{refs[0].name} Community Day" if kind == "monthly" else "Community Day Roundup"),
            event_key=f"manual-{stamp}-{_slug(refs[0].name)}",
            pokemon=refs,
            updated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            manual=True,
            hero_url=hero_url,
            attacks=attacks,
        )
        self.store.set("guilds", str(guild_id), "theme", theme.to_dict())
        return theme

    def clear_manual_theme(self, guild_id: int) -> None:
        self.store.delete("guilds", str(guild_id), "theme")

    # ---- settings ---------------------------------------------------------
    def set_uicons(self, guild_id: int, url: str) -> UiconsResult:
        """Point a server at a UICONS repo: its root or the link to its index.json. Checks it and says what it found."""
        try:
            base = normalise_uicons_base(url)
        except ValueError as error:
            raise ServiceError(str(error)) from error
        report = self.icons.inspect(base)
        if not report.usable:
            raise ServiceError(
                f"I couldn't find an index.json or pokemon/25.png at {base}. Is it a UICONS repository? "
                "Paste the link to its root folder or to its index.json."
            )
        self.store.set("guilds", str(guild_id), "uicons_url", base)
        return UiconsResult(base, report.summary())

    def set_type_uicons(self, guild_id: int, url: str | None) -> UiconsResult:
        """Point a server's *type* icons at a UICONS repo (its type/<n>.png), or back at the bundled set with an empty url.
        This never affects the Pokémon artwork source."""
        if not url or not url.strip():
            self.store.set("guilds", str(guild_id), "type_uicons_url", "")
            return UiconsResult("the bundled type icons", "Type icons now use the bot's own set.")
        try:
            base = normalise_uicons_base(url)
        except ValueError as error:
            raise ServiceError(str(error)) from error
        report = self.icons.inspect(base)
        if report.index_found and report.type_icons < 18:
            raise ServiceError(f"{base} has only {report.type_icons}/18 type icons (type/<n>.png).")
        if not report.usable:
            raise ServiceError(f"I couldn't find an index.json at {base}. Is it a UICONS repository?")
        self.store.set("guilds", str(guild_id), "type_uicons_url", base)
        return UiconsResult(base, f"Type icons will come from {base}. {report.summary()}")

    def refresh_stats(self) -> bool:
        return self.stats.refresh()

    # ---- cards ------------------------------------------------------------
    def _reroll_key(self, guild_id: int, event_key: str, user_id: int) -> str:
        return f"{guild_id}:{event_key}:{user_id}"

    def reroll(self, guild_id: int, user_id: int) -> None:
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet.")
        self._require_joined(guild_id, theme, user_id)
        key = self._reroll_key(guild_id, theme.event_key, user_id)
        self.store.set("rerolls", key, int(self.store.get("rerolls", key, default=0)) + 1)

    def _icon(self, base: str, ref: PokemonRef | None, shiny: bool = False):
        return self.icons.get(base, ref, shiny) if ref else None

    def render_card(self, guild_id: int, user_id: int, extended: bool = False) -> RenderedCard:
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet. An admin can set one with /bingoadmin theme set.")
        self._require_joined(guild_id, theme, user_id)
        base = self.uicons_for(guild_id)
        generator = self._generator()
        card = self._card_for(guild_id, user_id, theme, generator)
        assets = self._assets_for(base, theme, card, generator, extended, type_base=self.type_uicons_for(guild_id))
        notice = None
        if extended and assets.lineup:
            notice = (f"This event has {len(assets.lineup) + assets.lineup_more} different stat profiles, too many for one CP table, "
                      "so the extended section is a line-up of each one's CP instead.")
        return RenderedCard(self.renderer.generate(card, assets, extended=extended), card, theme, notice)

    # ---- opt-in ------------------------------------------------------------------------------------
    def _require_joined(self, guild_id: int, theme: Theme, user_id: int) -> None:
        if not self.entries.is_joined(guild_id, theme.event_key, user_id):
            raise NotJoinedError(f"No card yet: join this event first with `/bingo join` ({theme.title}).")

    SAMPLE_USER = 0  # a fixed pseudo-member, so the announced sample card is the same every time and belongs to nobody

    def render_sample(self, guild_id: int, theme: Theme | None = None) -> bytes:
        """A sample card (standard, not extended) for announcing a theme. No membership needed."""
        theme = theme or self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet.")
        generator = self._generator()
        card = self._card_for(guild_id, self.SAMPLE_USER, theme, generator)
        assets = self._assets_for(self.uicons_for(guild_id), theme, card, generator, False, type_base=self.type_uicons_for(guild_id))
        return self.renderer.generate(card, assets, extended=False)

    def _card_for(self, guild_id: int, user_id: int, theme: Theme, generator: CardGenerator) -> Card:
        reroll = int(self.store.get("rerolls", self._reroll_key(guild_id, theme.event_key, user_id), default=0))
        try:
            return generator.generate(theme, guild_id, user_id, self.seed_salt, reroll)
        except CardError as error:
            raise ServiceError(str(error)) from error

    def join(self, guild_id: int, user_id: int, now: dt.datetime | None = None) -> JoinResult:
        """Opt a member in to the active event only. Nothing carries over to later months."""
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet. Ask an admin to set one with /bingoadmin theme set.")
        now = now or dt.datetime.now(dt.timezone.utc)
        ends = theme.ends_on
        today = self._today()
        meta = {
            "title": theme.title,
            "kind": theme.kind,
            "ends_on": ends.isoformat() if ends else None,
            "month": (ends or today).strftime("%Y-%m"),
            "purge_after": purge_date(ends, today, self.retention.days).isoformat(),
        }
        newly = self.entries.join(guild_id, theme.event_key, user_id, now.isoformat(timespec="seconds"), meta)
        return JoinResult(theme, newly)

    # ---- asset assembly -----------------------------------------------------------------------
    def _attack_assets(self, base: str, type_base: str | None, theme: Theme, keys: list[str]) -> list[AttackAsset]:
        """The theme's featured attacks that belong to the Pokémon on this card, ready to draw."""
        out = []
        for attack in theme.attacks:
            if attack.pokemon.key in keys:
                out.append(AttackAsset(
                    self._icon(base, attack.evolution), attack.move,
                    self.icons.type_icon(type_base, attack.move_type_id) if attack.move_type_id else None,
                    owner=keys.index(attack.pokemon.key), category=attack.category,
                ))
        return out

    def _assets_for(self, base: str, theme: Theme, card: Card, generator: CardGenerator, extended: bool,
                    type_base: str | None = None) -> RenderAssets:
        refs = {p.key: p for p in theme.pokemon if p.key}
        assets = RenderAssets()
        if card.layout == "year_end":
            cache: dict[str, object] = {}
            for index, cell in enumerate(card.cells):
                if cell.key and cell.key not in cache:
                    cache[cell.key] = self._icon(base, refs.get(cell.key))
                if cell.key and cache.get(cell.key) is not None:
                    assets.cell_sprites[index] = cache[cell.key]
            self._year_end_header(base, theme, assets)
            if theme.hero_url:
                assets.hero = self.icons.fetch_image(theme.hero_url)  # shown whole and sharp at the top of the roundup card
            return assets

        featured = [refs[k] for k in card.keys]
        normals = [self._icon(base, ref) for ref in featured]
        if len(featured) == 1:
            shiny = self._icon(base, featured[0], shiny=True) or normals[0]
            if normals[0] is not None:
                assets.left, assets.right, assets.centre = [normals[0]], [shiny], [normals[0]]
            # Shiny colour on the even squares, normal colour on the odd ones (grey/orange on Geodude).
            if normals[0] is not None and shiny is not None:
                normal_colour = dominant_colour(normals[0])
                if shiny.info.get("uicons_exact", True):
                    assets.colours = [dominant_colour(shiny), normal_colour]
                else:  # the repo has no shiny for this Pokémon: its standard icon is shown, with a darker second tint
                    assets.colours = [normal_colour, shade(normal_colour, 0.6)]
            if theme.hero_url:
                assets.hero = self.icons.fetch_image(theme.hero_url)
        else:  # a form and its original, or any multi-Pokémon day: each side shows its own Pokémon
            sprites = [n for n in normals if n is not None]
            half = (len(sprites) + 1) // 2
            assets.left, assets.right, assets.centre = sprites[:half], sprites[half:], sprites
            assets.colours = [dominant_colour(n) if n is not None else c for n, c in zip(normals, DEFAULT_COLOURS)]
        assets.attacks = self._attack_assets(base, type_base, theme, card.keys)
        if extended:
            self._extended_assets(base, type_base, theme, card, generator, assets)
        return assets

    LINEUP_LEVELS = (15, 20, 25, 35)
    LINEUP_ROWS = 6

    def extended_plan(self, card: Card):
        """Which CP columns this card's extended mode shows and how they are told apart (see stats/profiles.py)."""
        cfg = self.rules.get("extended") or {}
        markers = tuple(str(m).lower() for m in (cfg.get("regional_markers") or DEFAULT_REGIONAL))
        columns = max(1, min(int(cfg.get("max_columns", DEFAULT_MAX_COLUMNS)), DEFAULT_MAX_COLUMNS))  # the layout holds two
        return plan_extended(self.stats.get(), card.keys, str(cfg.get("differentiation", "auto")).lower(), columns, markers)

    def _extended_assets(self, base: str, type_base: str | None, theme: Theme, card: Card, generator: CardGenerator, assets: RenderAssets) -> None:
        species = self.stats.get().species
        plan = self.extended_plan(card)
        refs = {p.key: p for p in theme.pokemon if p.key}
        resolver = self._resolver()
        ref_of = lambda key: refs.get(key) or resolver.resolve_key(key)  # noqa: E731 (implied forms are not in the theme)
        if plan.layout == "lineup":
            for profile in plan.profiles[: self.LINEUP_ROWS]:
                form = species[profile.key]
                name = form.species.replace("_", " ").title()
                label = name if not form.form_name or form.form_name.lower() == "normal" else f"{name} ({form.form_name})"
                table = generator.cp_table(profile.key)
                assets.lineup.append(LineupRow(self._icon(base, ref_of(profile.key)), label, {l: table[l] for l in self.LINEUP_LEVELS}))
            assets.lineup_more = max(0, len(plan.profiles) - self.LINEUP_ROWS)
            return
        assets.cp_tables = [generator.cp_table(p.key) for p in plan.profiles]
        assets.marker = plan.marker
        if plan.marker == "type":  # only the type(s) that set each column apart, from the resolved forms' typings
            assets.type_icons = [[i for i in (self.icons.type_icon(type_base, t) for t in types) if i is not None]
                                 for types in plan.types]
        elif plan.marker == "pokemon":
            assets.type_icons = [[i] if (i := self._icon(base, ref_of(p.key))) is not None else [] for p in plan.profiles]
        elif plan.marker == "gender":
            assets.column_genders = list(plan.genders)

    def _year_end_header(self, base: str, theme: Theme, assets: RenderAssets) -> None:
        """The whole line-up in the header: Day 1 on the left, Day 2 on the right (or halves if no days).
        Every distinct Pokémon form appears once, and none is silently dropped."""
        pool = [p for p in theme.pokemon if p.resolved]
        days = sorted({p.day for p in pool if p.day})
        if len(days) >= 2:
            groups = [[p for p in pool if p.day == days[0]], [p for p in pool if p.day and p.day != days[0]]]
            assets.day_labels = (days[0], days[1])
        else:
            half = (len(pool) + 1) // 2
            groups = [pool[:half], pool[half:]]
        for group, side in zip(groups, ("left", "right")):
            sprites = []
            for pokemon in group[:MAX_HEADER_SPRITES]:
                icon = self._icon(base, pokemon)
                if icon is None:
                    log.error("no icon for an event Pokémon in the header", extra={"pokemon": pokemon.name})
                else:
                    sprites.append(icon)
            setattr(assets, side, sprites)

    # ---- checklist, submissions and reviews -----------------------------------------------------
    def _context(self, guild_id: int, user_id: int):
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet.")
        self._require_joined(guild_id, theme, user_id)
        generator = self._generator()
        card = self._card_for(guild_id, user_id, theme, generator)
        return theme, card, squares_from_card(card, self.stats.get())

    def _event_days(self, theme: Theme) -> list[dt.date] | None:
        return [dt.date.fromisoformat(d) for d in theme.event_dates] or None

    def _need_reader(self) -> None:
        if not self.screens.available:
            raise ServiceError(
                "Screenshot checking isn't switched on for this bot yet: the host needs Tesseract (see the README). "
                "Ask an admin."
            )

    def submit_screenshot(self, guild_id: int, user_id: int, image: Image.Image, submitted_ms: int) -> Outcome:
        """The one submit entry point: works out whether this is a Pokémon's page or the Pokémon list and handles it accordingly."""
        self._need_reader()
        if self.screens.kind(image) == "group":
            return self.submit_group(guild_id, user_id, image, submitted_ms)
        return self.submit_pokemon(guild_id, user_id, image, submitted_ms)

    @staticmethod
    def next_steps(progress: Progress) -> str:
        """What the player still has to do, in plain words, from their checklist."""
        def squares(rows) -> str:
            return ", ".join(str(r.index + 1) for r in rows)
        open_rows = [r for r in progress.rows if r.status == "open"]
        waiting = [r for r in progress.rows if r.status == "pending_group"]
        staff = [r for r in progress.rows if r.status == "review"]
        lines = []
        if waiting:
            lines.append(f"\u27A1\uFE0F Send your Pokémon list screenshot (all your bingo Pokémon together) to confirm square {squares(waiting)}.")
        if open_rows:
            lines.append(f"\u27A1\uFE0F Still to do: square {squares(open_rows)}. Send each Pokémon's page (tap *Appraise* so the date shows).")
        if staff:
            lines.append(f"\U0001F50E With staff: square {squares(staff)}. You'll be told when it's decided.")
        if not lines:
            lines.append("\U0001F389 Every square is verified!")
        return "\n".join(lines)

    def status_text(self, guild_id: int, user_id: int) -> str:
        """The player's checklist followed by what to do next (what `/bingo submit` ends with)."""
        progress = self.progress(guild_id, user_id)
        return self.format_progress(progress) + "\n\n" + self.next_steps(progress)

    def info(self, guild_id: int, user_id: int) -> str:
        """The event at a glance: theme, days, closing time, how it works, and where this player is up to."""
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet.")
        names = ", ".join(p.name for p in theme.pokemon)
        lines = [f"**{theme.title}**" + (f": {names}" if names else "")]
        days = ", ".join(dt.date.fromisoformat(d).strftime("%a %d %b %Y") for d in theme.event_dates)
        if days and theme.ends_on:
            zone = str(self._tz) if self._tz else "the server's local time"
            lines.append(f"Event day{'s' if len(theme.event_dates) > 1 else ''}: {days}. Entries stay open until the end of {theme.ends_on.strftime('%a %d %b')} ({zone}).")
        lines.append(self.messages.get("info_howto", DEFAULT_HOWTO).strip())
        try:
            lines.append("**You:** " + self.status_text(guild_id, user_id).replace("\n\n", "\n"))
        except NotJoinedError:
            lines.append("**You:** you haven't joined yet. Use `/bingo join` to get your own card.")
        return "\n\n".join(lines)

    def progress(self, guild_id: int, user_id: int) -> Progress:
        theme, card, specs = self._context(guild_id, user_id)
        saved = self.entries.squares(guild_id, theme.event_key, user_id)
        rows = []
        for spec in specs:
            entry = saved.get(spec.index, {})
            rows.append(ProgressRow(spec.index, spec.label, entry.get("status", "open"), entry.get("reason", "")))
        return Progress(theme, rows, self.entries.complete_at(guild_id, theme.event_key, user_id))

    def _completion(self, guild_id: int, theme: Theme, user_id: int, total: int) -> Completion | None:
        at = self.entries.finish_if_done(guild_id, theme.event_key, user_id, total)
        if at is None:
            return None
        placements = self.entries.rankings(guild_id, theme.event_key)
        mine = next(p for p in placements if p.user_id == user_id)
        draw = sum(1 for p in placements if p.rank == mine.rank) > 1
        return Completion(user_id, mine.rank, medal_for_rank(mine.rank), at, draw)

    def _new_review(self, guild_id: int, theme: Theme, user_id: int, stage: str, spec: SquareSpec, reason: str, at_ms: int) -> ReviewRequest:
        review_id = secrets.token_hex(4)
        self.store.set("reviews", str(guild_id), review_id, {
            "user_id": user_id, "event_key": theme.event_key, "stage": stage, "square": spec.index,
            "reason": reason, "status": "open", "at": at_ms,
        })
        return ReviewRequest(review_id, user_id, stage, spec.label, reason)

    def submit_pokemon(self, guild_id: int, user_id: int, image: Image.Image, submitted_ms: int) -> Outcome:
        """One Pokémon's own page (appraisal open if possible). Looks for the square it fits; the group image confirms it."""
        self._need_reader()
        theme, card, specs = self._context(guild_id, user_id)
        saved = self.entries.squares(guild_id, theme.event_key, user_id)
        open_specs = [s for s in specs if s.index not in saved]
        known_order = next((e.get("date_order") for e in saved.values() if e.get("date_order")), None)  # this player's own date format
        verdict: Verdict = judge_pokemon(self.screens.appraisal(image), open_specs, self._event_days(theme), known_order)
        late = self._late_reason(theme, submitted_ms)
        if late and verdict.outcome == "pending_group":
            verdict.outcome, verdict.reason = "review", late
        spec = next((s for s in specs if s.index == verdict.square), None)
        if verdict.outcome == "reject":
            return Outcome("rejected", f"\u274C {verdict.reason}")
        if verdict.outcome == "review" and spec is None:
            return Outcome("unclear", f"\u2753 {verdict.reason} Please send a clearer screenshot of the Pokémon's page.")
        if verdict.outcome == "review":
            review = self._new_review(guild_id, theme, user_id, "pokemon", spec, verdict.reason, submitted_ms)
            self.entries.put_square(guild_id, theme.event_key, user_id, spec.index, {
                "status": REVIEW, "stage": "pokemon", "cps": verdict.cps, "submitted_at": submitted_ms,
                "reason": verdict.reason, "review_id": review.review_id, "date_ok": verdict.date_ok, "date_order": verdict.date_order})
            return Outcome("review", f"\U0001F50E I'm not sure about this one ({verdict.reason}). Staff will take a look.", review)
        self.entries.put_square(guild_id, theme.event_key, user_id, spec.index, {
            "status": PENDING_GROUP, "cps": verdict.cps, "submitted_at": submitted_ms,
            "date_ok": verdict.date_ok, "date_order": verdict.date_order})
        return Outcome("pending", f"\u2705 Square {spec.index + 1} ({spec.label}) looks good. ")

    def submit_group(self, guild_id: int, user_id: int, image: Image.Image, submitted_ms: int) -> Outcome:
        """The Pokémon list screenshot. It confirms Pokémon whose page was already sent (the CP wasn't powered up since), and on its own
        it can confirm plain squares: a cell with the same-day halo, a CP in range and the species' own name, on an event day."""
        self._need_reader()
        theme, card, specs = self._context(guild_id, user_id)
        by_index = {s.index: s for s in specs}
        saved = self.entries.squares(guild_id, theme.event_key, user_id)
        pending = [
            PendingSquare(i, entry.get("cps", []), by_index[i].low, by_index[i].high, bool(entry.get("date_ok")))
            for i, entry in sorted(saved.items()) if entry.get("status") == PENDING_GROUP and i in by_index
        ]
        group = self.screens.group(image)
        if not group.cells:
            return Outcome("unclear", "\u2753 I couldn't read any Pokémon in that image. Send the Pokémon list screenshot (the one with the CP numbers).")
        result = judge_group(group, pending) if pending else GroupResult()
        # Plain squares the list can confirm by itself (only on an event day, when the same-day halo proves the catch date).
        today = dt.datetime.fromtimestamp(submitted_ms / 1000, self._tz).date()
        days = self._event_days(theme)
        open_specs = [s for s in specs if s.index not in saved]
        alone = group_only_matches(group, open_specs, result.used, bool(days) and today in days)
        late = self._late_reason(theme, submitted_ms)
        if late:  # a late list is staff's call, not an automatic pass
            result.review.extend((i, late) for i in result.verified)
            result.verified = []
        reviews = []
        for index in result.verified:
            entry = saved[index]
            self.entries.put_square(guild_id, theme.event_key, user_id, index, {**entry, "status": VERIFIED, "evidence_at": submitted_ms})
        verified_alone = []
        for index, cell in alone:
            if late:
                result.review.append((index, late))
                saved = {**saved, index: {"status": PENDING_GROUP, "cps": [cell.cp], "submitted_at": submitted_ms}}
                continue
            self.entries.put_square(guild_id, theme.event_key, user_id, index, {
                "status": VERIFIED, "source": "list", "cps": [cell.cp], "submitted_at": submitted_ms, "evidence_at": submitted_ms})
            verified_alone.append(index)
        for index, reason in result.review:
            review = self._new_review(guild_id, theme, user_id, "group", by_index[index], reason, submitted_ms)
            self.entries.put_square(guild_id, theme.event_key, user_id, index, {
                **saved[index], "status": REVIEW, "stage": "group", "reason": reason, "group_at": submitted_ms, "review_id": review.review_id})
            reviews.append(review)
        completed = self._completion(guild_id, theme, user_id, len(specs))
        parts = []
        if result.verified:
            parts.append("\u2705 Verified: " + ", ".join(f"square {i + 1}" for i in result.verified))
        if verified_alone:
            parts.append("\u2705 Verified from your list alone (same-day glow, the species' name and a CP in range): "
                         + ", ".join(f"square {i + 1}" for i in verified_alone))
        if result.review:
            parts.append("\U0001F50E Sent to staff: " + ", ".join(f"square {i + 1}" for i, _ in result.review))
        if result.unmatched:
            parts.append("Not in this image yet: " + ", ".join(f"square {i + 1}" for i in result.unmatched))
        if not (result.verified or verified_alone or result.review):
            parts.append("I couldn't confirm any square from this list on its own. A list confirms a square when the Pokémon still has its own name, "
                         "shows the blue same-day halo and its CP fits; squares with a gender or size clue, shinies and renamed Pokémon need "
                         "each Pokémon's own page.")
        kind = "verified" if (result.verified or verified_alone) else ("review" if reviews else "waiting")
        return Outcome(kind, "\n".join(parts), reviews=reviews or None, completed=completed)

    def override_square(self, guild_id: int, staff_id: int, role_ids: list[int], is_admin: bool, member_id: int, number: int, action: str) -> DecisionOutcome:
        """Staff's last word on a square, whatever the bot decided: 'reopen' undoes a verification (or a rejection) so the player can
        submit again; 'verify' accepts the square outright. A card that was complete drops out of the standings if a square is reopened."""
        if not self.staff.is_staff(guild_id, staff_id, role_ids, is_admin):
            raise ServiceError("Only staff can change a square. An admin can add you with /bingoadmin staff add.")
        theme, card, specs = self._context(guild_id, member_id)
        index = number - 1
        spec = next((s for s in specs if s.index == index), None)
        if spec is None:
            raise ServiceError(f"There is no square {number} on that card (it has {len(specs)}).")
        entry = self.entries.squares(guild_id, theme.event_key, member_id).get(index)
        if entry and entry.get("review_id"):  # settle any open staff review for it so its buttons can't undo this later
            review = self.store.get("reviews", str(guild_id), entry["review_id"])
            if review and review.get("status") == "open":
                review.update({"status": "overridden", "decided_by": staff_id})
                self.store.set("reviews", str(guild_id), entry["review_id"], review)
        if action == "reopen":
            self.entries.clear_square(guild_id, theme.event_key, member_id, index)
            self.entries.clear_completion(guild_id, theme.event_key, member_id)
            return DecisionOutcome(member_id, False, f"Square {number} ({spec.label}) reopened for <@{member_id}>. They can submit it again.")
        now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
        self.entries.put_square(guild_id, theme.event_key, member_id, index, {
            "status": VERIFIED, "source": "staff", "cps": (entry or {}).get("cps", []), "submitted_at": now_ms, "evidence_at": now_ms, "approved_by": staff_id})
        completed = self._completion(guild_id, theme, member_id, len(specs))
        return DecisionOutcome(member_id, True, f"Square {number} ({spec.label}) accepted for <@{member_id}>.", completed)

    def track_staff_message(self, guild_id: int, channel_id: int, message_id: int) -> None:
        """Schedule a message re-posted for staff (screenshots) for deletion with the rest of the event's data."""
        theme = self.theme_for(guild_id)
        after = self.entries.meta(guild_id, theme.event_key).get("purge_after") if theme else None
        if after:
            self.retention.track(guild_id, channel_id, message_id, dt.date.fromisoformat(after))

    def attach_review_message(self, guild_id: int, review_id: str, channel_id: int, message_id: int) -> None:
        review = self.store.get("reviews", str(guild_id), review_id)
        if review is None:
            return
        review.update({"channel": channel_id, "message": message_id})
        self.store.set("reviews", str(guild_id), review_id, review)
        after = self.entries.meta(guild_id, review["event_key"]).get("purge_after")
        if after:
            self.retention.track(guild_id, channel_id, message_id, dt.date.fromisoformat(after))

    def review_for_message(self, guild_id: int, message_id: int) -> tuple[str, dict] | None:
        for review_id, review in (self.store.get("reviews", str(guild_id), default={}) or {}).items():
            if review.get("message") == message_id:
                return review_id, review
        return None

    def decide_review(self, guild_id: int, review_id: str, approve: bool, staff_id: int, role_ids: list[int], is_admin: bool) -> DecisionOutcome:
        if not self.staff.is_staff(guild_id, staff_id, role_ids, is_admin):
            raise ServiceError("Only staff can approve or reject submissions. An admin can add you with /bingoadmin staff add.")
        review = self.store.get("reviews", str(guild_id), review_id)
        if review is None or review.get("status") != "open":
            raise ServiceError("That review has already been decided (or has expired).")
        user_id, event_key, index = int(review["user_id"]), review["event_key"], int(review["square"])
        entry = self.entries.squares(guild_id, event_key, user_id).get(index)
        review.update({"status": "approved" if approve else "rejected", "decided_by": staff_id})
        self.store.set("reviews", str(guild_id), review_id, review)
        if entry is None or entry.get("status") != REVIEW:
            return DecisionOutcome(user_id, approve, "That square has changed since; nothing to do.")
        completed = None
        if not approve:
            self.entries.clear_square(guild_id, event_key, user_id, index)
            return DecisionOutcome(user_id, False, f"Square {index + 1} was not accepted. They can submit another Pokémon for it.")
        if review["stage"] == "pokemon":  # eligible, but the group image still has to confirm it
            # Staff vouched for it, so the doubtful CP reading is dropped: any CP in the square's range will match.
            self.entries.put_square(guild_id, event_key, user_id, index, {**entry, "status": PENDING_GROUP, "cps": []})
            return DecisionOutcome(user_id, True, f"Square {index + 1} approved. It now needs your Pokémon list screenshot (`/bingo submit`).")
        self.entries.put_square(guild_id, event_key, user_id, index, {**entry, "status": VERIFIED, "evidence_at": entry.get("group_at", review["at"])})
        theme = self.theme_for(guild_id)
        total = len(squares_from_card(self._card_for(guild_id, user_id, theme, self._generator()), self.stats.get())) if theme else 0
        if theme and theme.event_key == event_key:
            completed = self._completion(guild_id, theme, user_id, total)
        return DecisionOutcome(user_id, True, f"Square {index + 1} approved.", completed)

    # ---- staff --------------------------------------------------------------------------------------
    def staff_add(self, guild_id: int, kind: str, target_id: int) -> bool:
        return self.staff.add(guild_id, kind, target_id)

    def staff_remove(self, guild_id: int, kind: str, target_id: int) -> bool:
        return self.staff.remove(guild_id, kind, target_id)

    # ---- standings ----------------------------------------------------------------------------------
    def results(self, guild_id: int, mention=lambda uid: f"<@{uid}>") -> str:
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet.")
        placements = self.entries.rankings(guild_id, theme.event_key)
        text = format_results(theme.title, placements, mention, len(self.entries.users(guild_id, theme.event_key)))
        return text + ("\n(Standings are provisional until the event ends: staff approvals can still change them.)" if placements else "")

    def winners(self, guild_id: int, month: str | None = None, mention=lambda uid: f"<@{uid}>") -> str:
        items = self.entries.archived(guild_id, month)
        if not items:
            return "No finished events to show yet." if not month else f"No results archived for {month}."
        return "\n\n".join(format_results(w["title"], EntryBook.placements_of(w), mention, w.get("entrants")) for w in items)

    def _archive_everywhere(self, old_event_key: str) -> None:
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        for guild in self.entries.guilds():
            meta = self.entries.meta(guild, old_event_key)
            if meta:
                self.entries.archive(guild, old_event_key, meta.get("title", old_event_key), meta.get("month", now[:7]), now)

    # ---- housekeeping -------------------------------------------------------------------------------
    def purge(self, today: dt.date | None = None) -> PurgeResult:
        """Delete expired checklists/review records; list tracked Discord messages that are due for deletion."""
        today = today or self._today()
        removed = self.retention.purge_expired_data(self.entries, today)
        return PurgeResult(self.retention.due(today), removed)

    def confirm_deleted(self, guild_id: int, message_id: int) -> None:
        self.retention.forget(guild_id, message_id)

    # ---- helpers for the Discord layer ----------------------------------------------------------
    MAX_SCREENSHOT_BYTES = 12 * 1024 * 1024
    MAX_SCREENSHOT_PIXELS = 40_000_000

    @classmethod
    def load_screenshot(cls, data: bytes) -> Image.Image:
        """Decode an uploaded screenshot in memory (never written to disk), refusing oversized or non-image files."""
        if len(data) > cls.MAX_SCREENSHOT_BYTES:
            raise ServiceError("That file is too large. Screenshots up to 12 MB are fine.")
        try:
            with Image.open(io.BytesIO(data)) as probe:
                if probe.width * probe.height > cls.MAX_SCREENSHOT_PIXELS:
                    raise ServiceError("That image is too large to read. Send an ordinary phone screenshot.")
                if min(probe.size) < 300:
                    raise ServiceError("That image is too small to read. Send a full phone screenshot.")
                probe.load()
                return probe.convert("RGB")
        except ServiceError:
            raise
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise ServiceError("I couldn't open that as an image. Please attach a screenshot (PNG or JPEG).") from error

    def congratulation(self, guild_id: int, completed: Completion, mention: str) -> str:
        theme = self.theme_for(guild_id)
        title = theme.title if theme else "the event"
        place = {1: "1st", 2: "2nd", 3: "3rd"}.get(completed.rank, f"{completed.rank}th")
        draw = " (a draw!)" if completed.draw else ""
        verb = f"**{place}** so far{draw}" if completed.rank <= 3 else "a **finisher**"
        return (f"{completed.medal} Congratulations {mention}! You completed **{title}**: {verb}, finished {format_time(completed.complete_at)}. "
                "Standings are provisional until the event ends.")

    @staticmethod
    def format_progress(progress: Progress) -> str:
        icons = {"verified": "\u2705", "pending_group": "\u23F3", "review": "\U0001F50E", "open": "\u2B1C"}
        notes = {"pending_group": " (send your Pokémon list to confirm)", "review": " (with staff)"}
        done = sum(1 for r in progress.rows if r.status == "verified")
        lines = [f"**{progress.theme.title}**: {done}/{len(progress.rows)} verified"]
        lines += [f"{icons.get(r.status, '\u2B1C')} Square {r.index + 1}: {r.label}{notes.get(r.status, '')}" for r in progress.rows]
        if progress.complete_at:
            lines.append(f"\U0001F3C1 Card complete: {format_time(progress.complete_at)}")
        return "\n".join(lines)

    def staff_list(self, guild_id: int) -> tuple[set[int], set[int]]:
        return self.staff.roles(guild_id), self.staff.users(guild_id)

    def staff_mentions(self, guild_id: int) -> str:
        roles, users = self.staff_list(guild_id)
        return " ".join([f"<@&{r}>" for r in sorted(roles)] + [f"<@{u}>" for u in sorted(users)])
