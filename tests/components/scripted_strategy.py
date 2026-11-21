"""The Scripted strategy (glossary: Scripted strategy; ADR 0007, Test components).

Stage 1 subset (#53): `open` records only; expectations on feedback and intent book are
#60.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import ClassVar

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

    Parameters, all required:

    - `min_history`: int, the minimum history it declares;
    - `schedule`: array of tables `{session, intents}`, one per session at most, where
      each intent is `{intent_id, lifecycle, legs, strength, strategy_reference}`,
      `legs` an array of `{instrument, weight}` and `strategy_reference` "" for none.

    Normalization sorts the schedule by session and writes weights and strengths as
    floats. The price basis is `split_adjusted`, the only one a snapshot has today.
    Intents are emitted as scheduled, valid or not, so tests can drive the pipeline's
    checks. Its `refit` checks nothing; `RefitCheckingStrategy` does.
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

    def refit(self, ctx: RefitContext) -> None:
        """Nothing to refit."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        return self._schedule.get(ctx.session, ())


def _parse(
    params: Mapping[str, ParamValue],
) -> tuple[int, dict[Session, tuple[Intent, ...]]]:
    min_history = params["min_history"]
    if isinstance(min_history, bool) or not isinstance(min_history, int) or min_history < 0:
        raise ValueError(f"min_history must be a non-negative int, got {min_history!r}")
    schedule: dict[Session, tuple[Intent, ...]] = {}
    for i, raw in enumerate(_sequence(params["schedule"], "schedule")):
        entry = _mapping(raw, f"schedule[{i}]", {"session", "intents"})
        session = _session(entry["session"], f"schedule[{i}].session")
        if session in schedule:
            raise ValueError(f"schedule has two entries for {session}")
        intents = _sequence(entry["intents"], f"schedule[{i}].intents")
        keys = {"intent_id", "lifecycle", "legs", "strength", "strategy_reference"}
        schedule[session] = tuple(
            _intent(_mapping(x, f"schedule[{i}].intents[{j}]", keys), f"schedule[{i}][{j}]")
            for j, x in enumerate(intents)
        )
    return min_history, schedule


def _intent_params(intent: Intent) -> Mapping[str, ParamValue]:
    return {
        "intent_id": intent.intent_id,
        "lifecycle": str(intent.lifecycle),
        "legs": tuple(
            {"instrument": str(leg.instrument), "weight": float(leg.weight)} for leg in intent.legs
        ),
        "strength": float(intent.strength),
        "strategy_reference": intent.strategy_reference or "",
    }


def _refit_sessions(value: ParamValue) -> tuple[Session, ...]:
    raw = _sequence(value, "expected_refit_sessions")
    refits = tuple(_session(r, f"expected_refit_sessions[{i}]") for i, r in enumerate(raw))
    if len(set(refits)) != len(refits):
        raise ValueError(f"expected_refit_sessions has duplicates: {refits}")
    return tuple(sorted(refits))


class RefitCheckingStrategy(ScriptedStrategy):
    """`ScriptedStrategy` that checks the sessions on which `refit` is called.

    Parameters: those of `ScriptedStrategy` plus `expected_refit_sessions`, required: an
    array of distinct dates, the sessions on which `refit` must be called (sorted by
    normalization). A refit on another session, a refit whose data view does not end at
    its session, or a `decide` at t with an expected refit session at or before t not
    yet refitted raises `ScriptedExpectationError`, naming expected and actual sessions.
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
        self._actual_refits.append(ctx.session)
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
