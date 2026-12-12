"""ResidualPairsTrading, the StatArb pair strategy of milestone M2 (#195; epic #191).

Pairs trading on the cumulative residual returns of the two legs against required
factors (D4, D5, D14 on #19). A refit takes the last `factor_model.lookback` + 1 calendar
sessions of the data view; a session is valid if both legs and every factor have a close
> 0 (D11 on #19). Its returns are the log returns of the total-return index (D3 on #19; D1 on #195)
between consecutive valid sessions, a multi-session return over invalid ones. Per leg one
weighted least-squares regression on a constant and the factors' returns with decay
weights (`"wls"`) or unit weights (`"ols"`; module `factor_model`); the cumulative residual
returns start at 0 at the factor window's first valid session. Under `"ols"` the residuals
of the window sum to 0, so the cumulative residual returns end at 0 at the anchor and, under
a `"frozen"` z-score, the z-score at the anchor is -mean/sd of the level fit. The level fit
runs on the cumulative residual returns in the hedge window: the last `hedge.lookback`
calendar sessions, ending at the refit session.
Those cumulative residual returns keep the factor window's origin (D6, D14 on #212; D2 on
#214). The level fit, the z-score of every `z_score` kind, the decisions with the unwind
policy and the exits come from the pair signal (module `pair_signal`; #194, #215), on the
cumulative residual returns.

The fitted state keeps one fit per fit name, `factor_model` (the constants and loadings) and
`hedge` (the level fit), each with its fit ID (module `features`; ADR 0010), and the anchor:
the factor window's last valid session and both legs' cumulative residual returns there. At a
decision, the cumulative residual returns of a fitted state are anchored at its anchor over
any span, with its constants and loadings, also before the factor window (D9, D14 on #212; D4
on #215): at a valid session s at or after the anchor, the anchor cumulative residual return
plus the residual returns that end after the anchor up to s; before the anchor, the anchor
cumulative residual return minus the residual returns that end after s up to the anchor. The
returns run between consecutive valid sessions, so an `open` freezes the
whole model for its intent (D5 on #19; D8 on #18).

Trace kinds (#272; D1, D3 on #236; #226), all written whatever the selection:
- `levels`: per decision and leg (first leg first) `log_total_return_index`, the log of the
  total-return index, and `cumulative_residual_return`, the leg's cumulative residual return
  under the current fitted state (the entry z-score's); both None on a session that is not
  valid, the cumulative residual return None also before the first valid refit.
- `fit`: the pair signal's (module `pair_signal`): one record per refit call, `valid` False
  and three None values for an invalid refit.
- `factor_fit`: one record per refit call, leg (first leg first) and factor (in factor
  order): `constant` (the leg's, repeated per factor) and `loading`; None values for an
  invalid refit.
- `signal`: the pair signal's (module `pair_signal`; #226).
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, assert_never

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.exits import TimeStop, exit_specs
from windtunnel.components.strategy.factor_model import (
    FACTOR_MODEL,
    FactorModelFit,
    FactorModelParams,
    OlsFactorModel,
    WlsFactorModel,
    factor_model_param,
    fit_factor_model,
    residual_returns,
)
from windtunnel.components.strategy.features import (
    Fit,
    FitId,
    decay_weights,
    equal_weights,
    log_returns,
    log_total_return_index,
    total_return_index,
    valid_sessions,
)
from windtunnel.components.strategy.pair_signal import (
    FIT,
    FIT_SCHEMA,
    HEDGE,
    SIGNAL,
    SIGNAL_SCHEMA,
    HedgeParams,
    LevelFit,
    PairSignal,
    ZScoreParams,
    fit_levels,
    fit_record,
    hedge_param,
    pair_param,
    threshold_params,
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
    TraceScalar,
)

_KEYS: Final = frozenset({"pair", "factor_model", "hedge", "z_score", "entry_z", "exit_z", "exits"})
_LEVELS: Final = "levels"
_FACTOR_FIT: Final = "factor_fit"
_TRACE_KINDS: Final[Mapping[str, TraceSchema]] = {
    _LEVELS: {
        "instrument": TraceFieldType.STR,
        "log_total_return_index": TraceFieldType.FLOAT,
        "cumulative_residual_return": TraceFieldType.FLOAT,
    },
    FIT: FIT_SCHEMA,
    _FACTOR_FIT: {
        "instrument": TraceFieldType.STR,
        "factor": TraceFieldType.STR,
        "constant": TraceFieldType.FLOAT,
        "loading": TraceFieldType.FLOAT,
    },
    SIGNAL: SIGNAL_SCHEMA,
}


@dataclass(frozen=True, slots=True)
class _Params:
    """The parsed parameters."""

    pair: tuple[str, str]
    factor_model: FactorModelParams
    hedge: HedgeParams
    z_score: ZScoreParams
    entry_z: Decimal
    exit_z: Decimal
    exits: tuple[TimeStop, ...]


def _parse(params: Mapping[str, ParamValue]) -> _Params:
    check_param_keys(params, _KEYS)
    pair = pair_param(params["pair"])
    factor_model = factor_model_param(params["factor_model"], pair)
    hedge = hedge_param(params["hedge"])
    # The hedge window lies inside the factor window, which spans factor_model.lookback + 1
    # sessions (D9 on #212).
    if hedge.lookback > factor_model.lookback + 1:
        raise ValueError(
            "hedge: lookback must be <= factor_model.lookback + 1 "
            f"({factor_model.lookback + 1}), got {hedge.lookback!r}"
        )
    z_score = z_score_param(params["z_score"])
    entry_z, exit_z = threshold_params(params["entry_z"], params["exit_z"])
    return _Params(pair, factor_model, hedge, z_score, entry_z, exit_z, exit_specs(params["exits"]))


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A valid refit: one fit per fit name, `factor_model` (per leg the constant and
    loadings) and `hedge` (the level fit of the cumulative residual returns), both with the
    refit's session and their fit IDs, and the anchor (the factor window's last valid
    session and both legs' cumulative residual returns there). The leg and factor IDs key
    the strategy reference."""

    factor_model: Fit[FactorModelFit]
    hedge: Fit[LevelFit]
    pair: tuple[Instrument, Instrument]
    factors: tuple[Instrument, ...]
    anchor_session: Session
    anchor_cumulative_residual_returns: tuple[float, float]

    @property
    def refit_session(self) -> Session:
        return self.hedge.refit_session

    def strategy_reference(self, mean: float, standard_deviation: float) -> str:
        """The canonical form recorded with an `open` (D6 on #161; D6 on #195): a JSON
        object with sorted keys, no whitespace, floats in their shortest round-trip form.
        `mean` and `standard_deviation` are those of the `open`'s decision (D16 on #212).
        The anchor follows from the snapshot, `refit_session` and `factor_model.lookback`."""
        legs = {
            str(leg): {
                "constant": constant,
                "loadings": dict(zip(map(str, self.factors), loadings, strict=True)),
            }
            for leg, constant, loadings in zip(
                self.pair,
                self.factor_model.parameters.constants.tolist(),
                self.factor_model.parameters.loadings.tolist(),
                strict=True,
            )
        }
        return json.dumps(
            {
                "hedge_ratio": self.hedge.parameters.hedge_ratio,
                "legs": legs,
                "mean": mean,
                "refit_session": self.refit_session.isoformat(),
                "standard_deviation": standard_deviation,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )


class ResidualPairsTrading:
    """Implements `Strategy`: pairs trading on the z-score of the spread of the legs'
    cumulative residual returns against required factors.

    Parameters, all required (ADR 0004, no defaults):

    - `pair`: an array of two distinct instrument IDs; the first is the reference leg
      with weight 1. IDs are opaque (ADR 0002).
    - `factor_model`: a table with `kind` `"wls"` (decay weights) or `"ols"` (unit weights), and:
      - `factors`: a non-empty array of distinct instrument IDs, none of them a leg. They
        are required instruments and never traded (D6 on #19).
      - `return_type`: `"log"`, the only value so far (D1 on #195).
      - `lookback`: int, the regression window in returns: the last `lookback` + 1
        calendar sessions.
      - `min_observations`: int with number of factors + 2 ≤ `min_observations` ≤
        `lookback`, the returns a refit needs.
      - `half_life`: int ≥ 1, the decay half-life in calendar sessions (D3 on #195); only
        under `"wls"`, refused under `"ols"`.
    - `hedge`: a table with `kind` `"ols"`, OLS with intercept on the cumulative residual
      returns, the only kind so far; `lookback` and `min_observations` as in `PairsTrading`,
      counted in levels, and `lookback` ≤ `factor_model.lookback` + 1: the hedge window, the
      last `lookback` calendar sessions, lies inside the factor window (D9 on #212).
    - `z_score`: a table as in `PairsTrading`, `"frozen"`, `"rolling"` or `"ewm"`, counted
      in levels; its window is free of the factor window, and outside it the fitted
      state's constants and loadings apply (D9 on #212). Under `"rolling"` the decision
      session's |z| is at most (n - 1)/√n for n valid levels in the window, and less under
      `"ewm"`; an `entry_z` above it never opens (D21 on #212).
    - `entry_z` > 0 and `exit_z` with 0 ≤ `exit_z` < `entry_z`, `Decimal` (a str in TOML).
    - `exits`: an array of exit specs as in the module `exits`; `[]` is an explicit value.

    The refit schedule is the strategy entry's. `min_history` is
    max(`factor_model.min_observations` + 1, `hedge.min_observations`), under `"rolling"`
    and `"ewm"` with `z_score.min_observations` in the maximum too: a return needs the close
    before it, a level only its own session's closes (D14 on #212; D3 on #215); the required
    instruments are the pair and the factors; the price basis is `split_adjusted`. A refit
    is valid with at least `factor_model.min_observations` returns in the factor window (D1
    on #214), a full-rank leg regression (D2 on #195) and a valid level fit with at least
    `hedge.min_observations` levels in the hedge window (D8 on #161); otherwise the previous
    fitted state stays, whatever the `z_score` kind (D20 on #212). A decision without a
    z-score (a decision session that is not valid, or under `"rolling"` and `"ewm"` too few
    valid levels in the window or a constant spread there) gives no entry and no z-score
    exit; the unwind and the exit specs still act (#194).
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        p = _parse(params)
        return {
            "pair": p.pair,
            "factor_model": p.factor_model.normalized(),
            "hedge": p.hedge.normalized(),
            "z_score": p.z_score.normalized(),
            "entry_z": p.entry_z,
            "exit_z": p.exit_z,
            "exits": params["exits"],
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        p = _parse(params)
        self._pair = (Instrument(p.pair[0]), Instrument(p.pair[1]))
        self._factors = tuple(Instrument(f) for f in p.factor_model.factors)
        self._instruments = (*self._pair, *self._factors)
        self._lookback = p.factor_model.lookback
        self._min_observations = p.factor_model.min_observations
        self._factor_model = p.factor_model
        self._hedge_lookback = p.hedge.lookback
        self._hedge_min_observations = p.hedge.min_observations
        self._min_history = max(
            self._min_observations + 1, self._hedge_min_observations, p.z_score.min_levels
        )
        self._signal = PairSignal[_FittedState](self._pair, p.z_score, p.entry_z, p.exit_z, p.exits)

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return self._min_history

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        return frozenset(self._instruments)

    @property
    def trace_kinds(self) -> Mapping[str, TraceSchema]:
        return _TRACE_KINDS

    def refit(self, ctx: RefitContext) -> None:
        """Replace the fitted state by a valid fit of the window; otherwise keep it. Writes the
        `fit` record and the `factor_fit` records of the call."""
        window = self._lookback + 1
        index = total_return_index(ctx.data_view, self._instruments)[-window:]
        sessions = ctx.data_view.sessions[-window:]
        fitted = self._fit(index, sessions, ctx.session)
        ctx.trace_sink.record(FIT, fit_record(None if fitted is None else fitted.hedge))
        for record in self._factor_fit_records(fitted):
            ctx.trace_sink.record(_FACTOR_FIT, record)
        self._signal.refit(fitted)

    def _factor_fit_records(
        self, fitted: _FittedState | None
    ) -> list[dict[str, TraceScalar | None]]:
        """The values of the `factor_fit` records of a refit call, leg-major (first leg first,
        factors in factor order), the leg's constant repeated per factor; None values if the
        refit is invalid (not adopted), whatever the cause."""
        parameters = None if fitted is None else fitted.factor_model.parameters
        return [
            {
                "instrument": str(leg),
                "factor": str(factor),
                "constant": None if parameters is None else float(parameters.constants[k]),
                "loading": None if parameters is None else float(parameters.loadings[k, j]),
            }
            for k, leg in enumerate(self._pair)
            for j, factor in enumerate(self._factors)
        ]

    def _fit(
        self, index: NDArray[np.float64], sessions: Sequence[Session], refit_session: Session
    ) -> _FittedState | None:
        """The fitted state of a window's total-return index, or None if it is invalid."""
        valid = valid_sessions(index)
        returns, ends = log_returns(index, valid)
        # Age in calendar sessions from a return's end session to the refit session.
        ages = len(index) - 1 - ends
        match self._factor_model:
            case WlsFactorModel(half_life=half_life):
                weights = decay_weights(ages, half_life)
            case OlsFactorModel():
                weights = equal_weights(len(returns))
            case _:
                assert_never(self._factor_model)
        fit = fit_factor_model(returns[:, :2], returns[:, 2:], weights, self._min_observations)
        if fit is None:
            return None
        cumulative = np.cumsum(fit.residual_returns, axis=0)
        cumulative_residual_returns = np.vstack([np.zeros((1, 2)), cumulative])
        # Cumulative residual return 0 belongs to the first valid session, k to ends[k-1] (D2
        # on #214). The hedge window is the last hedge.lookback calendar sessions up to the
        # refit session (D6 on #212); its cumulative residual returns keep the factor window's
        # origin (D14 on #212).
        in_hedge_window = np.flatnonzero(valid) >= len(index) - self._hedge_lookback
        level_fit = fit_levels(
            cumulative_residual_returns, in_hedge_window, self._hedge_min_observations
        )
        if level_fit is None:
            return None
        # Both fits are built here, in one expression, from the one `refit_session` argument.
        return _FittedState(
            Fit(FACTOR_MODEL, refit_session, fit),
            Fit(HEDGE, refit_session, level_fit),
            self._pair,
            self._factors,
            # The fit's count check leaves at least factor_model.min_observations >= 3 returns.
            sessions[ends[-1]],
            (float(cumulative_residual_returns[-1, 0]), float(cumulative_residual_returns[-1, 1])),
        )

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The pair signal's decision; writes the `levels` records of the decision session
        (first leg first) after it."""
        index = total_return_index(ctx.data_view, self._instruments)
        # The decision session's row per `factor_model` fit (by fit ID), taken from the
        # rows the z-scores are computed from, so the `levels` record needs no second pass.
        decision_rows: dict[FitId, NDArray[np.float64]] = {}

        def cumulative_residual_returns_of(
            fitted: _FittedState, sessions: int
        ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
            rows, valid = self._cumulative_residual_returns(ctx, index, fitted, sessions)
            decision_rows[fitted.factor_model.fit_id] = rows[-1]
            return rows, valid

        intents = self._signal.decide(ctx, cumulative_residual_returns_of)
        current = self._signal.fitted
        # The row under the current `factor_model` fit, the entry z-score's; a missing key
        # raises.
        entry_row = None if current is None else decision_rows[current.factor_model.fit_id]
        logs, valid_row = log_total_return_index(index[-1:])
        valid_session = bool(valid_row[0])
        for k, leg in enumerate(self._pair):
            ctx.trace_sink.record(
                _LEVELS,
                {
                    "instrument": str(leg),
                    "log_total_return_index": float(logs[0, k]) if valid_session else None,
                    "cumulative_residual_return": (
                        float(entry_row[k]) if valid_session and entry_row is not None else None
                    ),
                },
            )
        return intents

    def _cumulative_residual_returns(
        self,
        ctx: DecisionContext,
        total_return: NDArray[np.float64],
        fitted: _FittedState,
        sessions: int,
    ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
        """Both legs' cumulative residual returns under `fitted` over the last `sessions` calendar
        sessions of the data view (rows), NaN where a session is invalid, and the validity
        mask: a session is valid if both legs and every factor have a close > 0. The cumulative
        residual returns are anchored at the fitted state's anchor (D14 on #212; D4 on #215)."""
        view_sessions = ctx.data_view.sessions
        anchor = view_sessions.index(fitted.anchor_session)
        first = max(len(view_sessions) - sessions, 0)
        start = min(anchor, first)
        index = total_return[start:]
        valid = valid_sessions(index)
        returns, ends = log_returns(index, valid)
        residuals = residual_returns(
            returns[:, :2],
            returns[:, 2:],
            fitted.factor_model.parameters.constants,
            fitted.factor_model.parameters.loadings,
        )
        anchor_cumulative_residual_returns = np.array(fitted.anchor_cumulative_residual_returns)
        # Rows of `index`; the returns are ordered by the row they end at.
        anchor_row = anchor - start
        after_anchor = int(np.searchsorted(ends, anchor_row, side="right"))
        cumulative_residual_returns = np.full((len(index), 2), np.nan)
        for row in np.flatnonzero(valid[first - start :]) + (first - start):
            through_row = int(np.searchsorted(ends, row, side="right"))
            if row >= anchor_row:
                cumulative_residual_returns[row] = anchor_cumulative_residual_returns + residuals[
                    after_anchor:through_row
                ].sum(axis=0)
            else:
                cumulative_residual_returns[row] = anchor_cumulative_residual_returns - residuals[
                    through_row:after_anchor
                ].sum(axis=0)
        return cumulative_residual_returns[first - start :], valid[first - start :]
