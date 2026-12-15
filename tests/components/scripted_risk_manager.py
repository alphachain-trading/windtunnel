"""The Scripted risk manager (glossary: Scripted risk manager; ADR 0007, Test components).

It returns fates from a schedule in its parameters, so tests can drive the Risk
manager's paths and the pipeline's guard through Run (#59).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import ClassVar, Final

from tests.components.scripted_strategy import ScriptedExpectationError
from windtunnel.decision_pipeline import ProposedOrder
from windtunnel.kernel import ParamValue, PortfolioView, Session
from windtunnel.strategy_interface import DataView, IntentBook, IntentKey, Passed, Scaled, Vetoed

# The keys of a schedule entry per fate: exactly the fields that fate needs.
_COMMON: Final = frozenset({"session", "strategy_id", "intent_id", "fate"})
ENTRY_KEYS: Final[Mapping[str, frozenset[str]]] = {
    "passed": _COMMON,
    "scaled": _COMMON | {"factor", "reason"},
    "vetoed": _COMMON | {"reason"},
}

type _Key = tuple[Session, str, str]


def _session(value: ParamValue, where: str) -> Session:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f"{where} must be a date, got {value!r}")
    return Session(value)


def _string(value: ParamValue, where: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{where} must be a string, got {value!r}")
    return value


def _sequence(value: ParamValue, where: str) -> tuple[ParamValue, ...]:
    if not isinstance(value, tuple):
        raise ValueError(f"{where} must be an array, got {value!r}")
    return value


def _fate(entry: Mapping[str, ParamValue], where: str) -> Passed | Scaled | Vetoed:
    kind = entry["fate"]
    if kind == "passed":
        return Passed()
    reason = _string(entry["reason"], f"{where}.reason")
    if kind == "vetoed":
        return Vetoed(reason)
    factor = entry["factor"]
    if isinstance(factor, bool) or not isinstance(factor, int | float):
        raise ValueError(f"{where}.factor must be a number, got {factor!r}")
    # The range is not checked, so tests can drive the pipeline's guard.
    return Scaled(float(factor), reason)


def _parse(params: Mapping[str, ParamValue]) -> dict[_Key, Passed | Scaled | Vetoed]:
    schedule: dict[_Key, Passed | Scaled | Vetoed] = {}
    for i, raw in enumerate(_sequence(params["schedule"], "schedule")):
        where = f"schedule[{i}]"
        if not isinstance(raw, Mapping) or raw.get("fate") not in ENTRY_KEYS:
            raise ValueError(f"{where} must be a table with a fate in {sorted(ENTRY_KEYS)}")
        keys = ENTRY_KEYS[str(raw["fate"])]
        if set(raw) != keys:
            raise ValueError(f"{where} must have exactly {sorted(keys)}, got {sorted(raw)}")
        key = (
            _session(raw["session"], f"{where}.session"),
            _string(raw["strategy_id"], f"{where}.strategy_id"),
            _string(raw["intent_id"], f"{where}.intent_id"),
        )
        if key in schedule:
            raise ValueError(f"schedule has two entries for {key}")
        schedule[key] = _fate(raw, where)
    return schedule


def _entry_params(key: _Key, fate: Passed | Scaled | Vetoed) -> Mapping[str, ParamValue]:
    session, strategy_id, intent_id = key
    entry: dict[str, ParamValue] = {
        "session": session,
        "strategy_id": strategy_id,
        "intent_id": intent_id,
    }
    if isinstance(fate, Passed):
        return {**entry, "fate": "passed"}
    if isinstance(fate, Vetoed):
        return {**entry, "fate": "vetoed", "reason": fate.reason}
    return {**entry, "fate": "scaled", "factor": fate.factor, "reason": fate.reason}


class ScriptedRiskManager:
    """Returns fates from a per-(session, strategy ID, intent ID) schedule in its parameters.

    Parameter `schedule`, required: an array of tables, each with exactly the keys of its
    fate: `{session, strategy_id, intent_id, fate}` with `fate` "passed", plus
    `{factor, reason}` for "scaled" and `{reason}` for "vetoed". Normalization sorts it
    and writes factors as floats; factors are not range-checked.

    In `review`, at the session of the data view's last session: a scheduled proposed
    order gets its scheduled fate, whatever its lifecycle (so tests can drive the guard);
    an unscheduled one that needs a decision is `Passed`; any other gets nothing. A
    scheduled entry of the session that matches no proposed order raises
    `ScriptedExpectationError`. A session without records is never reviewed, so its
    entries are not checked.
    """

    KEYS: ClassVar[frozenset[str]] = frozenset({"schedule"})

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != cls.KEYS:
            raise ValueError(
                f"{cls.__name__} takes exactly {sorted(cls.KEYS)}, got {sorted(params)}"
            )
        schedule = _parse(params)
        return {"schedule": tuple(_entry_params(k, schedule[k]) for k in sorted(schedule))}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._schedule = _parse(self.normalize_params(params))

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        session = data_view.sessions[-1]
        fates: dict[IntentKey, Passed | Scaled | Vetoed] = {}
        for proposed in proposed_orders:
            key = (proposed.strategy_id, proposed.intent.intent_id)
            scheduled = self._schedule.get((session, *key))
            if scheduled is not None:
                fates[key] = scheduled
            elif proposed.needs_decision:
                fates[key] = Passed()
        unmatched = sorted(
            (s, sid, iid)
            for s, sid, iid in self._schedule
            if s == session and (sid, iid) not in fates
        )
        if unmatched:
            raise ScriptedExpectationError(
                f"scheduled fates on {session} match no proposed order: {unmatched}; "
                f"proposed: {[(p.strategy_id, p.intent.intent_id) for p in proposed_orders]}"
            )
        return fates


class OrderCheckingRiskManager(ScriptedRiskManager):
    """`ScriptedRiskManager` that checks the processing order it is given (ADR 0003).

    Parameters: those of `ScriptedRiskManager` plus `expected_review_orders`, required:
    an array of `{session, intent_ids}`, the intent IDs of the proposed orders in the
    order `review` must receive them on that session. A mismatch, or a review on a
    session without an entry, raises `ScriptedExpectationError` with both orders.
    """

    KEYS: ClassVar[frozenset[str]] = ScriptedRiskManager.KEYS | {"expected_review_orders"}

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != cls.KEYS:
            raise ValueError(
                f"{cls.__name__} takes exactly {sorted(cls.KEYS)}, got {sorted(params)}"
            )
        expected = _expected(params["expected_review_orders"])
        return {
            **ScriptedRiskManager.normalize_params({"schedule": params["schedule"]}),
            "expected_review_orders": tuple(
                {"session": s, "intent_ids": ids} for s, ids in sorted(expected.items())
            ),
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        self._schedule = _parse(normalized)
        self._expected = _expected(normalized["expected_review_orders"])

    def review(
        self,
        proposed_orders: Sequence[ProposedOrder],
        data_view: DataView,
        portfolio_view: PortfolioView,
        intent_books: Mapping[str, IntentBook],
    ) -> Mapping[IntentKey, Passed | Scaled | Vetoed]:
        session = data_view.sessions[-1]
        actual = tuple(p.intent.intent_id for p in proposed_orders)
        if self._expected.get(session) != actual:
            raise ScriptedExpectationError(
                f"review on {session}: expected order {self._expected.get(session)}, "
                f"actual {actual}"
            )
        return super().review(proposed_orders, data_view, portfolio_view, intent_books)


def _expected(value: ParamValue) -> dict[Session, tuple[str, ...]]:
    expected: dict[Session, tuple[str, ...]] = {}
    for i, raw in enumerate(_sequence(value, "expected_review_orders")):
        where = f"expected_review_orders[{i}]"
        if not isinstance(raw, Mapping) or set(raw) != {"session", "intent_ids"}:
            raise ValueError(f"{where} must be a table with exactly ['intent_ids', 'session']")
        session = _session(raw["session"], f"{where}.session")
        if session in expected:
            raise ValueError(f"expected_review_orders has two entries for {session}")
        expected[session] = tuple(
            _string(x, f"{where}.intent_ids[{j}]")
            for j, x in enumerate(_sequence(raw["intent_ids"], f"{where}.intent_ids"))
        )
    return expected
