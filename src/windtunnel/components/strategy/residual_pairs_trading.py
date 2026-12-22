"""ResidualPairsTrading, a StatArb pair strategy on residual returns (#195; epic #191).

Pairs trading on the cumulative residual returns of the eligible instruments against
required factors (D4, D5, D14 on #19). Its pair selection (module `pair_selection`; glossary:
Pair selection) chooses at each refit the pairs it may open intents on from the candidate
pairs of its eligible instruments, within a sector if the strategy has sectors (module
`sectors`; glossary: Sector): the configured pair under `"fixed"`, the up to `max_pairs`
pairs with the lowest p-values of an Engle-Granger test among those that pass under
`"engle_granger"` (#318; #319), per sector. Each selected pair has its own fitted state and
at most one active intent at a time; pairs are independent (D4 on #161, per pair). A refit
takes the last `factor_model.lookback` + 1 calendar sessions of the data view.

Two masks (D3.3 on #390; #396). A session is valid for a sector if every factor of the
sector (`factor_model.factors` and its sector factor) and every instrument of the sector
inside its eligibility window there has a close > 0 (D11 on #19, applied to the instruments
in their window; #395); a strategy without sectors has one group of all eligible instruments
and the factors, which is the mask of one for all. A session is valid for a pair if both
legs and the factors of their sector have a close > 0. The factor fit uses the sessions valid
for the sector, listwise over the sector: one sample for all its equations. The level fit,
the Engle-Granger test, the z-score and the `exit_z_score` of a pair use the sessions valid
for the pair, so a gap in one instrument keeps the session for the pairs without it. The
log returns of the total-return index (D3 on #19; D1 on #195) run between consecutive valid
sessions, a multi-session return over invalid ones.
Per participating eligible instrument (below) one
weighted least-squares regression on a constant and the returns of its sector's factors (the
factors common to all sectors, then its sector factor) with decay
weights (`"wls"`) or unit weights (`"ols"`; the parameter group in module `factor_model`, the
fit in module `features`); the cumulative residual
returns of a pair start at 0 at the factor window's first session valid for the pair. Under
`"ols"` the residuals of the factor window sum to 0 over the sessions valid for the sector,
so a pair's cumulative residual returns end at 0 at the anchor only where its mask equals the
sector's in the window; under a `"frozen"` z-score the z-score at the anchor is then
-mean/sd of the level fit. The level fit
of a candidate pair runs on its levels (glossary: Level), the cumulative residual returns, in
the hedge window: the last `hedge.lookback` calendar sessions, one more under `"returns"`,
ending at the refit session; its hedge ratio comes from the `hedge` group's estimator on the
levels or on their returns, the residual returns (#413). Under `"engle_granger"` the
Engle-Granger test (module `features`) runs on its own OLS fit of the levels in that window:
it tests the traded spread only under `"ols"` on `"levels"`. The selection does not depend on
`kind`, and on `fit_on` only through that window and its valid levels: under `"returns"` the
window spans one session more and the test needs `hedge.min_observations` + 1 valid levels.
The same window in sessions and the same valid levels required select the same pairs in all
four combinations. A selected pair's own level fit, under the
`hedge` group's estimator, can be invalid outside `"ols"` on `"levels"`; that pair then gets
no fitted state. The first leg of a candidate pair is the instrument listed earlier in
`eligible`, the test is run once, in that orientation, with `lags` lagged differences and
MacKinnon's (1994) asymptotic p-value.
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
a candidate pair takes part iff both legs do. All participants of a sector share the factor
window's rows and one factor fit; a sector without a candidate pair of participants is not
adopted. At a
decision session at or after an instrument's last session no `open` follows on a pair with it,
and its active intents close with exit reason `end_of_eligibility` (module `pair_signal`).

Each sector adopts or keeps its fits on its own (D3.4 on #390; ADR 0010: a sector's fits
are identified by (sector, fit ID)), by the conditions below applied to the sector; a sector
takes part in a refit only if its sector factor's first bar is at or before the factor
window's first session (#395's rule for an instrument's window, applied to the sector
factor), otherwise it has no fit there and keeps its previous state. The fitted state of a
sector keeps one fit per fit name, `factor_model` (the constants and loadings of every
participating instrument of the sector), and a `hedge` fit (the level fit) per selected pair,
each with its fit ID (module `features`; ADR 0010; the `hedge` fit of a pair is identified by its
pair and its fit ID), the selected pairs, and the anchor: the factor window's last session
valid for the sector and the participants' cumulative residual returns there under the sector
mask, and per selected pair its two legs' cumulative residual returns there under the pair
mask. All selected pairs of a sector share the refit's `factor_model` fit, anchor and refit
session. Under
`"engle_granger"` the pair selection is a fit of its own, `pair_selection`, with the fit ID
`pair_selection-<refit session>` carried by the `cointegration` records. A pair selection with
no pair (below) has no `hedge` fit; the strategy keeps the adopted `factor_model` fit and its
anchor beside the pair signal's fitted state, so the `levels` records have values while no
pair is selected. At a
decision, the cumulative residual returns of a fitted state are anchored at its anchor over
any span, with its constants and loadings, also before the factor window (D9, D14 on #212; D4
on #215): at a session s valid for the pair at or after the anchor, the pair's anchor
cumulative residual return plus the residual returns that end after the anchor up to s;
before the anchor, the anchor cumulative residual return minus the residual returns that end
after s up to the anchor. The returns run between consecutive sessions valid for the pair, so
an `open` freezes the whole model and its pair for its intent (D5 on #19; D8 on #18).

Trace kinds (#272; D1, D3 on #236; #226), all written whatever the selection:
- `levels`: per decision and eligible instrument (in the configured order)
  `log_total_return_index`, the log of the total-return index, and
  `cumulative_residual_return`, the instrument's cumulative residual return
  under the current fitted state and anchor of its sector; both on the sector's mask: None on
  a session that is not valid for the instrument's sector, and for an instrument outside its
  eligibility window there (the session's validity ignores it); the cumulative residual return
  None also before the sector's first valid refit and for an instrument that is not a
  participant of its sector's current fitted state. So the record equals a pair's leg level
  only while the pair's mask equals the sector's: after a gap of another instrument of the
  sector (a session valid for the pair but not for the sector) the pair's levels differ from
  the record by the constants of the extra returns, and on that session the record is None
  while the pair has a z-score. On the M7 snapshot every member of a sector whose sector
  factor starts late (XLRE from 2015-10-08, XLC from 2018-06-19) has no `log_total_return_index`
  before that session, although it has bars: the sector mask needs the sector factor. The
  sector has no fit there either (above), so no z-score is lost. Without sectors the record
  is the one of a strategy with one mask. The
  `log_total_return_index` keeps the index's base and the dividends before the window's first
  session (the mask is applied after the index).
- `fit`: the pair signal's (module `pair_signal`): one record per refit call and candidate
  pair, in candidate-pair order, with the pair's legs; `valid` False and three None values
  for a refit of the pair's sector that is not adopted (per sector: `valid` is the same on
  every record of a sector within a call); `valid` True with the pair's level fit's values if
  the refit selected the pair and with three None values otherwise (also for an adopted empty
  selection and a pair with a leg that is not a participant).
- `factor_fit`: one record per refit call, eligible instrument (in the configured order) and
  factor of its sector (`factor_model.factors` in order, then its sector factor):
  `constant` (the instrument's, repeated per factor) and `loading`; None values for a sector
  whose refit is not adopted (also one that does not take part) and for an instrument that
  is not a participant.
- `cointegration`, declared only under `"engle_granger"`: one record per refit call and
  candidate pair, in candidate-pair order (lexicographic in `eligible` order): `fit_id` (the
  `pair_selection` fit ID, also on an empty selection; None on a refit of the pair's sector
  that is not adopted),
  `first_leg`, `second_leg`, `hedge_ratio`, `observations` (the pair's valid levels in the
  hedge window, on its own mask), `statistic`, `p_value` and `selected`. The values are None
  for a pair without a valid level fit (also one with a leg that is not a participant) and
  for every pair of a sector whose refit is not adopted. `selected` is True for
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
    FitOn,
    LevelFit,
    cumulative_residual_returns,
    decay_weights,
    engle_granger,
    equal_weights,
    fit_factor_model,
    fit_hedge,
    log_returns,
    residual_returns,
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
from windtunnel.components.strategy.sectors import Sectors, sectors_param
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
        "sectors",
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
    sectors: Sectors
    eligibility_windows: EligibilityWindows
    hedge: HedgeParams
    z_score: ZScoreParams
    entry_conditions: tuple[EntryCondition, ...]
    exit_z: Decimal
    exits: tuple[TimeStop, ...]


def _parse(params: Mapping[str, ParamValue]) -> _Params:
    check_param_keys(params, _KEYS)
    pair_selection = pair_selection_param(params["pair_selection"])
    # The bound on `min_observations` counts the sector factor of each regression; the
    # sectors themselves are checked against the factors, so this only needs to know whether
    # there are any.
    sectors_value = params["sectors"]
    sector_factors = 1 if isinstance(sectors_value, tuple) and sectors_value else 0
    factor_model = factor_model_param(
        params["factor_model"], pair_selection.eligible, sector_factors
    )
    sectors = sectors_param(sectors_value, pair_selection.eligible, factor_model.factors)
    windows = eligibility_windows_param(params["eligibility_windows"], pair_selection.eligible)
    hedge = hedge_param(params["hedge"])
    check_hedge_window(pair_selection, hedge.min_observations)
    # The hedge window lies inside the factor window, which spans factor_model.lookback + 1
    # sessions (D9 on #212); under "returns" the hedge window spans lookback + 1 (#413).
    if hedge.sessions > factor_model.lookback + 1:
        if hedge.fit_on is FitOn.LEVELS:
            bound, value = "factor_model.lookback + 1", factor_model.lookback + 1
        else:
            bound, value = 'factor_model.lookback under fit_on "returns"', factor_model.lookback
        raise ValueError(f"hedge: lookback must be <= {bound} ({value}), got {hedge.lookback!r}")
    z_score = z_score_param(params["z_score"])
    conditions = entry_conditions(params["entry_conditions"])
    exit_z = exit_z_param(params["exit_z"], conditions)
    return _Params(
        pair_selection,
        factor_model,
        sectors,
        windows,
        hedge,
        z_score,
        conditions,
        exit_z,
        exit_specs(params["exits"]),
    )


@dataclass(frozen=True, slots=True)
class _FactorState:
    """The adopted factor-model fit of one sector at a refit with its anchor: the factor
    window's last session valid for the sector and the cumulative residual returns of every
    participating instrument of the sector there. The `levels` records of the sector's
    instruments and the cumulative residual returns of a decision follow it.

    `participants` are the sector's instruments (as positions among its instruments, in
    `eligible` order) whose eligibility window covered the factor window at the refit (#395);
    the fit and the anchor hold one column per participant, in that order."""

    factor_model: Fit[FactorModelFit]
    anchor_session: Session
    anchor_cumulative_residual_returns: tuple[float, ...]
    participants: tuple[int, ...]

    def positions(self) -> dict[int, int]:
        """The position among the participants (the column of the fit and the anchor) of each
        participant, by its position among the sector's instruments: the one place that maps
        the two."""
        return _positions(self.participants)


def _positions(participants: Sequence[int]) -> dict[int, int]:
    return {k: position for position, k in enumerate(participants)}


@dataclass(frozen=True, slots=True)
class _Masked:
    """The total-return index of a data view, NaN outside the eligibility windows, with where
    each column is inside its window (always for a factor), the effective first sessions of
    the eligible instruments and the first session with a bar of each sector factor (by its
    column)."""

    index: NDArray[np.float64]
    inside: NDArray[np.bool_]
    first_sessions: tuple[Session | None, ...]
    sector_factor_first_bars: Mapping[int, Session | None]


@dataclass(frozen=True, slots=True)
class _Group:
    """A sector, or the one group of all eligible instruments of a strategy without sectors:
    the unit of mask, factor fit and adoption (glossary: Sector).

    `members` are its instruments as indices into the eligible instruments, `columns` the
    columns of the strategy's total-return index that make its own index: the members, the
    factors common to all sectors, then its sector factor, so a position among the members is
    also a column of that index. `factors` are the regressors, `candidates` its candidate
    pairs as positions among the members and `candidate_indices` their indices among all
    candidate pairs."""

    members: tuple[int, ...]
    columns: tuple[int, ...]
    factors: tuple[Instrument, ...]
    sector_factor_column: int | None
    candidates: tuple[tuple[int, int], ...]
    candidate_indices: tuple[int, ...]

    def sector_valid(
        self, index: NDArray[np.float64], inside: NDArray[np.bool_]
    ) -> NDArray[np.bool_]:
        """The sessions valid for the sector (the sector mask, D3.3 on #390): every column of
        the sector, also an instrument that takes no part, has a close > 0 where it is inside
        its eligibility window. `index` and `inside` are over all columns of the strategy."""
        return valid_sessions(index[:, self.columns], inside[:, self.columns])

    def pair_valid(
        self, sector_index: NDArray[np.float64], legs: tuple[int, int]
    ) -> NDArray[np.bool_]:
        """The sessions valid for a pair (the pair mask, D3.3 on #390): both legs (positions
        among the members) and the sector's factors have a close > 0; a leg outside its
        eligibility window has none. `sector_index` is the index of the sector's `columns`."""
        cut = [*legs, *range(len(self.members), len(self.columns))]
        return valid_sessions(sector_index[:, cut], np.ones((len(sector_index), len(cut)), bool))


@dataclass(frozen=True, slots=True)
class _PairLevels:
    """A candidate pair's cumulative residual returns on its valid sessions, which of them
    lie in the hedge window, and the levels at the sector's anchor."""

    levels: NDArray[np.float64]
    in_hedge_window: NDArray[np.bool_]
    anchor: tuple[float, float]


@dataclass(frozen=True, slots=True)
class _FittedState:
    """A refit's fitted state of one selected pair: one fit per fit name, `factor_model` (per
    participating instrument of the pair's sector the constant and loadings, in the factor
    state) and `hedge` (the pair's level fit of the cumulative residual returns), both with
    the refit's session and their fit IDs, the anchor (in the factor state, and the pair's own
    levels there), the pair, its sector, its legs among the sector's instruments and its
    columns among the factor state's participants. The leg and factor IDs key the strategy
    reference."""

    factor_state: _FactorState
    hedge: Fit[LevelFit]
    pair: tuple[Instrument, Instrument]
    columns: tuple[int, int]
    factors: tuple[Instrument, ...]
    group: int
    legs: tuple[int, int]
    anchor: tuple[float, float]

    @property
    def refit_session(self) -> Session:
        return self.hedge.refit_session

    def strategy_reference(self, mean: float, standard_deviation: float) -> str:
        """The canonical form recorded with an `open` (D6 on #161; D6 on #195): a JSON
        object with sorted keys, no whitespace, floats in their shortest round-trip form.
        `mean` and `standard_deviation` are those of the `open`'s decision (D16 on #212).
        `legs` holds the selected pair's constants and loadings, on the factors of its sector.
        The anchor follows from the snapshot, `refit_session`, `factor_model.lookback`, the
        eligibility windows and the sectors."""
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
    """An adopted refit of one sector: the factor state, the fitted state of each selected
    pair by the index of its candidate pair among the sector's, in candidate-pair order (among
    the tests under `"engle_granger"`, `{0: ...}` under `"fixed"`, its one candidate pair,
    untested; empty for the empty selection), and per candidate pair its test (None without a
    valid level fit; under `"fixed"` there is none)."""

    factor_state: _FactorState
    fitted: Mapping[int, _FittedState]
    tests: tuple[CointegrationTest | None, ...]


def _pair_selection_fit_id(refit_session: Session) -> str:
    """The fit ID of the pair selection of a refit: `pair_selection-<refit session>`
    (ADR 0010); the fit holds no parameters of its own, so only its ID is formed. Every
    sector's pair selection has this ID: a sector's fit is identified by (sector, fit ID)."""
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
        are required instruments and never traded (D6 on #19). With sectors they are the
        factors common to all sectors (the market factor).
      - `return_type`: `"log"`, the only value so far (D1 on #195).
      - `lookback`: int, the regression window in returns: the last `lookback` + 1
        calendar sessions.
      - `min_observations`: int with number of regressors + 3 ≤ `min_observations` ≤
        `lookback`, the returns a refit needs; the regressors are `factors` and, with
        sectors, the sector factor.
      - `half_life`: int ≥ 1, the decay half-life in calendar sessions (D3 on #195); only
        under `"wls"`, refused under `"ols"`.
    - `sectors`: an array of tables, each with exactly `name` (a non-empty str),
      `sector_factor` (an instrument ID, neither eligible nor one of `factor_model.factors`)
      and `instruments` (an array of at least two distinct eligible instruments); names and
      sector factors are distinct and every eligible instrument is in exactly one sector.
      Candidate pairs form only within a sector, and each sector's instruments are regressed on
      `factor_model.factors` (common to all sectors), then its sector factor. `[]` is the
      explicit value for no sectors: every two eligible instruments form a candidate pair,
      regressed on `factor_model.factors`. Normalized: sorted by name, instruments in
      `eligible` order (module `sectors`). A config with one sector equals the config without
      sectors whose `factor_model.factors` end with the sector factor, as long as the sector
      factor's first bar is at or before the first session of every factor window (a sufficient
      condition); at a refit where it is not, the sector has no fit, while without sectors the
      factor's missing returns only count against `min_observations`.
    - `eligibility_windows`: a table with exactly the keys `first_sessions` and
      `last_sessions`, each a table from an eligible instrument's ID to a `datetime.date`
      (a date in TOML); `{}` is the explicit value for an end that is not narrowed (module
      `eligibility_windows`). First <= last for an instrument in both. There is no check
      against the snapshot: a window beyond an instrument's data has no effect (D3.2 on #390).
    - `hedge`: a table as in `PairsTrading`: `kind` `"ols"` or `"pca"`, `fit_on`
      `"levels"` (the cumulative residual returns) or `"returns"` (the residual returns),
      `lookback` and `min_observations` counted in observations of `fit_on` (#413); the
      hedge window, the last `lookback` calendar sessions (`lookback` + 1 under
      `"returns"`), lies inside the factor window (D9 on #212), so `lookback` ≤
      `factor_model.lookback` + 1, or ≤ `factor_model.lookback` under `"returns"`.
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
    max(`factor_model.min_observations` + 1, `hedge.min_observations` (+ 1 under
    `"returns"`)), under `"rolling"`
    and `"ewm"` with `z_score.min_observations` in the maximum too: a return needs the close
    before it, a level only its own session's closes (D14 on #212; D3 on #215); the required
    instruments are the eligible instruments, the factors and the sector factors; the price
    basis is
    `split_adjusted`. A refit is valid with at least `factor_model.min_observations` returns in the
    factor window (D1 on #214), a full-rank leg regression (D2 on #195) and a valid level fit
    with at least `hedge.min_observations` observations of `hedge.fit_on` in the hedge window
    (D8 on #161) for at least one candidate pair, per sector (under `"engle_granger"`: a valid
    Engle-Granger test, whose OLS level fit needs as many valid levels as the hedge's; a
    selected pair without a valid level fit of the `hedge` group, possible only under another
    `kind` or `fit_on` than `"ols"` on `"levels"`, gets no fitted state and no `open`, and
    the pair selection is unchanged); otherwise the sector's previous fitted state stays
    (ADR 0005, amended by #16; glossary: Refit), whatever the `z_score` kind (D20 on #212), and
    the other sectors' refits are adopted on their own (ADR 0010). A valid refit of a sector
    under `"engle_granger"` at which none of its tested pairs passes selects no pair: it is
    adopted, its `factor_model` fit replaces the previous one, its previous pairs are dropped,
    and there is no `open` on its pairs until a later refit selects a pair (the glossary entry
    Fitted state says "one per fit name and, for the `hedge` fit, one per pair the strategy may
    open intents on", and in a strategy with sectors one `factor_model` and `pair_selection`
    fit per sector; after an empty selection it holds no `hedge` fit of the sector). An
    intent opened earlier keeps its own fitted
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
            "sectors": p.sectors.normalized(),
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
        # of `eligible` (its first leg the earlier one), within a sector.
        self._candidates = p.sectors.candidate_pairs(p.pair_selection.eligible)
        self._common_factors = tuple(Instrument(f) for f in p.factor_model.factors)
        # The groups: each sector as its instruments and sector factor, or without sectors one
        # group of all eligible instruments without a sector factor.
        groups: tuple[tuple[tuple[str, ...], str | None], ...] = tuple(
            (s.instruments, s.sector_factor) for s in p.sectors.sectors
        ) or ((tuple(p.pair_selection.eligible), None),)
        sector_factors = tuple(Instrument(f) for _, f in groups if f is not None)
        # The columns of the total-return index: the eligible instruments, the common factors,
        # then the sector factors in sector order.
        self._instruments = (*self._eligible, *self._common_factors, *sector_factors)
        legs = len(self._eligible)
        common = tuple(range(legs, legs + len(self._common_factors)))
        position = {str(i): k for k, i in enumerate(self._eligible)}
        group_of = {position[i]: g for g, (ids, _) in enumerate(groups) for i in ids}
        self._group_of = group_of
        built: list[_Group] = []
        next_sector_factor = legs + len(common)
        for g, (ids, sector_factor) in enumerate(groups):
            members = tuple(position[i] for i in ids)
            column = None
            factors = self._common_factors
            if sector_factor is not None:
                column = next_sector_factor
                next_sector_factor += 1
                factors = (*factors, Instrument(sector_factor))
            among_members = {m: k for k, m in enumerate(members)}
            indices = tuple(c for c, (a, _) in enumerate(self._candidates) if group_of[a] == g)
            built.append(
                _Group(
                    members,
                    (*members, *common, *(() if column is None else (column,))),
                    factors,
                    column,
                    tuple(
                        (
                            among_members[self._candidates[c][0]],
                            among_members[self._candidates[c][1]],
                        )
                        for c in indices
                    ),
                    indices,
                )
            )
        self._groups = tuple(built)
        homes: dict[int, tuple[int, int]] = {}
        for g, group in enumerate(self._groups):
            for slot, c in enumerate(group.candidate_indices):
                homes[c] = (g, slot)
        self._homes = homes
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
        self._hedge = p.hedge
        self._min_history = max(
            self._min_observations + 1, p.hedge.min_levels, p.z_score.min_levels
        )
        self._signal = PairSignal[_FittedState](
            [(self._eligible[a], self._eligible[b]) for a, b in self._candidates],
            p.z_score,
            p.entry_conditions,
            p.exit_z,
            p.exits,
        )
        # Per sector, the current adopted factor-model fit and its anchor: it outlives the pair
        # selection (an empty selection leaves the signal without a fitted state of the
        # sector), and a sector keeps it when its refit is not adopted.
        self._factor_states: list[_FactorState | None] = [None] * len(self._groups)
        # Per sector, the fitted states of its selected pairs; the pair signal holds the union.
        self._selected: list[tuple[_FittedState, ...]] = [()] * len(self._groups)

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
        """Replace the fitted states of each sector by the selection of its valid fit of the
        window; otherwise keep them (ADR 0005; glossary: Refit). A sector whose factor model
        is valid and whose pair selection selects no pair is adopted with the empty selection:
        no fitted state of the sector until a later refit selects a pair. Each sector is
        adopted or kept on its own. Writes the `fit` records (one per candidate pair), the
        `factor_fit` records and, under `"engle_granger"`, the `cointegration` records of the
        call."""
        window = self._lookback + 1
        masked = self._windowed(ctx.data_view)
        index, inside = masked.index[-window:], masked.inside[-window:]
        sessions = ctx.data_view.sessions[-window:]
        participants = self._windows.participants(masked.first_sessions, sessions[0], ctx.session)
        refits = [
            self._fit(g, masked, index, inside, sessions, ctx.session, participants)
            for g in range(len(self._groups))
        ]
        for record in self._fit_records(refits):
            ctx.trace_sink.record(FIT, record)
        for record in self._factor_fit_records(refits):
            ctx.trace_sink.record(_FACTOR_FIT, record)
        if _COINTEGRATION in self._trace_kinds:
            for record in self._cointegration_records(refits, ctx.session):
                ctx.trace_sink.record(_COINTEGRATION, record)
        if all(refit is None for refit in refits):
            return
        for g, refit in enumerate(refits):
            if refit is not None:
                self._factor_states[g] = refit.factor_state
                self._selected[g] = tuple(refit.fitted.values())
        self._signal.refit(tuple(state for selected in self._selected for state in selected))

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
        first_bars: dict[int, Session | None] = {}
        for group in self._groups:
            column = group.sector_factor_column
            if column is not None:
                rows = np.flatnonzero(index[:, column] > 0)
                first_bars[column] = view.sessions[int(rows[0])] if len(rows) else None
        return _Masked(np.where(inside, index, np.nan), inside, first_sessions, first_bars)

    def _fit_records(self, refits: Sequence[_Refit | None]) -> list[dict[str, TraceScalar | None]]:
        """The values of the `fit` records of a refit call, one per candidate pair in
        candidate-pair order: `valid` is whether the refit of the pair's sector was adopted,
        and the level fit's values are the pair's if the refit selected it, otherwise None."""
        records: list[dict[str, TraceScalar | None]] = []
        for c, (first, second) in enumerate(self._candidates):
            pair = (self._eligible[first], self._eligible[second])
            g, slot = self._homes[c]
            refit = refits[g]
            hedge = None
            if refit is not None and slot in refit.fitted:
                hedge = refit.fitted[slot].hedge
            records.append(fit_record(pair, hedge, refit is not None))
        return records

    def _factor_fit_records(
        self, refits: Sequence[_Refit | None]
    ) -> list[dict[str, TraceScalar | None]]:
        """The values of the `factor_fit` records of a refit call, eligible-instrument-major
        (in the configured order, the factors of the instrument's sector in order: the common
        factors, then its sector factor), the instrument's constant repeated per factor; None
        values if the refit of its sector is invalid (not adopted), whatever the cause, and for
        an instrument that is not a participant of the adopted refit (#395)."""
        records: list[dict[str, TraceScalar | None]] = []
        for k, leg in enumerate(self._eligible):
            g = self._group_of[k]
            group, refit = self._groups[g], refits[g]
            parameters = None if refit is None else refit.factor_state.factor_model.parameters
            positions = {} if refit is None else refit.factor_state.positions()
            row = positions.get(group.members.index(k))
            for j, factor in enumerate(group.factors):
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
        self, refits: Sequence[_Refit | None], refit_session: Session
    ) -> list[dict[str, TraceScalar | None]]:
        """The values of the `cointegration` records of a refit call, one per candidate pair in
        candidate-pair order: the `pair_selection` fit ID, also on an empty selection (None if
        the refit of the pair's sector is not adopted), the legs, the test's values (None for a
        pair without a valid level fit and for every pair of a sector whose refit is not
        adopted) and whether the pair was selected."""
        records: list[dict[str, TraceScalar | None]] = []
        for c, (first, second) in enumerate(self._candidates):
            g, slot = self._homes[c]
            refit = refits[g]
            test = None if refit is None else refit.tests[slot]
            records.append(
                {
                    "fit_id": None if refit is None else _pair_selection_fit_id(refit_session),
                    "first_leg": str(self._eligible[first]),
                    "second_leg": str(self._eligible[second]),
                    "hedge_ratio": None if test is None else test.hedge_ratio,
                    "observations": None if test is None else test.observations,
                    "statistic": None if test is None else test.statistic,
                    "p_value": None if test is None else test.p_value,
                    "selected": refit is not None and slot in refit.fitted,
                }
            )
        return records

    def _pair_levels(
        self,
        group: _Group,
        sector_index: NDArray[np.float64],
        factor_state: _FactorState,
        candidate: tuple[int, int],
        anchor_row: int,
        window_start: int,
    ) -> _PairLevels | None:
        """The cumulative residual returns of a candidate pair (positions among the sector's
        instruments, both participants) over the factor window `sector_index`, on the sessions
        valid for the pair, under the sector's constants and loadings: one row per valid
        session, row 0 is 0; the sessions from row `window_start` on are in the hedge window,
        and the anchor is the pair's levels at row `anchor_row`. None without a valid
        session."""
        members = len(group.members)
        valid = group.pair_valid(sector_index, candidate)
        rows = np.flatnonzero(valid)
        if len(rows) == 0:
            return None
        returns, _ = log_returns(sector_index, valid)
        parameters = factor_state.factor_model.parameters
        positions = factor_state.positions()
        fitted_rows = [positions[k] for k in candidate]
        residuals = residual_returns(
            returns[:, list(candidate)],
            # A slice, as in the fit (D3 on #395): the matrix product rounds as before.
            returns[:, members:],
            parameters.constants[fitted_rows],
            parameters.loadings[fitted_rows],
        )
        levels: NDArray[np.float64] = np.vstack([np.zeros((1, 2)), np.cumsum(residuals, axis=0)])
        # The hedge window is the last hedge.lookback calendar sessions up to the refit
        # session (D6 on #212); its cumulative residual returns keep the factor window's
        # origin (D14 on #212).
        at_anchor = levels[int(np.searchsorted(rows, anchor_row))]
        return _PairLevels(levels, rows >= window_start, (float(at_anchor[0]), float(at_anchor[1])))

    def _fit(
        self,
        g: int,
        masked: _Masked,
        index: NDArray[np.float64],
        inside: NDArray[np.bool_],
        sessions: Sequence[Session],
        refit_session: Session,
        participants: tuple[int, ...],
    ) -> _Refit | None:
        """The adopted refit of sector `g` over a window's total-return index (NaN outside the
        eligibility windows, `inside` where each column is inside its window), or None if it is
        not adopted: its sector factor has no bar yet at the window's first session, no
        candidate pair of two participants, an invalid factor model, or no candidate pair with
        a valid level fit. `participants` are the eligible instruments whose window covers the
        factor window."""
        group = self._groups[g]
        if group.sector_factor_column is not None:
            first_bar = masked.sector_factor_first_bars[group.sector_factor_column]
            # The sector factor's default window starts at its first bar (D2 on #395 applied
            # to it): a sector whose factor starts later has no fit yet.
            if first_bar is None or first_bar > sessions[0]:
                return None
        taking_part = set(participants)
        participating = tuple(k for k, m in enumerate(group.members) if m in taking_part)
        in_sector = set(participating)
        testable = [c for c in group.candidates if in_sector.issuperset(c)]
        # No candidate pair of participants: not adopted, before the factor fit (#395; D8 on
        # #318 for a pair selection without a testable pair).
        if not testable:
            return None
        sector_index = index[:, group.columns]
        valid = group.sector_valid(index, inside)
        returns, ends = log_returns(sector_index, valid)
        # Age in calendar sessions from a return's end session to the refit session.
        ages = len(index) - 1 - ends
        match self._factor_model:
            case WlsFactorModel(half_life=half_life):
                weights = decay_weights(ages, half_life)
            case OlsFactorModel():
                weights = equal_weights(len(returns))
            case _:
                assert_never(self._factor_model)
        members = len(group.members)
        fit = fit_factor_model(
            returns[:, list(participating)], returns[:, members:], weights, self._min_observations
        )
        if fit is None:
            return None
        window_cumulative = window_cumulative_residual_returns(fit)
        factor_state = _FactorState(
            Fit(FACTOR_MODEL, refit_session, fit),
            # The fit's count check leaves at least factor_model.min_observations >= 3 returns.
            sessions[ends[-1]],
            tuple(float(level) for level in window_cumulative[-1]),
            participating,
        )
        anchor_row = int(ends[-1])
        # The pair's own levels: on the sessions valid for the pair (D3.3 on #390). The anchor
        # session is valid for the sector, so for each of its pairs: the legs are participants,
        # inside their windows over the whole factor window.
        levels: dict[tuple[int, int], _PairLevels] = {}
        for candidate in testable:
            computed = self._pair_levels(
                group,
                sector_index,
                factor_state,
                candidate,
                anchor_row,
                len(index) - self._hedge.sessions,
            )
            if computed is not None:
                levels[candidate] = computed
        match self._selection:
            case FixedPairSelection():
                (candidate,) = group.candidates
                if candidate not in levels:
                    return None
                pair = levels[candidate]
                level_fit = self._level_fit(pair)
                if level_fit is None:
                    return None
                return _Refit(
                    factor_state,
                    {
                        0: self._fitted_state(
                            g, factor_state, refit_session, candidate, level_fit, pair.anchor
                        )
                    },
                    (),
                )
            case EngleGrangerPairSelection(lags=lags, max_p_value=max_p_value, max_pairs=max_pairs):
                # A candidate pair with a leg outside the participants has no test.
                tests = tuple(
                    engle_granger(
                        levels[candidate].levels,
                        levels[candidate].in_hedge_window,
                        lags,
                        self._hedge.min_levels,
                    )
                    if candidate in levels
                    else None
                    for candidate in group.candidates
                )
                # No testable pair: not adopted, the previous fitted state stays (D8 on #318).
                if all(test is None for test in tests):
                    return None
                # One fitted state per selected pair, all on this refit's factor state; an empty
                # selection is adopted (D8 on #318).
                fitted: dict[int, _FittedState] = {}
                for k in select(tests, max_p_value, max_pairs):
                    # `select` passes only pairs with a test, so only pairs with levels.
                    candidate = group.candidates[k]
                    # Under "ols" on "levels" this is the test's level fit; under another
                    # estimator it can be invalid, and the pair gets no fitted state (#413).
                    level_fit = self._level_fit(levels[candidate])
                    if level_fit is None:
                        continue
                    fitted[k] = self._fitted_state(
                        g,
                        factor_state,
                        refit_session,
                        candidate,
                        level_fit,
                        levels[candidate].anchor,
                    )
                return _Refit(factor_state, fitted, tests)
            case _:
                assert_never(self._selection)

    def _level_fit(self, pair: _PairLevels) -> LevelFit | None:
        """The level fit of a candidate pair's levels in the hedge window under the `hedge`
        group's `kind` and `fit_on`, or None if it is invalid."""
        return fit_hedge(
            pair.levels,
            pair.in_hedge_window,
            self._hedge.kind,
            self._hedge.fit_on,
            self._hedge.min_observations,
        )

    def _fitted_state(
        self,
        g: int,
        factor_state: _FactorState,
        refit_session: Session,
        candidate: tuple[int, int],
        level_fit: LevelFit,
        anchor: tuple[float, float],
    ) -> _FittedState:
        """The fitted state of the candidate pair `candidate` (positions among the instruments
        of sector `g`), both participants of the factor state. Both fits are built from the one
        `refit_session` argument; `anchor` is the pair's levels at the factor state's anchor."""
        group = self._groups[g]
        first, second = candidate
        positions = factor_state.positions()
        return _FittedState(
            factor_state,
            Fit(HEDGE, refit_session, level_fit),
            (self._eligible[group.members[first]], self._eligible[group.members[second]]),
            (positions[first], positions[second]),
            group.factors,
            g,
            candidate,
            anchor,
        )

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        """The pair signal's decision; writes the `levels` records of the decision session
        (eligible instruments in the configured order) after it."""
        masked = self._windowed(ctx.data_view)
        sector_indices = [masked.index[:, group.columns] for group in self._groups]

        def cumulative_residual_returns_of(
            fitted: _FittedState, sessions: int
        ) -> tuple[NDArray[np.float64], NDArray[np.bool_]]:
            group = self._groups[fitted.group]
            sector_index = sector_indices[fitted.group]
            # The sum is taken over all participants of the sector, as the fit's, so that it
            # rounds as before (#396).
            valid = group.pair_valid(sector_index, fitted.legs)
            state = fitted.factor_state
            anchors = [0.0] * len(state.participants)
            for column, value in zip(fitted.columns, fitted.anchor, strict=True):
                anchors[column] = value
            rows, valid = cumulative_residual_returns(
                sector_index,
                valid,
                state.participants,
                len(group.factors),
                ctx.data_view.sessions,
                state.factor_model,
                state.anchor_session,
                tuple(anchors),
                sessions,
            )
            # The selected pair's two columns; a leg outside its eligibility window has no
            # level, so the session is not valid for the pair.
            pair_rows = rows[:, list(fitted.columns)]
            return pair_rows, valid & np.isfinite(pair_rows).all(axis=1)

        intents = self._signal.decide(
            ctx, cumulative_residual_returns_of, self._windows.ended(ctx.session)
        )
        row = masked.index[-1]
        logs = np.full(row.shape, np.nan)
        np.log(row, out=logs, where=row > 0)
        # Per sector: the cumulative residual returns under its current factor state (the
        # `levels` records follow the sector's mask, under its fit and anchor) and whether the
        # decision session is valid for it.
        entry_rows: list[NDArray[np.float64] | None] = []
        valid_sessions_of: list[bool] = []
        for g, group in enumerate(self._groups):
            sector_index = sector_indices[g]
            valid = group.sector_valid(masked.index, masked.inside)
            valid_sessions_of.append(bool(valid[-1]))
            state = self._factor_states[g]
            if state is None:
                entry_rows.append(None)
                continue
            rows, _ = cumulative_residual_returns(
                sector_index,
                valid,
                state.participants,
                len(group.factors),
                ctx.data_view.sessions,
                state.factor_model,
                state.anchor_session,
                state.anchor_cumulative_residual_returns,
                self._signal.sessions,
            )
            entry_rows.append(rows[-1])
        for k, leg in enumerate(self._eligible):
            g = self._group_of[k]
            group, entry_row = self._groups[g], entry_rows[g]
            valid_session = valid_sessions_of[g]
            state = self._factor_states[g]
            level = None
            if valid_session and entry_row is not None and state is not None:
                position = state.positions().get(group.members.index(k))
                if position is not None:
                    level = float(entry_row[position])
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
