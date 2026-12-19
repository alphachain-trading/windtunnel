"""The parameter group `pair_selection` and the selection rule of the pair strategies
(glossary: Pair selection; #318), plain library code a strategy calls (ADR 0005); not a
component path.

`pair_selection` is a required group (D1 on #212): `kind` names how a refit chooses the
pair, and the table holds exactly that kind's keys, all required (ADR 0004):

- `"fixed"`, with `pair`: an array of two distinct instrument IDs, the first the reference
  leg with weight 1. The configured pair is the only candidate pair and every refit selects
  it. IDs are opaque (ADR 0002).
- `"engle_granger"`, with `eligible`, `lags`, `max_p_value` and `max_pairs`: `eligible`, an
  array of at least two distinct instrument IDs, the eligible instruments; every two of
  them in the same sector (every two of them in a strategy without sectors; module
  `sectors`), the earlier one in `eligible` the first leg, form a candidate pair. `lags`, an int
  >= 0, the lagged differences of the Engle-Granger test (module `features`). `max_p_value`,
  a `Decimal` (a str in TOML) with 0 < `max_p_value` <= 1, the largest p-value that passes.
  `max_pairs`, an int >= 1, the most pairs a refit selects.

The selection rule picks, among the candidate pairs that pass, the up to `max_pairs` ones
with the lowest p-values (Gatev, Goetzmann and Rouwenhorst (2006) trade the top 20 pairs,
ranked by a distance criterion; the p-value is the ranking of #318, the count that of #319).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from windtunnel.components.strategy.features import CointegrationTest
from windtunnel.components.strategy.pair_signal import pair_param
from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import ParamValue, decimal_param, int_param

# The fit name of a pair selection: the name of its parameter group (glossary: Fit).
PAIR_SELECTION: Final = "pair_selection"
_FIXED: Final = "fixed"
_ENGLE_GRANGER: Final = "engle_granger"
_KEYS: Final = {
    _FIXED: frozenset({"kind", "pair"}),
    _ENGLE_GRANGER: frozenset({"kind", "eligible", "lags", "max_p_value", "max_pairs"}),
}


@dataclass(frozen=True, slots=True)
class FixedPairSelection:
    """The `pair_selection` kind `"fixed"`: the configured pair."""

    pair: tuple[str, str]

    @property
    def eligible(self) -> tuple[str, ...]:
        """The eligible instruments: the pair, in its order."""
        return self.pair

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` included."""
        return {"kind": _FIXED, "pair": self.pair}


@dataclass(frozen=True, slots=True)
class EngleGrangerPairSelection:
    """The `pair_selection` kind `"engle_granger"`: the candidate pairs of the eligible
    instruments that pass the Engle-Granger test."""

    eligible: tuple[str, ...]
    lags: int
    max_p_value: Decimal
    max_pairs: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` included; `eligible` keeps its configured
        order, which fixes each candidate pair's first leg (ADR 0004: equal normalized
        parameters, equal results)."""
        return {
            "kind": _ENGLE_GRANGER,
            "eligible": self.eligible,
            "lags": self.lags,
            "max_p_value": self.max_p_value,
            "max_pairs": self.max_pairs,
        }


type PairSelectionParams = FixedPairSelection | EngleGrangerPairSelection


def pair_selection_param(value: ParamValue) -> PairSelectionParams:
    """The parameter group `pair_selection` (module `param_groups`): `kind` `"fixed"` with
    `pair` an array of two distinct instrument IDs; `"engle_granger"` with `eligible` an
    array of at least two distinct instrument IDs, `lags` an int >= 0, `max_p_value` a
    `Decimal` with 0 < `max_p_value` <= 1 and `max_pairs` an int >= 1. Refuses anything else
    with a `ValueError`."""
    return group_param(value, PAIR_SELECTION, _KEYS, _pair_selection)


def _pair_selection(group: Mapping[str, ParamValue]) -> PairSelectionParams:
    if group["kind"] == _FIXED:
        return FixedPairSelection(pair_param(group["pair"]))
    eligible = _instrument_ids(group["eligible"], "eligible")
    if len(eligible) < 2:
        raise ValueError(
            f"eligible must be an array of at least two instrument IDs, got {group['eligible']!r}"
        )
    lags = int_param(group["lags"], "lags")
    if lags < 0:
        raise ValueError(f"lags must be >= 0, got {lags!r}")
    max_p_value = decimal_param(group["max_p_value"], "max_p_value")
    if not 0 < max_p_value <= 1:
        raise ValueError(f"max_p_value must satisfy 0 < max_p_value <= 1, got {max_p_value!r}")
    max_pairs = int_param(group["max_pairs"], "max_pairs")
    if max_pairs < 1:
        raise ValueError(f"max_pairs must be >= 1, got {max_pairs!r}")
    return EngleGrangerPairSelection(eligible, lags, max_p_value, max_pairs)


def _instrument_ids(value: ParamValue, name: str) -> tuple[str, ...]:
    """The key `name`: an array of distinct instrument IDs, in the configured order."""
    if not isinstance(value, tuple) or not all(isinstance(i, str) for i in value):
        raise ValueError(f"{name} must be an array of instrument IDs, got {value!r}")
    ids = tuple(i for i in value if isinstance(i, str))
    if len(set(ids)) != len(ids):
        raise ValueError(f"{name} must hold distinct instrument IDs, got {value!r}")
    return ids


def check_hedge_window(selection: PairSelectionParams, min_observations: int) -> None:
    """Refuse a `hedge.min_observations` below 2 · `lags` + 3 under `"engle_granger"`: the
    Engle-Granger test needs that many valid levels, one residual degree of freedom more
    than statsmodels' bound (D9 on #212 checks the hedge window at parse time likewise).
    Raises a `ValueError`."""
    match selection:
        case FixedPairSelection():
            return
        case EngleGrangerPairSelection(lags=lags):
            lower = 2 * lags + 3
            if min_observations < lower:
                raise ValueError(
                    "hedge: min_observations must be >= 2 * pair_selection.lags + 3 "
                    f"({lower}), got {min_observations!r}"
                )


def select(
    tests: Sequence[CointegrationTest | None], max_p_value: Decimal, max_pairs: int
) -> tuple[int, ...]:
    """The indices of the selected candidate pairs, in candidate-pair order; empty if none
    passes.

    `tests` holds one test per candidate pair, in candidate-pair order, None for a pair
    without a valid level fit. A pair passes with p-value <= `max_p_value`; the selected ones
    are the up to `max_pairs` passing pairs ranked by p-value, ties broken by the lower
    statistic, then by candidate-pair order."""
    passing = sorted(
        (test.p_value, test.statistic, k)
        for k, test in enumerate(tests)
        if test is not None and test.p_value <= max_p_value
    )
    return tuple(sorted(k for _, _, k in passing[:max_pairs]))
