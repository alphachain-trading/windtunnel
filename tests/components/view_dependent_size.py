"""A Portfolio construction that sizes by the portfolio view and guards the cost estimate
(ADR 0007, Test components; #297).

It sizes with `EqualSize(gross_notional)` while the portfolio view holds no position and with
`EqualSize(gross_notional / 2)` while it holds one or the strategy's intent book a filled leg,
so a cost estimate sized against the decision's real portfolio view or intent book differs from
one sized against an empty portfolio and an empty intent book. It also
checks the calls the pipeline makes for the cost estimate (the intent
`COST_ESTIMATE_INTENT_ID`): under `estimate_calls` `"forbidden"` any such call raises, under
`"at_most_one_per_session"` a second one within one session does. State is per instance.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Final

from windtunnel.components.portfolio_construction import EqualSize
from windtunnel.decision_pipeline import COST_ESTIMATE_INTENT_ID, Target
from windtunnel.kernel import ParamValue, PortfolioView, Session, check_param_keys, decimal_param
from windtunnel.strategy_interface import (
    DataView,
    IntentBook,
    IntentKey,
    OpenIntent,
    RejectedUnsizable,
    UpdateIntent,
)

_MODES: Final = frozenset({"forbidden", "at_most_one_per_session"})


def _mode(params: Mapping[str, ParamValue]) -> str:
    mode = params["estimate_calls"]
    if not isinstance(mode, str) or mode not in _MODES:
        raise ValueError(f"estimate_calls must be one of {sorted(_MODES)}, got {mode!r}")
    return mode


class ViewDependentSize:
    """`EqualSize` that halves its notional while the portfolio view holds a position or the
    strategy's intent book a filled leg."""

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, {"gross_notional", "estimate_calls"})
        gross = decimal_param(params["gross_notional"], "gross_notional")
        if gross <= 0:
            raise ValueError(f"gross_notional must be positive, got {gross!r}")
        return {"gross_notional": gross, "estimate_calls": _mode(params)}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        gross = normalized["gross_notional"]
        assert isinstance(gross, Decimal)
        self._full = EqualSize({"gross_notional": gross})
        self._half = EqualSize({"gross_notional": gross / 2})
        self._mode = str(normalized["estimate_calls"])
        self._estimate_sessions: set[Session] = set()

    def size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        if any(intent_id == COST_ESTIMATE_INTENT_ID for _, intent_id in intents):
            if self._mode == "forbidden":
                raise RuntimeError("the cost estimate sized, but estimate_calls is forbidden")
            session = data_view.sessions[-1]
            if session in self._estimate_sessions:
                raise RuntimeError(f"a second cost estimate in session {session}")
            self._estimate_sessions.add(session)
        # Also halves on a filled leg in the intent book of a sized intent's strategy: the
        # estimate must see an empty book as well as an empty view (ADR 0005; #113).
        booked = any(
            leg.filled_quantity != 0
            for strategy_id in {strategy_id for strategy_id, _ in intents}
            for entry in intent_books[strategy_id].values()
            for leg in entry.legs
        )
        sizer = self._half if portfolio_view.positions or booked else self._full
        return sizer.size(intents, data_view, portfolio_view, intent_books)
