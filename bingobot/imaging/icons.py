"""Icon lookup for UICONS-style repositories.

UICONS file naming: pokemon/<dex>.png, pokemon/<dex>_s.png (shiny), and
pokemon/<dex>_f<formId>.png for forms. Missing files fall back to the base species.
"""

from __future__ import annotations

import io
import logging
import re
from typing import Protocol

from PIL import Image

from ..models import PokemonRef
from pathlib import Path

from ..scraping.http import HttpClient, HttpError, NotFoundError
from ..stats.models import type_icon_id

log = logging.getLogger(__name__)
_30_DAYS = 30 * 24 * 3600
_WARNED_TYPE_REPOS: set[str] = set()
TYPE_ICON_DIR = Path(__file__).parent / "assets" / "type_icons"


def type_icon(type_name: str | None) -> Image.Image | None:
    """Type icon from the bundled set. Accepts "grass", "GRASS" or "POKEMON_TYPE_GRASS"."""
    icon_id = type_icon_id(type_name) if type_name else None
    if icon_id is None:
        return None
    return Image.open(TYPE_ICON_DIR / f"{icon_id}.png").convert("RGBA")


def normalise_uicons_base(url: str) -> str:
    """Accept a raw base URL, a trailing /pokemon, or a github.com tree/blob URL."""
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
    if url.endswith("/pokemon"):
        url = url[: -len("/pokemon")]
    if not url.startswith("https://"):
        raise ValueError("UICONS URL must start with https://")
    return url


class IconProvider(Protocol):
    def get(self, base_url: str, ref: PokemonRef, shiny: bool = False) -> Image.Image | None: ...

    def fetch_image(self, url: str) -> Image.Image | None: ...

    def type_icon(self, base_url: str, type_name: str | None) -> Image.Image | None: ...


class UiconsProvider:
    def __init__(self, http: HttpClient) -> None:
        self.http = http

    def candidates(self, ref: PokemonRef, shiny: bool) -> list[str]:
        if ref.dex is None:
            return []
        suffix = "_s" if shiny else ""
        names = []
        if ref.form_id:
            names.append(f"{ref.dex}_f{ref.form_id}{suffix}.png")
        names.append(f"{ref.dex}{suffix}.png")
        return names

    def get(self, base_url: str, ref: PokemonRef, shiny: bool = False) -> Image.Image | None:
        base = normalise_uicons_base(base_url)
        for index, name in enumerate(self.candidates(ref, shiny)):
            try:
                body = self.http.get_bytes(
                    f"{base}/pokemon/{name}", cache=True, respect_robots=False, ttl_s=_30_DAYS, max_bytes=5 * 1024 * 1024
                )
                image = Image.open(io.BytesIO(body.data)).convert("RGBA")
            except NotFoundError:
                continue
            except (HttpError, OSError, ValueError) as error:
                log.warning("icon fetch failed", extra={"file": name, "error": str(error)})
                continue
            if index > 0:
                log.warning("form icon missing; used base species", extra={"pokemon": ref.name, "file": name})
            return image
        log.warning("no icon found", extra={"pokemon": ref.name, "shiny": shiny, "base": base})
        return None

    def fetch_image(self, url: str) -> Image.Image | None:
        """Download an arbitrary image (the news post's header). Obeys robots.txt; None on any failure."""
        try:
            body = self.http.get_bytes(url, cache=True, respect_robots=True, ttl_s=_30_DAYS, max_bytes=15 * 1024 * 1024)
            return Image.open(io.BytesIO(body.data)).convert("RGB")
        except (HttpError, OSError, ValueError) as error:
            log.warning("image fetch failed", extra={"url": url, "error": str(error)})
            return None

    def type_icon(self, base_url: str, type_name: str | None) -> Image.Image | None:
        """Type icon from <repo>/type/<n>.png (1 normal ... 18 fairy), else the bundled set."""
        icon_id = type_icon_id(type_name) if type_name else None
        if icon_id is None:
            return None
        try:
            body = self.http.get_bytes(
                f"{normalise_uicons_base(base_url)}/type/{icon_id}.png",
                cache=True, respect_robots=False, ttl_s=_30_DAYS, max_bytes=2 * 1024 * 1024,
            )
            return Image.open(io.BytesIO(body.data)).convert("RGBA")
        except (HttpError, OSError, ValueError):
            if base_url not in _WARNED_TYPE_REPOS:
                _WARNED_TYPE_REPOS.add(base_url)
                log.warning("type icons not found in the UICONS repo (<repo>/type/<n>.png); using the bundled set",
                            extra={"repo": base_url})
            return type_icon(type_name)  # repo has no type folder yet: use the bundled icons
