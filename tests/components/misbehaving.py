"""Misbehaving Portfolio construction and Risk manager (ADR 0007, Test components).

Each breaks one contract of the decision pipeline, chosen by its `fault` parameter, so
tests can drive the pipeline's guards through Run (#53, #59).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final, cast

from windtunnel.decision_pipeline import ProposedOrder, Target
from windtunnel.kernel import Instrument, ParamValue, PortfolioView
from windtunnel.strategy_interface import (
    DataView,
    IntentBook,
    IntentKey,
    OpenIntent,
    Passed,
    RejectedUnsizable,
    Scaled,
    UpdateIntent,
    Vetoed,
)


def _fault(params: Mapping[str, ParamValue], faults: frozenset[str], component: str) -> str:
    if set(params) != {"fault"}:
        raise ValueError(f"{component} takes exactly 'fault', got {sorted(params)}")
    fault = params["fault"]
    if not isinstance(fault, str) or fault not in faults:
        raise ValueError(f"{component} fault must be one of {sorted(faults)}, got {fault!r}")
    return fault


def _one_share_per_leg(intent: OpenIntent | UpdateIntent) -> dict[Instrument, int]:
    return {leg.instrument: 1 if leg.weight > 0 else -1 for leg in intent.legs}


class MisbehavingPortfolioConstruction:
    """Sizes every leg to one share in the direction of its weight, with one fault.

    Parameter `fault`, required:

    - `wrong_keys`: returns its results under the intent ID suffixed with `-wrong`;
    - `missing_leg`: leaves the first leg out of each target;
    - `extra_leg`: adds the instrument `ZZZ` to each target;
    - `rejected_unsizable`: rejects every intent as unsizable;
    - `zero_target`: sizes the first leg to zero shares although its weight is nonzero;
    - `mutate_intent_books`: assigns into the intent books it receives, on a decision whose
      books are not all empty (#113).
    """

    FAULTS: Final = frozenset(
        {
            "wrong_keys",
            "missing_leg",
            "extra_leg",
            "rejected_unsizable",
            "zero_target",
            "mutate_intent_books",
        }
    )

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        return {"fault": _fault(params, cls.FAULTS, cls.__name__)}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._fault = _fault(params, self.FAULTS, type(self).__name__)

    def size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        results: dict[IntentKey, Target | RejectedUnsizable] = {}
        if self._fault == "mutate_intent_books" and any(intent_books.values()):
            cast(dict[str, IntentBook], intent_books)["scripted"] = {}
        for (strategy_id, intent_id), intent in intents.items():
            quantities = _one_share_per_leg(intent)
            key = (strategy_id, intent_id)
            if self._fault == "wrong_keys":
                key = (strategy_id, f"{intent_id}-wrong")
            elif self._fault == "missing_leg":
                del quantities[intent.legs[0].instrument]
            elif self._fault == "extra_leg":
                quantities[Instrument("ZZZ")] = 1
            elif self._fault == "zero_target":
                quantities[intent.legs[0].instrument] = 0
            elif self._fault == "rejected_unsizable":
                results[key] = RejectedUnsizable("scripted rejection")
                continue
            results[key] = Target(quantities)
        return results


class MisbehavingRiskManager:
    """Reviews every proposed order with one fault.

    Parameter `fault`, required:

    - `wrong_keys`: returns `Passed` under the intent ID suffixed with `-wrong`;
    - `enlarge_target`: doubles each target it is given in place, then passes.
    """

    FAULTS: Final = frozenset({"wrong_keys", "enlarge_target"})

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        return {"fault": _fault(params, cls.FAULTS, cls.__name__)}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._fault = _fault(params, self.FAULTS, type(self).__name__)

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        fates: dict[IntentKey, Passed | Scaled | Vetoed] = {}
        for proposed in proposed_orders:
            key = (proposed.strategy_id, proposed.intent.intent_id)
            if self._fault == "wrong_keys":
                fates[(key[0], f"{key[1]}-wrong")] = Passed()
                continue
            if proposed.target is not None:
                target = cast(dict[Instrument, int], proposed.target.quantities)
                for instrument in list(target):
                    target[instrument] *= 2
            if proposed.needs_decision:
                fates[key] = Passed()
        return fates
