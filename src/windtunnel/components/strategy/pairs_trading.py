"""PairsTrading, Stage 2's strategy (#161; epic #160).

One pair fixed in the run config (glossary: Pair). A refit estimates the hedge ratio β by
OLS with intercept of the first leg's log total-return index on the second's, in level
space, and the mean and sample standard deviation of the spread s = log index₁ - β · log
index₂ over the valid sessions of the last `hedge.lookback` calendar sessions (D1 on #18;
D2, D8 on #161). The index includes the cash dividends and is computed from history start
(D3 on #19; `total_return`).
The level fit, the z-score of every `z_score` kind, the decisions with the unwind policy
and the exits come from the pair signal (module `pair_signal`; #194, #215), on the log
total-return indices.

Trace kinds (#226; D3 on #220): `fit`, one record per refit call, valid or not, with the
hedge ratio, mean and standard deviation of the level fit (None if it is invalid; valid
means adopted); `levels`, two records per decision, first leg then second, with the log
total-return index of the decision session as seen at that decision, None where the
session is invalid for the pair; and the pair signal's `signal`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.exits import TimeStop, exit_specs
from windtunnel.components.strategy.pair_signal import (
    SIGNAL,
    SIGNAL_SCHEMA,
    HedgeParams,
    LevelFit,
    PairSignal,
    ZScoreParams,
    fit_levels,
    hedge_param,
    pair_param,
    threshold_params,
    z_score_param,
)
from windtunnel.components.strategy.total_return import total_return_index
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    Session,
    TraceFieldType,
    TraceSchema,
    check_param_keys,
)
from windtunnel.strategy_interface import (
    DataView,
    DecisionContext,
    Intent,
    PriceBasis,
    RefitContext,
)

_KEYS: Final = frozenset({"pair", "hedge", "z_score", "entry_z", "exit_z", "exits"})
_FIT: Final = "fit"
_LEVELS: Final = "levels"
_TRACE_KINDS: Final[Mapping[str, TraceSchema]] = {
    _FIT: {
        "valid": TraceFieldType.BOOL,
        "hedge_ratio": TraceFieldType.FLOAT,
        "mean": TraceFieldType.FLOAT,
        "standard_deviation": TraceFieldType.FLOAT,
    },
    _LEVELS: {"instrument": TraceFieldType.STR, "level": TraceFieldType.FLOAT},
    SIGNAL: SIGNAL_SCHEMA,
}


@dataclass(frozen=True, slots=True)
class _Params:
    """The parsed parameters."""

    pair: tuple[str, str]
    hedge: HedgeParams
    z_score: ZScoreParams
    entry_z: Decimal
    exit_z: Decimal
    exits: tuple[TimeStop, ...]


def _parse(params: Mapping[str, ParamValue]) -> _Params:
    check_param_keys(params, _KEYS)
    pair = pair_param(params["pair"])
    hedge = hedge_param(params["hedge"])
    z_score = z_score_param(params["z_score"])
    entry_z, exit_z = threshold_params(params["entry_z"], params["exit_z"])
    return _Params(pair, hedge, z_score, entry_z, exit_z, exit_specs(params["exits"]))


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A valid refit: its session and the level fit of the log total-return indices
    (D6 on #161)."""

    refit_session: Session
    level_fit: LevelFit

    def strategy_reference(self, mean: float, standard_deviation: float) -> str:
        """The canonical form recorded with an `open` (D6 on #161): a JSON object with
        sorted keys, no whitespace, floats in their shortest round-trip form. `mean` and
        `standard_deviation` are those of the `open`'s decision (D16 on #212)."""
        return json.dumps(
            {
                "hedge_ratio": self.level_fit.hedge_ratio,
                "mean": mean,
                "refit_session": self.refit_session.isoformat(),
                "standard_deviation": standard_deviation,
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
    - `hedge`: a table with `kind` `"ols"`, OLS with intercept on the spread levels, the
      only kind so far; `lookback`, an int ≥ 3, the hedge window: the last `lookback`
      calendar sessions; `min_observations`, an int with 3 ≤ `min_observations` ≤
      `lookback`, the valid sessions in it a refit needs.
    - `z_score`: a table, the statistics of the z-score (module `pair_signal`):
      - `kind` `"frozen"`, without further keys: the spread's mean and standard deviation
        over the hedge window at the refit, kept per intent;
      - `kind` `"rolling"`, with `lookback`, an int ≥ 3, the window: the last `lookback`
        calendar sessions up to and including the decision session, and
        `min_observations`, an int with 3 ≤ `min_observations` ≤ `lookback`, the valid
        sessions in it a z-score needs: mean and sample standard deviation recomputed at
        every decision;
      - `kind` `"ewm"`, as `"rolling"` with `half_life`, an int ≥ 1 in calendar sessions:
        exponentially weighted mean and standard deviation.
      Under `"rolling"` the decision session's |z| is at most (n - 1)/√n for n valid
      sessions in the window, and less under `"ewm"`; an `entry_z` above it never opens
      (D21 on #212).
    - `entry_z` > 0 and `exit_z` with 0 ≤ `exit_z` < `entry_z`, `Decimal` (a str in TOML).
    - `exits`: an array of exit specs as in the module `exits`; `[]` is an explicit value.

    The refit schedule is the strategy entry's. `min_history` is `hedge.min_observations`,
    or max(`hedge.min_observations`, `z_score.min_observations`) under `"rolling"` and
    `"ewm"`; the required instruments are the pair, the price basis `split_adjusted`.
    Whether an intent is active comes from the intent book (D4 on #161); intent IDs are
    `pair-1`, `pair-2`, … in the order of the opens. An active intent that is being
    unwound gets a `close` at every decision until it is closed, regardless of the closes
    and the z-score (D1 on #162); a decision without a z-score (a decision session
    without a valid close of both legs, or under `"rolling"` and `"ewm"` too few valid
    sessions in the window or a constant spread there) otherwise gives no entry and no
    z-score exit, but an exit spec may fire.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        p = _parse(params)
        return {
            "pair": p.pair,
            "hedge": p.hedge.normalized(),
            "z_score": p.z_score.normalized(),
            "entry_z": p.entry_z,
            "exit_z": p.exit_z,
            "exits": params["exits"],
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        p = _parse(params)
        self._pair = (Instrument(p.pair[0]), Instrument(p.pair[1]))
        self._lookback, self._min_observations = p.hedge.lookback, p.hedge.min_observations
        self._min_history = max(p.hedge.min_observations, p.z_score.min_levels)
        self._z_score_sessions = p.z_score.sessions
        self._signal = PairSignal[_FittedState](self._pair, p.z_score, p.entry_z, p.exit_z, p.exits)

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return self._min_history

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        return frozenset(self._pair)

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        return _TRACE_KINDS

    def refit(self, ctx: RefitContext) -> None:
        """Replace the fitted state by a valid fit of the window; otherwise keep it. Writes
        the `fit` record of the call."""
        logs, valid = _log_index(ctx.data_view, self._pair, self._lookback)
        level_fit = fit_levels(logs, valid, self._min_observations)
        ctx.trace_sink.record(
            _FIT,
            {
                "valid": level_fit is not None,
                "hedge_ratio": None if level_fit is None else level_fit.hedge_ratio,
                "mean": None if level_fit is None else level_fit.mean,
                "standard_deviation": None if level_fit is None else level_fit.standard_deviation,
            },
        )
        self._signal.refit(None if level_fit is None else _FittedState(ctx.session, level_fit))

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The pair signal's decision; writes the `levels` records of the decision session
        first."""
        # The log total-return indices do not depend on the fitted state, so one
        # computation serves the levels and both z-scores (D3 on #226). The pair signal asks
        # for the z-score window, `z_score.sessions` sessions, the window computed here.
        logs, valid = _log_index(ctx.data_view, self._pair, self._z_score_sessions)
        for leg, level in zip(self._pair, logs[-1], strict=True):
            # NaN where `_log_index` masks the session as invalid for the pair.
            ctx.trace_sink.record(
                _LEVELS,
                {"instrument": str(leg), "level": None if np.isnan(level) else float(level)},
            )
        return self._signal.decide(ctx, lambda _fitted, _sessions: (logs, valid))
