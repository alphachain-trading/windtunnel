"""The checks on Portfolio construction's result, shared by the decision path and the cost
estimate so the rule lives in one place (ADR 0003, Responsibilities; D4 on #59)."""

from __future__ import annotations

from collections.abc import Mapping

from windtunnel.decision_pipeline.errors import DecisionPipelineError
from windtunnel.decision_pipeline.portfolio_construction import Target
from windtunnel.strategy_interface import IntentKey, OpenIntent, RejectedUnsizable, UpdateIntent


def check_sized(
    sized: Mapping[IntentKey, Target | RejectedUnsizable],
    intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
) -> Mapping[IntentKey, Target | RejectedUnsizable]:
    """`sized` if it holds exactly one entry per intent, each a target over exactly the
    intent's legs and nonzero on every leg with a nonzero weight, or a rejection; else
    `DecisionPipelineError`."""
    if set(sized) != set(intents):
        raise DecisionPipelineError(
            f"Portfolio construction returned keys {sorted(sized)}, expected {sorted(intents)}"
        )
    results: dict[IntentKey, Target | RejectedUnsizable] = {}
    for key, result in sized.items():
        if not isinstance(result, RejectedUnsizable):
            legs = {leg.instrument for leg in intents[key].legs}
            if set(result.quantities) != legs:
                raise DecisionPipelineError(f"target of {key} does not cover exactly its legs")
            # Every leg with a nonzero weight gets a nonzero target, otherwise the
            # record is unsizable (ADR 0003, Responsibilities; D4 on #59).
            zero = sorted(
                str(leg.instrument)
                for leg in intents[key].legs
                if leg.weight != 0 and result.quantities[leg.instrument] == 0
            )
            if zero:
                raise DecisionPipelineError(
                    f"target of {key} is zero on {zero}, whose weights are nonzero; "
                    "Portfolio construction must reject it as unsizable"
                )
        results[key] = result
    return results
