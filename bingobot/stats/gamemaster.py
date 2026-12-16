"""Game Master parsing, validation and multi-source fetching.

Any URL can be listed in config/sources.yaml. Sources are tried in order and the first
one that downloads, parses and validates wins. A bad or older download never replaces a
good cache.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
import os
import re
import tempfile
from pathlib import Path

from ..scraping.http import HttpClient, HttpError
from .masterfile import MasterfileError, is_masterfile, parse_masterfile
from .models import CACHE_FORMAT, SpeciesStats, StatsData, type_icon_id
from .supplementary import Supplementary, apply as apply_supplementary, from_game_master

log = logging.getLogger(__name__)

_POKEMON_TEMPLATE = re.compile(r"^V(\d{4})_POKEMON_(.+)$")
_SPAWN_TEMPLATE = re.compile(r"^SPAWN_V(\d{4})_POKEMON_(.+)$")


class GameMasterError(Exception):
    pass


def _templates(data) -> list[dict]:
    """Accept {"template": [...]}, {"itemTemplates": [...]} or a bare list."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("template", "itemTemplates", "templates"):
            if isinstance(data.get(key), list):
                return data[key]
    raise GameMasterError("unrecognised Game Master structure")


def _payload(entry: dict) -> dict:
    # Legacy files nest fields under "data"; some shapes put them at the top level.
    return entry.get("data") if isinstance(entry.get("data"), dict) else entry


def _timestamp(data) -> int | None:
    if isinstance(data, dict):
        for key in ("timestampMs", "batchId", "timestamp_ms"):
            try:
                return int(data[key])
            except (KeyError, TypeError, ValueError):
                continue
    return None


def parse_game_master(data, source: str = "unknown") -> StatsData:
    species: dict[str, SpeciesStats] = {}
    genders: dict[tuple[int, str], tuple[float | None, float | None]] = {}
    multipliers: list[float] = []

    for entry in _templates(data):
        template_id = entry.get("templateId") or ""
        body = _payload(entry)

        spawn = _SPAWN_TEMPLATE.match(template_id)
        if spawn and isinstance(body.get("genderSettings"), dict):
            gender = body["genderSettings"].get("gender") or {}
            male, female = gender.get("malePercent"), gender.get("femalePercent")
            if male is None and female is None and gender.get("genderlessPercent"):
                male = female = 0.0
            genders[(int(spawn.group(1)), spawn.group(2))] = (male, female)
            continue

        if not multipliers and isinstance(body.get("playerLevel"), dict):
            values = body["playerLevel"].get("cpMultiplier")
            if isinstance(values, list) and values:
                multipliers = [float(v) for v in values]
            continue

        match = _POKEMON_TEMPLATE.match(template_id)
        if not match:
            continue
        block = body.get("pokemon") or body.get("pokemonSettings")
        if not isinstance(block, dict) or not isinstance(block.get("stats"), dict):
            continue
        stats = block["stats"]
        try:
            attack, defense, stamina = (
                int(stats["baseAttack"]),
                int(stats["baseDefense"]),
                int(stats["baseStamina"]),
            )
        except (KeyError, TypeError, ValueError):
            continue
        dex, suffix = int(match.group(1)), match.group(2)
        types = tuple(
            t for t in (type_icon_id(x) for x in (block.get("type") or block.get("type1"), block.get("type2"))) if t
        )
        species[suffix] = SpeciesStats(
            types=types,
            key=suffix,
            dex=dex,
            species=str(block.get("uniqueId") or block.get("pokemonId") or suffix.split("_")[0]),
            attack=attack,
            defense=defense,
            stamina=stamina,
        )

    # Attach gender data (spawn templates share the dex number and suffix).
    for suffix, stat in list(species.items()):
        male, female = genders.get((stat.dex, suffix), genders.get((stat.dex, stat.species), (None, None)))
        if male is not None or female is not None:
            species[suffix] = replace(stat, male=male, female=female)

    return StatsData(species=species, cp_multipliers=multipliers, timestamp_ms=_timestamp(data), source=source)


