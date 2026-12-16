"""Icon lookup for UICONS repositories (https://github.com/UIcons/UIcons).

What is implemented of the standard (only the folders the bot uses):
  * the repository is addressed by its root, or by the link to its ``index.json`` (a map of folder -> file list)
  * pokemon/<id>[_b{bread}][_e{evolution}][_f{form}][_c{costume}][_g{gender}][_a{alignment}][_s].png, flags in that order
  * type/<id>.png
  * fallbacks: a missing shiny falls back to the standard icon, a missing form to the base species, and when nothing at all
    exists to the substitute icon pokemon/0.png
With an index, existence is checked locally (no request per missing file). Without one, the same candidates are probed in order.
"""

from __future__ import annotations

import io
import itertools
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from PIL import Image

from ..models import PokemonRef
from ..scraping.http import HttpClient, HttpError, NotFoundError
from ..stats.models import type_icon_id

log = logging.getLogger(__name__)
_30_DAYS = 30 * 24 * 3600
INDEX_TTL_S = 6 * 3600
_WARNED_TYPE_REPOS: set[str] = set()
TYPE_ICON_DIR = Path(__file__).parent / "assets" / "type_icons"
SUBSTITUTE = "0.png"


def type_icon(type_name: str | None) -> Image.Image | None:
    """Type icon from the bundled set. Accepts "grass", "GRASS" or "POKEMON_TYPE_GRASS"."""
    icon_id = type_icon_id(type_name) if type_name else None
    if icon_id is None:
        return None
    return Image.open(TYPE_ICON_DIR / f"{icon_id}.png").convert("RGBA")


def normalise_uicons_base(url: str) -> str:
    """Accept the repo root, the link to its index.json, a trailing /pokemon, or a github.com tree/blob URL."""
    url = url.strip().rstrip("/")
    tree = re.match(r"^https://github\.com/([^/]+)/([^/]+)/(?:tree|blob)/([^/]+)/?(.*)$", url)
    if tree:
        owner, repo, branch, path = tree.groups()
        url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}" + (f"/{path}" if path else "")
    else:
        repo_only = re.match(r"^https://github\.com/([^/]+)/([^/]+?)(?:\.git)?$", url)
        if repo_only:
            owner, repo = repo_only.groups()
            url = f"https://raw.githubusercontent.com/{owner}/{repo}/HEAD"
    if url.endswith("/index.json"):
        url = url[: -len("/index.json")]
    if url.endswith("/pokemon"):
        url = url[: -len("/pokemon")]
    if not url.startswith("https://"):
        raise ValueError("UICONS URL must start with https://")
    return url


@dataclass(frozen=True)
class IconIndex:
    """The repo's index.json: folder -> set of file names (nested folders such as reward/item are flattened)."""

    folders: dict[str, frozenset[str]]

    @classmethod
    def from_json(cls, raw) -> IconIndex:
        folders: dict[str, frozenset[str]] = {}

        def walk(prefix: str, node) -> None:
            if isinstance(node, list):
                folders[prefix] = frozenset(x for x in node if isinstance(x, str))
            elif isinstance(node, dict):
                for key, child in node.items():
                    walk(f"{prefix}/{key}" if prefix else str(key), child)
            # anything else (the stray "index.html" / script-name entries) is ignored

        walk("", raw)
        if "pokemon" not in folders:
            raise ValueError("index.json has no 'pokemon' folder")
        return cls(folders)

    def has(self, folder: str, name: str) -> bool:
        return name in self.folders.get(folder, frozenset())


def pokemon_candidates(
    dex: int,
    *,
    form: int | None = None,
    shiny: bool = False,
    evolution: int | None = None,
    costume: int | None = None,
    gender: int | None = None,
    alignment: int | None = None,
    bread: int | None = None,
) -> list[str]:
    """File names to try, best first. Each optional flag can be dropped, shiny last, so a shiny request tries the shiny form,
    then the plain form, then the base species' shiny, then the base species (then the caller adds 0.png)."""
    def options(prefix: str, value: int | None) -> list[str]:
        return [f"_{prefix}{value}", ""] if value else [""]

    combos = itertools.product(
        options("b", bread), options("e", evolution), options("f", form), options("c", costume),
        options("g", gender), options("a", alignment), ["_s", ""] if shiny else [""],
    )
    names = [f"{dex}{''.join(parts)}.png" for parts in combos]
    return list(dict.fromkeys(names))


@dataclass(frozen=True)
class RepoReport:
    index_found: bool
    pokemon_icons: int
    shiny_icons: int
    substitute: bool  # pokemon/0.png present
    type_icons: int  # of the 18
    sample_ok: bool  # pokemon/25.png reachable (used when there is no index)

    @property
    def usable(self) -> bool:
        return self.index_found or self.sample_ok

    def summary(self) -> str:
        if self.index_found:
            text = (f"index.json found: {self.pokemon_icons:,} Pokémon icons ({self.shiny_icons:,} shiny), "
                    f"type icons {self.type_icons}/18, substitute 0.png {'present' if self.substitute else 'MISSING'}.")
        else:
            text = "No index.json found, so icons will be looked up one by one (slower)."
        if self.index_found and self.type_icons < 18:
            text += " Missing type icons fall back to the bot's own."
        return text


class IconProvider(Protocol):
    def get(self, base_url: str, ref: PokemonRef, shiny: bool = False) -> Image.Image | None: ...

    def fetch_image(self, url: str) -> Image.Image | None: ...

    def type_icon(self, base_url: str | None, type_name: str | None) -> Image.Image | None: ...

    def inspect(self, base_url: str) -> RepoReport: ...


