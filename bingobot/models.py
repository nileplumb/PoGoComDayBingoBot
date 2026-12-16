from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date


@dataclass
class PokemonRef:
    """A Pokémon named by the news page, resolved against the Game Master when possible."""

    name: str  # display name as scraped, e.g. "Alolan Vulpix"
    key: str | None = None  # Game Master key, e.g. "VULPIX_ALOLA"
    dex: int | None = None
    form_id: int | None = None  # numeric form id used in UICONS filenames, if known
    bonus: bool = False  # "you might even encounter" species
    day: str | None = None  # "Day 1" / "Day 2" on multi-day events

    @property
    def resolved(self) -> bool:
        return self.key is not None


@dataclass
class FeaturedAttack:
    """A Community Day special attack: which Pokémon to evolve, what it becomes, and the attack with its type."""

    pokemon: PokemonRef  # the featured Pokémon whose evolution line this belongs to (Pawniard)
    evolution: PokemonRef  # the evolved Pokémon that learns it (Kingambit)
    move: str  # the attack's name exactly as the article gives it
    category: str = "charged"  # "fast" | "charged"
    move_id: int | None = None  # from the masterfile
    move_type_id: int | None = None  # from the masterfile's move definition (17 = Dark), never inferred
    availability: str | None = None  # where the masterfile lists it for that Pokémon, e.g. "elite charged"
    via: str | None = None  # the stage the player evolves, e.g. "Bisharp"


@dataclass
class Theme:
    kind: str  # "monthly" or "year_end"
    title: str
    event_key: str  # changes when the event changes, so everyone gets a new card
    pokemon: list[PokemonRef] = field(default_factory=list)
    source_url: str | None = None
    updated_at: str | None = None
    manual: bool = False  # set by an admin; scraping will not overwrite it
    hero_url: str | None = None  # the news post's header image, used as the card background
    event_dates: list[str] = field(default_factory=list)  # ISO dates of the event day(s), when the news page says
    attacks: list[FeaturedAttack] = field(default_factory=list)  # featured evolution attacks (scraped or set by an admin)
    event_type: str = "community_day"  # "community_day" | "classic" (Community Day Classic)
    evolution: PokemonRef | None = None  # (older manual themes: replaced by attacks)
    move: str | None = None
    move_type: str | None = None

    @property
    def ends_on(self) -> date | None:
        return max((date.fromisoformat(d) for d in self.event_dates), default=None)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> Theme:
        pokemon = [PokemonRef(**p) for p in raw.get("pokemon", [])]
        evolution = PokemonRef(**raw["evolution"]) if raw.get("evolution") else None
        attacks = [FeaturedAttack(**{**a, "pokemon": PokemonRef(**a["pokemon"]), "evolution": PokemonRef(**a["evolution"])})
                   for a in raw.get("attacks", [])]
        theme = cls(**{**raw, "pokemon": pokemon, "evolution": evolution, "attacks": attacks})
        if not attacks and evolution is not None and theme.move and pokemon:  # a manual theme saved by an older version
            from .stats.models import type_icon_id
            theme.attacks = [FeaturedAttack(pokemon[0], evolution, theme.move, "charged", move_type_id=type_icon_id(theme.move_type))]
        return theme
