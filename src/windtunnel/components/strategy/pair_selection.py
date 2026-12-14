"""The parameter group `pair_selection` of the pair strategies (glossary: Pair selection;
#318), plain library code a strategy calls (ADR 0005); not a component path.

`pair_selection` is a required group (D1 on #212): `kind` names how a refit chooses the
pair, and the table holds exactly that kind's keys, all required (ADR 0004):

- `"fixed"`, with `pair`: an array of two distinct instrument IDs, the first the reference
  leg with weight 1. The configured pair is the only candidate pair and every refit selects
  it. IDs are opaque (ADR 0002).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from windtunnel.components.strategy.pair_signal import pair_param
from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import ParamValue

# The fit name of a pair selection: the name of its parameter group (glossary: Fit).
PAIR_SELECTION: Final = "pair_selection"
_FIXED: Final = "fixed"
_KEYS: Final = {_FIXED: frozenset({"kind", "pair"})}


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


type PairSelectionParams = FixedPairSelection


def pair_selection_param(value: ParamValue) -> PairSelectionParams:
    """The parameter group `pair_selection` (module `param_groups`): `kind` `"fixed"` with
    `pair` an array of two distinct instrument IDs. Refuses anything else with a
    `ValueError`."""
    return group_param(value, PAIR_SELECTION, _KEYS, _pair_selection)


def _pair_selection(group: Mapping[str, ParamValue]) -> PairSelectionParams:
    return FixedPairSelection(pair_param(group["pair"]))
