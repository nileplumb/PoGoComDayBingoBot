from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass, field, fields


CACHE_FORMAT = 2  # 1: Game-Master-only caches written before forms, evolutions and moves existed


def normalise_key(name: str) -> str:
    """'Mr. Mime' -> 'MR_MIME', "Farfetch'd" -> 'FARFETCHD', 'Nidoran♀' -> 'NIDORAN_FEMALE'."""
    text = name.replace("’", "").replace("'", "").replace("♀", " female").replace("♂", " male")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper()


@dataclass(frozen=True)
class Evolution:
    dex: int
    form_id: int | None = None  # None: the evolved species' default form
    requirement: str | None = None  # e.g. a quest the evolution needs (informational)


@dataclass(frozen=True)
class MoveInfo:
    id: int
    name: str
    type_id: int | None  # 1 normal ... 18 fairy, the numbering used by UICONS type icons
    fast: bool
    power: int | None = None


@dataclass(frozen=True)
class SpeciesStats:
    """One species, or one form of a species (each form has its own typing and, where the data says so, stats).

    ``key`` is unique per form: the species name for the default form (SEEDOT) and the form's proto name for
    others (VULPIX_ALOLA). ``male``/``female`` are fractions; both 0 means genderless, both None means unknown.
    """

    key: str
    dex: int
    species: str  # base species name, normalised (VULPIX), also for forms
    attack: int
    defense: int
    stamina: int
    male: float | None = None
    female: float | None = None
    types: tuple[int, ...] = ()  # type ids, e.g. (15,) for Alolan Vulpix (Ice)
    form_id: int | None = None  # the game's form id, which is also the UICONS "_f" number
    form_name: str | None = None
    default_form: bool = True
    family: int | None = None
    evolutions: tuple[Evolution, ...] = ()
    quick_moves: tuple[int, ...] = ()
    charged_moves: tuple[int, ...] = ()
    elite_quick_moves: tuple[int, ...] = ()
    elite_charged_moves: tuple[int, ...] = ()

    @property
    def genderless(self) -> bool:
        return self.male == 0 and self.female == 0

    def knows_move(self, move_id: int) -> str | None:
        """Where this form can get a move: 'quick', 'charged', 'elite quick', 'elite charged', or None."""
        for label, ids in (("quick", self.quick_moves), ("charged", self.charged_moves),
                           ("elite quick", self.elite_quick_moves), ("elite charged", self.elite_charged_moves)):
            if move_id in ids:
                return label
        return None


def _type_id(value) -> int | None:
    if isinstance(value, int):
        return value if 1 <= value <= 18 else None
    return type_icon_id(str(value))


