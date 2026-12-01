"""PairsTrading, Stage 2's strategy (#161; epic #160).

One pair fixed in the run config (glossary: Pair). A refit estimates the hedge ratio β by
OLS with intercept of the first leg's log total-return index on the second's, in level
space, and the mean and sample standard deviation of the spread s = log index₁ - β · log
index₂ over the valid sessions of the last `lookback` calendar sessions (D1 on #18; D2,
D8 on #161). The index includes the cash dividends and is computed from history start
(D3 on #19; `total_return`).
The level fit, the z-score, the decisions with the unwind policy and the exits come from
the pair signal (module `pair_signal`; #194), on the log total-return indices.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.exits import exit_specs
from windtunnel.components.strategy.pair_signal import (
    LevelFit,
    PairSignal,
    fit_levels,
    pair_param,
    threshold_params,
    z_score,
)
from windtunnel.components.strategy.total_return import total_return_index
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    Session,
    check_param_keys,
    int_param,
)
from windtunnel.strategy_interface import (
    DataView,
    DecisionContext,
    Intent,
    PriceBasis,
    RefitContext,
)

_KEYS: Final = frozenset({"pair", "lookback", "min_observations", "entry_z", "exit_z", "exits"})
# The smallest window with a nonzero residual after a fit with intercept and slope.
_MIN_WINDOW: Final = 3


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A valid refit: its session and the level fit of the log total-return indices
    (D6 on #161)."""

    refit_session: Session
    level_fit: LevelFit

    def strategy_reference(self) -> str:
        """The canonical form recorded with an `open` (D6 on #161): a JSON object with
        sorted keys, no whitespace, floats in their shortest round-trip form."""
        return json.dumps(
            {
                "hedge_ratio": self.level_fit.hedge_ratio,
                "mean": self.level_fit.mean,
                "refit_session": self.refit_session.isoformat(),
                "standard_deviation": self.level_fit.standard_deviation,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )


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
        pair = pair_param(params["pair"])
        lookback = int_param(params["lookback"], "lookback")
        if lookback < _MIN_WINDOW:
            raise ValueError(f"lookback must be >= {_MIN_WINDOW}, got {lookback!r}")
        min_observations = int_param(params["min_observations"], "min_observations")
        if not _MIN_WINDOW <= min_observations <= lookback:
            raise ValueError(
                f"min_observations must satisfy {_MIN_WINDOW} <= min_observations <= "
                f"lookback ({lookback}), got {min_observations!r}"
            )
        entry_z, exit_z = threshold_params(params["entry_z"], params["exit_z"])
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
        self._signal = PairSignal[_FittedState](
            self._pair, entry_z, exit_z, exit_specs(normalized["exits"])
        )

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
        level_fit = fit_levels(logs, valid, self._min_observations)
        self._signal.refit(None if level_fit is None else _FittedState(ctx.session, level_fit))

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        return self._signal.decide(ctx, lambda fitted: self._z_score(ctx, fitted))

    def _z_score(self, ctx: DecisionContext, fitted: _FittedState) -> float | None:
        """The z-score of the decision session's log total-return indices under `fitted`,
        or None if the session is invalid (D2 on #161)."""
        logs, valid = _log_index(ctx.data_view, self._pair, 1)
        return z_score(fitted.level_fit, logs[-1]) if valid[-1] else None
