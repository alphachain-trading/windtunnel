"""ResidualPairsTrading, the StatArb pair strategy of milestone M2 (#195; epic #191).

Pairs trading on the cumulative residual returns of the two legs against required
factors (D4, D5, D14 on #19). A refit takes the last `lookback` + 1 calendar sessions of
the data view; a session is valid if both legs and every factor have a close > 0 (D11 on
#19). Its returns are the log returns of the total-return index (D3 on #19; D1 on #195)
between consecutive valid sessions, a multi-session return over invalid ones. Per leg one
weighted least-squares regression on a constant and the factors' returns with decay
weights (module `factor_model`); the residual levels are the cumulative residual returns,
0 at the window's first valid session. The level fit, the z-score, the decisions with the
unwind policy and the exits come from the pair signal (module `pair_signal`; #194), on
the residual levels.

The fitted state keeps the constants and loadings and the anchor: the window's last valid
session and both legs' residual levels there. At a decision, a leg's residual level is
the anchor level plus its residual returns from the anchor to the decision session under
the fitted state's constant and loadings, so an `open` freezes the whole model for its
intent (D5 on #19; D8 on #18).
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
from windtunnel.components.strategy.factor_model import (
    FactorFit,
    fit_factor_model,
    log_returns,
    residual_returns,
)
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
    DecisionContext,
    Intent,
    PriceBasis,
    RefitContext,
)

_KEYS: Final = frozenset(
    {
        "pair",
        "factors",
        "lookback",
        "min_observations",
        "half_life",
        "return_type",
        "entry_z",
        "exit_z",
        "exits",
    }
)
# The only return type so far (D1 on #195); another enters when it is implemented.
_RETURN_TYPES: Final = ("log",)
# The smallest number of returns for the level fit's window.
_MIN_RETURNS: Final = 3


@dataclass(frozen=True, slots=True)
class _Params:
    pair: tuple[str, str]
    factors: tuple[str, ...]
    lookback: int
    min_observations: int
    half_life: int
    return_type: str
    entry_z: Decimal
    exit_z: Decimal
    exits: tuple[TimeStop, ...]


def _factors_param(value: ParamValue, pair: tuple[str, str]) -> tuple[str, ...]:
    """The parameter `factors`: a non-empty array of distinct instrument IDs, none of them
    a leg (D4, D6 on #19). Refuses anything else with a `ValueError`."""
    if not (isinstance(value, tuple) and value and all(isinstance(i, str) for i in value)):
        raise ValueError(f"factors must be a non-empty array of instrument IDs, got {value!r}")
    factors = tuple(str(i) for i in value)
    if len(set(factors)) != len(factors):
        raise ValueError(f"factors must hold distinct instrument IDs, got {value!r}")
    if set(factors) & set(pair):
        raise ValueError(f"factors must not hold a leg of the pair {pair!r}, got {value!r}")
    return factors


def _parse(params: Mapping[str, ParamValue]) -> _Params:
    check_param_keys(params, _KEYS)
    pair = pair_param(params["pair"])
    factors = _factors_param(params["factors"], pair)
    lookback = int_param(params["lookback"], "lookback")
    min_observations = int_param(params["min_observations"], "min_observations")
    # Enough returns for a residual with a nonzero degree of freedom after the constant
    # and the loadings, and for the level fit. This also bounds `lookback` from below.
    lower = max(_MIN_RETURNS, len(factors) + 2)
    if not lower <= min_observations <= lookback:
        raise ValueError(
            f"min_observations must satisfy max({_MIN_RETURNS}, number of factors + 2) = "
            f"{lower} <= min_observations <= lookback ({lookback}), got {min_observations!r}"
        )
    half_life = int_param(params["half_life"], "half_life")
    if half_life < 1:
        raise ValueError(f"half_life must be >= 1, got {half_life!r}")
    return_type = params["return_type"]
    if not isinstance(return_type, str) or return_type not in _RETURN_TYPES:
        raise ValueError(f"return_type must be one of {list(_RETURN_TYPES)}, got {return_type!r}")
    entry_z, exit_z = threshold_params(params["entry_z"], params["exit_z"])
    return _Params(
        pair,
        factors,
        lookback,
        min_observations,
        half_life,
        return_type,
        entry_z,
        exit_z,
        exit_specs(params["exits"]),
    )


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A valid refit: its session, the level fit of the residual levels, per leg the
    constant and loadings, and the anchor (the window's last valid session and both legs'
    residual levels there). The leg and factor IDs key the strategy reference."""

    refit_session: Session
    level_fit: LevelFit
    pair: tuple[Instrument, Instrument]
    factors: tuple[Instrument, ...]
    leg_fits: tuple[FactorFit, ...]
    anchor_session: Session
    anchor_levels: tuple[float, float]

    def strategy_reference(self) -> str:
        """The canonical form recorded with an `open` (D6 on #161; D6 on #195): a JSON
        object with sorted keys, no whitespace, floats in their shortest round-trip form.
        The anchor follows from the snapshot, `refit_session` and `lookback`."""
        legs = {
            str(leg): {
                "constant": fit.constant,
                "loadings": dict(zip(map(str, self.factors), fit.loadings, strict=True)),
            }
            for leg, fit in zip(self.pair, self.leg_fits, strict=True)
        }
        return json.dumps(
            {
                "hedge_ratio": self.level_fit.hedge_ratio,
                "legs": legs,
                "mean": self.level_fit.mean,
                "refit_session": self.refit_session.isoformat(),
                "standard_deviation": self.level_fit.standard_deviation,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )


def _residuals(returns: NDArray[np.float64], leg_fits: Sequence[FactorFit]) -> NDArray[np.float64]:
    """The residual returns of both legs (columns) from returns whose first two columns are
    the legs and the rest the factors."""
    factors = returns[:, 2:]
    return np.column_stack(
        [residual_returns(returns[:, k], factors, leg_fits[k]) for k in range(2)]
    )


class ResidualPairsTrading:
    """Implements `Strategy`: pairs trading on the z-score of the spread of the legs'
    cumulative residual returns against required factors.

    Parameters, all required (ADR 0004, no defaults):

    - `pair`: an array of two distinct instrument IDs; the first is the reference leg
      with weight 1. IDs are opaque (ADR 0002).
    - `factors`: a non-empty array of distinct instrument IDs, none of them a leg. They
      are required instruments and never traded (D6 on #19).
    - `lookback`: int, the refit window in returns: the last `lookback` + 1 calendar
      sessions.
    - `min_observations`: int with max(3, number of factors + 2) ≤ `min_observations`
      ≤ `lookback`, the returns a refit needs.
    - `half_life`: int ≥ 1, the decay half-life in calendar sessions (D3 on #195).
    - `return_type`: `"log"`, the only value so far (D1 on #195).
    - `entry_z` > 0 and `exit_z` with 0 ≤ `exit_z` < `entry_z`, `Decimal` (a str in TOML).
    - `exits`: an array of exit specs as in the module `exits`; `[]` is an explicit value.

    The refit schedule is the strategy entry's. `min_history` is `min_observations` + 1,
    since a return needs the close before it; the required instruments are the pair and
    the factors; the price basis is `split_adjusted`. A refit is valid with at least
    `min_observations` returns, a full-rank leg regression (D2 on #195) and a valid level
    fit (D8 on #161); otherwise the previous fitted state stays. A decision session that
    is not valid gives no entry and no z-score exit; the unwind and the exit specs still
    act (#194).
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        p = _parse(params)
        return {
            "pair": p.pair,
            "factors": p.factors,
            "lookback": p.lookback,
            "min_observations": p.min_observations,
            "half_life": p.half_life,
            "return_type": p.return_type,
            "entry_z": p.entry_z,
            "exit_z": p.exit_z,
            "exits": params["exits"],
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        p = _parse(params)
        self._pair = (Instrument(p.pair[0]), Instrument(p.pair[1]))
        self._factors = tuple(Instrument(f) for f in p.factors)
        self._instruments = (*self._pair, *self._factors)
        self._lookback = p.lookback
        self._min_observations = p.min_observations
        self._half_life = p.half_life
        self._signal = PairSignal[_FittedState](self._pair, p.entry_z, p.exit_z, p.exits)

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return self._min_observations + 1

    @property
    def required_instruments(self) -> frozenset[Instrument]:
        return frozenset(self._instruments)

    def refit(self, ctx: RefitContext) -> None:
        """Replace the fitted state by a valid fit of the window; otherwise keep it."""
        window = self._lookback + 1
        index = total_return_index(ctx.data_view, self._instruments)[-window:]
        sessions = ctx.data_view.sessions[-window:]
        self._signal.refit(self._fit(index, sessions, ctx.session))

    def _fit(
        self, index: NDArray[np.float64], sessions: Sequence[Session], refit_session: Session
    ) -> _FittedState | None:
        """The fitted state of a window's total-return index, or None if it is invalid."""
        valid = (index > 0).all(axis=1)
        returns, ends = log_returns(index, valid)
        # Age in calendar sessions from a return's end session to the refit session.
        ages = len(index) - 1 - ends
        leg_fits = fit_factor_model(returns[:, :2], returns[:, 2:], ages, self._half_life)
        if leg_fits is None:
            return None
        cumulative = np.cumsum(_residuals(returns, leg_fits), axis=0)
        levels = np.vstack([np.zeros((1, 2)), cumulative])
        # One level point more than returns: the 0 at the window's first valid session.
        level_fit = fit_levels(
            levels, np.ones(len(levels), dtype=np.bool_), self._min_observations + 1
        )
        if level_fit is None:
            return None
        return _FittedState(
            refit_session,
            level_fit,
            self._pair,
            self._factors,
            leg_fits,
            # A valid level fit has at least 4 points, so the window has returns.
            sessions[ends[-1]],
            (float(levels[-1, 0]), float(levels[-1, 1])),
        )

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        return self._signal.decide(ctx, lambda fitted: self._z_score(ctx, fitted))

    def _z_score(self, ctx: DecisionContext, fitted: _FittedState) -> float | None:
        """The z-score of the decision session's residual levels under `fitted`, or None
        if the session is invalid. The levels run from the fitted state's anchor."""
        anchor = ctx.data_view.sessions.index(fitted.anchor_session)
        index = total_return_index(ctx.data_view, self._instruments)[anchor:]
        valid = (index > 0).all(axis=1)
        if not valid[-1]:
            return None
        returns, _ = log_returns(index, valid)
        levels = np.array(fitted.anchor_levels) + _residuals(returns, fitted.leg_fits).sum(axis=0)
        return z_score(fitted.level_fit, levels)
