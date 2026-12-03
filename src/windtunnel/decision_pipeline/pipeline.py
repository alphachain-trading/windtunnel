"""The decision pipeline of one run (ADR 0003, Pipeline; ADR 0005, In the pipeline).

Strategy → intents → Portfolio construction → proposed orders → Risk manager → netting
→ orders. The intent lifecycle is #59; internal crosses and the commission split are
#61.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from fractions import Fraction
from typing import Final

from windtunnel.decision_pipeline.errors import DecisionPipelineError
from windtunnel.decision_pipeline.netting import cross_split
from windtunnel.decision_pipeline.portfolio_construction import PortfolioConstruction, Target
from windtunnel.decision_pipeline.risk_manager import ProposedOrder, RiskManager
from windtunnel.decision_pipeline.trace_recorder import TraceRecorder, TraceRow
from windtunnel.kernel import (
    AuditLegRow,
    AuditRecordRow,
    FateKind,
    Instrument,
    MarkPrice,
    Order,
    PortfolioView,
    Session,
    TraceSchema,
)
from windtunnel.order_management import Allocation, OrderManagement
from windtunnel.strategy_interface import (
    INTENT_TYPES,
    CloseIntent,
    DataView,
    DecisionContext,
    Fate,
    Intent,
    IntentKey,
    IntentStatus,
    OpenIntent,
    Passed,
    RefitContext,
    RejectedUnsizable,
    Scaled,
    Strategy,
    UpdateIntent,
    Vetoed,
)


def _reducing(target: Mapping[Instrument, int], filled: Mapping[Instrument, int]) -> bool:
    """ADR 0003: no leg grows or flips; the target lies between zero and the filled
    quantity, both included, on every leg of `target` (which covers the record's legs and
    the legs with nonzero filled quantity, a dropped leg at 0)."""
    return all(
        0 <= quantity <= filled.get(instrument, 0)
        if filled.get(instrument, 0) >= 0
        else filled[instrument] <= quantity <= 0
        for instrument, quantity in target.items()
    )


# The fixed reason of a veto because a nonzero-target leg rounds to zero (ADR 0006).
ROUNDS_TO_ZERO: Final = "end state rounds to zero on a leg with a nonzero target"


def _settle(
    proposed: ProposedOrder, fate: Passed | Scaled | Vetoed, held: Mapping[Instrument, int]
) -> tuple[Passed | Scaled | Vetoed, Mapping[Instrument, int]]:
    """The fate and the end state per leg (ADR 0003, Scaling and rounding).

    The one place of rounding: f · target, exact, rounded toward zero, with f at its
    shortest round-trip decimal form (`repr`), the form the audit trail stores, so every
    end state can be checked by hand from its row. A leg with a
    nonzero target whose end state rounds to zero vetoes the intent; a veto leaves the
    holdings unchanged. A close ends at 0 on every leg.
    """
    if proposed.target is None:
        return fate, dict.fromkeys(held, 0)
    target = proposed.target.quantities
    if isinstance(fate, Passed):
        return fate, dict(target)
    if isinstance(fate, Vetoed):
        return fate, dict(held)
    end_state = {i: math.trunc(Fraction(repr(fate.factor)) * q) for i, q in target.items()}
    if any(target[i] != 0 and end_state[i] == 0 for i in target):
        return Vetoed(ROUNDS_TO_ZERO), dict(held)
    return fate, end_state


class DecisionPipeline:
    """Implements the Engine's `DecisionPipeline` for one strategy."""

    def __init__(
        self,
        strategy_id: str,
        strategy: Strategy,
        universe: tuple[Instrument, ...],
        portfolio_construction: PortfolioConstruction,
        risk_manager: RiskManager,
        order_management: OrderManagement,
        trace: frozenset[str],
    ) -> None:
        # Checks the strategy's trace kinds before the first step (D2 on #41).
        self._trace = TraceRecorder(strategy_id, strategy.trace_kinds, trace)
        self._strategy_id = strategy_id
        self._strategy = strategy
        self._universe = universe
        self._portfolio_construction = portfolio_construction
        self._risk_manager = risk_manager
        self._order_management = order_management
        # The session of the previous decision, whose records the feedback reports.
        self._previous: Session | None = None

    def refit(self, session: Session, data_view: DataView) -> None:
        ctx = RefitContext(
            session=session,
            universe=self._universe,
            data_view=data_view,
            trace_sink=self._trace.sink(session),
        )
        # A refit never produces intents (ADR 0005); anything returned is a strategy bug.
        returned = self._strategy.refit(ctx)  # type: ignore[func-returns-value]  # checked
        if returned is not None:
            raise DecisionPipelineError(f"refit must return None, got {returned!r}")

    def trace_records(self) -> Mapping[str, tuple[TraceSchema, Sequence[TraceRow]]]:
        """The trace records of the selected kinds, sorted by kind, each with its schema
        and its rows in emission order (ADR 0006, Trace records)."""
        return self._trace.records()

    def decide(
        self,
        session: Session,
        data_view: DataView,
        portfolio_view: PortfolioView,
        marks: Mapping[Instrument, MarkPrice],
    ) -> Sequence[Order]:
        # The intent book and the feedback come from Order management, valued with the
        # marks of step 2 (D2 on #60).
        previous, self._previous = self._previous, session
        ctx = DecisionContext(
            session=session,
            universe=self._universe,
            data_view=data_view,
            intent_book=self._order_management.intent_book(self._strategy_id, previous, marks),
            feedback=self._order_management.feedback(self._strategy_id, previous),
            trace_sink=self._trace.sink(session),
        )
        records = self._keyed(self._strategy.decide(ctx))
        if not records:
            return ()
        # Filled quantities come from Order management only (decision 2 on #59); zero
        # before an `open` (ADR 0003).
        filled = {key: self._order_management.filled_quantities(key) for key in records}
        sized = self._size(
            {k: r for k, r in records.items() if not isinstance(r, CloseIntent)},
            data_view,
            portfolio_view,
        )
        proposed = self._propose(records, sized, filled)
        # ADR 0003 processing order: closes and reducing updates first, then opens and
        # the other updates, each in emission order.
        ordered = [p for p in proposed if not p.needs_decision] + [
            p for p in proposed if p.needs_decision
        ]
        fates = self._review(ordered, data_view, portfolio_view)
        end_states: dict[IntentKey, Mapping[Instrument, int]] = {}
        record_rows: list[AuditRecordRow] = []
        leg_rows: list[AuditLegRow] = []
        by_key = {(p.strategy_id, p.intent.intent_id): p for p in proposed}
        for key, record in records.items():
            fate: Fate
            end_state: Mapping[Instrument, int]
            if key in by_key:
                fate, end_state = _settle(by_key[key], fates.get(key, Passed()), filled[key])
                end_states[key] = end_state
            else:
                result = sized[key]
                assert isinstance(result, RejectedUnsizable)  # no proposed order: rejected
                fate, end_state = result, filled[key]
            rows = self._audit(session, key, record, by_key.get(key), fate, end_state, filled[key])
            record_rows.append(rows[0])
            leg_rows.extend(rows[1])
        self._order_management.record_audit(record_rows, leg_rows)
        return self._net(session, ordered, end_states, filled)

    def _keyed(self, intents: Sequence[Intent]) -> dict[IntentKey, Intent]:
        keyed: dict[IntentKey, Intent] = {}
        for intent in intents:
            if not isinstance(intent, INTENT_TYPES):
                raise DecisionPipelineError(f"decide returned a non-intent: {intent!r}")
            if not isinstance(intent.intent_id, str) or not intent.intent_id:
                raise DecisionPipelineError(
                    f"intent ID must be a non-empty str: {intent.intent_id!r}"
                )
            if isinstance(intent, CloseIntent) and (
                not isinstance(intent.exit_reason, str) or not intent.exit_reason
            ):
                raise DecisionPipelineError(
                    f"exit reason must be a non-empty str: {intent.exit_reason!r}"
                )
            key = (self._strategy_id, intent.intent_id)
            if key in keyed:
                raise DecisionPipelineError(f"more than one record for intent {key} in a decision")
            # ADR 0005, Failures: an invalid intent is a strategy bug and fails the run.
            status = self._order_management.intent_status(key)
            if isinstance(intent, OpenIntent):
                if status is not None:
                    raise DecisionPipelineError(f"open of intent {key}, whose ID was already used")
            elif status is not IntentStatus.ACTIVE:
                state = "was never opened" if status is None else f"is {status}"
                raise DecisionPipelineError(
                    f"{intent.lifecycle} of intent {key}, which is not active: it {state}"
                )
            if not isinstance(intent, CloseIntent):
                self._check_legs(key, intent)
            keyed[key] = intent
        return keyed

    def _check_legs(self, key: IntentKey, intent: OpenIntent | UpdateIntent) -> None:
        if not intent.legs:
            raise DecisionPipelineError(f"intent {key} has no legs")
        instruments = [leg.instrument for leg in intent.legs]
        unknown = sorted(set(instruments) - set(self._universe))
        if unknown:
            raise DecisionPipelineError(f"intent {key} has legs outside the universe: {unknown}")
        if len(set(instruments)) != len(instruments):
            raise DecisionPipelineError(f"intent {key} has two legs on one instrument")
        weights = [leg.weight for leg in intent.legs]
        if not all(math.isfinite(w) for w in weights) or all(w == 0 for w in weights):
            raise DecisionPipelineError(f"intent {key} has non-finite or all-zero weights")
        if not math.isfinite(intent.strength) or intent.strength <= 0:
            raise DecisionPipelineError(f"intent {key} has strength {intent.strength!r}; need > 0")

    def _size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        if not intents:
            return {}
        sized = self._portfolio_construction.size(intents, data_view, portfolio_view)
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

    def _propose(
        self,
        records: Mapping[IntentKey, Intent],
        sized: Mapping[IntentKey, Target | RejectedUnsizable],
        filled: Mapping[IntentKey, Mapping[Instrument, int]],
    ) -> list[ProposedOrder]:
        """Proposed orders in emission order; a rejected record has none."""
        proposed = []
        for key, record in records.items():
            held = filled[key]
            if isinstance(record, CloseIntent):
                # A close passes Portfolio construction unsized: minus the filled quantity.
                quantities = {i: -q for i, q in held.items()}
                proposed.append(ProposedOrder(self._strategy_id, record, None, quantities, False))
                continue
            result = sized[key]
            if isinstance(result, RejectedUnsizable):
                continue
            # The target over the record's legs and the held legs, a dropped leg at 0.
            target = {**dict.fromkeys(held, 0), **result.quantities}
            quantities = {i: q - held.get(i, 0) for i, q in target.items()}
            # The one place where an update is classified as reducing (ADR 0003).
            reducing = isinstance(record, UpdateIntent) and _reducing(target, held)
            proposed.append(
                ProposedOrder(self._strategy_id, record, Target(target), quantities, reducing)
            )
        return proposed

    def _review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        """The Risk manager's decisions; the guard of ADR 0003 fails the run on any breach."""
        fates = self._risk_manager.review(proposed_orders, data_view, portfolio_view)
        by_key = {(p.strategy_id, p.intent.intent_id): p for p in proposed_orders}
        # Never a decision on a close or a reducing update (ADR 0003, Responsibilities).
        for key in fates:
            proposed = by_key.get(key)
            if proposed is not None and not proposed.needs_decision:
                what = "close" if proposed.target is None else "reducing update"
                raise DecisionPipelineError(
                    f"Risk manager decided on the {what} of intent {key}; ADR 0003 forbids it"
                )
        # Exactly one decision per open and non-reducing update.
        expected = {key for key, p in by_key.items() if p.needs_decision}
        if set(fates) != expected:
            raise DecisionPipelineError(
                f"Risk manager returned fates for {sorted(fates)}, expected {sorted(expected)}"
            )
        for key, fate in fates.items():
            if isinstance(fate, Scaled):
                factor = fate.factor
                # f = 1 is a pass, not a scale (D3 on #59); f = 0 would be a liquidation.
                if not isinstance(factor, float) or not 0 < factor < 1:
                    raise DecisionPipelineError(
                        f"Risk manager scaled intent {key} by {factor!r}; a scale factor "
                        "lies in (0, 1), f = 1 is Passed"
                    )
            elif not isinstance(fate, Passed | Vetoed):
                raise DecisionPipelineError(f"Risk manager returned {fate!r} for intent {key}")
            if not isinstance(fate, Passed) and (
                not isinstance(fate.reason, str) or not fate.reason
            ):
                raise DecisionPipelineError(
                    f"Risk manager returned {fate!r} for intent {key} without a reason"
                )
        return fates

    def _audit(
        self,
        session: Session,
        key: IntentKey,
        record: Intent,
        proposed: ProposedOrder | None,
        fate: Fate,
        end_state: Mapping[Instrument, int],
        held: Mapping[Instrument, int],
    ) -> tuple[AuditRecordRow, list[AuditLegRow]]:
        strategy_id, intent_id = key
        kind = {
            Passed: FateKind.PASSED,
            Scaled: FateKind.SCALED,
            Vetoed: FateKind.VETOED,
            RejectedUnsizable: FateKind.REJECTED_UNSIZABLE,
        }[type(fate)]
        record_row = AuditRecordRow(
            strategy_id=strategy_id,
            intent_id=intent_id,
            session=session,
            lifecycle=record.lifecycle,
            strength=None if isinstance(record, CloseIntent) else record.strength,
            strategy_reference=record.strategy_reference
            if isinstance(record, OpenIntent)
            else None,
            fate=kind,
            factor=fate.factor if isinstance(fate, Scaled) else None,
            reason=None if isinstance(fate, Passed) else fate.reason,
            exit_reason=record.exit_reason if isinstance(record, CloseIntent) else None,
        )
        weights = (
            {}
            if isinstance(record, CloseIntent)
            else {leg.instrument: leg.weight for leg in record.legs}
        )
        legs = [*weights, *sorted(i for i in held if i not in weights)]
        leg_rows = [
            AuditLegRow(
                strategy_id=strategy_id,
                intent_id=intent_id,
                session=session,
                instrument=instrument,
                weight=weights.get(instrument),
                # Null when rejected; 0 on every leg of a close (D6 on #59).
                target=None
                if proposed is None
                else 0
                if proposed.target is None
                else proposed.target.quantities[instrument],
                proposed_order=None if proposed is None else proposed.quantities[instrument],
                end_state=end_state.get(instrument, 0),
            )
            for instrument in legs
        ]
        return record_row, leg_rows

    def _net(
        self,
        session: Session,
        ordered: Sequence[ProposedOrder],
        end_states: Mapping[IntentKey, Mapping[Instrument, int]],
        filled: Mapping[IntentKey, Mapping[Instrument, int]],
    ) -> list[Order]:
        # Netting receives per leg the end state minus the filled quantity (ADR 0003), in
        # processing order.
        by_instrument: dict[Instrument, list[Allocation]] = {}
        for proposed in ordered:
            key = (proposed.strategy_id, proposed.intent.intent_id)
            for instrument, end_state in end_states[key].items():
                quantity = end_state - filled[key].get(instrument, 0)
                if quantity != 0:
                    by_instrument.setdefault(instrument, []).append(
                        Allocation(key[0], key[1], instrument, quantity)
                    )
        # The offsetting part is an internal cross, the net remainder an order carrying
        # its market allocations; an intent leg has at most one of each, and an
        # instrument whose allocations cancel sends no order (ADR 0003, Netting).
        orders = []
        for instrument in sorted(by_instrument):
            allocations = by_instrument[instrument]
            crossed_parts = cross_split([a.quantity for a in allocations])
            crossed = [
                replace(a, quantity=c) for a, c in zip(allocations, crossed_parts, strict=True) if c
            ]
            market = [
                replace(a, quantity=a.quantity - c)
                for a, c in zip(allocations, crossed_parts, strict=True)
                if a.quantity != c
            ]
            if crossed:
                self._order_management.record_crosses(session, instrument, crossed)
            if market:
                orders.append(self._order_management.place_order(session, instrument, market))
        return orders
