"""Portfolio construction and Risk manager that check the intent books they receive
(ADR 0007, Test components; #113).

Both take the parameter `expected_intent_books`, required: an array of
`{session, intent_books}`, one entry per session at most, where `intent_books` is a table
strategy ID -> array of the expected book entries in book order, in the format of
`ExpectationCheckingStrategy`'s `intent_book`. On a session with an entry the component
compares the whole `intent_books` it receives, both the strategy IDs and the intent IDs,
with the expectation by `repr` (a Decimal's scale counts) and raises
`ScriptedExpectationError` with expected and actual values on a mismatch. A session
without an entry is not checked.

`size` is called only on a decision with an `open` or an `update`, `review` only on one with
records, so an expected session must be one on which the component is called; a later call
raises if an earlier expected session was never checked.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal

from tests.components.scripted_strategy import (
    ScriptedExpectationError,
    entry_params,
    expected_entry,
    parse_mapping,
    parse_sequence,
    parse_session,
)
from windtunnel.components.portfolio_construction import EqualSize
from windtunnel.decision_pipeline import ProposedOrder, Target
from windtunnel.kernel import ParamValue, PortfolioView, Session, check_param_keys, decimal_param
from windtunnel.strategy_interface import (
    DataView,
    IntentBook,
    IntentBookEntry,
    IntentKey,
    OpenIntent,
    Passed,
    RejectedUnsizable,
    Scaled,
    UpdateIntent,
    Vetoed,
)

type _Expected = dict[Session, dict[str, tuple[tuple[str, IntentBookEntry], ...]]]


def _normalize(value: ParamValue) -> tuple[ParamValue, ...]:
    """The canonical form of `expected_intent_books`, sorted by session."""
    parsed = _parse(value)
    return tuple(
        {
            "session": session,
            "intent_books": {
                sid: tuple(entry_params(e) for _, e in book) for sid, book in sorted(books.items())
            },
        }
        for session, books in sorted(parsed.items())
    )


def _parse(value: ParamValue) -> _Expected:
    expected: _Expected = {}
    for i, raw in enumerate(parse_sequence(value, "expected_intent_books")):
        where = f"expected_intent_books[{i}]"
        entry = parse_mapping(raw, where, {"session", "intent_books"})
        session = parse_session(entry["session"], f"{where}.session")
        if session in expected:
            raise ValueError(f"expected_intent_books has two entries for {session}")
        books = entry["intent_books"]
        if not isinstance(books, Mapping):
            raise ValueError(f"{where}.intent_books must be a table, got {books!r}")
        expected[session] = {}
        for sid, raw_book in books.items():
            book = parse_sequence(raw_book, f"{where}.intent_books.{sid}")
            entries = tuple(
                expected_entry(e, f"{where}.intent_books.{sid}[{j}]") for j, e in enumerate(book)
            )
            expected[session][sid] = tuple((e.intent_id, e) for e in entries)
    return expected


class _BookCheck:
    """The comparison both components share; state is per instance."""

    def __init__(self, params: Mapping[str, ParamValue], what: str) -> None:
        self._expected = _parse(params["expected_intent_books"])
        self._what = what
        self._checked: set[Session] = set()

    def check(self, session: Session, intent_books: Mapping[str, IntentBook]) -> None:
        missed = sorted(s for s in self._expected if s < session and s not in self._checked)
        if missed:
            raise ScriptedExpectationError(
                f"{self._what} on {session}: never called on expected session {missed[0]}"
            )
        expected = self._expected.get(session)
        if expected is None:
            return
        self._checked.add(session)
        actual = {sid: tuple(book.items()) for sid, book in intent_books.items()}
        if repr(expected) != repr(actual):
            raise ScriptedExpectationError(
                f"{self._what} on {session}: intent books mismatch:\n"
                f"expected {expected!r}\nactual   {actual!r}"
            )


class BookCheckingSize:
    """`EqualSize(gross_notional)` that checks the intent books it receives.

    Parameters: `gross_notional` and `expected_intent_books`, both required.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, {"gross_notional", "expected_intent_books"})
        gross = decimal_param(params["gross_notional"], "gross_notional")
        if gross <= 0:
            raise ValueError(f"gross_notional must be positive, got {gross!r}")
        return {
            "gross_notional": gross,
            "expected_intent_books": _normalize(params["expected_intent_books"]),
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        gross = normalized["gross_notional"]
        assert isinstance(gross, Decimal)
        self._sizer = EqualSize({"gross_notional": gross})
        self._check = _BookCheck(normalized, "size")

    def size(
        self,
        intents: Mapping[IntentKey, OpenIntent | UpdateIntent],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Target | RejectedUnsizable]:
        self._check.check(data_view.sessions[-1], intent_books)
        return self._sizer.size(intents, data_view, portfolio_view, intent_books)


class BookCheckingRiskManager:
    """Passes every proposed order that needs a decision and checks the intent books.

    Parameter `expected_intent_books`, required.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, {"expected_intent_books"})
        return {"expected_intent_books": _normalize(params["expected_intent_books"])}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._check = _BookCheck(self.normalize_params(params), "review")

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        self._check.check(data_view.sessions[-1], intent_books)
        return {
            (p.strategy_id, p.intent.intent_id): Passed()
            for p in proposed_orders
            if p.needs_decision
        }
