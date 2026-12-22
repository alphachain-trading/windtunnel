"""The pair signal of the strategy library (#194), plain library code a strategy calls
(ADR 0005); not a component path. Shared by the pair strategies, each of which supplies
its own levels, one series per leg, and whose fitted states each hold the pair they trade:
the legs of an `open` are the fitted state's pair, and an intent keeps the pair of its
entry with the rest of its fitted state (glossary: Pair selection). A pair signal holds
the candidate pairs of its strategy, in order, and decides on each of them in turn (#319).

The level fit, the spread, the moments of every kind of `z_score` and the z-score are
feature functions in module `features` (ADR 0010; #296), composed here. The parameter groups
`hedge` and `z_score` of both pair strategies are parsed here (module `param_groups`; #213).
Whatever the `hedge` group's `kind` and `fit_on`, the spread, its moments and the z-score are
in levels (#413).

The z-score of a decision session is (s - mean) / standard deviation under a fitted state
(D5 on #212; #215). Its user supplies, under a given fitted state, both legs' levels over the
last n + 1 calendar sessions up to and including the decision session and their validity: the
z-score window and the session before it (the entry condition `z_reversal` reads the previous
session's z-score, #304). The decision's z-score reads the last n of them; the spread takes
the fitted state's β.
- `"frozen"`: n is 1, mean and standard deviation are the level fit's.
- `"rolling"`: n is `lookback`; mean and sample standard deviation (ddof 1) of the spread
  at the valid sessions of the window, recomputed at every decision.
- `"ewm"`: as `"rolling"`, with exponentially decaying weights, age in calendar sessions to
  the decision session (D12, D13 on #212).
A decision has no z-score if its session is invalid, or, under `"rolling"` and `"ewm"`,
if the window holds fewer than `min_observations` valid levels or all spread values in it
are equal, detected on the inputs (D15 on #212). Under `"rolling"` the decision session's
|z| is at most (n - 1)/√n for n valid levels, and less under `"ewm"` (D21 on #212).

`PairSignal` decides, per candidate pair, from that z-score under a given fitted state: the
frozen one of the pair's active intent at an exit, the pair's current one at an entry. The
fitted state's type is the user's (`FittedState`); its strategy reference records the mean
and standard deviation of the `open`'s decision (D16 on #212).
A decision trades on the spread's z-score (D11 on #18) and the entry conditions (module
`entry_conditions`; #297): the entry rule fires iff every entry condition passes, on the
side the `z_threshold` gives: long spread (+1, -β) at z ≤ -entry_z, short spread (-1, +β)
at z ≥ entry_z, at most one active intent per pair (D4 on #161; #319), pairs independent;
an active intent keeps the fitted state of its entry and closes at z ≥ -exit_z (long) or
z ≤ exit_z (short) (D8 on #18); under `"rolling"` and `"ewm"` its z-score's mean and
standard deviation are recomputed at every decision on the levels of that fitted state
(D7 on #212).

Unwind policy (#162; D9 on #18; D1, D2 on #162): an active intent is being unwound if a
leg of its `open` did not fill or a `close` of it left a leg nonzero; the strategy then
sends a `close` at every decision until the intent book shows the intent closed, without
a valid close and whatever the z-score, since a `close` needs no price. It never retries
an `open`, and opens nothing on a pair while an intent on that pair is active; the unwind
of one intent blocks only its own pair (#319).

End of eligibility (#395; D1.4, D3.1 on #390): `decide` gets the instruments `ended`, those
whose eligibility window's last session is at or before the decision session (module
`eligibility_windows`). An active intent with a leg in `ended` gets a `close` with exit reason
`end_of_eligibility` unless a `close` of it was sent already (then the unwind's resend, reason
`unwind`), also when a leg of its `open` expired, and before the z-score exit and the exit
specs. A pair with a leg in `ended` opens nothing: with the entry rule firing, the `signal`
record has `blocked` `end_of_eligibility`.

Exits (#193; D3 to D9 on #189): at a decision with an active intent, an intent being
unwound gets only the unwind's `close`; otherwise the z-score exit, which needs a valid
close and has no cooldown; otherwise the exit specs in array order (module `exits`), the
first that fires closing the intent, also on a session without a valid close. After a
time stop with cooldown `until_refit` decided on session c, a new `open` on the stopped
intent's pair needs a fitted state of that pair whose refit session is after c, and other
pairs are not blocked (#319); a refit that keeps the previous state does not lift it, and a
`close` sent again by the unwind keeps it.

Exit reasons (#224): a `close` states `z_score_exit` for the z-score exit, the kind of the
exit spec that fired (`time_stop`), `end_of_eligibility` for the first `close` of an intent
on an instrument at its last session or later (#395), or `unwind` for every `close` the
unwind policy sends, including one sent again.

Trace kind `fit` (#226; D3 on #236), declared by every user, with its builder `fit_record`:
one record per refit call and candidate pair, valid or not, in candidate-pair order. Its
fields: `first_leg` and `second_leg`, the candidate pair; `valid`, whether the refit was
adopted (a valid factor model where there is one and, if it selects pairs, a valid level fit
of at least one pair, and every other condition of its refit), the same on every record of
a call (of a sector, in a strategy with sectors); `hedge_ratio`, `mean` and
`standard_deviation`, the pair's level fit, None if `valid` is False or if the refit did not
select the pair. A refit that selects no pair is adopted (`refit` with no fitted state), so
`valid` is True with three None values (ADR 0010: a refit that keeps the previous fit has
`valid` False).

Trace kind `signal` (#226; D12 on #220), declared by every user: one record per decision and
candidate pair, in candidate-pair order, written after the pair's intents are fixed, with the
intent ID of the pair's active intent, or of the new intent on an `open`, otherwise None. Its
fields: `first_leg` and `second_leg`, the candidate pair; `fit_session`, the refit session of
the pair's current fitted state (None before the first valid refit and while the pair is not
selected); `z_score`, `mean` and `standard_deviation`, the z-score of the decision session
under the current fitted state (the entry rule's) and the mean and standard deviation it
used; `side`,
`long` or `short` if the entry rule fires, i.e. every entry condition passes; `blocked`, set
exactly when `side` is set and the decision opened nothing: `unwind`, `active_intent`,
`end_of_eligibility` or `cooldown`, in that precedence (a decision that closes an intent with
`end_of_eligibility` has an active intent, so it is `unwind` for an intent being unwound,
otherwise `active_intent`); `exit_z_score`, the z-score under the active intent's fitted
state, None without an active intent, while it is unwound, or without a z-score; `action`,
`open`, `close` or `none`.
The entry z-score is computed also while an intent is active, during the cooldown and
during an unwind, and never changes a decision there.

Trace kinds of the entry conditions (#297): at every decision and pair with an entry z-score,
one record per configured entry condition, written before the pair's `signal` record, with the
same intent ID argument; each condition's kind and fields are in module `entry_conditions`,
plus `first_leg` and `second_leg`, the pair.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final, Protocol, assert_never

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.entry_conditions import (
    EntryCondition,
    EntryEvaluation,
    EntryInput,
    evaluate,
    trace_kinds,
    z_threshold,
)
from windtunnel.components.strategy.exits import Cooldown, TimeStop, first_exit
from windtunnel.components.strategy.features import (
    Fit,
    FitOn,
    HedgeKind,
    LevelFit,
    ewm_moments,
    rolling_moments,
    spread,
    z_score,
)
from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    Session,
    TraceFieldType,
    TraceSchema,
    decimal_param,
    int_param,
)
from windtunnel.strategy_interface import (
    CloseIntent,
    DecisionContext,
    Intent,
    IntentBookEntry,
    IntentStatus,
    Leg,
    OpenIntent,
    TraceScalar,
)

# The exit reasons of the z-score exit and of the unwind; an exit spec's is its kind.
_Z_SCORE_EXIT: Final = "z_score_exit"
_UNWIND: Final = "unwind"
_END_OF_ELIGIBILITY: Final = "end_of_eligibility"
# The fit name of the level fit: the name of its parameter group (glossary: Fit).
HEDGE: Final = "hedge"
_HEDGE_KEYS: Final = frozenset({"kind", "fit_on", "lookback", "min_observations"})
_FROZEN: Final = "frozen"
_ROLLING: Final = "rolling"
_EWM: Final = "ewm"
_Z_SCORE_KEYS: Final = {
    _FROZEN: frozenset({"kind"}),
    _ROLLING: frozenset({"kind", "lookback", "min_observations"}),
    _EWM: frozenset({"kind", "lookback", "min_observations", "half_life"}),
}
# The smallest window with a nonzero residual after a fit with intercept and slope.
_MIN_WINDOW: Final = 3

# The trace kinds `fit` and `signal`, declared by both pair strategies (D2 on #226; D2 on #272
# places `fit` here, superseding the placement part of D2 on #226).
FIT: Final = "fit"
_PAIR_SCHEMA: Final[TraceSchema] = {
    "first_leg": TraceFieldType.STR,
    "second_leg": TraceFieldType.STR,
}
FIT_SCHEMA: Final[TraceSchema] = {
    **_PAIR_SCHEMA,
    "valid": TraceFieldType.BOOL,
    "hedge_ratio": TraceFieldType.FLOAT,
    "mean": TraceFieldType.FLOAT,
    "standard_deviation": TraceFieldType.FLOAT,
}
SIGNAL: Final = "signal"
SIGNAL_SCHEMA: Final[TraceSchema] = {
    **_PAIR_SCHEMA,
    "fit_session": TraceFieldType.SESSION,
    "z_score": TraceFieldType.FLOAT,
    "mean": TraceFieldType.FLOAT,
    "standard_deviation": TraceFieldType.FLOAT,
    "side": TraceFieldType.STR,
    "blocked": TraceFieldType.STR,
    "exit_z_score": TraceFieldType.FLOAT,
    "action": TraceFieldType.STR,
}


def pair_param(value: ParamValue) -> tuple[str, str]:
    """The parameter `pair`: an array of two distinct instrument IDs, the first the
    reference leg with weight 1. Refuses anything else with a `ValueError`."""
    if not (
        isinstance(value, tuple) and len(value) == 2 and all(isinstance(i, str) for i in value)
    ):
        raise ValueError(f"pair must be an array of two instrument IDs, got {value!r}")
    first, second = str(value[0]), str(value[1])
    if first == second:
        raise ValueError(f"pair must hold two distinct instrument IDs, got {value!r}")
    return first, second


def exit_z_param(exit_z: ParamValue, conditions: Sequence[EntryCondition]) -> Decimal:
    """The parameter `exit_z` with 0 <= `exit_z` < `entry_z`, the `z_threshold`'s of the
    entry `conditions`, as `Decimal` (a str in TOML). Refuses anything else with a
    `ValueError`."""
    entry_z = z_threshold(conditions).entry_z
    exit_ = decimal_param(exit_z, "exit_z")
    if not 0 <= exit_ < entry_z:
        raise ValueError(f"exit_z must satisfy 0 <= exit_z < entry_z ({entry_z}), got {exit_z!r}")
    return exit_


@dataclass(frozen=True, slots=True)
class HedgeParams:
    """The parameter group `hedge` (D4 on #212; #413): the estimator `kind`, the series
    `fit_on` the hedge ratio is fitted on, the hedge window and the observations in it a
    level fit needs. `lookback` and `min_observations` count observations of `fit_on`
    (glossary: Lookback): levels, or returns, which span one session more."""

    kind: HedgeKind
    fit_on: FitOn
    lookback: int
    min_observations: int

    @property
    def sessions(self) -> int:
        """The hedge window in calendar sessions: `lookback`, plus 1 under `"returns"`."""
        return self.lookback + self._extra_level

    @property
    def min_levels(self) -> int:
        """The valid levels a level fit needs: `min_observations`, plus 1 under `"returns"`
        (n returns between consecutive valid sessions need n + 1 valid levels)."""
        return self.min_observations + self._extra_level

    @property
    def _extra_level(self) -> int:
        match self.fit_on:
            case FitOn.LEVELS:
                return 0
            case FitOn.RETURNS:
                return 1
            case _:
                assert_never(self.fit_on)

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` included."""
        return {
            "kind": self.kind.value,
            "fit_on": self.fit_on.value,
            "lookback": self.lookback,
            "min_observations": self.min_observations,
        }


def hedge_param(value: ParamValue) -> HedgeParams:
    """The parameter group `hedge` (module `param_groups`): `kind` `"ols"` or `"pca"`,
    `fit_on` `"levels"` or `"returns"`, `lookback` an int ≥ 3 and `min_observations` an int
    with 3 ≤ `min_observations` ≤ `lookback`. Refuses anything else with a `ValueError`."""
    return group_param(value, HEDGE, {kind.value: _HEDGE_KEYS for kind in HedgeKind}, _hedge)


def _window(group: Mapping[str, ParamValue]) -> tuple[int, int]:
    """The keys `lookback`, an int >= 3, and `min_observations`, an int with
    3 <= `min_observations` <= `lookback`, of a window of levels (`hedge`, `z_score`)."""
    lookback = int_param(group["lookback"], "lookback")
    if lookback < _MIN_WINDOW:
        raise ValueError(f"lookback must be >= {_MIN_WINDOW}, got {lookback!r}")
    min_observations = int_param(group["min_observations"], "min_observations")
    if not _MIN_WINDOW <= min_observations <= lookback:
        raise ValueError(
            f"min_observations must satisfy {_MIN_WINDOW} <= min_observations <= "
            f"lookback ({lookback}), got {min_observations!r}"
        )
    return lookback, min_observations


def _hedge(group: Mapping[str, ParamValue]) -> HedgeParams:
    fit_on = group["fit_on"]
    values = [f.value for f in FitOn]
    if fit_on not in values:
        raise ValueError(f"fit_on must be one of {values}, got {fit_on!r}")
    return HedgeParams(HedgeKind(str(group["kind"])), FitOn(str(fit_on)), *_window(group))


@dataclass(frozen=True, slots=True)
class FrozenZScore:
    """The `z_score` kind `"frozen"`: the level fit's mean and standard deviation, kept per
    intent with its fitted state (D5 on #212)."""

    @property
    def sessions(self) -> int:
        """The calendar sessions of levels a decision needs: its own."""
        return 1

    @property
    def min_levels(self) -> int:
        """The valid levels a z-score needs: the decision session's."""
        return 1

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form."""
        return {"kind": _FROZEN}


@dataclass(frozen=True, slots=True)
class RollingZScore:
    """The `z_score` kind `"rolling"`: mean and sample standard deviation of the spread at
    the valid sessions of the last `lookback` calendar sessions up to and including the
    decision session, with at least `min_observations` of them (D5, D13 on #212)."""

    lookback: int
    min_observations: int

    @property
    def sessions(self) -> int:
        """The calendar sessions of levels a decision needs: the window."""
        return self.lookback

    @property
    def min_levels(self) -> int:
        """The valid levels a z-score needs."""
        return self.min_observations

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` included."""
        return {
            "kind": _ROLLING,
            "lookback": self.lookback,
            "min_observations": self.min_observations,
        }


@dataclass(frozen=True, slots=True)
class EwmZScore:
    """The `z_score` kind `"ewm"`: as `"rolling"`, with weights 0.5^(age / `half_life`),
    age in calendar sessions to the decision session (D5, D12, D13 on #212)."""

    lookback: int
    min_observations: int
    half_life: int

    @property
    def sessions(self) -> int:
        """The calendar sessions of levels a decision needs: the window."""
        return self.lookback

    @property
    def min_levels(self) -> int:
        """The valid levels a z-score needs."""
        return self.min_observations

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` included."""
        return {
            "kind": _EWM,
            "lookback": self.lookback,
            "min_observations": self.min_observations,
            "half_life": self.half_life,
        }


type ZScoreParams = FrozenZScore | RollingZScore | EwmZScore


def z_score_param(value: ParamValue) -> ZScoreParams:
    """The parameter group `z_score` (module `param_groups`): `kind` `"frozen"` without
    further keys; `"rolling"` with `lookback` an int >= 3 and `min_observations` an int with
    3 <= `min_observations` <= `lookback` (D19 on #212); `"ewm"` with those and `half_life`
    an int >= 1, in calendar sessions. Refuses anything else with a `ValueError`."""
    return group_param(value, "z_score", _Z_SCORE_KEYS, _z_score)


def _z_score(group: Mapping[str, ParamValue]) -> ZScoreParams:
    kind = group["kind"]
    if kind == _FROZEN:
        return FrozenZScore()
    lookback, min_observations = _window(group)
    if kind == _ROLLING:
        return RollingZScore(lookback, min_observations)
    half_life = int_param(group["half_life"], "half_life")
    if half_life < 1:
        raise ValueError(f"half_life must be >= 1, got {half_life!r}")
    return EwmZScore(lookback, min_observations, half_life)


def pair_trace_kinds(
    own: Mapping[str, TraceSchema], conditions: Sequence[EntryCondition]
) -> Mapping[str, TraceSchema]:
    """The trace kinds of a pair strategy: its own plus those of its entry conditions, each
    with the legs of its pair."""
    return {
        **own,
        **{kind: {**_PAIR_SCHEMA, **schema} for kind, schema in trace_kinds(conditions).items()},
    }


def _legs_record(pair: Pair) -> dict[str, TraceScalar | None]:
    """The fields `first_leg` and `second_leg` of a record of the candidate pair."""
    return {"first_leg": str(pair[0]), "second_leg": str(pair[1])}


def fit_record(
    pair: Pair, hedge: Fit[LevelFit] | None, adopted: bool
) -> dict[str, TraceScalar | None]:
    """The values of the `fit` record of a refit call for the candidate `pair`: `valid` is
    `adopted`, whether the refit was adopted. The level fit's values are None without a
    `hedge` fit of the pair: if the refit is not adopted, whatever the cause, or if it did not
    select the pair."""
    level_fit = None if hedge is None else hedge.parameters
    return {
        **_legs_record(pair),
        "valid": adopted,
        "hedge_ratio": None if level_fit is None else level_fit.hedge_ratio,
        "mean": None if level_fit is None else level_fit.mean,
        "standard_deviation": None if level_fit is None else level_fit.standard_deviation,
    }


@dataclass(frozen=True, slots=True)
class _ZScore:
    """A decision's z-score and the mean and standard deviation it used."""

    value: float
    mean: float
    standard_deviation: float
    spread: float


def _z_score_of(
    params: ZScoreParams,
    hedge: Fit[LevelFit],
    levels: NDArray[np.float64],
    valid: NDArray[np.bool_],
) -> _ZScore | None:
    """The z-score of the window's last session under the `hedge` fit, or None (D15 on #212),
    composed from the feature functions: the spread, the moments of the `z_score` kind and
    the z-score.

    `levels` holds one row per calendar session of the window, the last the decision
    session, and one column per leg (first, second); `valid` the sessions with levels."""
    if not valid[-1]:
        return None
    values, _ = spread(levels, valid, hedge)
    moments: tuple[float, float] | None
    match params:
        case FrozenZScore():
            moments = (hedge.parameters.mean, hedge.parameters.standard_deviation)
        case RollingZScore(min_observations=min_observations):
            moments = rolling_moments(values, valid, min_observations)
        case EwmZScore(min_observations=min_observations, half_life=half_life):
            moments = ewm_moments(values, valid, half_life, min_observations)
        case _:
            assert_never(params)
    if moments is None:
        return None
    mean, standard_deviation = moments
    current = values[valid][-1]
    return _ZScore(z_score(current, mean, standard_deviation), mean, standard_deviation, current)


class FittedState(Protocol):
    """What the pair signal needs from its user's fitted state: the pair (the first leg with
    weight 1), the refit session, the `hedge` fit (the level fit under its fit ID) and the
    strategy reference recorded with an `open`, given the mean and standard deviation of the
    `open`'s decision (D16 on #212). The refit session is the `hedge` fit's. An intent keeps
    the pair of its entry with the rest of the fitted state."""

    @property
    def pair(self) -> tuple[Instrument, Instrument]: ...

    @property
    def refit_session(self) -> Session: ...

    @property
    def hedge(self) -> Fit[LevelFit]: ...

    def strategy_reference(self, mean: float, standard_deviation: float) -> str: ...


type Pair = tuple[Instrument, Instrument]


# Both legs' levels over the last n + 1 calendar sessions (`PairSignal.sessions`) up to and
# including the decision session under a fitted state, one row per session, and the validity mask.
type LevelsOf[F] = Callable[[F, int], tuple[NDArray[np.float64], NDArray[np.bool_]]]


@dataclass(frozen=True, slots=True)
class _OpenedSpread[F: FittedState]:
    """An intent the strategy opened: long or short spread, and the fitted state of its
    entry (D8 on #18)."""

    long: bool
    fitted: F


@dataclass(frozen=True, slots=True)
class _Unwind:
    """The active intent is being unwound: its `close` is sent again."""

    intent_id: str


@dataclass(frozen=True, slots=True)
class _EndOfEligibility:
    """A leg of the active intent's pair reached its last session: its first `close` states
    `end_of_eligibility`. `unwinding` tells whether a leg of its `open` expired, which only
    decides the `blocked` value of the `signal` record."""

    intent_id: str
    unwinding: bool


@dataclass(frozen=True, slots=True)
class _EndedBlock:
    """A leg of the pair is at or after its last session, which suppresses an entry."""


@dataclass(frozen=True, slots=True)
class _ZScoreExit:
    """The z-score exit closes the active intent."""

    intent_id: str


@dataclass(frozen=True, slots=True)
class _ExitSpec:
    """The first exit spec that fires, `spec`, closes the active intent."""

    intent_id: str
    spec: TimeStop


@dataclass(frozen=True, slots=True)
class _Entry[F: FittedState]:
    """The entry rule opens long or short spread under the current fitted state, with the
    decision's z-score."""

    long: bool
    fitted: F
    z: _ZScore


@dataclass(frozen=True, slots=True)
class _CooldownBlock:
    """The cooldown suppresses an entry."""


@dataclass(frozen=True, slots=True)
class _NoAction:
    """No rule acts."""


# Which rule acted at a decision; its evaluation changes no state (D2 on #225).
type _Evaluation[F: FittedState] = (
    _Unwind
    | _EndOfEligibility
    | _ZScoreExit
    | _ExitSpec
    | _Entry[F]
    | _EndedBlock
    | _CooldownBlock
    | _NoAction
)


def _z_score_exit(z: float, long: bool, exit_z: Decimal) -> bool:
    """The z-score exit rule: a long spread closes at z >= -exit_z, a short spread at
    z <= exit_z."""
    # Decimal on the left: Python compares it with a float exactly (D5 on #161).
    return -exit_z <= z if long else exit_z >= z


def _unwinding(entry: IntentBookEntry) -> bool:
    """Whether an active intent is being unwound, from the intent book alone (D2 on #162).

    A strength of None means a `close` was sent and the intent is still active (none is in
    force after a `close`, ADR 0005, Intent book). A leg with a weight in force and filled
    quantity 0 means an allocation of the `open` expired: a leg with a nonzero weight
    never targets zero shares, such an intent is unsizable or vetoed (ADR 0003).
    """
    return entry.strength is None or any(
        leg.weight is not None and leg.filled_quantity == 0 for leg in entry.legs
    )


class PairSignal[F: FittedState]:
    """The decisions of one pair strategy over its candidate pairs: per pair its current
    fitted state and its cooldown, the fitted state of each intent it opened (which holds
    the intent's pair), and the intent IDs `pair-1`, `pair-2`, … in the order of the opens,
    one counter over all pairs."""

    def __init__(
        self,
        pairs: Sequence[Pair],
        z_score: ZScoreParams,
        entry_conditions: Sequence[EntryCondition],
        exit_z: Decimal,
        exits: Sequence[TimeStop],
    ) -> None:
        self._pairs = tuple(pairs)
        self._z_score = z_score
        self._entry_conditions = tuple(entry_conditions)
        self._exit_z = exit_z
        self._exits = tuple(exits)
        self._fitted: dict[Pair, F] = {}
        self._opened: dict[str, _OpenedSpread[F]] = {}
        # Per pair, the decision session of the last time stop with cooldown `until_refit`
        # (D4 on #189; per pair since #319).
        self._cooldown_session: dict[Pair, Session] = {}

    @property
    def sessions(self) -> int:
        """The calendar sessions of levels a decision needs: the z-score window and the
        session before it."""
        return self._z_score.sessions + 1

    def refit(self, fitted: Sequence[F] | None) -> None:
        """Replace the fitted states by a valid refit's, one per pair the strategy may open
        intents on (the empty sequence: a refit that selects no pair, so there is no entry
        until a later refit selects one; an active intent keeps its own fitted state, and the
        cooldowns are unaffected); None, an invalid refit, keeps them."""
        if fitted is not None:
            self._fitted = {state.pair: state for state in fitted}

    def decide(
        self, ctx: DecisionContext, levels_of: LevelsOf[F], ended: frozenset[Instrument]
    ) -> Sequence[Intent]:
        """The intents of a decision, the pairs' in candidate-pair order. `ended` holds the
        instruments at or after their last session (module `eligibility_windows`; empty for a
        strategy without eligibility windows). `levels_of` gives
        both legs' levels over the last n + 1 calendar sessions (`sessions`) up to and
        including the decision session under a fitted state, and their validity; it is
        called at most twice per pair: under the pair's current fitted state, if there is
        one, and under the active intent's, unless that intent is being unwound.
        A pair's two z-scores come first; the rules then decide from them, and the `signal`
        record is written after the pair's intents are fixed (D1 on #226)."""
        active: dict[Pair, list[IntentBookEntry]] = {}
        for e in ctx.intent_book.values():
            if e.status is IntentStatus.ACTIVE:
                active.setdefault(self._opened[e.intent_id].fitted.pair, []).append(e)
        # Every active intent is on a candidate pair; otherwise no pair would exit, unwind or
        # be blocked by it.
        assert active.keys() <= set(self._pairs)
        intents: list[Intent] = []
        for pair in self._pairs:
            intents.extend(self._decide_pair(ctx, pair, active.get(pair, ()), levels_of, ended))
        return intents

    def _decide_pair(
        self,
        ctx: DecisionContext,
        pair: Pair,
        active: Sequence[IntentBookEntry],
        levels_of: LevelsOf[F],
        ended: frozenset[Instrument],
    ) -> Sequence[Intent]:
        """The decision on one candidate pair, from the active intents it holds."""
        # At most one per pair: no open on a pair while an intent on it is active (D4 on
        # #161); a second one is the loud guard for #239.
        entry = None
        if active:
            (entry,) = active
        unwinding = entry is not None and _unwinding(entry)
        fitted = self._fitted.get(pair)
        entry_z, previous_z = (None, None) if fitted is None else self._zs(fitted, levels_of)
        # Every entry condition, at every decision with an entry z-score; once, so the
        # records reuse the values (D2 on #225).
        conditions = (
            None
            if fitted is None or entry_z is None
            else self._evaluate_conditions(ctx, fitted, entry_z, previous_z)
        )
        exit_z = None
        if entry is not None and not unwinding:
            exit_z = self._z(self._opened[entry.intent_id].fitted, levels_of)
        evaluation = self._evaluate(ctx, pair, entry, unwinding, entry_z, conditions, exit_z, ended)
        intents = self._emit(ctx.session, evaluation)
        self._record(ctx, pair, entry, entry_z, conditions, exit_z, evaluation, intents)
        return intents

    def _evaluate_conditions(
        self, ctx: DecisionContext, fitted: F, z: _ZScore, previous_z: _ZScore | None
    ) -> EntryEvaluation:
        """Every entry condition on the entry z-score `z` and the previous session's
        `previous_z`, with the legs the entry rule would open on the side of `z`."""
        entry = EntryInput(
            z_score=z.value,
            previous_z_score=None if previous_z is None else previous_z.value,
            spread=z.spread,
            mean=z.mean,
            fit_id=str(fitted.hedge.fit_id),
            hedge_ratio=fitted.hedge.parameters.hedge_ratio,
            legs=self._legs(z_threshold(self._entry_conditions).long(z.value), fitted),
            cost_estimate=ctx.cost_estimate,
        )
        return evaluate(self._entry_conditions, entry)

    def _legs(self, long: bool, fitted: F) -> tuple[Leg, Leg]:
        """The legs of an `open` on the given side, those of the fitted state's pair: (+1, -β)
        long, (-1, +β) short."""
        sign = 1.0 if long else -1.0
        first, second = fitted.pair
        return (Leg(first, sign), Leg(second, -sign * fitted.hedge.parameters.hedge_ratio))

    def _evaluate(
        self,
        ctx: DecisionContext,
        pair: Pair,
        entry: IntentBookEntry | None,
        unwinding: bool,
        entry_z: _ZScore | None,
        conditions: EntryEvaluation | None,
        exit_z: _ZScore | None,
        ended: frozenset[Instrument],
    ) -> _Evaluation[F]:
        """Which rule acts at the decision on `pair`, from its active intent, whether it is
        being unwound, the entry z-score under the pair's current fitted state, the entry
        conditions evaluated on it, the exit z-score under the active intent's and the
        instruments at or after their last session; changes no state (D2 on #225).

        An active intent: the unwind's resend (a `close` was sent, strength None) first, then
        the end of eligibility of a leg of the intent's pair, then the unwind of an expired
        `open` leg, then the exits (#395)."""
        if entry is not None:
            resent = entry.strength is None
            if unwinding and resent:
                return _Unwind(entry.intent_id)
            if not ended.isdisjoint(self._opened[entry.intent_id].fitted.pair):
                return _EndOfEligibility(entry.intent_id, unwinding)
            if unwinding:
                return _Unwind(entry.intent_id)
            return self._evaluate_exit(ctx, entry, exit_z)
        return self._evaluate_entry(pair, entry_z, conditions, ended)

    def _z_before(
        self,
        fitted: F,
        levels: NDArray[np.float64],
        valid: NDArray[np.bool_],
        sessions_before: int,
    ) -> _ZScore | None:
        """The z-score of the session `sessions_before` sessions before the last row of
        `levels` under `fitted`, from its own window: the last n rows up to it. The one place
        that slices the window, for the decision's z-score (0) and the previous session's (1)."""
        n = self._z_score.sessions
        last = len(levels) - sessions_before
        return _z_score_of(self._z_score, fitted.hedge, levels[:last][-n:], valid[:last][-n:])

    def _z(self, fitted: F, levels_of: LevelsOf[F]) -> _ZScore | None:
        """The decision session's z-score under `fitted`, or None."""
        levels, valid = levels_of(fitted, self.sessions)
        return self._z_before(fitted, levels, valid, 0)

    def _zs(self, fitted: F, levels_of: LevelsOf[F]) -> tuple[_ZScore | None, _ZScore | None]:
        """The decision session's z-score under `fitted` and the previous calendar
        session's under the same fitted state, each from its own window of the last n
        sessions, by the same function (ADR 0010); None where there is none. The previous
        one is None without the decision's."""
        levels, valid = levels_of(fitted, self.sessions)
        z = self._z_before(fitted, levels, valid, 0)
        if z is None:
            return None, None
        # `levels` holds at least two rows: a data view holds at least `min_history` >= 3
        # sessions and `levels_of` returns min(n + 1, len(view)) rows.
        return z, self._z_before(fitted, levels, valid, 1)

    def _evaluate_exit(
        self, ctx: DecisionContext, entry: IntentBookEntry, z: _ZScore | None
    ) -> _Evaluation[F]:
        """The z-score exit on `z`, the z-score under the intent's fitted state, then the
        exit specs (D9 on #189)."""
        opened = self._opened[entry.intent_id]
        if z is not None and _z_score_exit(z.value, opened.long, self._exit_z):
            return _ZScoreExit(entry.intent_id)
        fired = first_exit(self._exits, entry.open_session, ctx.data_view.sessions)
        if fired is None:
            return _NoAction()
        return _ExitSpec(entry.intent_id, fired)

    def _evaluate_entry(
        self,
        pair: Pair,
        z: _ZScore | None,
        conditions: EntryEvaluation | None,
        ended: frozenset[Instrument],
    ) -> _Evaluation[F]:
        """The end of eligibility of a leg, then the cooldown, then the entry rule: every
        entry condition passes on `z`, the z-score under the pair's current fitted state, with
        the side the `z_threshold` gives."""
        fitted = self._fitted.get(pair)
        if fitted is None:
            return _NoAction()
        if not ended.isdisjoint(pair):
            return _EndedBlock()
        stopped_on = self._cooldown_session.get(pair)
        if stopped_on is not None and fitted.refit_session <= stopped_on:
            return _CooldownBlock()
        if z is None or conditions is None:
            return _NoAction()
        long = conditions.side
        if long is None:
            return _NoAction()
        return _Entry(long, fitted, z)

    def _emit(self, session: Session, evaluation: _Evaluation[F]) -> Sequence[Intent]:
        """The intents of the rule that acted at the decision on `session`; the only place
        that changes state: the opened intents with their intent IDs and fitted states,
        and the cooldowns (D2 on #225)."""
        match evaluation:
            case _Unwind(intent_id):
                return (CloseIntent(intent_id, _UNWIND),)
            case _EndOfEligibility(intent_id):
                return (CloseIntent(intent_id, _END_OF_ELIGIBILITY),)
            case _ZScoreExit(intent_id):
                return (CloseIntent(intent_id, _Z_SCORE_EXIT),)
            case _ExitSpec(intent_id, spec):
                if spec.cooldown is Cooldown.UNTIL_REFIT:
                    self._cooldown_session[self._opened[intent_id].fitted.pair] = session
                return (CloseIntent(intent_id, spec.kind),)
            case _Entry(long, fitted, z):
                intent_id = f"pair-{len(self._opened) + 1}"
                self._opened[intent_id] = _OpenedSpread(long, fitted)
                legs = self._legs(long, fitted)
                reference = fitted.strategy_reference(z.mean, z.standard_deviation)
                return (OpenIntent(intent_id, legs, 1.0, reference),)
            case _EndedBlock() | _CooldownBlock() | _NoAction():
                return ()
            case _:
                assert_never(evaluation)

    def _record(
        self,
        ctx: DecisionContext,
        pair: Pair,
        entry: IntentBookEntry | None,
        entry_z: _ZScore | None,
        conditions: EntryEvaluation | None,
        exit_z: _ZScore | None,
        evaluation: _Evaluation[F],
        intents: Sequence[Intent],
    ) -> None:
        """The records of the decision on `pair`: one per entry condition, then the `signal`
        record, from the z-scores, the evaluated conditions, the rule that acted and the intents
        it emitted."""
        long = None if conditions is None else conditions.side
        side = None if long is None else "long" if long else "short"
        opened = [i.intent_id for i in intents if isinstance(i, OpenIntent)]
        fitted = self._fitted.get(pair)
        intent_id = opened[0] if opened else None if entry is None else entry.intent_id
        for result in () if conditions is None else conditions.results:
            ctx.trace_sink.record(result.kind, {**_legs_record(pair), **result.record}, intent_id)
        ctx.trace_sink.record(
            SIGNAL,
            {
                **_legs_record(pair),
                "fit_session": None if fitted is None else fitted.refit_session,
                "z_score": None if entry_z is None else entry_z.value,
                "mean": None if entry_z is None else entry_z.mean,
                "standard_deviation": None if entry_z is None else entry_z.standard_deviation,
                "side": side,
                "blocked": None if side is None else _blocked(evaluation),
                "exit_z_score": None if exit_z is None else exit_z.value,
                "action": "open" if opened else "close" if intents else "none",
            },
            intent_id,
        )


def _blocked(evaluation: _Evaluation[Any]) -> str | None:
    """Why a decision whose entry rule fires opened nothing, from the rule that acted;
    None if the entry acted, which always opens.

    With the entry rule firing there is a fitted state and a z-score, so without an active
    intent and outside the cooldown the entry acts: `_NoAction` then means an active intent
    that no exit closes. The precedence unwind, active intent, end of eligibility, cooldown is
    `_evaluate`'s order; a decision that closes an intent with `end_of_eligibility` has an
    active intent, so it is `unwind` if the intent is being unwound, otherwise
    `active_intent`."""
    match evaluation:
        case _Entry():
            return None
        case _Unwind():
            return "unwind"
        case _EndOfEligibility(unwinding=unwinding):
            return "unwind" if unwinding else "active_intent"
        case _ZScoreExit() | _ExitSpec() | _NoAction():
            return "active_intent"
        case _EndedBlock():
            return _END_OF_ELIGIBILITY
        case _CooldownBlock():
            return "cooldown"
        case _:
            assert_never(evaluation)
