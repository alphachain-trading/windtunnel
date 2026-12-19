"""The parameter `sectors` of the residual pair strategy (glossary: Sector; #396; D3.3 on #390),
plain library code a strategy calls (ADR 0005); not a component path.

`sectors` is a required array of tables, each with exactly `name`, `sector_factor` and
`instruments`; `[]` is the explicit value for no sectors (ADR 0004, no defaults), as
`exits = []` is. Without sectors every two eligible instruments form a candidate pair and the
regressors are `factor_model.factors`. With sectors:

- `name` is a non-empty str, distinct across sectors;
- `sector_factor` is an instrument ID that is not eligible and not one of
  `factor_model.factors`, distinct across sectors;
- `instruments` is an array of at least two distinct eligible instruments;
- every eligible instrument is in exactly one sector.

Candidate pairs form only within a sector, the earlier instrument of `eligible` the first leg.
The regressors of a sector are `factor_model.factors` (common to all sectors), then its sector
factor. The normalized form sorts the sectors by name and keeps each sector's instruments in
`eligible` order, so reordering them changes no result (ADR 0004). A sector is one unit of
mask, factor fit and adoption (module `residual_pairs_trading`).

Precedent: sector-neutral pairs with sector ETFs as factors (Avellaneda and Lee 2010); a
partition into sectors as GICS does.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Final

from windtunnel.kernel import ParamValue, check_param_keys

_NAME: Final = "sectors"
_KEYS: Final = frozenset({"name", "sector_factor", "instruments"})


@dataclass(frozen=True, slots=True)
class Sector:
    """A sector, or the one group of all eligible instruments of a strategy without sectors
    (`sector_factor` None, `name` empty): its instruments in `eligible` order."""

    name: str
    sector_factor: str | None
    instruments: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Sectors:
    """The parameter `sectors`: the sectors sorted by name, empty for no sectors."""

    sectors: tuple[Sector, ...]

    def normalized(self) -> tuple[Mapping[str, ParamValue], ...]:
        """The parameter in its normalized form: the sectors sorted by name, each with its
        instruments in `eligible` order."""
        # A sector of the parameter has a sector factor; only the group of a strategy without
        # sectors has none.
        return tuple(
            {
                "name": s.name,
                "sector_factor": str(s.sector_factor),
                "instruments": s.instruments,
            }
            for s in self.sectors
        )

    def groups(self, eligible: Sequence[str]) -> tuple[Sector, ...]:
        """The sectors, or without sectors one group of all `eligible` instruments."""
        return self.sectors or (Sector("", None, tuple(eligible)),)

    def candidate_pairs(self, eligible: Sequence[str]) -> tuple[tuple[int, int], ...]:
        """The candidate pairs as indices into `eligible`: every two instruments of one
        group, in lexicographic order of the indices (the earlier one the first leg)."""
        group_of = {i: k for k, g in enumerate(self.groups(eligible)) for i in g.instruments}
        return tuple(
            (a, b)
            for a, b in combinations(range(len(eligible)), 2)
            if group_of[eligible[a]] == group_of[eligible[b]]
        )


def sectors_param(value: ParamValue, eligible: Sequence[str], factors: Sequence[str]) -> Sectors:
    """The parameter `sectors`: an array of tables as in the module doc; `[]` for none.
    Refuses anything else with a `ValueError` naming `sectors`."""
    if not isinstance(value, tuple):
        raise ValueError(f"{_NAME} must be an array of tables, got {value!r}")
    try:
        sectors = [_sector(element, eligible, factors) for element in value]
        _check_partition(sectors, eligible)
    except ValueError as error:
        raise ValueError(f"{_NAME}: {error}") from None
    order = {i: k for k, i in enumerate(eligible)}
    return Sectors(
        tuple(
            Sector(s.name, s.sector_factor, tuple(sorted(s.instruments, key=order.__getitem__)))
            for s in sorted(sectors, key=lambda s: s.name)
        )
    )


def _sector(element: ParamValue, eligible: Sequence[str], factors: Sequence[str]) -> Sector:
    if not isinstance(element, Mapping):
        raise ValueError(f"each sector must be a table, got {element!r}")
    check_param_keys(element, _KEYS)
    name = element["name"]
    if not isinstance(name, str) or not name:
        raise ValueError(f"name must be a non-empty str, got {name!r}")
    factor = element["sector_factor"]
    if not isinstance(factor, str):
        raise ValueError(f"{name!r}: sector_factor must be an instrument ID, got {factor!r}")
    if factor in eligible:
        raise ValueError(f"{name!r}: sector_factor {factor!r} must not be an eligible instrument")
    if factor in factors:
        raise ValueError(f"{name!r}: sector_factor {factor!r} must not be one of the factors")
    instruments = element["instruments"]
    if not (isinstance(instruments, tuple) and all(isinstance(i, str) for i in instruments)):
        raise ValueError(f"{name!r}: instruments must be an array of instrument IDs")
    ids = tuple(str(i) for i in instruments)
    if len(ids) < 2 or len(set(ids)) != len(ids):
        raise ValueError(f"{name!r}: instruments must hold at least two distinct IDs, got {ids!r}")
    for i in ids:
        if i not in eligible:
            raise ValueError(f"{name!r}: instrument {i!r} is not an eligible instrument")
    return Sector(name, factor, ids)


def _check_partition(sectors: Sequence[Sector], eligible: Sequence[str]) -> None:
    if not sectors:
        return
    names = [s.name for s in sectors]
    if len(set(names)) != len(names):
        raise ValueError(f"names must be distinct, got {names!r}")
    sector_factors = [s.sector_factor for s in sectors]
    if len(set(sector_factors)) != len(sector_factors):
        raise ValueError(f"sector_factors must be distinct, got {sector_factors!r}")
    seen: dict[str, str] = {}
    for s in sectors:
        for i in s.instruments:
            if i in seen:
                raise ValueError(f"instrument {i!r} is in two sectors: {seen[i]!r} and {s.name!r}")
            seen[i] = s.name
    missing = [i for i in eligible if i not in seen]
    if missing:
        raise ValueError(f"every eligible instrument must be in a sector, missing {missing!r}")
