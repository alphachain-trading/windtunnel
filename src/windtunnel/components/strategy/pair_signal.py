"""The pair signal of the strategy library (#194), plain library code a strategy calls
(ADR 0005); not a component path. Shared by the pair strategies, each of which supplies
its own levels, one series per leg.

The level fit estimates the hedge ratio β by OLS with intercept of the first leg's level
on the second's, and the mean and sample standard deviation of the spread
s = level₁ - β · level₂ over the valid sessions of a window (D1 on #18; D2, D8 on #161).
The z-score of a session is (s - mean) / standard deviation under a fitted state.
The parameter groups `hedge` and `z_score` of both pair strategies are parsed here
(module `param_groups`; #213).

`PairSignal` decides from the z-score its user supplies for the decision session under a
given fitted state: the frozen one of the active intent at an exit, the current one at an
entry. The fitted state's type is the user's (`FittedState`).
A decision trades on the spread's z-score (D11 on #18): long spread (+1, -β) at
z ≤ -entry_z, short spread (-1, +β) at z ≥ entry_z, at most one active intent;
an active intent keeps the fitted state of its entry and closes at z ≥ -exit_z (long) or
z ≤ exit_z (short) (D8 on #18).

Unwind policy (#162; D9 on #18; D1, D2 on #162): an active intent is being unwound if a
leg of its `open` did not fill or a `close` of it left a leg nonzero; the strategy then
sends a `close` at every decision until the intent book shows the intent closed, without
a valid close and whatever the z-score, since a `close` needs no price. It never retries
an `open`, and opens nothing while an intent is active.

Exits (#193; D3 to D9 on #189): at a decision with an active intent, an intent being
unwound gets only the unwind's `close`; otherwise the z-score exit, which needs a valid
close and has no cooldown; otherwise the exit specs in array order (module `exits`), the
first that fires closing the intent, also on a session without a valid close. After a
time stop with cooldown `until_refit` decided on session c, a new `open` needs a fitted
state whose refit session is after c; a refit that keeps the previous state does not lift
it, and a `close` sent again by the unwind keeps it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.exits import Cooldown, TimeStop, first_exit
from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import Instrument, ParamValue, Session, decimal_param, int_param
from windtunnel.strategy_interface import (
    CloseIntent,
    DecisionContext,
    Intent,
    IntentBookEntry,
    IntentStatus,
    Leg,
    OpenIntent,
)

_OLS: Final = "ols"
_HEDGE_KEYS: Final = frozenset({"kind", "lookback", "min_observations"})
_FROZEN: Final = "frozen"
_FROZEN_KEYS: Final = frozenset({"kind"})
# The smallest window with a nonzero residual after a fit with intercept and slope.
_MIN_WINDOW: Final = 3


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


def threshold_params(entry_z: ParamValue, exit_z: ParamValue) -> tuple[Decimal, Decimal]:
    """The parameters `entry_z` > 0 and `exit_z` with 0 <= `exit_z` < `entry_z`, as
    `Decimal` (a str in TOML). Refuses anything else with a `ValueError`."""
    entry = decimal_param(entry_z, "entry_z")
    if not entry > 0:
        raise ValueError(f"entry_z must be > 0, got {entry_z!r}")
    exit_ = decimal_param(exit_z, "exit_z")
    if not 0 <= exit_ < entry:
        raise ValueError(f"exit_z must satisfy 0 <= exit_z < entry_z ({entry}), got {exit_z!r}")
    return entry, exit_


@dataclass(frozen=True, slots=True)
class HedgeParams:
    """The parameter group `hedge` of kind `"ols"`, the only kind so far (D4 on #212): the
    hedge window, the last `lookback` calendar sessions, and the valid sessions in it a
    level fit needs."""

    lookback: int
    min_observations: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` included."""
        return {
            "kind": _OLS,
            "lookback": self.lookback,
            "min_observations": self.min_observations,
        }


def hedge_param(value: ParamValue) -> HedgeParams:
    """The parameter group `hedge` (module `param_groups`): `kind` `"ols"`, `lookback` an
    int ≥ 3 and `min_observations` an int with 3 ≤ `min_observations` ≤ `lookback`.
    Refuses anything else with a `ValueError`."""
    return group_param(value, "hedge", {_OLS: _HEDGE_KEYS}, _hedge)


def _hedge(group: Mapping[str, ParamValue]) -> HedgeParams:
    lookback = int_param(group["lookback"], "lookback")
    if lookback < _MIN_WINDOW:
        raise ValueError(f"lookback must be >= {_MIN_WINDOW}, got {lookback!r}")
    min_observations = int_param(group["min_observations"], "min_observations")
    if not _MIN_WINDOW <= min_observations <= lookback:
        raise ValueError(
            f"min_observations must satisfy {_MIN_WINDOW} <= min_observations <= "
            f"lookback ({lookback}), got {min_observations!r}"
        )
    return HedgeParams(lookback, min_observations)


def z_score_param(value: ParamValue) -> Mapping[str, ParamValue]:
    """The parameter group `z_score` (module `param_groups`) in its normalized form:
    `kind` `"frozen"`, the only kind so far, with no keys of its own; the mean and standard
    deviation of the level fit are kept per intent. Refuses anything else with a
    `ValueError`."""
    return group_param(value, "z_score", {_FROZEN: _FROZEN_KEYS}, lambda _: {"kind": _FROZEN})


@dataclass(frozen=True, slots=True)
class LevelFit:
    """A valid level fit: the hedge ratio and the spread's mean and sample standard
    deviation (D6 on #161)."""

    hedge_ratio: float
    mean: float
    standard_deviation: float


def fit_levels(
    levels: NDArray[np.float64], valid: NDArray[np.bool_], min_observations: int
) -> LevelFit | None:
    """The level fit of a window, or None if the fit is invalid (D2, D8 on #161).

    `levels` holds one row per session and one column per leg (first, second), `valid`
    the sessions to use. Pure: OLS, mean and standard deviation use only the valid
    sessions (pairwise deletion). Invalid with fewer than `min_observations` of them, if
    a leg's valid levels are all equal (detected on the inputs, since the mean of equal
    floats need not equal them) or if the spread's standard deviation is 0.
    """
    rows = levels[valid]
    if len(rows) < min_observations:
        return None
    first, second = rows[:, 0], rows[:, 1]
    if np.ptp(first) == 0:
        return None
    if np.ptp(second) == 0:
        return None
    dx = second - second.mean()
    hedge_ratio = float(dx @ (first - first.mean()) / (dx @ dx))
    spread = first - hedge_ratio * second
    standard_deviation = float(spread.std(ddof=1))
    if standard_deviation == 0:
        return None
    return LevelFit(hedge_ratio, float(spread.mean()), standard_deviation)


def z_score(fit: LevelFit, levels: NDArray[np.float64]) -> float:
    """The z-score of the spread of one session's levels (first, second) under `fit`."""
    spread = levels[0] - fit.hedge_ratio * levels[1]
    return float((spread - fit.mean) / fit.standard_deviation)


class FittedState(Protocol):
    """What the pair signal needs from its user's fitted state: the refit session, the
    level fit and the strategy reference recorded with an `open`."""

    @property
    def refit_session(self) -> Session: ...

    @property
    def level_fit(self) -> LevelFit: ...

    def strategy_reference(self) -> str: ...


@dataclass(frozen=True, slots=True)
class _OpenedSpread[F: FittedState]:
    """An intent the strategy opened: long or short spread, and the fitted state of its
    entry (D8 on #18)."""

    long: bool
    fitted: F


def _entry_side(z: float, entry_z: Decimal) -> bool | None:
    """The entry rule: long spread (True) at z <= -entry_z, short spread (False) at
    z >= entry_z, otherwise no entry (None)."""
    # Decimal on the left: Python compares it with a float exactly (#161).
    if -entry_z >= z:
        return True
    if entry_z <= z:
        return False
    return None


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
    """The decisions of one pair strategy: its current fitted state, the fitted state of
    each intent it opened, the cooldown and the intent IDs `pair-1`, `pair-2`, … in the
    order of the opens."""

    def __init__(
        self,
        pair: tuple[Instrument, Instrument],
        entry_z: Decimal,
        exit_z: Decimal,
        exits: Sequence[TimeStop],
    ) -> None:
        self._pair = pair
        self._entry_z = entry_z
        self._exit_z = exit_z
        self._exits = tuple(exits)
        self._fitted: F | None = None
        self._opened: dict[str, _OpenedSpread[F]] = {}
        # The decision session of the last time stop with cooldown `until_refit`; one
        # field suffices with at most one active intent (D6 on #189).
        self._cooldown_session: Session | None = None

    def refit(self, fitted: F | None) -> None:
        """Replace the fitted state by a valid refit's; None, an invalid refit, keeps it."""
        if fitted is not None:
            self._fitted = fitted

    def decide(
        self, ctx: DecisionContext, z_score_of: Callable[[F], float | None]
    ) -> Sequence[Intent]:
        """The intents of a decision. `z_score_of` gives the decision session's z-score
        under a fitted state, or None if the session is invalid; it is called at most
        once, and only when a rule needs the z-score."""
        active = [e for e in ctx.intent_book.values() if e.status is IntentStatus.ACTIVE]
        if active:
            # At most one: no open while an intent is active (D4 on #161).
            (entry,) = active
            if _unwinding(entry):
                return (CloseIntent(entry.intent_id),)
            return self._exit(ctx, entry, z_score_of)
        return self._entry(ctx, z_score_of)

    def _exit(
        self,
        ctx: DecisionContext,
        entry: IntentBookEntry,
        z_score_of: Callable[[F], float | None],
    ) -> Sequence[Intent]:
        """The z-score exit, then the exit specs (D9 on #189)."""
        opened = self._opened[entry.intent_id]
        z = z_score_of(opened.fitted)
        if z is not None and _z_score_exit(z, opened.long, self._exit_z):
            return (CloseIntent(entry.intent_id),)
        fired = first_exit(self._exits, entry.open_session, ctx.data_view.sessions)
        if fired is None:
            return ()
        if fired.cooldown is Cooldown.UNTIL_REFIT:
            self._cooldown_session = ctx.session
        return (CloseIntent(entry.intent_id),)

    def _entry(
        self, ctx: DecisionContext, z_score_of: Callable[[F], float | None]
    ) -> Sequence[Intent]:
        fitted = self._fitted
        if fitted is None:
            return ()
        stopped_on = self._cooldown_session
        if stopped_on is not None and fitted.refit_session <= stopped_on:
            return ()
        z = z_score_of(fitted)
        if z is None:
            return ()
        long = _entry_side(z, self._entry_z)
        if long is None:
            return ()
        intent_id = f"pair-{len(self._opened) + 1}"
        self._opened[intent_id] = _OpenedSpread(long, fitted)
        sign = 1.0 if long else -1.0
        first, second = self._pair
        legs = (Leg(first, sign), Leg(second, -sign * fitted.level_fit.hedge_ratio))
        return (OpenIntent(intent_id, legs, 1.0, fitted.strategy_reference()),)
