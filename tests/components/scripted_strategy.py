"""The Scripted strategy (glossary: Scripted strategy; ADR 0007, Test components).

Stage 1 subset (#53): `open` records only; expectations on feedback and intent book are
#60.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime

from windtunnel.kernel import Instrument, ParamValue, Session
from windtunnel.strategy_interface import (
    DecisionContext,
    Intent,
    Leg,
    Lifecycle,
    PriceBasis,
    RefitContext,
)


def _mapping(value: ParamValue, where: str, keys: set[str]) -> Mapping[str, ParamValue]:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise ValueError(f"{where} must be a table with exactly {sorted(keys)}, got {value!r}")
    return value


def _sequence(value: ParamValue, where: str) -> tuple[ParamValue, ...]:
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


def _session(value: ParamValue, where: str) -> Session:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError(f"{where} must be a date, got {value!r}")
    return Session(value)


def _intent(entry: Mapping[str, ParamValue], where: str) -> Intent:
    legs = tuple(
        Leg(
            instrument=Instrument(_string(leg["instrument"], f"{where}.legs[{i}].instrument")),
            weight=_number(leg["weight"], f"{where}.legs[{i}].weight"),
        )
        for i, raw in enumerate(_sequence(entry["legs"], f"{where}.legs"))
        for leg in [_mapping(raw, f"{where}.legs[{i}]", {"instrument", "weight"})]
    )
    reference = entry["strategy_reference"]
    return Intent(
        intent_id=_string(entry["intent_id"], f"{where}.intent_id"),
        lifecycle=Lifecycle(_string(entry["lifecycle"], f"{where}.lifecycle")),
        legs=legs,
        strength=_number(entry["strength"], f"{where}.strength"),
        strategy_reference=None if reference == "" else _string(reference, where),
    )


class ScriptedStrategy:
    """Emits intents from a per-session schedule in its parameters; ignores its data view.

    Parameters, required:

    - `min_history`: int, the minimum history it declares;
    - `schedule`: array of tables `{session, intents}`, one per session at most, where
      each intent is `{intent_id, lifecycle, legs, strength, strategy_reference}`,
      `legs` an array of `{instrument, weight}` and `strategy_reference` "" for none.

    Optional:

    - `expected_refit_sessions`: array of distinct dates, the sessions on which `refit`
      must be called. A refit on another session, a refit whose data view does not end at
      its session, or a `decide` at t with an expected refit session at or before t not
      yet refitted raises `ScriptedExpectationError`, naming expected and actual sessions.
      The last check also catches a refit called after its session's `decide`. Without
      the parameter, `refit` checks nothing.

    The price basis is `split_adjusted`, the only one a snapshot has today. Intents are
    emitted as scheduled, valid or not, so tests can drive the pipeline's checks.
    """

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        required, optional = {"min_history", "schedule"}, {"expected_refit_sessions"}
        if not required <= set(params) <= required | optional:
            raise ValueError(
                "ScriptedStrategy takes min_history and schedule, optionally "
                f"expected_refit_sessions, got {sorted(params)}"
            )
        min_history = params["min_history"]
        if isinstance(min_history, bool) or not isinstance(min_history, int) or min_history < 0:
            raise ValueError(f"min_history must be a non-negative int, got {min_history!r}")
        self._min_history = min_history
        self._schedule: dict[Session, tuple[Intent, ...]] = {}
        for i, raw in enumerate(_sequence(params["schedule"], "schedule")):
            entry = _mapping(raw, f"schedule[{i}]", {"session", "intents"})
            session = _session(entry["session"], f"schedule[{i}].session")
            if session in self._schedule:
                raise ValueError(f"schedule has two entries for {session}")
            intents = _sequence(entry["intents"], f"schedule[{i}].intents")
            keys = {"intent_id", "lifecycle", "legs", "strength", "strategy_reference"}
            self._schedule[session] = tuple(
                _intent(_mapping(x, f"schedule[{i}].intents[{j}]", keys), f"schedule[{i}][{j}]")
                for j, x in enumerate(intents)
            )
        self._expected_refits: tuple[Session, ...] | None = None
        if "expected_refit_sessions" in params:
            raw_refits = _sequence(params["expected_refit_sessions"], "expected_refit_sessions")
            refits = tuple(
                _session(r, f"expected_refit_sessions[{i}]") for i, r in enumerate(raw_refits)
            )
            if len(set(refits)) != len(refits):
                raise ValueError(f"expected_refit_sessions has duplicates: {refits}")
            self._expected_refits = tuple(sorted(refits))
        self._actual_refits: list[Session] = []

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return self._min_history

    def refit(self, ctx: RefitContext) -> None:
        self._actual_refits.append(ctx.session)
        if self._expected_refits is None:
            return
        if ctx.session not in self._expected_refits:
            self._mismatch(f"unexpected refit on {ctx.session}")
        last = ctx.data_view.sessions[-1] if ctx.data_view.sessions else None
        if last != ctx.session:
            raise ScriptedExpectationError(
                f"refit on {ctx.session} got a data view ending at {last}, expected {ctx.session}"
            )

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        if self._expected_refits is not None:
            missed = [
                str(s)
                for s in self._expected_refits
                if s <= ctx.session and s not in self._actual_refits
            ]
            if missed:
                self._mismatch(f"no refit on {missed} before decide on {ctx.session}")
        return self._schedule.get(ctx.session, ())

    def _mismatch(self, what: str) -> None:
        expected = [str(s) for s in self._expected_refits or ()]
        actual = [str(s) for s in self._actual_refits]
        raise ScriptedExpectationError(
            f"{what}: expected refit sessions {expected}, actual {actual}"
        )