def validate(stats: StatsData, min_species: int, require_moves: bool = False) -> None:
    if len(stats.species) < min_species:
        raise GameMasterError(f"only {len(stats.species)} species (need {min_species})")
    if len(stats.cp_multipliers) < 40 or not 0.05 < stats.cp_multipliers[0] < 0.2:
        raise GameMasterError("missing or implausible CP multipliers")
    if any(b <= a for a, b in zip(stats.cp_multipliers, stats.cp_multipliers[1:])):
        raise GameMasterError("CP multipliers are not increasing")
    for s in stats.species.values():
        if not all(1 <= v <= 1000 for v in (s.attack, s.defense, s.stamina)):
            raise GameMasterError(f"implausible base stats for {s.key}")
    if require_moves:
        if len(stats.moves) < 100:
            raise GameMasterError(f"only {len(stats.moves)} moves")
        if not any(s.types for s in stats.species.values()):
            raise GameMasterError("no Pokémon types in the data")


def distinct_dex(stats: StatsData) -> int:
    return len({s.dex for s in stats.species.values()})


class StatsProvider:
    """Loads stats from a cache, the bundled snapshot, or any configured source URL."""

    def __init__(
        self,
        sources: list[dict],
        cache_dir: Path,
        http: HttpClient,
        snapshot_path: Path,
        min_species: int = 400,
        max_bytes: int = 120 * 1024 * 1024,
        supplementary_path: Path | None = None,
        supplementary_sources: list[dict] | None = None,
    ) -> None:
        self.sources = sources
        self.cache_path = Path(cache_dir) / "stats_cache.json"
        self.meta_path = Path(cache_dir) / "stats_meta.json"
        self.http = http
        self.snapshot_path = Path(snapshot_path)
        self.min_species = min_species
        self.max_bytes = max_bytes
        self._data: StatsData | None = None
        self.supplementary_path = Path(supplementary_path) if supplementary_path else self.snapshot_path.parent / "supplementary.json"
        self.supplementary_cache = Path(cache_dir) / "supplementary_cache.json"
        self.supplementary_sources = supplementary_sources or []
        self._supplementary: Supplementary | None = None

    def supplementary(self) -> Supplementary | None:
        """CP multipliers and gender ratios: the freshest good copy (downloaded) or the bundled one."""
        if self._supplementary is None:
            self._supplementary = Supplementary.load(self.supplementary_cache) or Supplementary.load(self.supplementary_path)
        return self._supplementary

    def get(self) -> StatsData:
        if self._data is None:
            self._data = self._load_local()
        return self._data

    def _load_local(self) -> StatsData:
        """The downloaded cache if it was written by this version, otherwise the bundled snapshot.

        A cache from an older version (format 1: no forms, evolutions or moves) is ignored in favour of the bundled masterfile
        snapshot until the first successful download replaces it, so upgrading never leaves the bot on old data."""
        for path, label in ((self.cache_path, "cache"), (self.snapshot_path, "bundled snapshot")):
            try:
                raw = json.loads(path.read_text())
                if label == "cache" and int(raw.get("format", 1)) < CACHE_FORMAT:
                    log.info("ignoring an old-format stats cache", extra={"source": raw.get("source")})
                    continue
                data = apply_supplementary(StatsData.from_json(raw), self.supplementary())
                log.info("stats loaded", extra={"origin": label, "source": data.source, "species": len(data.species)})
                return data
            except (OSError, ValueError, KeyError, TypeError):
                continue
        raise GameMasterError("no cached stats and no bundled snapshot")

    def refresh(self) -> bool:
        """Try each source in order. Returns True if the cache was replaced.

        A download only replaces the current data if it parses, validates and is not suspiciously smaller; anything
        else (network error, HTML error page, truncated file) keeps the last known good data."""
        meta = self._read_meta()
        current = self.get()
        supplementary_changed = self._refresh_supplementary(meta, current)
        for source in self.sources:
            name, url = source.get("name", source["url"]), source["url"]
            if not url.startswith(("http://", "https://")):
                log.warning("skipping non-http source", extra={"source": name})
                continue
            try:
                body = self.http.get_bytes(
                    url,
                    max_bytes=self.max_bytes,
                    cache=False,
                    respect_robots=False,
                    validators=meta.get(name, {}),
                )
                if body is None:  # 304 Not Modified
                    log.info("stats source unchanged", extra={"source": name})
                    if supplementary_changed:
                        self._write_cache(self._data)
                    return supplementary_changed
                parsed = self._parse(json.loads(body.data), name)
                if current.species and distinct_dex(parsed) < 0.95 * distinct_dex(current):
                    raise GameMasterError(
                        f"source has {distinct_dex(parsed)} species but the current data has {distinct_dex(current)}"
                    )
                if parsed.timestamp_ms and current.timestamp_ms and parsed.timestamp_ms < current.timestamp_ms:
                    raise GameMasterError("source is older than the cached data")
            except (HttpError, GameMasterError, MasterfileError, ValueError) as error:
                log.warning("stats source failed", extra={"source": name, "error": str(error)})
                continue
            self._write_cache(parsed)
            meta[name] = body.validators
            self._write_meta(meta)
            self._data = parsed
            log.info("stats refreshed", extra={"source": name, "species": len(parsed.species), "moves": len(parsed.moves)})
            return True
        log.warning("all stats sources failed; keeping existing data")
        if supplementary_changed:
            self._write_cache(self._data)
        return supplementary_changed

    def _parse(self, raw, name: str) -> StatsData:
        """Auto-detect the format: WatWowMap masterfile (default) or a Pokémon GO Game Master."""
        if is_masterfile(raw):
            parsed = apply_supplementary(parse_masterfile(raw, source=name), self.supplementary())
            validate(parsed, self.min_species, require_moves=True)
        else:
            parsed = parse_game_master(raw, source=name)
            validate(parsed, self.min_species)
        return parsed

    def _refresh_supplementary(self, meta: dict, current: StatsData) -> bool:
        """Best effort: update CP multipliers / gender ratios from a configured Game Master. Never raises."""
        for source in self.supplementary_sources:
            name, url = source.get("name", source["url"]), source["url"]
            if not url.startswith(("http://", "https://")):
                continue
            try:
                body = self.http.get_bytes(url, max_bytes=self.max_bytes, cache=False, respect_robots=False,
                                           validators=meta.get(f"supplementary:{name}", {}))
                if body is None:
                    return False
                game_master = parse_game_master(json.loads(body.data), source=name)
                validate(game_master, 1)
                supp = from_game_master(game_master)
            except (HttpError, GameMasterError, ValueError) as error:
                log.warning("supplementary source failed", extra={"source": name, "error": str(error)})
                continue
            _atomic_write(self.supplementary_cache, json.dumps(supp.to_json(), separators=(",", ":")))
            meta[f"supplementary:{name}"] = body.validators
            self._write_meta(meta)
            self._supplementary = supp
            # gender ratios for species that had none; multipliers are kept from the data in use
            for key, entry in list(current.species.items()):
                if entry.male is None and entry.female is None and entry.dex in supp.gender:
                    male, female = supp.gender[entry.dex]
                    current.species[key] = replace(entry, male=male, female=female)
            log.info("supplementary data refreshed", extra={"source": name, "gender_entries": len(supp.gender)})
            return True
        return False

    def _read_meta(self) -> dict:
        try:
            return json.loads(self.meta_path.read_text())
        except (OSError, ValueError):
            return {}

    def _write_meta(self, meta: dict) -> None:
        _atomic_write(self.meta_path, json.dumps(meta))

    def _write_cache(self, data: StatsData) -> None:
        _atomic_write(self.cache_path, json.dumps(data.to_json(), separators=(",", ":")))


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.replace(tmp, path)
