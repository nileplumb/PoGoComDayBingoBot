"""WatWowMap Masterfile-Generator ("master-latest-raw.json") importer.

Structure (checked against the real file):
  pokemon[dex]  the species and its DEFAULT form: pokemonName, defaultFormId, types (ids), attack/defense/stamina,
                quick/charged/elite moves (move ids), evolutions [{evoId, formId?}], family, forms [form ids]
  forms[id]     one form: formName, proto (e.g. VULPIX_ALOLA) and ONLY the fields that differ from the default
                (types, stats, moves, evolutions); isCostume marks event costumes
  moves[id]     moveId, moveName, type (id), fast, power
  types[id]     typeId, typeName
Form ids are the game's own, which is also the number used in UICONS file names (37_f55.png).
"""

from __future__ import annotations

import logging

from .models import Evolution, MoveInfo, SpeciesStats, StatsData, _type_id, normalise_key

log = logging.getLogger(__name__)
OVERRIDABLE = ("attack", "defense", "stamina", "types", "quickMoves", "chargedMoves", "eliteQuickMoves", "eliteChargedMoves", "evolutions")


class MasterfileError(Exception):
    pass


def is_masterfile(raw) -> bool:
    return isinstance(raw, dict) and all(isinstance(raw.get(k), dict) for k in ("pokemon", "forms", "moves"))


def _evolutions(items) -> tuple[Evolution, ...]:
    out = []
    for item in items or ():
        try:
            out.append(Evolution(int(item["evoId"]), item.get("formId"), item.get("questRequirement")))
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(out)


def parse_masterfile(raw, source: str = "masterfile") -> StatsData:
    if not is_masterfile(raw):
        raise MasterfileError("not a WatWowMap masterfile (needs pokemon, forms and moves)")
    species: dict[str, SpeciesStats] = {}
    for record in raw["pokemon"].values():
        try:
            dex, name = int(record["pokedexId"]), str(record["pokemonName"])
        except (KeyError, TypeError, ValueError):
            continue
        default_form = record.get("defaultFormId")
        form_ids = list(record.get("forms") or ([default_form] if default_form is not None else [None]))
        base_key = normalise_key(name)
        for form_id in form_ids:
            form = raw["forms"].get(str(form_id), {}) if form_id is not None else {}
            if form.get("isCostume"):
                continue
            merged = {k: record.get(k) for k in OVERRIDABLE}
            merged.update({k: form[k] for k in OVERRIDABLE if k in form})
            try:
                attack, defense, stamina = int(merged["attack"]), int(merged["defense"]), int(merged["stamina"])
            except (KeyError, TypeError, ValueError):
                log.warning("masterfile entry without base stats", extra={"pokemon": name, "form": form_id})
                continue
            is_default = form_id is None or form_id == default_form
            key = base_key if is_default else normalise_key(form.get("proto") or f"{name}_{form_id}")
            if key in species:  # a proto colliding with another form: keep the first, it is only cosmetic
                continue
            species[key] = SpeciesStats(
                key=key, dex=dex, species=base_key, attack=attack, defense=defense, stamina=stamina,
                types=tuple(t for t in (_type_id(t) for t in merged["types"] or ()) if t),
                form_id=form_id if form_id is not None else None,
                form_name=form.get("formName"),
                default_form=is_default,
                family=record.get("family"),
                evolutions=_evolutions(merged["evolutions"]),
                quick_moves=tuple(merged["quickMoves"] or ()),
                charged_moves=tuple(merged["chargedMoves"] or ()),
                elite_quick_moves=tuple(merged["eliteQuickMoves"] or ()),
                elite_charged_moves=tuple(merged["eliteChargedMoves"] or ()),
            )
    moves = {}
    for record in raw["moves"].values():
        try:
            move = MoveInfo(int(record["moveId"]), str(record["moveName"]), _type_id(record.get("type")),
                            bool(record.get("fast")), record.get("power"))
        except (KeyError, TypeError, ValueError):
            continue
        moves[move.id] = move
    type_names = {}
    for record in (raw.get("types") or {}).values():
        try:
            type_names[int(record["typeId"])] = str(record["typeName"])
        except (KeyError, TypeError, ValueError):
            continue
    return StatsData(species=species, cp_multipliers=[], source=source, moves=moves, type_names=type_names)
