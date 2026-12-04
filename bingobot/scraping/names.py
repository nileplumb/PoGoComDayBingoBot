from __future__ import annotations

import re
import unicodedata

from ..models import PokemonRef
from ..stats.models import StatsData

# Regional adjective on the news page -> possible Game Master form suffixes.
REGIONAL = {
    "alolan": ["ALOLA", "ALOLAN"],
    "galarian": ["GALARIAN", "GALAR"],
    "hisuian": ["HISUIAN", "HISUI"],
    "paldean": ["PALDEA", "PALDEAN"],
}


def normalise(name: str) -> str:
    text = name.replace("’", "").replace("'", "")  # Farfetch'd -> Farfetchd
    text = text.replace("♀", " female").replace("♂", " male")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", " ", text).strip().upper()
    return text.replace(" ", "_")


class NameResolver:
    def __init__(self, stats: StatsData, form_ids: dict[str, int] | None = None) -> None:
        self.stats = stats
        self.form_ids = form_ids or {}

    def resolve(self, name: str, bonus: bool = False) -> PokemonRef:
        clean = name.strip().rstrip("*").strip()
        words = clean.split()
        key = None
        if len(words) > 1 and words[0].lower() in REGIONAL:
            base = normalise(" ".join(words[1:]))
            for suffix in REGIONAL[words[0].lower()]:
                if f"{base}_{suffix}" in self.stats.species:
                    key = f"{base}_{suffix}"
                    break
        if key is None:
            plain = normalise(clean)
            if plain in self.stats.species:
                key = plain
            else:  # older Game Masters key both Nidorans as NIDORAN
                for gendered in ("_FEMALE", "_MALE"):
                    if plain.endswith(gendered) and plain[: -len(gendered)] in self.stats.species:
                        key = plain[: -len(gendered)]
        if key is None:
            return PokemonRef(name=clean, bonus=bonus)
        return PokemonRef(
            name=clean,
            key=key,
            dex=self.stats.species[key].dex,
            form_id=self.form_ids.get(key),
            bonus=bonus,
        )
