"""Turn the names printed in a news article ("Alolan Vulpix", "Mr. Mime", "Zorua") into species + form, using the masterfile.

Nothing is hard-coded per Pokémon: species come from the masterfile's names, and a form is matched by the masterfile's own
form names ("Alola" matches "Alolan", "Hisuian" matches "Hisuian", "Origin" matches "Origin Forme"). With no form named in the
article, the species' default form is used (so a plain "Zorua" is the normal Zorua, never the Hisuian one).
"""

from __future__ import annotations

import logging

from ..models import PokemonRef
from ..stats.models import SpeciesStats, StatsData, normalise_key

log = logging.getLogger(__name__)


def normalise(name: str) -> str:
    return normalise_key(name)


def form_aliases(form_name: str) -> set[str]:
    """How an article may spell a form: 'Alola' -> alola, alolan, alola form ..."""
    base = form_name.lower().strip()
    return {base, base + "n", base + "an", f"{base} form", f"{base} forme", f"{base}n form", f"{base}n forme"}


class NameResolver:
    def __init__(self, stats: StatsData) -> None:
        self.stats = stats
        self._species: dict[str, int] = {}
        for s in stats.species.values():
            if s.default_form:
                self._species.setdefault(s.species, s.dex)

    def _split(self, words: list[str]) -> tuple[int, list[str]] | None:
        """(dex, leading words) for the longest species name at the end of the words ('Alolan Vulpix' -> 37, ['Alolan'])."""
        for i in range(len(words)):
            dex = self._species.get(normalise_key(" ".join(words[i:])))
            if dex is not None:
                return dex, words[:i]
        return None

    def _form(self, dex: int, prefix: list[str]) -> SpeciesStats | None:
        default = self.stats.species[self.stats.default_key(dex)]
        if not prefix:
            return default
        phrase = " ".join(prefix).lower()
        for form in self.stats.forms_of(dex):
            if not form.default_form and form.form_name and (phrase in form_aliases(form.form_name) or
                                                              all(w.lower() in form_aliases(form.form_name) for w in prefix)):
                return form
        return None

    def resolve(self, name: str, bonus: bool = False) -> PokemonRef:
        clean = name.strip().rstrip("*").strip()
        found = self._split(clean.split())
        if found is None:
            log.warning("Pokémon not found in the masterfile", extra={"pokemon": clean})
            return PokemonRef(name=clean, bonus=bonus)
        dex, prefix = found
        form = self._form(dex, prefix)
        if form is None:
            log.warning("form not found in the masterfile; using the default form", extra={"pokemon": clean, "form_words": " ".join(prefix)})
            form = self.stats.species[self.stats.default_key(dex)]
        return PokemonRef(name=clean, key=form.key, dex=form.dex, form_id=form.form_id, bonus=bonus)

    def resolve_key(self, key: str, bonus: bool = False) -> PokemonRef:
        s = self.stats.species[key]
        return PokemonRef(name=s.species.title(), key=s.key, dex=s.dex, form_id=s.form_id, bonus=bonus)
