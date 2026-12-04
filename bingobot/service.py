"""Application service: the only place that wires stats, scraping, icons, cards and imaging.

Everything here is synchronous so it can be tested without Discord; the bot calls it
through asyncio.to_thread.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from .cards import Card, CardError, CardGenerator
from .imaging.base import ImageGenerator, RenderAssets
from .imaging.icons import IconProvider, normalise_uicons_base
from .models import PokemonRef, Theme
from .scraping.base import ScrapedEvent, Scraper
from .scraping.names import NameResolver
from .scraping.http import HttpError, NotFoundError
from .stats.gamemaster import StatsProvider
from .store import JsonStore

log = logging.getLogger(__name__)


class ServiceError(Exception):
    """A problem worth telling the user about in plain words."""


@dataclass
class RenderedCard:
    png: bytes
    card: Card
    theme: Theme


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
        form_ids: dict[str, int] | None = None,
        today=dt.date.today,
    ) -> None:
        self.store = store
        self.stats = stats
        self.scraper = scraper
        self.icons = icons
        self.renderer = renderer
        self.rules = rules
        self.default_uicons_url = default_uicons_url
        self.seed_salt = seed_salt
        self.messages = messages or {}
        self.form_ids = form_ids or {}
        self._today = today

    # ---- helpers ----------------------------------------------------------
    def _generator(self) -> CardGenerator:
        return CardGenerator(self.stats.get(), self.rules)

    def _resolver(self) -> NameResolver:
        return NameResolver(self.stats.get(), self.form_ids)

    def uicons_for(self, guild_id: int) -> str:
        url = self.store.get("guilds", str(guild_id), "uicons_url") or self.default_uicons_url
        if not url:
            raise ServiceError("No UICONS repository is configured. An admin can set one with /bingo uicons.")
        return url

    def theme_for(self, guild_id: int) -> Theme | None:
        override = self.store.get("guilds", str(guild_id), "theme")
        if override:
            return Theme.from_dict(override)
        raw = self.store.get("theme")
        return Theme.from_dict(raw) if raw else None

    # ---- theme ------------------------------------------------------------
    def _pick_event(self, events: list[ScrapedEvent]) -> ScrapedEvent | None:
        if not events:
            return None
        today = self._today()
        current = (today.year, today.month)
        dated = [e for e in events if e.year and e.month and (e.year, e.month) >= current]
        if dated:
            return min(dated, key=lambda e: (e.year, e.month))
        return events[0]

    def _theme_from_event(self, event: ScrapedEvent) -> Theme:
        resolver = self._resolver()
        pokemon = [resolver.resolve(p.name, p.bonus) for p in event.pokemon]
        if event.kind == "year_end":
            key = f"year-end-{event.year or self._today().year}"
        else:
            first = pokemon[0].name if pokemon else "event"
            stamp = f"{event.year}-{event.month:02d}" if event.year and event.month else self._today().strftime("%Y-%m")
            key = f"{stamp}-{_slug(first)}"
        return Theme(
            kind=event.kind,
            title=event.title or key,
            event_key=key,
            pokemon=pokemon,
            source_url=event.url,
            updated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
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
        unresolved = [p.name for p in theme.pokemon if not p.resolved]
        message = f"Theme: {theme.title} ({len(theme.pokemon)} Pokémon)."
        if unresolved:
            message += f" No stats yet for: {', '.join(unresolved)}."
            log.warning("unresolved Pokémon", extra={"names": unresolved})
        return RefreshResult(changed, theme, message)

    def set_manual_theme(self, guild_id: int, names: list[str], title: str | None, kind: str) -> Theme:
        resolver = self._resolver()
        refs = [resolver.resolve(n) for n in names if n.strip()]
        if not refs:
            raise ServiceError("Give at least one Pokémon name.")
        missing = [r.name for r in refs if not r.resolved]
        if missing:
            raise ServiceError(f"I don't have stats for: {', '.join(missing)}. Check the spelling, or refresh stats.")
        stamp = self._today().strftime("%Y-%m")
        theme = Theme(
            kind=kind,
            title=title or (f"{refs[0].name} Community Day" if kind == "monthly" else "Community Day Roundup"),
            event_key=f"manual-{stamp}-{_slug(refs[0].name)}",
            pokemon=refs,
            updated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            manual=True,
        )
        self.store.set("guilds", str(guild_id), "theme", theme.to_dict())
        return theme

    def clear_manual_theme(self, guild_id: int) -> None:
        self.store.delete("guilds", str(guild_id), "theme")

    # ---- settings ---------------------------------------------------------
    def set_uicons(self, guild_id: int, url: str) -> str:
        try:
            base = normalise_uicons_base(url)
        except ValueError as error:
            raise ServiceError(str(error)) from error
        probe = PokemonRef(name="Pikachu", key="PIKACHU", dex=25)
        if self.icons.get(base, probe) is None:
            raise ServiceError(f"Couldn't find `pokemon/25.png` under {base}. Is it a UICONS repository?")
        self.store.set("guilds", str(guild_id), "uicons_url", base)
        return base

    def refresh_stats(self) -> bool:
        return self.stats.refresh()

    # ---- cards ------------------------------------------------------------
    def _reroll_key(self, guild_id: int, event_key: str, user_id: int) -> str:
        return f"{guild_id}:{event_key}:{user_id}"

    def reroll(self, guild_id: int, user_id: int) -> None:
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet.")
        key = self._reroll_key(guild_id, theme.event_key, user_id)
        self.store.set("rerolls", key, int(self.store.get("rerolls", key, default=0)) + 1)

    def _icon(self, base: str, ref: PokemonRef | None, shiny: bool = False):
        return self.icons.get(base, ref, shiny) if ref else None

    def render_card(self, guild_id: int, user_id: int) -> RenderedCard:
        theme = self.theme_for(guild_id)
        if theme is None:
            raise ServiceError("There is no active bingo theme yet. An admin can set one with /bingo theme set.")
        base = self.uicons_for(guild_id)
        generator = self._generator()
        reroll = int(self.store.get("rerolls", self._reroll_key(guild_id, theme.event_key, user_id), default=0))
        try:
            card = generator.generate(theme, guild_id, user_id, self.seed_salt, reroll)
        except CardError as error:
            raise ServiceError(str(error)) from error
        refs = {p.key: p for p in theme.pokemon if p.key}
        assets = RenderAssets()
        if card.layout == "monthly":
            key = next(c.key for c in card.cells if c.key)
            ref = refs[key]
            assets.sprite = self._icon(base, ref)
            assets.shiny = self._icon(base, ref, shiny=True)
            assets.cp_table = generator.cp_table(key)
        else:
            cache: dict[str, object] = {}
            for index, cell in enumerate(card.cells):
                if cell.key not in cache:
                    cache[cell.key] = self._icon(base, refs.get(cell.key))
                if cache[cell.key] is not None:
                    assets.cell_sprites[index] = cache[cell.key]
            year = re.search(r"(\d{4})", theme.event_key)
            assets.title = f"{year.group(1)} Community Day Roundup" if year else theme.title
        return RenderedCard(self.renderer.generate(card, assets), card, theme)
