"""Risk manager interface (ADR 0003, Responsibilities)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from windtunnel.decision_pipeline.portfolio_construction import Target
from windtunnel.kernel import Instrument, ParamValue, PortfolioView
from windtunnel.strategy_interface import (
    CloseIntent,
    DataView,
    Intent,
    IntentBook,
    IntentKey,
    Passed,
    Scaled,
    Vetoed,
)


@dataclass(frozen=True, slots=True)
class ProposedOrder:
    """The proposed order of one intent (glossary: Proposed order) with its context.

    `target` covers the record's legs and the intent's legs with nonzero filled quantity,
    a dropped leg at 0; it is None for a `close`, which passes Portfolio construction
    unsized. `quantities` is per leg the target minus the intent's filled quantity (for
    a `close`, minus the filled quantity). `reducing` is the pipeline's classification of
    an `update` (ADR 0003); it is False for an `open` and a `close`.
    """

    strategy_id: str
    intent: Intent
    target: Target | None
    quantities: Mapping[Instrument, int]
    reducing: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "quantities", MappingProxyType(dict(self.quantities)))

    @property
    def needs_decision(self) -> bool:
        """True for an `open` or a non-reducing `update`: the Risk manager decides on it."""
        return not isinstance(self.intent, CloseIntent) and not self.reducing


class RiskManager(Protocol):
    """Decides whether and at most how much, per intent as a whole.

    Run constructs it as `Class(normalized params)` from the run config. `intent_books` of
    `review` holds the intent book of each strategy of the run by strategy ID, the one the
    strategy received at this decision time (ADR 0001, Step order; ADR 0005, Intent book):
    settled, before this decision's records.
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

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        """One fate per proposed order with `needs_decision`, keyed by intent.

        `intent_books` is read-only: look a book up by strategy ID
        (`intent_books[proposed.strategy_id]`).

        `proposed_orders` holds all proposed orders of the decision in ADR 0003
        processing order: closes and reducing updates first, then opens and the other
        updates, each in emission order. The pipeline fails the run if the returned keys
        differ from those with `needs_decision`.
        """
        ...
