"""Strategy protocol (ADR 0005, Shape of a strategy)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from windtunnel.kernel import Instrument, ParamValue, TraceSchema
from windtunnel.strategy_interface.decision_context import DecisionContext
from windtunnel.strategy_interface.intent import Intent
from windtunnel.strategy_interface.price_basis import PriceBasis
from windtunnel.strategy_interface.refit_context import RefitContext


class Strategy(Protocol):
    """A stateful strategy; Run builds a fresh instance per run (ADR 0005).

    Run constructs it as `Class(normalized params)` from the run config entry; the class
    validates and normalizes its own parameters, with no defaults.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        """The normalized form of `params` (ADR 0004, Canonical form; decision 2 on #62).

        Pure and idempotent, needs no instance: Run calls it on the class before the run
        config ID is computed and constructs the component from its result. No defaults;
        unknown or missing keys and invalid values raise `ValueError`. A Decimal parameter
        is accepted as a str or a `Decimal` and normalized to a `Decimal`.
        """
        ...

    @property
    def price_basis(self) -> PriceBasis:
        """The price basis the strategy requires; checked by Run."""
        ...

    @property
    def min_history(self) -> int:
        """Minimum history in sessions, computed from the parameters; checked by Run.

        The sessions the data view must hold at the first decision: those of
        `[history_start, period_start]`, both included (ADR 0005, Minimum history).
        """
        ...

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """The instruments the strategy needs in the universe, computed from the
        parameters; empty if it needs none. Checked by Run (ADR 0005, Universe and session).
        """
        ...

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        """The trace kinds the strategy writes, each with its schema, computed from the
        parameters; empty if it writes none (ADR 0005, Trace). Names match
        `[a-z][a-z0-9_]*`; the field names `session` and `intent_id` are reserved. Run
        checks the declaration before the first step and every record against it.
        """
        ...

    def refit(self, ctx: RefitContext) -> None:
        """Recompute fitted state, or keep it, on a session the refit schedule picks and
        at the first session of the period.

        Called at most once per session, before that session's `decide`, never under the
        schedule `never` (ADR 0001, Refit schedule). Required
        of every strategy; one without fitted state implements it empty and states
        `refit_schedule = "never"` (decision A on #56).
        """
        ...

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The intents of this decision; an empty sequence is valid."""
        ...
