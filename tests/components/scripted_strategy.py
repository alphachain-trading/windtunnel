"""The Scripted strategy (glossary: Scripted strategy; ADR 0007, Test components).

Records of all three lifecycles (#59); `ExpectationCheckingStrategy` checks feedback and
intent book (#60), `RefitCheckingStrategy` the refit sessions.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import ClassVar, Final

from windtunnel.kernel import (
    AllocationKind,
    ExpiryReason,
    Instrument,
    ParamValue,
    Session,
    TraceFieldType,
    TraceSchema,
    decimal_param,
    int_param,
)
from windtunnel.strategy_interface import (
    AllocationFeedback,
    CloseIntent,
    DecisionContext,
    Expired,
    Fate,
    Filled,
    Intent,
    IntentBookEntry,
    IntentBookLeg,
    IntentPnl,
    IntentStatus,
    Leg,
    Lifecycle,
    OpenIntent,
    Passed,
    PriceBasis,
    RecordFeedback,
    RefitContext,
    RejectedUnsizable,
    Scaled,
    UpdateIntent,
    Vetoed,
)

# The keys of an intent table per lifecycle: exactly the fields of its record type, except
# a close's exit reason, which is always `EXIT_REASON` (D13 on #220).
INTENT_KEYS: dict[Lifecycle, set[str]] = {
    Lifecycle.OPEN: {"intent_id", "lifecycle", "legs", "strength", "strategy_reference"},
    Lifecycle.UPDATE: {"intent_id", "lifecycle", "legs", "strength"},
    Lifecycle.CLOSE: {"intent_id", "lifecycle"},
}

# The fixed exit reason of every close the Scripted strategy sends.
EXIT_REASON: Final = "scripted"


def parse_mapping(value: ParamValue, where: str, keys: set[str]) -> Mapping[str, ParamValue]:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise ValueError(f"{where} must be a table with exactly {sorted(keys)}, got {value!r}")
    return value


def parse_sequence(value: ParamValue, where: str) -> tuple[ParamValue, ...]:
    if not isinstance(value, tuple):
        raise ValueError(f"{where} must be an array, got {value!r}")
    return value


def _number(value: ParamValue, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{where} must be a number, got {value!r}")
    return float(value)


def _string(value: ParamValue, where: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{where} must be a string, got {value!r}")
    return value


class ScriptedExpectationError(AssertionError):
    """The run did not call the Scripted strategy as its parameters expect."""


def parse_session(value: ParamValue, where: str) -> Session:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f"{where} must be a date, got {value!r}")
    return Session(value)


def _intent(raw: ParamValue, where: str) -> Intent:
    if not isinstance(raw, Mapping) or "lifecycle" not in raw:
        raise ValueError(f"{where} must be a table with a lifecycle, got {raw!r}")
    try:
        lifecycle = Lifecycle(_string(raw["lifecycle"], f"{where}.lifecycle"))
    except ValueError:
        raise ValueError(f"{where}.lifecycle is not a lifecycle: {raw['lifecycle']!r}") from None
    entry = parse_mapping(raw, where, INTENT_KEYS[lifecycle])
    intent_id = _string(entry["intent_id"], f"{where}.intent_id")
    if lifecycle is Lifecycle.CLOSE:
        return CloseIntent(intent_id, EXIT_REASON)
    legs = tuple(
        Leg(
            instrument=Instrument(_string(leg["instrument"], f"{where}.legs[{i}].instrument")),
            weight=_number(leg["weight"], f"{where}.legs[{i}].weight"),
        )
        for i, raw in enumerate(parse_sequence(entry["legs"], f"{where}.legs"))
        for leg in [parse_mapping(raw, f"{where}.legs[{i}]", {"instrument", "weight"})]
    )
    strength = _number(entry["strength"], f"{where}.strength")
    if lifecycle is Lifecycle.UPDATE:
        return UpdateIntent(intent_id, legs, strength)
    reference = entry["strategy_reference"]
    return OpenIntent(
        intent_id, legs, strength, None if reference == "" else _string(reference, where)
    )


class ScriptedStrategy:
    """Emits intents from a per-session schedule in its parameters; ignores its data view.

    Parameters, all required:

    - `min_history`: int, the minimum history it declares;
    - `schedule`: array of tables `{session, intents}`, one per session at most, where
      each intent has exactly the keys of its lifecycle: `open` takes `{intent_id,
      lifecycle, legs, strength, strategy_reference}`, `update` `{intent_id, lifecycle,
      legs, strength}` and `close` `{intent_id, lifecycle}`; `legs` is an array of
      `{instrument, weight}` and `strategy_reference` "" for none. Every `close` states
      the fixed exit reason `"scripted"`; tests of invalid exit reasons use a strategy of
      their own (D13 on #220).

    Normalization sorts the schedule by session and writes weights and strengths as
    floats. The price basis is `split_adjusted`, the only one a snapshot has today.
    Intents are emitted as scheduled, valid or not, so tests can drive the pipeline's
    checks. Its `refit` checks nothing; `RefitCheckingStrategy` does. It declares one
    trace kind, `decision`, with the field `intents` (`int`), and every `decide` writes
    one record of it: the number of intents it emits (D6 on #41).
    """

    KEYS: ClassVar[frozenset[str]] = frozenset({"min_history", "schedule"})

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != cls.KEYS:
            raise ValueError(
                f"{cls.__name__} takes exactly {sorted(cls.KEYS)}, got {sorted(params)}"
            )
        min_history, schedule = _parse(params)
        return {
            "min_history": min_history,
            "schedule": tuple(
                {"session": session, "intents": tuple(_intent_params(i) for i in intents)}
                for session, intents in sorted(schedule.items())
            ),
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        self._min_history, self._schedule = _parse(self.normalize_params(params))

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return self._min_history

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        """None: the schedule may name any instrument, so tests can drive the pipeline's checks."""
        return frozenset()

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        return {"decision": {"intents": TraceFieldType.INT}}

    def refit(self, ctx: RefitContext) -> None:
        """Nothing to refit."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        intents = self._schedule.get(ctx.session, ())
        ctx.trace_sink.record("decision", {"intents": len(intents)})
        return intents


def _parse(
    params: Mapping[str, ParamValue],
) -> tuple[int, dict[Session, tuple[Intent, ...]]]:
    min_history = int_param(params["min_history"], "min_history")
    if min_history < 0:
        raise ValueError(f"min_history must be >= 0, got {min_history!r}")
    schedule: dict[Session, tuple[Intent, ...]] = {}
    for i, raw in enumerate(parse_sequence(params["schedule"], "schedule")):
        entry = parse_mapping(raw, f"schedule[{i}]", {"session", "intents"})
        session = parse_session(entry["session"], f"schedule[{i}].session")
        if session in schedule:
            raise ValueError(f"schedule has two entries for {session}")
        intents = parse_sequence(entry["intents"], f"schedule[{i}].intents")
        schedule[session] = tuple(
            _intent(x, f"schedule[{i}].intents[{j}]") for j, x in enumerate(intents)
        )
    return min_history, schedule


def _intent_params(intent: Intent) -> Mapping[str, ParamValue]:
    params: dict[str, ParamValue] = {
        "intent_id": intent.intent_id,
        "lifecycle": str(intent.lifecycle),
    }
    if isinstance(intent, CloseIntent):
        return params
    params["legs"] = tuple(
        {"instrument": str(leg.instrument), "weight": float(leg.weight)} for leg in intent.legs
    )
    params["strength"] = float(intent.strength)
    if isinstance(intent, OpenIntent):
        params["strategy_reference"] = intent.strategy_reference or ""
    return params


def _refit_sessions(value: ParamValue) -> tuple[Session, ...]:
    raw = parse_sequence(value, "expected_refit_sessions")
    refits = tuple(parse_session(r, f"expected_refit_sessions[{i}]") for i, r in enumerate(raw))
    if len(set(refits)) != len(refits):
        raise ValueError(f"expected_refit_sessions has duplicates: {refits}")
    return tuple(sorted(refits))


class RefitCheckingStrategy(ScriptedStrategy):
    """`ScriptedStrategy` that checks the sessions on which `refit` is called.

    Parameters: those of `ScriptedStrategy` plus `expected_refit_sessions`, required: an
    array of distinct dates, the sessions on which `refit` must be called (sorted by
    normalization). A refit on another session, a second refit on the same session, a
    refit whose data view does not end at its session, or a `decide` at t with an
    expected refit session at or before t not yet refitted raises
    `ScriptedExpectationError`, naming expected and actual sessions.
    The last check also catches a refit called after its session's `decide`.
    """

    KEYS: ClassVar[frozenset[str]] = ScriptedStrategy.KEYS | {"expected_refit_sessions"}

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != cls.KEYS:
            raise ValueError(
                f"{cls.__name__} takes exactly {sorted(cls.KEYS)}, got {sorted(params)}"
            )
        scripted = {k: v for k, v in params.items() if k != "expected_refit_sessions"}
        return {
            **ScriptedStrategy.normalize_params(scripted),
            "expected_refit_sessions": _refit_sessions(params["expected_refit_sessions"]),
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        self._min_history, self._schedule = _parse(normalized)
        self._expected_refits = _refit_sessions(normalized["expected_refit_sessions"])
        self._actual_refits: list[Session] = []

    def refit(self, ctx: RefitContext) -> None:
        second = ctx.session in self._actual_refits
        self._actual_refits.append(ctx.session)
        if second:
            self._mismatch(f"second refit on {ctx.session}")
        if ctx.session not in self._expected_refits:
            self._mismatch(f"unexpected refit on {ctx.session}")
        last = ctx.data_view.sessions[-1] if ctx.data_view.sessions else None
        if last != ctx.session:
            raise ScriptedExpectationError(
                f"refit on {ctx.session} got a data view ending at {last}, expected {ctx.session}"
            )

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        missed = [
            str(s)
            for s in self._expected_refits
            if s <= ctx.session and s not in self._actual_refits
        ]
        if missed:
            self._mismatch(f"no refit on {missed} before decide on {ctx.session}")
        return super().decide(ctx)

    def _mismatch(self, what: str) -> None:
        expected = [str(s) for s in self._expected_refits]
        actual = [str(s) for s in self._actual_refits]
        raise ScriptedExpectationError(
            f"{what}: expected refit sessions {expected}, actual {actual}"
        )


# --- ExpectationCheckingStrategy (#60) ------------------------------------------------

_FATE_KEYS: dict[str, set[str]] = {
    "passed": set(),
    "scaled": {"factor", "reason"},
    "vetoed": {"reason"},
    "rejected_unsizable": {"reason"},
}
_RECORD_KEYS = {"intent_id", "lifecycle", "fate", "allocations"}
_OUTCOME_KEYS: dict[str, set[str]] = {
    "filled": {"outcome", "instrument", "kind", "quantity", "price", "commission_share"},
    "expired": {"outcome", "instrument", "kind", "quantity", "reason"},
}
_ENTRY_KEYS = {
    "intent_id",
    "strategy_reference",
    "status",
    "open_session",
    "strength",
    "legs",
    "intent_pnl",
    "stale",
}
_LEG_KEYS = {
    "instrument",
    "weight",
    "filled_quantity",
    "average_entry_price",
    "realized_pnl",
    "commission",
}

# The expected feedback and intent book entries (in book order) of one session.
type _Expectation = tuple[tuple[RecordFeedback, ...], tuple[IntentBookEntry, ...]]


def _choice(value: ParamValue, where: str, choices: Mapping[str, set[str]]) -> str:
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{where} must be one of {sorted(choices)}, got {value!r}")
    return value


def _tagged(raw: ParamValue, where: str, tag: str) -> ParamValue:
    if not isinstance(raw, Mapping) or tag not in raw:
        raise ValueError(f"{where} must be a table with {tag!r}, got {raw!r}")
    return raw[tag]


def _expected_fate(kind: str, entry: Mapping[str, ParamValue], where: str) -> Fate:
    if kind == "passed":
        return Passed()
    reason = _string(entry["reason"], f"{where}.reason")
    if kind == "scaled":
        return Scaled(_number(entry["factor"], f"{where}.factor"), reason)
    return Vetoed(reason) if kind == "vetoed" else RejectedUnsizable(reason)


def _expected_outcome(raw: ParamValue, where: str) -> AllocationFeedback:
    outcome = _choice(_tagged(raw, where, "outcome"), f"{where}.outcome", _OUTCOME_KEYS)
    entry = parse_mapping(raw, where, _OUTCOME_KEYS[outcome])
    instrument = Instrument(_string(entry["instrument"], f"{where}.instrument"))
    try:
        kind = AllocationKind(_string(entry["kind"], f"{where}.kind"))
    except ValueError:
        raise ValueError(f"{where}.kind is not an allocation kind: {entry['kind']!r}") from None
    quantity = int_param(entry["quantity"], f"{where}.quantity")
    if outcome == "filled":
        return Filled(
            instrument,
            kind,
            quantity,
            decimal_param(entry["price"], f"{where}.price"),
            decimal_param(entry["commission_share"], f"{where}.commission_share"),
        )
    try:
        reason = ExpiryReason(_string(entry["reason"], f"{where}.reason"))
    except ValueError:
        raise ValueError(f"{where}.reason is not an expiry reason: {entry['reason']!r}") from None
    return Expired(instrument, kind, quantity, reason)


def _expected_record(raw: ParamValue, where: str) -> RecordFeedback:
    kind = _choice(_tagged(raw, where, "fate"), f"{where}.fate", _FATE_KEYS)
    entry = parse_mapping(raw, where, _RECORD_KEYS | _FATE_KEYS[kind])
    try:
        lifecycle = Lifecycle(_string(entry["lifecycle"], f"{where}.lifecycle"))
    except ValueError:
        raise ValueError(f"{where}.lifecycle is not a lifecycle: {entry['lifecycle']!r}") from None
    allocations = parse_sequence(entry["allocations"], f"{where}.allocations")
    return RecordFeedback(
        _string(entry["intent_id"], f"{where}.intent_id"),
        lifecycle,
        _expected_fate(kind, entry, where),
        tuple(_expected_outcome(a, f"{where}.allocations[{i}]") for i, a in enumerate(allocations)),
    )


def _optional_number(value: ParamValue, where: str) -> float | None:
    return None if value == "" else _number(value, where)


def _expected_leg(raw: ParamValue, where: str) -> IntentBookLeg:
    entry = parse_mapping(raw, where, _LEG_KEYS)
    average = entry["average_entry_price"]
    return IntentBookLeg(
        instrument=Instrument(_string(entry["instrument"], f"{where}.instrument")),
        weight=_optional_number(entry["weight"], f"{where}.weight"),
        filled_quantity=int_param(entry["filled_quantity"], f"{where}.filled_quantity"),
        average_entry_price=None
        if average == ""
        else decimal_param(average, f"{where}.average_entry_price"),
        realized_pnl=decimal_param(entry["realized_pnl"], f"{where}.realized_pnl"),
        commission=decimal_param(entry["commission"], f"{where}.commission"),
    )


def expected_entry(raw: ParamValue, where: str) -> IntentBookEntry:
    entry = parse_mapping(raw, where, _ENTRY_KEYS)
    try:
        status = IntentStatus(_string(entry["status"], f"{where}.status"))
    except ValueError:
        raise ValueError(f"{where}.status is not an intent status: {entry['status']!r}") from None
    stale = entry["stale"]
    if not isinstance(stale, bool):
        raise ValueError(f"{where}.stale must be a bool, got {stale!r}")
    reference = entry["strategy_reference"]
    legs = parse_sequence(entry["legs"], f"{where}.legs")
    return IntentBookEntry(
        intent_id=_string(entry["intent_id"], f"{where}.intent_id"),
        strategy_reference=None
        if reference == ""
        else _string(reference, f"{where}.strategy_reference"),
        status=status,
        open_session=parse_session(entry["open_session"], f"{where}.open_session"),
        strength=_optional_number(entry["strength"], f"{where}.strength"),
        legs=tuple(_expected_leg(x, f"{where}.legs[{i}]") for i, x in enumerate(legs)),
        intent_pnl=IntentPnl(decimal_param(entry["intent_pnl"], f"{where}.intent_pnl"), stale),
    )


def _expectations(value: ParamValue) -> dict[Session, _Expectation]:
    expectations: dict[Session, _Expectation] = {}
    for i, raw in enumerate(parse_sequence(value, "expectations")):
        where = f"expectations[{i}]"
        entry = parse_mapping(raw, where, {"session", "feedback", "intent_book"})
        session = parse_session(entry["session"], f"{where}.session")
        if session in expectations:
            raise ValueError(f"expectations has two entries for {session}")
        feedback = parse_sequence(entry["feedback"], f"{where}.feedback")
        book = parse_sequence(entry["intent_book"], f"{where}.intent_book")
        expectations[session] = (
            tuple(_expected_record(r, f"{where}.feedback[{j}]") for j, r in enumerate(feedback)),
            tuple(expected_entry(e, f"{where}.intent_book[{j}]") for j, e in enumerate(book)),
        )
    return expectations


def _optional(value: float | str | None) -> ParamValue:
    return "" if value is None else value


def _record_params(record: RecordFeedback) -> Mapping[str, ParamValue]:
    fate = record.fate
    params: dict[str, ParamValue] = {
        "intent_id": record.intent_id,
        "lifecycle": str(record.lifecycle),
        "fate": {
            Passed: "passed",
            Scaled: "scaled",
            Vetoed: "vetoed",
            RejectedUnsizable: "rejected_unsizable",
        }[type(fate)],
        "allocations": tuple(_outcome_params(a) for a in record.allocations),
    }
    if isinstance(fate, Scaled):
        params["factor"] = fate.factor
    if not isinstance(fate, Passed):
        params["reason"] = fate.reason
    return params


def _outcome_params(outcome: AllocationFeedback) -> Mapping[str, ParamValue]:
    params: dict[str, ParamValue] = {
        "instrument": str(outcome.instrument),
        "kind": str(outcome.kind),
        "quantity": outcome.quantity,
    }
    if isinstance(outcome, Filled):
        return params | {
            "outcome": "filled",
            "price": outcome.price,
            "commission_share": outcome.commission_share,
        }
    return params | {"outcome": "expired", "reason": str(outcome.reason)}


def entry_params(entry: IntentBookEntry) -> Mapping[str, ParamValue]:
    return {
        "intent_id": entry.intent_id,
        "strategy_reference": _optional(entry.strategy_reference),
        "status": str(entry.status),
        "open_session": entry.open_session,
        "strength": _optional(entry.strength),
        "legs": tuple(
            {
                "instrument": str(leg.instrument),
                "weight": _optional(leg.weight),
                "filled_quantity": leg.filled_quantity,
                "average_entry_price": ""
                if leg.average_entry_price is None
                else leg.average_entry_price,
                "realized_pnl": leg.realized_pnl,
                "commission": leg.commission,
            }
            for leg in entry.legs
        ),
        "intent_pnl": entry.intent_pnl.amount,
        "stale": entry.intent_pnl.stale,
    }


class ExpectationCheckingStrategy(ScriptedStrategy):
    """`ScriptedStrategy` that checks its feedback and intent book per session.

    Parameters: those of `ScriptedStrategy` plus `expectations`, required (D14 on #60):
    an array of `{session, feedback, intent_book}`, one per session at most.

    - `feedback`: the expected records of the previous decision in emission order, each
      `{intent_id, lifecycle, fate, allocations}` plus `factor` and `reason` for
      `scaled`, `reason` for `vetoed` and `rejected_unsizable`; each allocation
      `{outcome = "filled", instrument, kind, quantity, price, commission_share}` or
      `{outcome = "expired", instrument, kind, quantity, reason}`.
    - `intent_book`: the expected entries in book order, each `{intent_id,
      strategy_reference, status, open_session, strength, legs, intent_pnl, stale}`,
      each leg `{instrument, weight, filled_quantity, average_entry_price, realized_pnl,
      commission}`; "" stands for none.

    Decimals are written as strings. On a session with an entry, `decide` compares the
    whole feedback and the whole intent book by `repr`, so a Decimal must match its scale
    too, and raises `ScriptedExpectationError` with expected and actual values.
    Sessions without an entry are not checked.
    """

    KEYS: ClassVar[frozenset[str]] = ScriptedStrategy.KEYS | {"expectations"}

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != cls.KEYS:
            raise ValueError(
                f"{cls.__name__} takes exactly {sorted(cls.KEYS)}, got {sorted(params)}"
            )
        scripted = {k: v for k, v in params.items() if k != "expectations"}
        expectations = _expectations(params["expectations"])
        return {
            **ScriptedStrategy.normalize_params(scripted),
            "expectations": tuple(
                {
                    "session": session,
                    "feedback": tuple(_record_params(r) for r in feedback),
                    "intent_book": tuple(entry_params(e) for e in book),
                }
                for session, (feedback, book) in sorted(expectations.items())
            ),
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        self._min_history, self._schedule = _parse(normalized)
        self._expectations = _expectations(normalized["expectations"])

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        expected = self._expectations.get(ctx.session)
        if expected is not None:
            feedback, book = expected
            self._check(ctx.session, "feedback", feedback, ctx.feedback)
            self._check(ctx.session, "intent book", book, tuple(ctx.intent_book.values()))
        return super().decide(ctx)

    @staticmethod
    def _check(session: Session, what: str, expected: object, actual: object) -> None:
        if repr(expected) != repr(actual):
            raise ScriptedExpectationError(
                f"decide on {session}: {what} mismatch:\nexpected {expected!r}\nactual   {actual!r}"
            )
