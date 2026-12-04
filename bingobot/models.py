from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass
class PokemonRef:
    """A Pokémon named by the news page, resolved against the Game Master when possible."""

    name: str  # display name as scraped, e.g. "Alolan Vulpix"
    key: str | None = None  # Game Master key, e.g. "VULPIX_ALOLA"
    dex: int | None = None
    form_id: int | None = None  # numeric form id used in UICONS filenames, if known
    bonus: bool = False  # "you might even encounter" species

    @property
    def resolved(self) -> bool:
        return self.key is not None


@dataclass
class Theme:
    kind: str  # "monthly" or "year_end"
    title: str
    event_key: str  # changes when the event changes, so everyone gets a new card
    pokemon: list[PokemonRef] = field(default_factory=list)
    source_url: str | None = None
    updated_at: str | None = None
    manual: bool = False  # set by an admin; scraping will not overwrite it

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> Theme:
        pokemon = [PokemonRef(**p) for p in raw.get("pokemon", [])]
        return cls(**{**raw, "pokemon": pokemon})
