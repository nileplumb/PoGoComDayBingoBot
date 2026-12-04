from __future__ import annotations

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class SpeciesStats:
    """Base stats for one species or regional form.

    ``key`` is the Game Master suffix, e.g. ``SEEDOT`` or ``VULPIX_ALOLA``.
    ``male``/``female`` are fractions; both 0 means genderless, both None means unknown.
    """

    key: str
    dex: int
    species: str
    attack: int
    defense: int
    stamina: int
    male: float | None = None
    female: float | None = None

    @property
    def genderless(self) -> bool:
        return self.male == 0 and self.female == 0


@dataclass
class StatsData:
    species: dict[str, SpeciesStats]
    cp_multipliers: list[float]
    timestamp_ms: int | None = None
    source: str = "unknown"
    extra: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {
            "timestamp_ms": self.timestamp_ms,
            "source": self.source,
            "cp_multipliers": self.cp_multipliers,
            "species": [asdict(s) for s in self.species.values()],
        }

    @classmethod
    def from_json(cls, raw: dict) -> StatsData:
        species = {s["key"]: SpeciesStats(**s) for s in raw["species"]}
        return cls(
            species=species,
            cp_multipliers=list(raw["cp_multipliers"]),
            timestamp_ms=raw.get("timestamp_ms"),
            source=raw.get("source", "unknown"),
        )
