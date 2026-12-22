"""PairsTrading, a pair strategy (#161; epic #160).

One pair fixed in the run config (glossary: Pair). Its levels (glossary: Level) are the
legs' log total-return indices. A refit estimates the hedge ratio β with the `hedge` group's
estimator, OLS with intercept of the first leg on the second or the first principal
component, on the levels or on their returns, the log total returns (#413), and the mean
and sample standard deviation of the spread s = log index₁ - β · log index₂ over the valid
sessions of the hedge window: the last `hedge.lookback` calendar sessions, one more under
`"returns"` (D1 on #18; D2, D8 on #161). The index includes the cash dividends and is
computed from history start (D3 on #19; module `features`).
The level fit, the spread, the moments and the z-score are feature functions (module
`features`; ADR 0010), composed by the pair signal for every `z_score` kind; the decisions
with the unwind policy and the exits come from the pair signal (module `pair_signal`; #194,
#215), on the log total-return indices.

Trace kinds (#226; D3 on #220; #297): `fit`, one record per refit call, valid or not, with the
legs of the pair and the hedge ratio, mean and standard deviation of the level fit (None if
it is invalid; valid means adopted); `levels`, two records per decision, first leg then
second, with the log total-return index of the decision session as seen at that decision,
None where the session is invalid for the pair; and the pair signal's `signal`, plus the
kind of each configured entry condition (module `entry_conditions`); `fit`, `signal` and the
entry-condition kinds carry `first_leg` and `second_leg` (#319).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

import numpy as np

from windtunnel.components.strategy.entry_conditions import (
    EntryCondition,
    entry_conditions,
)
from windtunnel.components.strategy.exits import TimeStop, exit_specs
from windtunnel.components.strategy.features import (
    Fit,
    LevelFit,
    fit_hedge,
    log_total_return_index,
    total_return_index,
)
from windtunnel.components.strategy.pair_signal import (
    FIT,
    FIT_SCHEMA,
    HEDGE,
    SIGNAL,
    SIGNAL_SCHEMA,
    HedgeParams,
    PairSignal,
    ZScoreParams,
    exit_z_param,
    fit_record,
    hedge_param,
    pair_param,
    pair_trace_kinds,
    z_score_param,
)
from windtunnel.kernel import (
    Instrument,
    ParamValue,
    Session,
    TraceFieldType,
    TraceSchema,
    check_param_keys,
)
from windtunnel.strategy_interface import (
    DecisionContext,
    Intent,
    PriceBasis,
    RefitContext,
)

_KEYS: Final = frozenset({"pair", "hedge", "z_score", "entry_conditions", "exit_z", "exits"})
_LEVELS: Final = "levels"
_TRACE_KINDS: Final[Mapping[str, TraceSchema]] = {
    FIT: FIT_SCHEMA,
    _LEVELS: {"instrument": TraceFieldType.STR, "level": TraceFieldType.FLOAT},
    SIGNAL: SIGNAL_SCHEMA,
}


@dataclass(frozen=True, slots=True)
class _Params:
    """The parsed parameters."""

    pair: tuple[str, str]
    hedge: HedgeParams
    z_score: ZScoreParams
    entry_conditions: tuple[EntryCondition, ...]
    exit_z: Decimal
    exits: tuple[TimeStop, ...]


def _parse(params: Mapping[str, ParamValue]) -> _Params:
    check_param_keys(params, _KEYS)
    pair = pair_param(params["pair"])
    hedge = hedge_param(params["hedge"])
    z_score = z_score_param(params["z_score"])
    conditions = entry_conditions(params["entry_conditions"])
    exit_z = exit_z_param(params["exit_z"], conditions)
    return _Params(pair, hedge, z_score, conditions, exit_z, exit_specs(params["exits"]))


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A valid refit: the `hedge` fit, the level fit of the log total-return indices
    (D6 on #161), under its fit ID."""

    hedge: Fit[LevelFit]
    pair: tuple[Instrument, Instrument]

    @property
    def refit_session(self) -> Session:
        return self.hedge.refit_session

    def strategy_reference(self, mean: float, standard_deviation: float) -> str:
        """The canonical form recorded with an `open` (D6 on #161): a JSON object with
        sorted keys, no whitespace, floats in their shortest round-trip form. `mean` and
        `standard_deviation` are those of the `open`'s decision (D16 on #212)."""
        return json.dumps(
            {
                "hedge_ratio": self.hedge.parameters.hedge_ratio,
                "mean": mean,
                "refit_session": self.refit_session.isoformat(),
                "standard_deviation": standard_deviation,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )


class PairsTrading:
    """Implements `Strategy`: pairs trading on the z-score of a refitted spread.

    Parameters, all required (ADR 0004, no defaults):

    - `pair`: an array of two distinct instrument IDs; the first is the reference leg
      with weight 1. IDs are opaque (ADR 0002).
    - `hedge`: a table with `kind` `"ols"`, OLS with intercept of the first leg on the
      second, or `"pca"`, the first principal component of both legs (#413); `fit_on`
      `"levels"` or `"returns"`, the series the hedge ratio is fitted on (glossary: Level);
      `lookback`, an int ≥ 3, the hedge window in observations of `fit_on`: the last
      `lookback` calendar sessions, `lookback` + 1 under `"returns"` (glossary: Lookback);
      `min_observations`, an int with 3 ≤ `min_observations` ≤ `lookback`, the
      observations in it a refit needs: valid levels, or returns between consecutive valid
      sessions. The spread, its moments and the z-score are in levels in every combination.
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
    - `entry_conditions`: a non-empty array of entry conditions as in the module
      `entry_conditions`, with exactly one of kind `"z_threshold"` and its `entry_z` > 0,
      `Decimal` (a str in TOML); an intent opens iff every condition passes.
    - `exit_z` with 0 ≤ `exit_z` < the `z_threshold`'s `entry_z`, `Decimal` (a str in TOML).
    - `exits`: an array of exit specs as in the module `exits`; `[]` is an explicit value.

    The refit schedule is the strategy entry's. `min_history` is the valid levels a level
    fit needs, `hedge.min_observations` (+ 1 under `"returns"`), or the maximum of that and
    `z_score.min_observations` under `"rolling"` and `"ewm"`; the required instruments are
    the pair, the price basis `split_adjusted`.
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
            "entry_conditions": tuple(c.normalized() for c in p.entry_conditions),
            "exit_z": p.exit_z,
            "exits": params["exits"],
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        p = _parse(params)
        self._pair = (Instrument(p.pair[0]), Instrument(p.pair[1]))
        self._hedge = p.hedge
        self._min_history = max(p.hedge.min_levels, p.z_score.min_levels)
        self._trace_kinds = pair_trace_kinds(_TRACE_KINDS, p.entry_conditions)
        self._signal = PairSignal[_FittedState](
            [self._pair], p.z_score, p.entry_conditions, p.exit_z, p.exits
        )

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
        return self._trace_kinds

    def refit(self, ctx: RefitContext) -> None:
        """Replace the fitted state by a valid fit of the window; otherwise keep it. Writes
        the `fit` record of the call."""
        logs, valid = log_total_return_index(
            total_return_index(ctx.data_view, self._pair)[-self._hedge.sessions :]
        )
        level_fit = fit_hedge(
            logs, valid, self._hedge.kind, self._hedge.fit_on, self._hedge.min_observations
        )
        hedge = None if level_fit is None else Fit(HEDGE, ctx.session, level_fit)
        ctx.trace_sink.record(FIT, fit_record(self._pair, hedge, hedge is not None))
        self._signal.refit(None if hedge is None else (_FittedState(hedge, self._pair),))

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The pair signal's decision; writes the `levels` records of the decision session
        first."""
        # The log total-return indices do not depend on the fitted state, so one
        # computation serves the levels and both z-scores (D3 on #226). The pair signal asks
        # for the z-score window and the session before it, `signal.sessions` sessions, the
        # window computed here.
        logs, valid = log_total_return_index(
            total_return_index(ctx.data_view, self._pair)[-self._signal.sessions :]
        )
        for leg, level in zip(self._pair, logs[-1], strict=True):
            # NaN where `log_total_return_index` masks the session as invalid for the pair.
            ctx.trace_sink.record(
                _LEVELS,
                {"instrument": str(leg), "level": None if np.isnan(level) else float(level)},
            )
        # No eligibility windows: no instrument has reached a last session (#395).
        return self._signal.decide(ctx, lambda _fitted, _sessions: (logs, valid), frozenset())
