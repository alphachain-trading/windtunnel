"""PairsTrading, Stage 2's strategy (#161; epic #160).

One pair fixed in the run config (glossary: Pair). A refit estimates the hedge ratio β by
OLS with intercept of the first leg's log total-return index on the second's, in level
space, and the mean and sample standard deviation of the spread s = log index₁ - β · log
index₂ over the valid sessions of the last `lookback` calendar sessions (D1 on #18; D2,
D8 on #161). The index includes the cash dividends and is computed from history start
(D3 on #19; `total_return`).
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

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.exits import Cooldown, exit_specs, first_exit
from windtunnel.components.strategy.total_return import total_return_index
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    Session,
    check_param_keys,
    decimal_param,
    int_param,
)
from windtunnel.strategy_interface import (
    CloseIntent,
    DataView,
    DecisionContext,
    Intent,
    IntentBookEntry,
    IntentStatus,
    Leg,
    OpenIntent,
    PriceBasis,
    RefitContext,
)

_KEYS: Final = frozenset({"pair", "lookback", "min_observations", "entry_z", "exit_z", "exits"})
# The smallest window with a nonzero residual after a fit with intercept and slope.
_MIN_WINDOW: Final = 3


@dataclass(frozen=True, slots=True)
class FittedState:
    """A valid refit: its session, the hedge ratio and the spread's mean and sample
    standard deviation (D6 on #161)."""

    refit_session: Session
    hedge_ratio: float
    mean: float
    standard_deviation: float

    def strategy_reference(self) -> str:
        """The canonical form recorded with an `open` (D6 on #161): a JSON object with
        sorted keys, no whitespace, floats in their shortest round-trip form."""
        return json.dumps(
            {
                "hedge_ratio": self.hedge_ratio,
                "mean": self.mean,
                "refit_session": self.refit_session.isoformat(),
                "standard_deviation": self.standard_deviation,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

    def z_score(self, logs: NDArray[np.float64]) -> float:
        """The z-score of the spread of one session's log total-return indices (first,
        second)."""
        spread = logs[0] - self.hedge_ratio * logs[1]
        return float((spread - self.mean) / self.standard_deviation)


@dataclass(frozen=True, slots=True)
class _OpenedSpread:
    """An intent the strategy opened: long or short spread, and the fitted state of its
    entry (D8 on #18)."""

    long: bool
    fitted: FittedState


def _log_index(
    view: DataView, pair: tuple[Instrument, Instrument], lookback: int
) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
    """The log total-return indices of the last `lookback` sessions (rows) of the pair
    (columns), NaN where a session is invalid, and the validity mask.

    A session is valid if both legs have a close > 0 (D2 on #161). The index is NaN where
    a leg has none, which compares as False, and with dividends >= 0 positive where it has
    one. The log is taken only where valid, so a missing close raises no RuntimeWarning.
    Run refuses closes <= 0 before the first step (ADR 0002); the mask stays, because it
    also masks missing closes."""
    index = total_return_index(view, pair)[-lookback:]
    valid = (index > 0).all(axis=1)
    logs = np.full(index.shape, np.nan)
    np.log(index, out=logs, where=valid[:, None])
    return logs, valid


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


def fit(
    session: Session,
    logs: NDArray[np.float64],
    valid: NDArray[np.bool_],
    min_observations: int,
) -> FittedState | None:
    """The fitted state of a window, or None if the fit is invalid (D2, D8 on #161).

    Pure: OLS, mean and standard deviation use only the valid sessions (pairwise
    deletion). Invalid with fewer than `min_observations` of them, if a leg's valid log
    total-return indices are all equal (detected on the inputs, since the mean of equal
    floats need not equal them) or if the spread's standard deviation is 0.
    """
    rows = logs[valid]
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
    return FittedState(session, hedge_ratio, float(spread.mean()), standard_deviation)


class PairsTrading:
    """Implements `Strategy`: pairs trading on the z-score of a refitted spread.

    Parameters, all required (ADR 0004, no defaults):

    - `pair`: an array of two distinct instrument IDs; the first is the reference leg
      with weight 1. IDs are opaque (ADR 0002).
    - `lookback`: int ≥ 3, the refit window in calendar sessions.
    - `min_observations`: int with 3 ≤ `min_observations` ≤ `lookback`, the valid
      sessions a refit needs.
    - `entry_z` > 0 and `exit_z` with 0 ≤ `exit_z` < `entry_z`, `Decimal` (a str in TOML).
    - `exits`: an array of exit specs as in the module `exits`; `[]` is an explicit value.

    The refit schedule is the strategy entry's. `min_history` is `min_observations`, the
    required instruments are the pair, the price basis `split_adjusted`. Whether an intent
    is active comes from the intent book (D4 on #161); intent IDs are `pair-1`, `pair-2`,
    … in the order of the opens. An active intent that is being unwound gets a `close` at
    every decision until it is closed, regardless of the closes and the z-score (D1 on
    #162); a decision session without a valid close of both legs otherwise gives no entry
    and no z-score exit, but an exit spec may fire.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        check_param_keys(params, _KEYS)
        pair = params["pair"]
        if not (
            isinstance(pair, tuple) and len(pair) == 2 and all(isinstance(i, str) for i in pair)
        ):
            raise ValueError(f"pair must be an array of two instrument IDs, got {pair!r}")
        if pair[0] == pair[1]:
            raise ValueError(f"pair must hold two distinct instrument IDs, got {pair!r}")
        lookback = int_param(params["lookback"], "lookback")
        if lookback < _MIN_WINDOW:
            raise ValueError(f"lookback must be >= {_MIN_WINDOW}, got {lookback!r}")
        min_observations = int_param(params["min_observations"], "min_observations")
        if not _MIN_WINDOW <= min_observations <= lookback:
            raise ValueError(
                f"min_observations must satisfy {_MIN_WINDOW} <= min_observations <= "
                f"lookback ({lookback}), got {min_observations!r}"
            )
        entry_z = decimal_param(params["entry_z"], "entry_z")
        if not entry_z > 0:
            raise ValueError(f"entry_z must be > 0, got {params['entry_z']!r}")
        exit_z = decimal_param(params["exit_z"], "exit_z")
        if not 0 <= exit_z < entry_z:
            raise ValueError(
                f"exit_z must satisfy 0 <= exit_z < entry_z ({entry_z}), got {params['exit_z']!r}"
            )
        exit_specs(params["exits"])
        return {
            "pair": pair,
            "lookback": lookback,
            "min_observations": min_observations,
            "entry_z": entry_z,
            "exit_z": exit_z,
            "exits": params["exits"],
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        pair, lookback = normalized["pair"], normalized["lookback"]
        min_observations = normalized["min_observations"]
        entry_z, exit_z = normalized["entry_z"], normalized["exit_z"]
        # normalize_params yields these types.
        assert isinstance(pair, tuple) and isinstance(lookback, int)
        assert isinstance(min_observations, int)
        assert isinstance(entry_z, Decimal) and isinstance(exit_z, Decimal)
        self._pair = (Instrument(str(pair[0])), Instrument(str(pair[1])))
        self._lookback = lookback
        self._min_observations = min_observations
        self._entry_z = entry_z
        self._exit_z = exit_z
        self._exits = exit_specs(normalized["exits"])
        self._fitted: FittedState | None = None
        self._opened: dict[str, _OpenedSpread] = {}
        # The decision session of the last time stop with cooldown `until_refit`; one
        # field suffices with at most one active intent (D6 on #189).
        self._cooldown_session: Session | None = None

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return self._min_observations

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        return frozenset(self._pair)

    def refit(self, ctx: RefitContext) -> None:
        """Replace the fitted state by a valid fit of the window; otherwise keep it."""
        logs, valid = _log_index(ctx.data_view, self._pair, self._lookback)
        fitted = fit(ctx.session, logs, valid, self._min_observations)
        if fitted is not None:
            self._fitted = fitted

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        active = [e for e in ctx.intent_book.values() if e.status is IntentStatus.ACTIVE]
        if active:
            # At most one: no open while an intent is active (D4 on #161).
            (entry,) = active
            if _unwinding(entry):
                return (CloseIntent(entry.intent_id),)
            return self._exit(ctx, entry)
        return self._entry(ctx)

    def _today(self, ctx: DecisionContext) -> NDArray[np.float64] | None:
        """The decision session's log total-return indices, or None if the session is
        invalid (D2 on #161)."""
        logs, valid = _log_index(ctx.data_view, self._pair, 1)
        return logs[-1] if valid[-1] else None

    def _exit(self, ctx: DecisionContext, entry: IntentBookEntry) -> Sequence[Intent]:
        """The z-score exit, then the exit specs (D9 on #189)."""
        opened = self._opened[entry.intent_id]
        today = self._today(ctx)
        if today is not None:
            z = opened.fitted.z_score(today)
            # Decimal on the left: Python compares it with a float exactly (D5 on #161).
            if -self._exit_z <= z if opened.long else self._exit_z >= z:
                return (CloseIntent(entry.intent_id),)
        fired = first_exit(self._exits, entry.open_session, ctx.data_view.sessions)
        if fired is None:
            return ()
        if fired.cooldown is Cooldown.UNTIL_REFIT:
            self._cooldown_session = ctx.session
        return (CloseIntent(entry.intent_id),)

    def _entry(self, ctx: DecisionContext) -> Sequence[Intent]:
        fitted = self._fitted
        if fitted is None:
            return ()
        stopped_on = self._cooldown_session
        if stopped_on is not None and fitted.refit_session <= stopped_on:
            return ()
        today = self._today(ctx)
        if today is None:
            return ()
        z = fitted.z_score(today)
        if -self._entry_z >= z:
            long = True
        elif self._entry_z <= z:
            long = False
        else:
            return ()
        intent_id = f"pair-{len(self._opened) + 1}"
        self._opened[intent_id] = _OpenedSpread(long, fitted)
        sign = 1.0 if long else -1.0
        first, second = self._pair
        legs = (Leg(first, sign), Leg(second, -sign * fitted.hedge_ratio))
        return (OpenIntent(intent_id, legs, 1.0, fitted.strategy_reference()),)
