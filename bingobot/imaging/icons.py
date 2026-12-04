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
from ..scraping.http import HttpClient, HttpError, NotFoundError

log = logging.getLogger(__name__)
_30_DAYS = 30 * 24 * 3600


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