@dataclass
class StatsData:
    species: dict[str, SpeciesStats]
    cp_multipliers: list[float]
    timestamp_ms: int | None = None
    source: str = "unknown"
    extra: dict = field(default_factory=dict)
    moves: dict[int, MoveInfo] = field(default_factory=dict)
    type_names: dict[int, str] = field(default_factory=dict)
    _by_form: dict | None = field(default=None, repr=False, compare=False)
    _move_names: dict | None = field(default=None, repr=False, compare=False)

    # ---- lookups ------------------------------------------------------------------------------
    def _forms(self) -> dict[tuple[int, int], str]:
        if self._by_form is None:
            self._by_form = {(s.dex, s.form_id): k for k, s in self.species.items() if s.form_id is not None}
        return self._by_form

    def form_key(self, dex: int, form_id: int | None) -> str | None:
        """Key of a specific form; None as form_id means the species' default form."""
        if form_id is None:
            return self.default_key(dex)
        return self._forms().get((dex, form_id))

    def default_key(self, dex: int) -> str | None:
        return next((k for k, s in self.species.items() if s.dex == dex and s.default_form), None)

    def forms_of(self, dex: int) -> list[SpeciesStats]:
        return [s for s in self.species.values() if s.dex == dex]

    @staticmethod
    def _move_key(name: str) -> str:
        # '+' is kept on purpose: "Chilling Water+" (id 509, a Mega-evolution move) is a different move from "Chilling Water"
        # (id 488). Stripping it made the two collide and the later id silently won.
        return re.sub(r"[^a-z0-9+]", "", name.lower())

    def moves_named(self, name: str) -> list[MoveInfo]:
        """Every move with exactly this name. Names are not unique: fast and charged moves share names (Scratch is
        ids 3 and 220) and the masterfile has duplicates, so callers disambiguate with ``move_named``."""
        if self._move_names is None:
            index: dict[str, list[MoveInfo]] = {}
            for m in sorted(self.moves.values(), key=lambda m: m.id):
                index.setdefault(self._move_key(m.name), []).append(m)
            self._move_names = index
        return list(self._move_names.get(self._move_key(name), ()))

    def move_named(self, name: str, fast: bool | None = None, known_by: SpeciesStats | None = None) -> MoveInfo | None:
        """The move called ``name``. When several share it: prefer the right category (``fast``), then the one the given
        form can actually learn (``known_by``), then one that has a type, then the lowest id."""
        found = self.moves_named(name)
        if not found:
            return None
        if fast is not None:
            found = [m for m in found if m.fast == fast] or found
        if known_by is not None:
            found = [m for m in found if known_by.knows_move(m.id)] or found
        return min(found, key=lambda m: (m.type_id is None, m.id))

    def type_name(self, type_id: int) -> str:
        return self.type_names.get(type_id, f"type {type_id}")

    def evolution_targets(self, key: str) -> list[str]:
        """Keys of the forms this form evolves into (an evolution without a form id means the default form)."""
        out = []
        for evo in self.species[key].evolutions:
            target = self.form_key(evo.dex, evo.form_id) or self.default_key(evo.dex)
            if target and target not in out:
                out.append(target)
        return out

    def evolution_line(self, key: str) -> list[str]:
        """Every later stage reachable from this form, nearest first."""
        seen: list[str] = []
        queue = self.evolution_targets(key)
        while queue:
            current = queue.pop(0)
            if current not in seen:
                seen.append(current)
                queue.extend(self.evolution_targets(current))
        return seen

    def evolves_into(self, key: str, target_key: str) -> bool:
        return target_key in self.evolution_line(key)

    # ---- (de)serialisation --------------------------------------------------------------------
    def to_json(self) -> dict:
        return {
            "format": CACHE_FORMAT,
            "timestamp_ms": self.timestamp_ms,
            "source": self.source,
            "cp_multipliers": self.cp_multipliers,
            "species": [asdict(s) for s in self.species.values()],
            "moves": [asdict(m) for m in self.moves.values()],
            "type_names": {str(k): v for k, v in self.type_names.items()},
        }

    @classmethod
    def from_json(cls, raw: dict) -> StatsData:
        known = {f.name for f in fields(SpeciesStats)}
        species = {}
        for s in raw["species"]:
            entry = {k: v for k, v in s.items() if k in known}  # tolerate caches written by older/newer versions
            entry["types"] = tuple(t for t in (_type_id(t) for t in s.get("types", ())) if t)
            entry["evolutions"] = tuple(Evolution(**e) for e in s.get("evolutions", ()))
            for name in ("quick_moves", "charged_moves", "elite_quick_moves", "elite_charged_moves"):
                entry[name] = tuple(s.get(name, ()))
            species[entry["key"]] = SpeciesStats(**entry)
        return cls(
            species=species,
            cp_multipliers=list(raw["cp_multipliers"]),
            timestamp_ms=raw.get("timestamp_ms"),
            source=raw.get("source", "unknown"),
            moves={m["id"]: MoveInfo(**m) for m in raw.get("moves", [])},
            type_names={int(k): v for k, v in raw.get("type_names", {}).items()},
        )


# Type icon numbering used by UICONS (type/<n>.png) and by the masterfile's type ids.
TYPE_ICON_IDS = {
    name: index
    for index, name in enumerate(
        ["NORMAL", "FIGHTING", "FLYING", "POISON", "GROUND", "ROCK", "BUG", "GHOST", "STEEL",
         "FIRE", "WATER", "GRASS", "ELECTRIC", "PSYCHIC", "ICE", "DRAGON", "DARK", "FAIRY"],
        start=1,
    )
}


def type_icon_id(type_ref: str | int | None) -> int | None:
    """'POKEMON_TYPE_GROUND' / 'ground' / 5 -> 5. Anything else -> None."""
    if type_ref is None:
        return None
    if isinstance(type_ref, int):
        return type_ref if 1 <= type_ref <= 18 else None
    return TYPE_ICON_IDS.get(str(type_ref).replace("POKEMON_TYPE_", "").upper())