class UiconsProvider:
    def __init__(self, http: HttpClient, now=time.time) -> None:
        self.http = http
        self._now = now
        self._indexes: dict[str, tuple[float, IconIndex | None]] = {}
        self._type_cache: dict[tuple[str, int], Image.Image | None] = {}  # type icons are cached on their own, apart from Pokémon art

    # ---- index ------------------------------------------------------------------------------------
    def index(self, base_url: str) -> IconIndex | None:
        base = normalise_uicons_base(base_url)
        cached = self._indexes.get(base)
        if cached and self._now() - cached[0] < INDEX_TTL_S:
            return cached[1]
        index = None
        try:
            body = self.http.get_bytes(f"{base}/index.json", cache=True, respect_robots=False,
                                       ttl_s=INDEX_TTL_S, max_bytes=8 * 1024 * 1024)
            index = IconIndex.from_json(json.loads(body.data))
        except (HttpError, ValueError) as error:
            log.info("no usable index.json; probing icons one by one", extra={"repo": base, "reason": str(error)})
        self._indexes[base] = (self._now(), index)
        return index

    def inspect(self, base_url: str) -> RepoReport:
        base = normalise_uicons_base(base_url)
        index = self.index(base)
        if index is not None:
            names = index.folders["pokemon"]
            types = index.folders.get("type", frozenset())
            return RepoReport(True, sum(1 for n in names if re.fullmatch(r"\d+(_.+)?\.png", n)),
                              sum(1 for n in names if n.endswith("_s.png")), SUBSTITUTE in names,
                              sum(1 for i in range(1, 19) if f"{i}.png" in types), False)
        try:
            self.http.get_bytes(f"{base}/pokemon/25.png", cache=True, respect_robots=False, ttl_s=_30_DAYS, max_bytes=5 * 1024 * 1024)
            return RepoReport(False, 0, 0, False, 0, True)
        except HttpError:
            return RepoReport(False, 0, 0, False, 0, False)

    # ---- Pokémon icons ----------------------------------------------------------------------------
    def candidates(self, ref: PokemonRef, shiny: bool) -> list[str]:
        if ref.dex is None:
            return []
        return pokemon_candidates(ref.dex, form=ref.form_id, shiny=shiny) + [SUBSTITUTE]

    def _download(self, base: str, folder: str, name: str, ttl: int = _30_DAYS) -> Image.Image | None:
        try:
            body = self.http.get_bytes(f"{base}/{folder}/{name}", cache=True, respect_robots=False, ttl_s=ttl, max_bytes=5 * 1024 * 1024)
            return Image.open(io.BytesIO(body.data)).convert("RGBA")
        except NotFoundError:
            return None
        except (HttpError, OSError, ValueError) as error:
            log.warning("icon fetch failed", extra={"file": name, "error": str(error)})
            return None

    def get(self, base_url: str, ref: PokemonRef, shiny: bool = False) -> Image.Image | None:
        """The best icon the repo has, following the standard's fallbacks. The result's .info says what happened:
        uicons_file (the file used), uicons_exact (False if a flag such as shiny/form had to be dropped) and
        uicons_substitute (True for the 0.png stand-in)."""
        base = normalise_uicons_base(base_url)
        names = self.candidates(ref, shiny)
        if not names:
            return None
        index = self.index(base)
        if index is not None:
            names = [n for n in names if index.has("pokemon", n)]
        for position, name in enumerate(names):
            image = self._download(base, "pokemon", name)
            if image is None:
                continue
            image.info.update(uicons_file=name, uicons_exact=(name == self.candidates(ref, shiny)[0]), uicons_substitute=(name == SUBSTITUTE))
            if name != self.candidates(ref, shiny)[0]:
                log.info("icon fallback used", extra={"pokemon": ref.name, "wanted": self.candidates(ref, shiny)[0], "used": name})
            return image
        log.warning("no icon found, not even the substitute", extra={"pokemon": ref.name, "shiny": shiny, "base": base})
        return None

    def fetch_image(self, url: str) -> Image.Image | None:
        """Download an arbitrary image (the news post's header). Obeys robots.txt; None on any failure."""
        try:
            body = self.http.get_bytes(url, cache=True, respect_robots=True, ttl_s=_30_DAYS, max_bytes=15 * 1024 * 1024)
            return Image.open(io.BytesIO(body.data)).convert("RGB")
        except (HttpError, OSError, ValueError) as error:
            log.warning("image fetch failed", extra={"url": url, "error": str(error)})
            return None

    # ---- type icons -------------------------------------------------------------------------------
    def type_icon(self, base_url: str | None, type_name: str | None) -> Image.Image | None:
        """type/<id>.png (1 normal ... 18 fairy) from the *type* repo ``base_url``, else the bundled set. ``None`` means the bundled
        set outright. This is a separate source, cache and fallback from ``get`` (Pokémon art): neither depends on the other."""
        icon_id = type_icon_id(type_name) if type_name else None
        if icon_id is None:
            return None
        if not base_url:
            return type_icon(type_name)
        base = normalise_uicons_base(base_url)
        if (base, icon_id) in self._type_cache:
            cached = self._type_cache[(base, icon_id)]
            return cached.copy() if cached is not None else type_icon(type_name)
        image = None
        index = self.index(base)
        if index is None or index.has("type", f"{icon_id}.png"):
            image = self._download(base, "type", f"{icon_id}.png")
        self._type_cache[(base, icon_id)] = image
        if image is not None:
            return image.copy()
        if base not in _WARNED_TYPE_REPOS:
            _WARNED_TYPE_REPOS.add(base)
            log.warning("type icons not found in the UICONS repo (<repo>/type/<n>.png); using the bundled set", extra={"repo": base})
        return type_icon(type_name)
