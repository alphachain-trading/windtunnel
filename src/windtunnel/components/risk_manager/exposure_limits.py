"""ExposureLimits, a Risk manager with a gross exposure cap and a per-intent cap (#320)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from decimal import Decimal

from windtunnel.decision_pipeline import ProposedOrder
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    PortfolioView,
    check_param_keys,
    decimal_param,
    price_from_float,
)
from windtunnel.strategy_interface import (
    BarField,
    DataView,
    IntentBook,
    IntentKey,
    Passed,
    Scaled,
    Vetoed,
)

_PARAMETERS = ("max_gross_exposure", "max_intent_gross_notional")


class ExposureLimits:
    """Vetoes an intent whose gross notional or resulting gross exposure is over a cap.

    Parameters, both required, positive amounts in the run's currency:

    - `max_gross_exposure`: the cap on the portfolio's gross exposure (glossary) after
      the decision's orders, valued at the closes of the decision session;
    - `max_intent_gross_notional`: the cap on one intent's gross notional, the sum of
      |target quantity| x close over its legs with a nonzero target. This is the cap per
      pair: there is at most one intent per pair, and the framework sees intents.

    A value equal to its cap passes. The component only vetoes; it never scales.

    Proposed orders are reviewed greedily in the given processing order. The positions
    start as the portfolio view's, plus the quantities of every proposed order without a
    decision (closes and reducing updates are never vetoed, so they count as ordered).
    Each record that needs a decision is then checked: first its intent notional, then
    the gross exposure of the positions plus its quantities. A passed record's
    quantities join the positions; a vetoed record adds nothing. Under a binding cap, a
    later record is vetoed while an earlier one passes. For the pair strategies, whose
    records follow candidate-pair order (D9 on #319), the order of `eligible` in the run
    config therefore decides which pair is vetoed, not the strength of its signal.

    The caps hold only at decision-time closes: an expired close can leave gross
    exposure above the cap until the next decision, and fills at the fill slot's price
    and later price moves can take it above the cap between decisions.

    Closes are those of the data view's last session. A record is vetoed with a reason
    if an instrument its check needs has no close there: the legs with a nonzero target
    for the intent check, the instruments with a nonzero position after the record for
    the gross check. `intent_books` is not used.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, set(_PARAMETERS))
        normalized: dict[str, ParamValue] = {}
        for name in _PARAMETERS:
            raw = params[name]
            value = decimal_param(raw, name)
            if value <= 0:
                raise ValueError(f"{name} must be positive, got {raw!r}")
            normalized[name] = value
        return normalized

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        max_gross_exposure = normalized["max_gross_exposure"]
        max_intent_gross_notional = normalized["max_intent_gross_notional"]
        assert isinstance(max_gross_exposure, Decimal)  # normalize_params yields Decimals
        assert isinstance(max_intent_gross_notional, Decimal)
        self._max_gross_exposure = max_gross_exposure
        self._max_intent_gross_notional = max_intent_gross_notional

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        prices = _decision_closes(data_view)
        positions = dict(portfolio_view.positions)
        for proposed in proposed_orders:
            if not proposed.needs_decision:
                _add(positions, proposed.quantities)
        fates: dict[IntentKey, Passed | Scaled | Vetoed] = {}
        for proposed in proposed_orders:
            if not proposed.needs_decision:
                continue
            key = (proposed.strategy_id, proposed.intent.intent_id)
            assert proposed.target is not None  # only a close has no target
            veto = self._intent_veto(proposed.target.quantities, prices)
            if veto is None:
                candidate = dict(positions)
                _add(candidate, proposed.quantities)
                veto = self._gross_veto(candidate, prices)
                if veto is None:
                    positions = candidate
            fates[key] = Passed() if veto is None else veto
        return fates

    def _intent_veto(
        self, target: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]
    ) -> Vetoed | None:
        held = {i: q for i, q in target.items() if q != 0}
        if missing := _missing(held, prices):
            return missing
        notional = _gross(held, prices)
        if notional > self._max_intent_gross_notional:
            return Vetoed(
                f"intent gross notional {notional} exceeds "
                f"max_intent_gross_notional {self._max_intent_gross_notional}"
            )
        return None

    def _gross_veto(
        self, candidate: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]
    ) -> Vetoed | None:
        held = {i: q for i, q in candidate.items() if q != 0}
        if missing := _missing(held, prices):
            return missing
        exposure = _gross(held, prices)
        if exposure > self._max_gross_exposure:
            return Vetoed(
                f"gross exposure {exposure} after this intent exceeds "
                f"max_gross_exposure {self._max_gross_exposure}"
            )
        return None


def _decision_closes(data_view: DataView) -> dict[Instrument, Decimal]:
    """The close of the data view's last session per instrument; none where it is NaN."""
    closes = data_view.bars(BarField.CLOSE, lookback=1)
    if closes.shape[0] == 0:
        return {}
    return {
        instrument: price_from_float(float(close))
        for instrument, close in zip(data_view.instruments, closes[-1], strict=True)
        if not math.isnan(close)
    }


def _add(positions: dict[Instrument, int], quantities: Mapping[Instrument, int]) -> None:
    for instrument, quantity in quantities.items():
        positions[instrument] = positions.get(instrument, 0) + quantity


def _missing(
    quantities: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]
) -> Vetoed | None:
    absent = sorted(i for i in quantities if i not in prices)
    if absent:
        return Vetoed(f"no close at decision time for {', '.join(absent)}")
    return None


def _gross(quantities: Mapping[Instrument, int], prices: Mapping[Instrument, Decimal]) -> Decimal:
    return sum((abs(q) * prices[i] for i, q in quantities.items()), start=Decimal(0))
