"""ResidualPairsTrading, a StatArb pair strategy on residual returns (#195; epic #191).

Pairs trading on the cumulative residual returns of the eligible instruments against
required factors (D4, D5, D14 on #19). Its pair selection (module `pair_selection`; glossary:
Pair selection) chooses at each refit the pairs it may open intents on from the candidate
pairs of its eligible instruments: the configured pair under `"fixed"`, the up to
`max_pairs` pairs with the lowest p-values of an Engle-Granger test among those that pass
under `"engle_granger"` (#318; #319). Each selected pair has its own fitted state and
at most one active intent at a time; pairs are independent (D4 on #161, per pair). A refit
takes the last `factor_model.lookback` + 1 calendar sessions of the data view; a session is
valid if every factor and every eligible instrument inside its eligibility window there has a
close > 0 (D11 on #19, applied to the instruments in their window; #395; one mask for all, so
a gap in one of them removes the session for every candidate pair). Its returns are the log
returns of the total-return index (D3 on #19; D1 on #195) between consecutive valid sessions,
a multi-session return over invalid ones.
Per participating eligible instrument (below) one
weighted least-squares regression on a constant and the factors' returns with decay
weights (`"wls"`) or unit weights (`"ols"`; the parameter group in module `factor_model`, the
fit in module `features`); the cumulative residual
returns start at 0 at the factor window's first valid session. Under `"ols"` the residuals
of the window sum to 0, so the cumulative residual returns end at 0 at the anchor and, under
a `"frozen"` z-score, the z-score at the anchor is -mean/sd of the level fit. The level fit
of a candidate pair runs on the cumulative residual returns in the hedge window: the last
`hedge.lookback` calendar sessions, ending at the refit session. Under `"engle_granger"` the
Engle-Granger test (module `features`) tests that same spread: the first leg of a candidate
pair is the instrument listed earlier in `eligible`, the test is run once, in that
orientation, with `lags` lagged differences and MacKinnon's (1994) asymptotic p-value.
Those cumulative residual returns keep the factor window's origin (D6, D14 on #212; D2 on
#214). The level fit, the spread, the moments and the z-score are feature functions (module
`features`; ADR 0010), composed by the pair signal for every `z_score` kind; the decisions
with the unwind policy and the exits come from the pair signal (module `pair_signal`; #194,
#215), on the cumulative residual returns.

Eligibility windows (glossary: Eligibility window; module `eligibility_windows`; #395): an
instrument's window starts at its first bar, or its first session set in the parameter
`eligibility_windows` if later, and ends at its last session set there, if any. The
total-return index is NaN outside the window, masked after the index is computed, so the
returns from the window's first session on are those of data starting there. An instrument
takes part in a refit iff its window covers the factor window, i.e. its first session is
at or before the factor window's first session (so it joins `lookback` sessions after its
first session, at the next refit), and the refit session is at or before its last session;
a candidate pair takes part iff both legs do. All participants share the factor window's rows
and one factor fit; a refit without a candidate pair of participants is not adopted. At a
decision session at or after an instrument's last session no `open` follows on a pair with it,
and its active intents close with exit reason `end_of_eligibility` (module `pair_signal`).

The fitted state keeps one fit per fit name, `factor_model` (the constants and loadings of
every participating eligible instrument), and a `hedge` fit (the level fit) per selected pair,
each with its fit ID (module `features`; ADR 0010; the `hedge` fit of a pair is identified by its
pair and its fit ID), the selected pairs, and the anchor: the factor window's last valid
session and the participants' cumulative residual returns there. All selected
pairs share the refit's `factor_model` fit, anchor and refit session. Under
`"engle_granger"` the pair selection is a fit of its own, `pair_selection`, with the fit ID
`pair_selection-<refit session>` carried by the `cointegration` records. A pair selection with
no pair (below) has no `hedge` fit; the strategy keeps the adopted `factor_model` fit and its
anchor beside the pair signal's fitted state, so the `levels` records have values while no
pair is selected. At a
decision, the cumulative residual returns of a fitted state are anchored at its anchor over
any span, with its constants and loadings, also before the factor window (D9, D14 on #212; D4
on #215): at a valid session s at or after the anchor, the anchor cumulative residual return
plus the residual returns that end after the anchor up to s; before the anchor, the anchor
cumulative residual return minus the residual returns that end after s up to the anchor. The
returns run between consecutive valid sessions, so an `open` freezes the
whole model and its pair for its intent (D5 on #19; D8 on #18).

Trace kinds (#272; D1, D3 on #236; #226), all written whatever the selection:
- `levels`: per decision and eligible instrument (in the configured order)
  `log_total_return_index`, the log of the total-return index, and
  `cumulative_residual_return`, the instrument's cumulative residual return
  under the current fitted state (the entry z-score's); both None on a session that is not
  valid, and for an instrument outside its eligibility window there (the session's validity
  ignores it); the cumulative residual return None also before the first valid refit and for
  an instrument that is not a participant of the current fitted state. The
  `log_total_return_index` keeps the index's base and the dividends before the window's first
  session (the mask is applied after the index).
- `fit`: the pair signal's (module `pair_signal`): one record per refit call and candidate
  pair, in candidate-pair order, with the pair's legs; `valid` False and three None values
  for an invalid refit; `valid` True with the pair's level fit's values if the refit
  selected the pair and with three None values otherwise (also for an adopted empty
  selection and a pair with a leg that is not a participant).
- `factor_fit`: one record per refit call, eligible instrument (in the configured order) and
  factor (in factor order): `constant` (the instrument's, repeated per factor) and `loading`;
  None values for an invalid refit and for an instrument that is not a participant.
- `cointegration`, declared only under `"engle_granger"`: one record per refit call and
  candidate pair, in candidate-pair order (lexicographic in `eligible` order): `fit_id` (the
  `pair_selection` fit ID, also on an empty selection; None on a refit that is not adopted),
  `first_leg`, `second_leg`, `hedge_ratio`, `observations` (the valid levels in the hedge
  window), `statistic`, `p_value` and `selected`. The values are None for a pair without a
  valid level fit (also one with a leg that is not a participant) and for every pair of a
  refit that is not adopted. `selected` is True for
  every selected pair. A `signal` record is joined to its `cointegration` record by
  (`fit_session`, `first_leg`, `second_leg`); this join works only when `cointegration` is
  in the trace selection.
- `signal`: the pair signal's (module `pair_signal`; #226): one record per decision and
  candidate pair, in candidate-pair order, with the pair's legs; `fit_session` is None while
  the pair is not selected.
- the kind of each configured entry condition (module `entry_conditions`; #297), with the
  legs of the pair.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations
from typing import Final, assert_never

import numpy as np
from numpy.typing import NDArray

from windtunnel.components.strategy.eligibility_windows import (
    EligibilityWindows,
    eligibility_windows_param,
)
from windtunnel.components.strategy.entry_conditions import (
    EntryCondition,
    entry_conditions,
)
from windtunnel.components.strategy.exits import TimeStop, exit_specs
from windtunnel.components.strategy.factor_model import (
    FACTOR_MODEL,
    FactorModelParams,
    OlsFactorModel,
    WlsFactorModel,
    factor_model_param,
)
from windtunnel.components.strategy.features import (
    CointegrationTest,
    FactorModelFit,
    Fit,
    FitId,
    LevelFit,
    cumulative_residual_returns,
    decay_weights,
    engle_granger,
    equal_weights,
    fit_factor_model,
    fit_levels,
    log_returns,
    total_return_index,
    valid_sessions,
    window_cumulative_residual_returns,
)
from windtunnel.components.strategy.pair_selection import (
    PAIR_SELECTION,
    EngleGrangerPairSelection,
    FixedPairSelection,
    PairSelectionParams,
    check_hedge_window,
    pair_selection_param,
    select,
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
    DataView,
    DecisionContext,
    Intent,
    PriceBasis,
    RefitContext,
    TraceScalar,
)

_KEYS: Final = frozenset(
    {
        "pair_selection",
        "factor_model",
        "eligibility_windows",
        "hedge",
        "z_score",
        "entry_conditions",
        "exit_z",
        "exits",
    }
)
_LEVELS: Final = "levels"
_FACTOR_FIT: Final = "factor_fit"
_COINTEGRATION: Final = "cointegration"
_COINTEGRATION_SCHEMA: Final[TraceSchema] = {
    "fit_id": TraceFieldType.STR,
    "first_leg": TraceFieldType.STR,
    "second_leg": TraceFieldType.STR,
    "hedge_ratio": TraceFieldType.FLOAT,
    "observations": TraceFieldType.INT,
    "statistic": TraceFieldType.FLOAT,
    "p_value": TraceFieldType.FLOAT,
    "selected": TraceFieldType.BOOL,
}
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

    pair_selection: PairSelectionParams
    factor_model: FactorModelParams
    eligibility_windows: EligibilityWindows
    hedge: HedgeParams
    z_score: ZScoreParams
    entry_conditions: tuple[EntryCondition, ...]
    exit_z: Decimal
    exits: tuple[TimeStop, ...]


def _parse(params: Mapping[str, ParamValue]) -> _Params:
    check_param_keys(params, _KEYS)
    pair_selection = pair_selection_param(params["pair_selection"])
    factor_model = factor_model_param(params["factor_model"], pair_selection.eligible)
    windows = eligibility_windows_param(params["eligibility_windows"], pair_selection.eligible)
    hedge = hedge_param(params["hedge"])
    check_hedge_window(pair_selection, hedge.min_observations)
    # The hedge window lies inside the factor window, which spans factor_model.lookback + 1
    # sessions (D9 on #212).
    if hedge.lookback > factor_model.lookback + 1:
        raise ValueError(
            "hedge: lookback must be <= factor_model.lookback + 1 "
            f"({factor_model.lookback + 1}), got {hedge.lookback!r}"
        )
    z_score = z_score_param(params["z_score"])
    conditions = entry_conditions(params["entry_conditions"])
    exit_z = exit_z_param(params["exit_z"], conditions)
    return _Params(
        pair_selection,
        factor_model,
        windows,
        hedge,
        z_score,
        conditions,
        exit_z,
        exit_specs(params["exits"]),
    )


@dataclass(frozen=True, slots=True)
class _FactorState:
    """The adopted factor-model fit of a refit with its anchor: the factor window's last
    valid session and the cumulative residual returns of every participating eligible
    instrument there. The levels records and the cumulative residual returns of a decision
    follow it.

    `participants` are the eligible instruments (as indices into the eligible instruments, in
    the configured order) whose eligibility window covered the factor window at the refit
    (#395); the fit and the anchor hold one column per participant, in that order."""

    factor_model: Fit[FactorModelFit]
    anchor_session: Session
    anchor_cumulative_residual_returns: tuple[float, ...]
    participants: tuple[int, ...]

    def positions(self) -> dict[int, int]:
        """The position among the participants (the column of the fit and the anchor) of each
        participant, by its index among the eligible instruments: the one place that maps
        the two."""
        return _positions(self.participants)


def _positions(participants: Sequence[int]) -> dict[int, int]:
    return {k: position for position, k in enumerate(participants)}


@dataclass(frozen=True, slots=True)
class _Masked:
    """The total-return index of a data view, NaN outside the eligibility windows, with where
    each column is inside its window (always for a factor) and the effective first sessions of
    the eligible instruments."""

    index: NDArray[np.float64]
    inside: NDArray[np.bool_]
    first_sessions: tuple[Session | None, ...]


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A refit's fitted state of one selected pair: one fit per fit name, `factor_model` (per
    participating eligible instrument the constant and loadings, in the factor state) and
    `hedge` (the pair's level fit of the cumulative residual returns), both with the refit's
    session and their fit IDs, the anchor (in the factor state), the pair and its columns
    among the factor state's participants. The leg and factor IDs key the strategy
    reference."""

    factor_state: _FactorState
    hedge: Fit[LevelFit]
    pair: tuple[Instrument, Instrument]
    columns: tuple[int, int]
    factors: tuple[Instrument, ...]

    @property
    def refit_session(self) -> Session:
        return self.hedge.refit_session

    def strategy_reference(self, mean: float, standard_deviation: float) -> str:
        """The canonical form recorded with an `open` (D6 on #161; D6 on #195): a JSON
        object with sorted keys, no whitespace, floats in their shortest round-trip form.
        `mean` and `standard_deviation` are those of the `open`'s decision (D16 on #212).
        `legs` holds the selected pair's constants and loadings. The anchor follows from
        the snapshot, `refit_session`, `factor_model.lookback` and the eligibility windows."""
        parameters = self.factor_state.factor_model.parameters
        constants = parameters.constants.tolist()
        loadings = parameters.loadings.tolist()
        legs = {
            str(leg): {
                "constant": constants[column],
                "loadings": dict(zip(map(str, self.factors), loadings[column], strict=True)),
            }
            for leg, column in zip(self.pair, self.columns, strict=True)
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


@dataclass(frozen=True, slots=True)
class _Refit:
    """An adopted refit: the factor state, the fitted state of each selected pair by the index
    of its candidate pair, in candidate-pair order (among the tests under `"engle_granger"`,
    `{0: ...}` under `"fixed"`, its one candidate pair, untested; empty for the empty
    selection), and per candidate pair its test (None without a valid level fit; under
    `"fixed"` there is none)."""

    factor_state: _FactorState
    fitted: Mapping[int, _FittedState]
    tests: tuple[CointegrationTest | None, ...]


def _pair_selection_fit_id(refit_session: Session) -> str:
    """The fit ID of the pair selection of a refit: `pair_selection-<refit session>`
    (ADR 0010); the fit holds no parameters of its own, so only its ID is formed."""
    return str(Fit(PAIR_SELECTION, refit_session, None).fit_id)


class ResidualPairsTrading:
    """Implements `Strategy`: pairs trading on the z-score of the spread of the legs'
    cumulative residual returns against required factors.

    Parameters, all required (ADR 0004, no defaults):

    - `pair_selection`: a table with `kind` (module `pair_selection`):
      - `"fixed"`, with `pair`: an array of two distinct instrument IDs, the first the
        reference leg with weight 1. Every refit selects this pair. IDs are opaque (ADR 0002).
      - `"engle_granger"`, with `eligible`, an array of at least two distinct instrument IDs,
        none of them a factor, in the order that fixes each candidate pair's first leg (kept
        in the normalized parameters; sorting would change the results); `lags`, an int
        >= 0; `max_p_value`, a `Decimal` (a str in TOML) with 0 < `max_p_value` <= 1;
        `max_pairs`, an int >= 1, the most pairs a refit selects.
        `hedge.min_observations` must be >= 2 · `lags` + 3. The selected pairs are the up to
        `max_pairs` ones with the lowest p-values among those with p <= `max_p_value` (ties:
        the lower statistic, then the earlier candidate pair). Open positions can exceed
        `max_pairs`: pairs held from earlier refits stay open and block only their own pair.
    - `factor_model`: a table with `kind` `"wls"` (decay weights) or `"ols"` (unit weights), and:
      - `factors`: a non-empty array of distinct instrument IDs, none of them an eligible
        instrument. They
        are required instruments and never traded (D6 on #19).
      - `return_type`: `"log"`, the only value so far (D1 on #195).
      - `lookback`: int, the regression window in returns: the last `lookback` + 1
        calendar sessions.
      - `min_observations`: int with number of factors + 3 ≤ `min_observations` ≤
        `lookback`, the returns a refit needs.
      - `half_life`: int ≥ 1, the decay half-life in calendar sessions (D3 on #195); only
        under `"wls"`, refused under `"ols"`.
    - `eligibility_windows`: a table with exactly the keys `first_sessions` and
      `last_sessions`, each a table from an eligible instrument's ID to a `datetime.date`
      (a date in TOML); `{}` is the explicit value for an end that is not narrowed (module
      `eligibility_windows`). First <= last for an instrument in both. There is no check
      against the snapshot: a window beyond an instrument's data has no effect (D3.2 on #390).
    - `hedge`: a table with `kind` `"ols"`, OLS with intercept on the cumulative residual
      returns, the only kind so far; `lookback` and `min_observations` as in `PairsTrading`,
      counted in levels, and `lookback` ≤ `factor_model.lookback` + 1: the hedge window, the
      last `lookback` calendar sessions, lies inside the factor window (D9 on #212).
    - `z_score`: a table as in `PairsTrading`, `"frozen"`, `"rolling"` or `"ewm"`, counted
      in levels; its window is free of the factor window, and outside it the fitted
      state's constants and loadings apply (D9 on #212). Under `"rolling"` the decision
      session's |z| is at most (n - 1)/√n for n valid levels in the window, and less under
      `"ewm"`; an `entry_z` above it never opens (D21 on #212).
    - `entry_conditions`: as in `PairsTrading`, a non-empty array of entry conditions (module
      `entry_conditions`) with exactly one of kind `"z_threshold"` and its `entry_z` > 0,
      `Decimal` (a str in TOML); an intent opens iff every condition passes.
    - `exit_z` with 0 ≤ `exit_z` < the `z_threshold`'s `entry_z`, `Decimal` (a str in TOML).
    - `exits`: an array of exit specs as in the module `exits`; `[]` is an explicit value.

    The refit schedule is the strategy entry's. `min_history` is
    max(`factor_model.min_observations` + 1, `hedge.min_observations`), under `"rolling"`
    and `"ewm"` with `z_score.min_observations` in the maximum too: a return needs the close
    before it, a level only its own session's closes (D14 on #212; D3 on #215); the required
    instruments are the eligible instruments and the factors; the price basis is
    `split_adjusted`. A refit is valid with at least `factor_model.min_observations` returns in the
    factor window (D1 on #214), a full-rank leg regression (D2 on #195) and a valid level fit
    with at least `hedge.min_observations` levels in the hedge window (D8 on #161) for at least
    one candidate pair; otherwise the previous fitted state stays (ADR 0005, amended by #16;
    glossary: Refit), whatever the `z_score` kind (D20 on #212). A valid refit under
    `"engle_granger"` at which no tested pair passes selects no pair: it is adopted, its
    `factor_model` fit replaces the previous one, the previous pairs are dropped, and there is
    no `open` until a later refit selects a pair (the glossary entry Fitted state says "one per
    fit name and, for the `hedge` fit, one per pair the strategy may open intents on"; after an
    empty selection it holds no `hedge` fit). An intent opened earlier keeps its own fitted
    state and its pair: it exits under them, also when a refit selects other pairs or none, and
    while it is active no other `open` on its pair follows (the signal records `blocked`
    `active_intent`); it does not block the other pairs (D2 on #318, changed by #319).

    The test's numbers (#318). The test is on residual levels over the hedge window, with the
    traded level fit. Its size under independent idiosyncratic random walks, measured with
    2000 repetitions at nominal 0.05: 0.059-0.075 (OLS factor fit, 63 or 253 levels) and up
    to 0.12 (WLS with half-life 126, 253 levels), from the factor regression's constant
    (the cumulative residual returns are a bridge) and the asymptotic p-value. Power on the
    synthetic factor pair (spread half-life 2 sessions, lags 1, p <= 0.05): 0.53 at 63, 0.98
    at 126 and 1.00 at 253 levels; at half-life 10: 0.10, 0.17 and 0.52. With 45 independent
    null pairs at 0.05, P(at least one passes) is 1 - 0.95^45, about 0.90; the expected number
    of false passes is 45 · 0.05 = 2.25 whatever the dependence. At the measured size (0.059 to
    about 0.12) that probability lies between about 0.935 and 0.997. `max_p_value` is a threshold
    only: no multiple-testing correction is built in (it applies to the raw p-value of every
    pair, and with `max_pairs` > 1 Holm's (1979) step-down would select fewer pairs than
    p <= `max_p_value`; it does not follow m = C(k, 2) when `eligible` changes). The size at
    0.05 / 45 (about 0.0011) is not measured. The p-value is asymptotic (Stata's `egranger` reports
    MacKinnon's 2010 finite-sample critical values instead). Legs that are almost affine
    (#288) give a spread of rounding noise, a hugely negative statistic and p near 0, and
    would win every refit; no guard exists, since it was not seen on real data. A decision without a
    z-score (a decision session that is not valid, or under `"rolling"` and `"ewm"` too few
    valid levels in the window or a constant spread there) gives no entry and no z-score
    exit; the unwind and the exit specs still act (#194).
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        p = _parse(params)
        return {
            "pair_selection": p.pair_selection.normalized(),
            "factor_model": p.factor_model.normalized(),
            "eligibility_windows": p.eligibility_windows.normalized(),
            "hedge": p.hedge.normalized(),
            "z_score": p.z_score.normalized(),
            "entry_conditions": tuple(c.normalized() for c in p.entry_conditions),
            "exit_z": p.exit_z,
            "exits": params["exits"],
        }

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        p = _parse(params)
        self._selection = p.pair_selection
        self._eligible = tuple(Instrument(i) for i in p.pair_selection.eligible)
        # The candidate pairs as columns of the eligible instruments, each pair in the order
        # of `eligible` (its first leg the earlier one).
        self._candidates = tuple(combinations(range(len(self._eligible)), 2))
        self._factors = tuple(Instrument(f) for f in p.factor_model.factors)
        self._instruments = (*self._eligible, *self._factors)
        self._lookback = p.factor_model.lookback
        self._min_observations = p.factor_model.min_observations
        self._factor_model = p.factor_model
        self._windows = p.eligibility_windows
        own = (
            {**_TRACE_KINDS, _COINTEGRATION: _COINTEGRATION_SCHEMA}
            if isinstance(p.pair_selection, EngleGrangerPairSelection)
            else _TRACE_KINDS
        )
        self._trace_kinds = pair_trace_kinds(own, p.entry_conditions)
        self._hedge_lookback = p.hedge.lookback
        self._hedge_min_observations = p.hedge.min_observations
        self._min_history = max(
            self._min_observations + 1, self._hedge_min_observations, p.z_score.min_levels
        )
        self._signal = PairSignal[_FittedState](
            [(self._eligible[a], self._eligible[b]) for a, b in self._candidates],
            p.z_score,
            p.entry_conditions,
            p.exit_z,
            p.exits,
        )
        # The current adopted factor-model fit and its anchor: it outlives the pair selection
        # (an empty selection leaves the signal without a fitted state).
        self._factor_state: _FactorState | None = None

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
        return self._trace_kinds

    def refit(self, ctx: RefitContext) -> None:
        """Replace the fitted states by the selection of a valid fit of the window; otherwise
        keep them (ADR 0005; glossary: Refit). A refit whose factor model is valid and whose
        pair selection selects no pair is adopted with the empty selection: no fitted state
        until a later refit selects a pair. Writes the `fit` records (one per candidate pair),
        the `factor_fit` records and, under `"engle_granger"`, the `cointegration` records of
        the call."""
        window = self._lookback + 1
        masked = self._windowed(ctx.data_view)
        index, inside = masked.index[-window:], masked.inside[-window:]
        sessions = ctx.data_view.sessions[-window:]
        participants = self._windows.participants(masked.first_sessions, sessions[0], ctx.session)
        refit = self._fit(index, inside, sessions, ctx.session, participants)
        for record in self._fit_records(refit):
            ctx.trace_sink.record(FIT, record)
        for record in self._factor_fit_records(refit):
            ctx.trace_sink.record(_FACTOR_FIT, record)
        if _COINTEGRATION in self._trace_kinds:
            for record in self._cointegration_records(refit, ctx.session):
                ctx.trace_sink.record(_COINTEGRATION, record)
        if refit is None:
            return
        self._factor_state = refit.factor_state
        self._signal.refit(tuple(refit.fitted.values()))

    def _windowed(self, view: DataView) -> _Masked:
        """The total-return index of the whole data view, NaN outside the eligibility window
        of an eligible instrument (the mask is applied after the index: returns from the window's
        first session on are those of data starting there, while the index keeps its base and
        dividends before it)."""
        index = total_return_index(view, self._instruments)
        legs = len(self._eligible)
        first_sessions = self._windows.first_sessions_of(index[:, :legs] > 0, view.sessions)
        inside = np.ones(index.shape, dtype=np.bool_)
        inside[:, :legs] = self._windows.in_window(first_sessions, view.sessions)
        return _Masked(np.where(inside, index, np.nan), inside, first_sessions)

    def _fit_records(self, refit: _Refit | None) -> list[dict[str, TraceScalar | None]]:
        """The values of the `fit` records of a refit call, one per candidate pair in
        candidate-pair order: `valid` is whether the refit was adopted, and the level fit's
        values are the pair's if the refit selected it, otherwise None."""
        records: list[dict[str, TraceScalar | None]] = []
        for c, (first, second) in enumerate(self._candidates):
            pair = (self._eligible[first], self._eligible[second])
            hedge = None
            if refit is not None and c in refit.fitted:
                hedge = refit.fitted[c].hedge
            records.append(fit_record(pair, hedge, refit is not None))
        return records

    def _factor_fit_records(self, refit: _Refit | None) -> list[dict[str, TraceScalar | None]]:
        """The values of the `factor_fit` records of a refit call, eligible-instrument-major
        (in the configured order, factors in factor order), the instrument's constant
        repeated per factor; None values if the refit is invalid (not adopted), whatever the
        cause, and for an instrument that is not a participant of the adopted refit (#395)."""
        parameters = None if refit is None else refit.factor_state.factor_model.parameters
        positions = {} if refit is None else refit.factor_state.positions()
        records: list[dict[str, TraceScalar | None]] = []
        for k, leg in enumerate(self._eligible):
            row = positions.get(k)
            for j, factor in enumerate(self._factors):
                constant = loading = None
                if parameters is not None and row is not None:
                    constant = float(parameters.constants[row])
                    loading = float(parameters.loadings[row, j])
                records.append(
                    {
                        "instrument": str(leg),
                        "factor": str(factor),
                        "constant": constant,
                        "loading": loading,
                    }
                )
        return records

    def _cointegration_records(
        self, refit: _Refit | None, refit_session: Session
    ) -> list[dict[str, TraceScalar | None]]:
        """The values of the `cointegration` records of a refit call, one per candidate pair in
        candidate-pair order: the `pair_selection` fit ID, also on an empty selection (None if
        the refit is not adopted), the legs, the test's values (None for a pair without a
        valid level fit and for every pair of a refit that is not adopted) and whether the
        pair was selected."""
        fit_id = None if refit is None else _pair_selection_fit_id(refit_session)
        records: list[dict[str, TraceScalar | None]] = []
        for c, (first, second) in enumerate(self._candidates):
            test = None if refit is None else refit.tests[c]
            records.append(
                {
                    "fit_id": fit_id,
                    "first_leg": str(self._eligible[first]),
                    "second_leg": str(self._eligible[second]),
                    "hedge_ratio": None if test is None else test.hedge_ratio,
                    "observations": None if test is None else test.observations,
                    "statistic": None if test is None else test.statistic,
                    "p_value": None if test is None else test.p_value,
                    "selected": refit is not None and c in refit.fitted,
                }
            )
        return records

    def _fit(
        self,
        index: NDArray[np.float64],
        inside: NDArray[np.bool_],
        sessions: Sequence[Session],
        refit_session: Session,
        participants: tuple[int, ...],
    ) -> _Refit | None:
        """The adopted refit of a window's total-return index (NaN outside the eligibility
        windows, `inside` where each column is inside its window), or None if it is not
        adopted: no candidate pair of two `participants`, an invalid factor model, or no
        candidate pair with a valid level fit."""
        taking_part = set(participants)
        testable = [c for c in self._candidates if taking_part.issuperset(c)]
        # No candidate pair of participants: not adopted, before the factor fit (#395; D8 on
        # #318 for a pair selection without a testable pair).
        if not testable:
            return None
        valid = valid_sessions(index, inside)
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
        legs = len(self._eligible)
        fit = fit_factor_model(
            returns[:, list(participants)], returns[:, legs:], weights, self._min_observations
        )
        if fit is None:
            return None
        window_cumulative = window_cumulative_residual_returns(fit)
        # Cumulative residual return 0 belongs to the first valid session, k to ends[k-1] (D2
        # on #214). The hedge window is the last hedge.lookback calendar sessions up to the
        # refit session (D6 on #212); its cumulative residual returns keep the factor window's
        # origin (D14 on #212).
        in_hedge_window = np.flatnonzero(valid) >= len(index) - self._hedge_lookback
        factor_state = _FactorState(
            Fit(FACTOR_MODEL, refit_session, fit),
            # The fit's count check leaves at least factor_model.min_observations >= 3 returns.
            sessions[ends[-1]],
            tuple(float(level) for level in window_cumulative[-1]),
            participants,
        )
        match self._selection:
            case FixedPairSelection():
                level_fit = fit_levels(
                    window_cumulative, in_hedge_window, self._hedge_min_observations
                )
                if level_fit is None:
                    return None
                return _Refit(
                    factor_state,
                    {0: self._fitted_state(factor_state, refit_session, (0, 1), level_fit)},
                    (),
                )
            case EngleGrangerPairSelection(lags=lags, max_p_value=max_p_value, max_pairs=max_pairs):
                # A candidate pair with a leg outside the participants has no test.
                positions = _positions(participants)
                tests = tuple(
                    engle_granger(
                        window_cumulative[:, [positions[a] for a in candidate]],
                        in_hedge_window,
                        lags,
                        self._hedge_min_observations,
                    )
                    if taking_part.issuperset(candidate)
                    else None
                    for candidate in self._candidates
                )
                # No testable pair: not adopted, the previous fitted state stays (D8 on #318).
                if all(test is None for test in tests):
                    return None
                # One fitted state per selected pair, all on this refit's factor state; an empty
                # selection is adopted (D8 on #318).
                fitted: dict[int, _FittedState] = {}
                for k in select(tests, max_p_value, max_pairs):
                    test = tests[k]
                    # `select` passes only pairs with a test.
                    assert test is not None
                    fitted[k] = self._fitted_state(
                        factor_state, refit_session, self._candidates[k], test.level_fit
                    )
                return _Refit(factor_state, fitted, tests)
            case _:
                assert_never(self._selection)

    def _fitted_state(
        self,
        factor_state: _FactorState,
        refit_session: Session,
        candidate: tuple[int, int],
        level_fit: LevelFit,
    ) -> _FittedState:
        """The fitted state of the candidate pair of eligible instruments `candidate`, both
        participants of the factor state. Both fits are built from the one `refit_session`
        argument."""
        first, second = candidate
        positions = factor_state.positions()
        return _FittedState(
            factor_state,
            Fit(HEDGE, refit_session, level_fit),
            (self._eligible[first], self._eligible[second]),
            (positions[first], positions[second]),
            self._factors,
        )

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The pair signal's decision; writes the `levels` records of the decision session
        (eligible instruments in the configured order) after it."""
        masked = self._windowed(ctx.data_view)
        # The decision session's row per `factor_model` fit (by fit ID), taken from the
        # rows the z-scores are computed from, so the `levels` record needs no second pass.
        decision_rows: dict[FitId, NDArray[np.float64]] = {}

        def cumulative_residual_returns_of(
            fitted: _FittedState, sessions: int
        ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
            rows, valid = self._cumulative_residual_returns(
                masked, ctx, fitted.factor_state, sessions
            )
            decision_rows[fitted.factor_state.factor_model.fit_id] = rows[-1]
            # The selected pair's two columns; a leg outside its eligibility window has no
            # level, so the session is not valid for the pair.
            pair_rows = rows[:, list(fitted.columns)]
            return pair_rows, valid & np.isfinite(pair_rows).all(axis=1)

        intents = self._signal.decide(
            ctx, cumulative_residual_returns_of, self._windows.ended(ctx.session)
        )
        state = self._factor_state
        # The row under the current `factor_model` fit, the entry z-score's. Without a
        # selected pair (an empty selection) no z-score reads it, so it is computed here.
        entry_row = None
        if state is not None:
            entry_row = decision_rows.get(state.factor_model.fit_id)
            if entry_row is None:
                rows, _ = self._cumulative_residual_returns(
                    masked, ctx, state, self._signal.sessions
                )
                entry_row = rows[-1]
        row = masked.index[-1]
        logs = np.full(row.shape, np.nan)
        np.log(row, out=logs, where=row > 0)
        valid_session = bool(valid_sessions(masked.index[-1:], masked.inside[-1:])[0])
        positions = {} if state is None else state.positions()
        for k, leg in enumerate(self._eligible):
            level = None
            if valid_session and entry_row is not None and k in positions:
                level = float(entry_row[positions[k]])
            ctx.trace_sink.record(
                _LEVELS,
                {
                    "instrument": str(leg),
                    # None outside the instrument's eligibility window; the session's
                    # validity ignores the instruments outside theirs.
                    "log_total_return_index": (
                        float(logs[k]) if valid_session and masked.inside[-1, k] else None
                    ),
                    "cumulative_residual_return": (
                        level if level is not None and np.isfinite(level) else None
                    ),
                },
            )
        return intents

    def _cumulative_residual_returns(
        self,
        masked: _Masked,
        ctx: DecisionContext,
        state: _FactorState,
        sessions: int,
    ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
        """The cumulative residual returns of the participants of a factor state (columns, in
        its order) over the last `sessions` calendar sessions, and their validity: the
        session's, over every factor and every eligible instrument inside its window, not only
        the participants (D3 on #395)."""
        legs = len(self._eligible)
        return cumulative_residual_returns(
            masked.index,
            masked.inside,
            state.participants,
            range(legs, masked.index.shape[1]),
            ctx.data_view.sessions,
            state.factor_model,
            state.anchor_session,
            state.anchor_cumulative_residual_returns,
            sessions,
        )
