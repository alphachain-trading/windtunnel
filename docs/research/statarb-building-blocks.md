# StatArb building blocks in statarb_sim

Research for [#14](https://github.com/alphachain-trading/windtunnel/issues/14), part of
the map [#3](https://github.com/alphachain-trading/windtunnel/issues/3). This feeds the
Stage 3 module cut ([#19](https://github.com/alphachain-trading/windtunnel/issues/19))
only. It is not a general survey of the legacy repo.

**Source.** The local read-only checkout `../statarb_sim`: `src/`, `tests/`, `fixtures/`,
plus `README.md`, `config/` and three epic briefs where a verdict needed them. Nothing in
it was executed. Paths below are relative to that repo and use `path:symbol`.

**Evidence labels.** Unmarked statements come from reading the code. *Simulation* marks a
standalone stdlib script that re-implements only the stated formula and imports nothing
from either repo (N = 4000 per case, 252 observations). *Golden* marks values read from
the committed files in `tests/golden/`. *Legacy claim* marks a README statement that was
not re-verified here.

**Verdicts.**

- **take over**: the code can move nearly as it is, with renames.
- **rewrite**: the idea or contract is worth keeping, the implementation is not.
- **discard**: do not bring it over.

**Names.** Legacy symbols appear in backticks as lookup material, not as proposed names.
Terms that are missing from `GLOSSARY.md` are listed under [Term gaps](#term-gaps).

## Result

58 items: **15 take over, 18 rewrite, 25 discard.**

The reusable core is small, pure and numeric: residual fit and apply, spread identity and
level, hedge ratio estimators, order translation, commission, and base and volatility
sizing. Most discards are portfolio-path remnants, the offline panel path, and research
features the legacy README itself reports as negative results.

## Ticket examples

| Example in #14 | Exists? | What is there instead |
|---|---|---|
| Cointegration tests | **No.** No Engle-Granger, Johansen, `coint` or similar anywhere in `src/` or `tests/`. | A plain ADF call (`statsmodels` `adfuller`) on the spread level, used as a diagnostic only. It never gates a trade. See finding 1. |
| Synthetic data generators | **Yes, but only as a test helper.** There is nothing under `src/`. | `tests/_synthetic.py:make_group_prices`, `make_umd`. See finding 4. |

## Main findings

1. **Legacy has no cointegration test, and its ADF output reaches no decision.**
   `adfuller` appears in `src/candidates/pair_candidate_panel_creator.py:_fast_pair_diagnostics`
   and `src/simulator/candidate_signals.py:_safe_adf`. In the first it is off by default
   (`PairSpreadConfig.skip_adf = True`), and the result is not persisted. The only gate,
   `CandidateSelectionConfig.adf_pvalue_max`, is documented as never set live and raises
   `KeyError` on current panels. `_safe_adf` still runs on every entry, because
   `Simulator._apply_action` calls `compute_analytics_from_weights` without
   `skip_diagnostics`, but its value lands only in `entry_adf_pvalue`, which nothing reads.
   Background, not checked in this ticket: plain ADF critical values do not apply to a
   spread with an estimated hedge ratio. Engle-Granger needs its own critical values, so
   lifting this call would not give a cointegration test.

2. **The mean-reversion gate barely filters.** Validity needs `kappa >= min_kappa` and
   `half_life <= max_half_life`, with live values `1e-6` and `126`. *Simulation:* a pure
   random walk passes this gate 84.8% of the time (median half-life 39 days), because the
   AR(1) slope estimate is biased toward reversion. *Golden:* 871 of 900 synthetic
   candidates are valid. Every pair in a group is scored, with no multiple-testing
   control. So the effective selection in legacy is close to "every pair in the group",
   and the z-score does the rest.

3. **The return-space hedge ratio does not recover the constructed hedge.** Hedge ratios
   are estimated on residual *returns*, while mean reversion lives in the *level*. For the
   generator's pairs (`log B = log A + OU`) the true hedge is 1. *Simulation, without the
   residual step:* the PCA hedge has median β = 0.227, which leaves the spread mostly
   random walk. The median estimated half-life is 31 days, against 7.5 days with a unit
   hedge and a true value of 8.3. *Golden:* the constructed pair `ALP0A|ALP0B` shows
   half-life 30.9. Whether this matters on real equities could not be determined here. It
   does decide what #19 should treat as the hedge module's contract.

4. **The synthetic generator has a known answer that no test asserts.** No test checks
   that the pipeline recovers the built-in pairs or their half-life. `test_synthetic_universe.py`
   covers determinism and shape only, and goldens pin outputs rather than truth. *Golden:*
   only 3 of 40 trades are on constructed pairs, although spreads between other names can
   still carry an OU component through a B leg. Two construction gaps also limit it:
   `make_group_prices` draws its own market factor, so the benchmark `SPYX` is independent
   of the group, and `Open` equals `Close`. The map's validation rule needs known answers,
   so the generator has to be rewritten around that purpose.

5. **The portfolio path is mostly a shell.** The README advertises sparse and dense
   portfolio spreads, but no generator exists: `create_portfolio_candidate_panel` is only
   mentioned in a docstring and has no definition. `PortfolioMeanReversionTrader` is
   dormant by its own header. Remnants remain in `candidate_selector.py` (`knee`,
   `dense_knee`, `success`, reference-relative metrics), in `candidate_activation.py` and in
   `make_spread_id_from_weights`. `spread_metrics.py` and `spread_metrics_feature_matrix.py`,
   the stated second consumer of `spread_primitives.py`, are not in the repo either.

6. **Signal and position are different objects.** The signal is a z-score on the residual
   spread level. The position is `direction * pair_notional * w / sum(|w|)` in raw stocks
   (`position_translator.py:translate_open`), marked on raw prices, with no benchmark or
   proxy hedge leg. Factor exposure removed in the signal is therefore still held in the
   position, and the weights fitted on residuals are reused as dollar weights. This
   boundary belongs in #19 and in the Strategy interface (#9).

7. **Decision and fill use the same close.** `Simulator.run` builds `current_prices` from
   the close at `date`, analytics read `.loc[:date]`, and `ExecutionEngine.execute_deltas`
   fills at that same price with no slippage. This feeds the causality contract (#5).
   Nothing should be taken over that assumes this convention.

8. **Two defects are pinned by tests, so porting the tests would port the defects.**
   - `RiskManager._check_ticker_exposure` splits notional equally across legs, while the
     translator splits by weight (`test_ticker_check_should_use_the_actual_leg_weights`,
     marked `expectedFailure`).
   - `Simulator._accrue_borrow_costs` charges only `direction < 0` positions, on full
     gross value. A long spread also has a short leg, yet
     `test_long_spread_accrues_no_borrow` asserts zero. This feeds the open cost-model
     question on the map.

9. **Duplication survives despite the stated "HARD RULE" against it.** The mean-reversion
   fit exists twice (`_fast_pair_diagnostics`, `_compute_mr_diagnostics`) with different
   gates. The z-score exists as a batched and a scalar path (`_finalize_batch_states`,
   `_compute_z_score`). The residual half-life is parsed out of key strings in three
   places (`_extract_rhl`, `_extract_residual_hl`, `ZScoreConfig.residual_hl`).

10. **Module boundaries leak in a few known places.** `candidate_generation.py` imports the
    private `_build_pair_candidate_rows_for_date`, `panel_batch.py` imports from
    `src/simulator/config.py`, the risk manager derives legs by splitting `spread_id`, and
    the trader reads a half-life out of `residual_key`. Pairwise NaN handling is exercised
    only by tests that inject gaps directly: both real callers build the group returns with
    `dropna="any"`, which removes every gap first.

11. **Legacy's strongest idea is a contract, not code.** Model and weights are frozen at
    the as-of date, a missing as-of model raises instead of falling back to a live fit, and
    perturb-the-future tests guard this. That contract is worth keeping in any module cut.

## Legacy modules and boundaries

The live path, in order. Each module is one group in the item list.

| Module | Legacy location | In | Out |
|---|---|---|---|
| A. Group inputs | `src/data/returns.py` | Prices of members, proxy, benchmark, risk-free | Aligned group returns |
| B. Residual model | `src/residuals/causal_residuals.py` | Aligned returns, fit date, config | Frozen model; residual return matrix |
| C. Spread construction | `src/residuals/spreads.py`, `pair_candidate_panel_creator.py`, `spread_primitives.py` | Residual returns of a pair | Weights, spread return, level |
| D. Candidates | `src/candidates/`, `src/simulator/candidate_*.py` | Residuals and weights per refit date | Diagnostics, selected and active candidates |
| E. Signal | `src/simulator/candidate_signals.py` | Frozen candidate, date | Z-score and readiness |
| F. Entry features | `src/analytics/spread_primitives.py`, `entry_feature_engine.py` | Level history at entry | Feature values (off in every checked config) |
| G. Rules, sizing, risk, orders | `src/simulator/traders/`, `sizing_engine.py`, `risk_manager.py`, `position_translator.py`, `execution.py` | Signal frame, positions, prices | Approved ticker deltas, fills, costs |
| H. Test assets | `tests/`, `fixtures/` | | |

Dependency order is A, B, C, D, E, then G. F is optional and can follow E or be dropped.

## Item list

### A. Group inputs

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 1 | Group return bundle | `src/data/returns.py:GroupReturnBundle`, `build_group_return_bundle` | Market data and a group in, aligned member, proxy and benchmark returns plus a raw risk-free yield out. | rewrite | Right shape, but `dropna="any"` lets one ticker's gap remove a date for the group, and it is bound to the legacy market data object. |
| 2 | Return computation | `src/data/returns.py:compute_returns` | Price matrix and method in, log or percent returns out. | take over | Pure and tiny. |
| 3 | Risk-free conversion | `src/residuals/causal_residuals.py:_to_daily_rf`, `_subtract_rf` | Annualized yield in percent and an index in, daily log rate and excess returns out. | take over | Pure and small; the unit handling is easy to get wrong. |

### B. Residual model

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 4 | Residual fit and apply | `src/residuals/causal_residuals.py:fit_causal_residual_model`, `apply_causal_residual_model`, `_wls_multi`, `FittedCausalResidualModel` | Group returns, fit date and config in, frozen two-stage WLS loadings out; apply maps any return slice to residuals. | take over | Pure core of the strategy, with a clean fit and apply split. |
| 5 | Decay weights | `src/residuals/causal_residuals.py:_make_sqrt_w` | Row count and half-life in, square-root weights out. | rewrite | Age is row position, not date distance, so a gap silently shifts weights (see legacy epic G). |
| 6 | Residual config and key | `src/residuals/causal_residuals.py:CausalResidualConfig`, `ResidualMode`, `AbsOrMult` | Mode and mode-specific fields in, validated config and a readable key out. | rewrite | Mode validation is good. Compatibility properties and regex key parsing are not; numbers should not be recovered from strings. |
| 7 | Residual PC removal | `src/residuals/causal_residuals.py` (`remove_residual_pcs`, `pc_components`) | Fit residuals in, leading components projected out. | discard | Documented as never used in production, and `reconstruction.py` rejects it as unverified. |
| 8 | Residual parameter files | `src/residuals/causal_residuals.py:save_residual_params`, `load_residual_params` | Fitted models to and from long-form parquet. | discard | Exists for the offline path; #10 decides what a run result stores. |
| 9 | As-of frozen residual lookup | `src/simulator/candidate_signals.py:_get_asof_residuals` | Group, residual key and as-of date in, full-history residual matrix out; raises if no model exists. | rewrite | Keep the rule (frozen model, loud failure), not the cache and its LRU bound. |

### C. Spread construction

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 10 | Spread identity | `src/residuals/spreads.py:spread_id`, `spread_members`, `generate_spread_ids` | Tickers in, canonical sorted id out, and back. | take over | Pure and well tested. |
| 11 | OLS hedge ratio | `src/residuals/spreads.py:ols_beta_no_intercept` | Two return series in, β out. | take over | Pure, hand-checked in tests. |
| 12 | PCA hedge ratio | `src/candidates/pair_candidate_panel_creator.py:_pca_spread_weights` | Residual returns of a pair in, weights with left = 1 and right negative out. | take over | Small and correct as written, but finding 3 says do not assume it as the default. |
| 13 | Hedge ratio dispatch | `src/candidates/pair_candidate_panel_creator.py:_compute_pair_weights` | Pair returns and a method in, weights by ticker out. | take over | Thin and clear; includes the unit hedge. |
| 14 | Spread level | `src/analytics/spread_primitives.py:compute_spread_level` | Residual matrix and weights in, spread return and cumulative level out. | take over | Single source for the level; fails loudly on a missing ticker. |
| 15 | Spread return builder | `src/residuals/spreads.py:build_spread_returns`, `SpreadConstructionResult` | Residual returns in, all pair spreads out. | discard | Only tests call it, and it cannot do PCA. |
| 16 | Relative weight helpers | `src/residuals/spreads.py:extract_relative_weights`, `add_relative_weights`, `_parse_weights_json` | Weight JSON in, ratios to the first leg out. | discard | Serve a JSON weights column that no longer exists. |

### D. Candidates

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 17 | Mean-reversion diagnostics | `src/candidates/pair_candidate_panel_creator.py:_fast_pair_diagnostics`, `src/simulator/candidate_signals.py:_compute_mr_diagnostics` | Spread level in, `kappa`, half-life, score and a failure reason out. | rewrite | Two copies with different gates. Half-life uses `ln2 / kappa`, not the exact AR(1) form; the gate is weak (finding 2); `mr_score` depends on spread scale. Failure reasons are worth keeping. |
| 18 | ADF diagnostic | `src/simulator/candidate_signals.py:_safe_adf`, `pair_candidate_panel_creator.py:_fast_pair_diagnostics` | Spread level in, p-value or None out. | discard | Reaches no decision, swallows exceptions, and is not a cointegration test (finding 1). A real test is new work. |
| 19 | Candidate scoring per refit date | `src/candidates/pair_candidate_panel_creator.py:_build_pair_candidate_rows_for_date` | Group returns, refit date and configs in, candidate and weight rows out. | rewrite | Good separation of hedge window and diagnostics window, buried in one loop of logging and row assembly. |
| 20 | Refit date walk | `src/utils/date_utils.py:make_ranking_dates`, `src/candidates/pair_candidate_panel_creator.py:resolve_asof_datetimes` | Dates, frequency and history floor in, refit dates out. | rewrite | Can return a resample label that is not a trading date (documented in `candidate_generation.py`). |
| 21 | Refit-date-only generation | `src/simulator/candidate_generation.py:generate_candidates` | Group returns and configs in, candidates, weights and fitted models out. | rewrite | Right shape for the walk, fitting only on refit dates, but it reaches into private functions. |
| 22 | Offline panel walk and batch | `src/candidates/pair_candidate_panel_creator.py:create_pair_candidate_panel`, `create_pair_candidates_for_date`, `src/candidates/panel_batch.py` | Configs in, persisted panels out. | discard | Legacy already planned to retire it (epic J); its founding reason no longer holds. |
| 23 | Candidate identity | `src/candidates/candidate_panel.py:make_candidate_hash`, `make_candidate_id` | Identity fields in, 16-hex id out. | rewrite | The hash omits the residual key, so two residual configs can collide. |
| 24 | Frozen candidate reference | `src/simulator/types.py:CandidateRef` | One immutable record of members, weights and as-of date. | take over | Small value object that carries the freeze contract. |
| 25 | Panel and weight files | `src/candidates/candidate_panel.py:save_candidate_panel_result`, `save_weights`, `finalize_candidate_panel`, `weights_lookup_from_df` | Candidate tables to and from parquet. | discard | Legacy artifact schema; #10 decides storage. Keep one lesson: weights must round-trip at full float precision. |
| 26 | Candidate selection | `src/candidates/candidate_selector.py:select_candidates`, `CandidateSelectionConfig` | Scored candidates and config in, selected subset and metadata out. | rewrite | The live path reduces to a validity and subtype filter; the rest is portfolio remnant or dead (finding 5). |
| 27 | Candidate filter wrapper | `src/simulator/candidate_filter.py:CandidateFilter` | Selected table and weights in, per-date references out. | discard | A layer over selection, with fan-out that exists only for multi-timescale runs. |
| 28 | Pair activation rule | `src/simulator/candidate_activation.py:_activate_pair_candidate` | New candidates and open positions in, active set out. | rewrite | The rule is needed: a newer candidate replaces an older one, unless a position still tracks the older one. Occupancy grain is inconsistent (legacy epic H). |
| 29 | Portfolio activation rule | `src/simulator/candidate_activation.py:_activate_portfolio_candidate` | One active candidate per group. | discard | Portfolio path has no generator. |

### E. Signal

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 30 | Z-score on the spread level | `src/simulator/candidate_signals.py:_finalize_batch_states`, `_compute_z_score`, `_ewm_mean_std_last`, `_rolling_mean_std_last`, `src/simulator/config.py:ZScoreConfig` | Level history in, z-score and readiness out. | rewrite | Keep one implementation of the single-lookback definition. Two paths exist today, and `_rolling_mean_std` has no caller. |
| 31 | Multi-lookback blending | `src/simulator/config.py:ZScoreConfig` (`weights`), `candidate_signals.py:_finalize_batch_states` | Several lookbacks in, one weighted z-score out. | discard | *Legacy claim:* blended z-scores show no improvement. |
| 32 | Multi-timescale machinery | `candidate_signals.py:build_candidate_analytics_states` post-pass, `ZScoreConfig.timescale_label`, `CandidateFilter.build_candidate_refs` fan-out | Several residual and z-score settings in one run. | discard | Guarded against in legacy, its occupancy is known defective, and separate runs are the simpler comparison. |
| 33 | Weight-based live diagnostics | `candidate_signals.py:compute_analytics_from_weights`, `src/simulator/simulator.py:_build_diagnostics_log_entries`, `_compute_weight_drift` | Realized or effective weights in, diagnostics rows out. | discard | Daily diagnostics are `off` in every checked config; this is research logging. |

### F. Entry features

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 34 | Area asymmetry feature | `src/analytics/spread_primitives.py:compute_x_area_asymmetry_ewm`, `compute_x_area_asymmetry_ewm_series` | Level array and half-life in, value in (-1, 1) out. | take over | Pure and tested. *Legacy claim:* the one validated entry feature. |
| 35 | Gain feature family | `spread_primitives.py:compute_bw_gain_stats`, `compute_bw_gain_ann_norm`, `compute_bw_gain_series`, `compute_fw_gain_series`, `_gain_stats_series_core`, `_weighted_gain_stats` | Level array in, six gain statistics out. | discard | *Legacy claim:* backward gain does not predict forward gain. The forward variant has no consumer in this repo. |
| 36 | Expanding percentile feature | `spread_primitives.py:_expanding_pct`, `compute_mean_ewm_pct`, `compute_mean_ewm_pct_series` | Level array in, causal rank in [-1, 1] out. | discard | No evidence of value, and it needs full history, which the code flags as unsolved under rolling windows. |
| 37 | Z-score delta | `spread_primitives.py:compute_delta_z_ewm` | Level array in, change in z-score out. | discard | Described as a gate, but no gate uses it in the trader. |
| 38 | Direction correction registry | `spread_primitives.py:SIGNED_FEATURE_NAMES`, `direction_correct` | Raw value and sign in, sign-corrected value out. | discard | The registry lists dozens of names with no implementation here. One multiplication does not need a mechanism. |
| 39 | Entry feature engine | `src/simulator/entry_feature_engine.py:EntryFeatureEngine` | Proposed entries in, features written into shared state out. | discard | Off in the checked configs, mutates shared state, swallows exceptions, and relies on sentinel parameters. |
| 40 | Interval score sizing | `src/simulator/sizing_engine.py:_compute_interval_multiplier`, `config.py:IntervalScoringConfig`, `FeatureIntervalSpec` | Features in, size multiplier out. | discard | *Legacy claim:* feature-weighted sizing degrades Sharpe at every tested multiplier. |

### G. Rules, sizing, risk, orders

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 41 | Pair z-score entry and exit | `src/simulator/traders/pair_spread_mean_reversion.py:PairSpreadMeanReversionTrader` (`_threshold_entries`, `_generate_closes`), `config.py:PairSpreadTraderConfig` | Signal frame and positions in, open and close proposals without size out. | rewrite | The rule and "direction only, no size" split are right; the DataFrame contract is tied to the legacy loop and #9 sets the interface. Keep the integer time stop. |
| 42 | String exit rules | `pair_spread_mean_reversion.py:_eval_exit_rule`, `_resolve_max_hold`, `_extract_rhl` | Expression strings in, boolean out via `eval`. | discard | `eval` on config strings, and a broken rule silently never fires. |
| 43 | Portfolio trader | `src/simulator/traders/portfolio_mean_reversion.py:PortfolioMeanReversionTrader` | Signal frame in, proposals out. | discard | Dormant, and its `exit_z` sign differs from the pair trader. Its stop ideas remain lookup material. |
| 44 | Open and close proposals | `src/simulator/actions.py:OpenCandidateAction`, `CloseCandidateAction` | Value objects from trader to sizing and execution. | rewrite | Keep the intent; the shape follows #9 and #7. |
| 45 | Scale, flip, substitute actions | `src/simulator/actions.py:ScaleCandidateAction`, `FlipCandidateAction`, `SubstituteCandidateAction` | Unused value objects. | discard | Nothing constructs them, and the simulator raises on them. |
| 46 | Base and volatility sizing | `src/simulator/sizing_engine.py:SizingEngine` (`size`, `_compute_median_roll_std`), `config.py:VolSizingConfig` | Proposals and spread volatility in, notional per trade out. | take over | Small and tested, once interval scoring is removed. |
| 47 | Portfolio limits | `src/simulator/risk_manager.py:RiskManager` | Sized proposals, positions and prices in, approved subset out. | rewrite | Gross, ticker and count caps are the right set. The ticker check ignores real leg weights (finding 8), and #7 sets where this sits. |
| 48 | Order translation | `src/simulator/position_translator.py:PositionTranslator` | Proposal, frozen weights and prices in, unit deltas per ticker out. | take over | Pure and validated. Finding 6 is about its meaning, not its arithmetic. |
| 49 | Commission formula | `src/simulator/execution.py:_compute_commission` | Shares and notional in, commission out. | take over | Pure, tested, and independent of any engine as a formula. |
| 50 | Borrow cost | `src/simulator/simulator.py:_accrue_borrow_costs` | Positions and an annual rate in, daily cost out. | rewrite | Charges only short spreads, on full gross value (finding 8). |
| 51 | Reconstruction views | `src/simulator/reconstruction.py`, `src/simulator/performance/daily_state_reconstruction.py` | Persisted artifacts in, level, z-score and daily state out. | discard | Replays the legacy loop and its artifacts. Golden runs of windtunnel serve this purpose. |

### H. Test assets

| # | Item | Legacy location | Boundary, inputs, outputs | Verdict | Reason |
|---|---|---|---|---|---|
| 52 | Synthetic universe generator | `tests/_synthetic.py:make_group_prices`, `make_umd`, `_ohlcv` | Seed and group sizes in, deterministic prices with OU pairs out. | rewrite | Good idea, but no asserted known answer and construction gaps (finding 4). |
| 53 | Test wiring helpers | `tests/_synthetic.py:build_sim_config`, `patched_universe`, `make_state`, `make_ref` | Legacy config and mocks. | discard | Tied to legacy objects. |
| 54 | Golden compare helper | `tests/_golden.py:assert_matches_golden` | Structure and a committed file in, tolerant diff out; rewritten only on request. | take over | Generic and fits the map's golden runs. Storage and update policy stay open. |
| 55 | Golden result files | `tests/golden/c1_main_run.json`, `c2_candidate_panels.json` | Pinned legacy outputs. | discard | Nothing has to match legacy output. |
| 56 | Causality and gap tests | `tests/test_asof_level_no_lookahead.py`, `test_candidate_arrival_invariant.py`, `test_gap_injection.py` | Perturb the future or punch a gap, then assert nothing before it changes. | rewrite | The best test pattern in the repo, but it must run through the real entry point of the new code. |
| 57 | Hand-computed unit tests | `tests/test_spreads.py`, `tests/test_spread_primitives.py`, `tests/test_execution_chain.py` (rounding, commission, translation cases) | Hand-checked expected values per block. | take over | Move with the blocks they cover, except the two pinned defects (finding 8). |
| 58 | Materials fixture | `fixtures/materials_v1/` | Pre-built panel, weights and residual parameters. | discard | Legacy schema on real data, and not bound to a windtunnel snapshot. |

## Not rated

Out of scope for #14, listed so the gap is visible: market data download and snapshots
(`src/data/market_snapshot.py`, `universe_loader.py`, `universe_config.py`,
`universe_marketdata.py`, `settled_bars.py`, `qc.py`), the simulation loop and factory
(`simulator.py`, `simulator_factory.py`), run persistence, performance reports and sweeps
(`simulation_persistence.py`, `performance/`, `sweep_*.py`). These belong to other
tickets on the map.

## Input for later tickets

- **#19 module cut.** Open questions this research raises: is the hedge estimated in
  return space or level space (finding 3); is a real cointegration test part of the
  selection module (findings 1, 2); does a position carry factor hedge legs (finding 6).
- **#5 causality.** Legacy decides and fills on one close (finding 7).
- **#7 risk placement, #9 Strategy interface.** Legacy order is propose, feature, size,
  approve, execute, with closes first. Sizing sits outside the trader.
- **#11 and #18 validation.** The first known-answer test should be recovery of hedge and
  half-life on synthetic pairs. On legacy this test would fail for the PCA hedge.
- **Map, cost model.** Borrow accrual needs a stated rule (finding 8).

## Term gaps

Concepts this list needs that `GLOSSARY.md` does not define. They are flagged for #20,
not proposed as entries here: activation of a candidate, candidate selection, sizing,
portfolio limits, entry feature, refit date as its own term, and the legacy "sleeve" idea
(one combination of residual, hedge and z-score settings).

## Could not determine

- **Which legacy commit was read.** Git must not run against the repo, so it is unconfirmed
  that the checkout equals the `legacy-freeze` tag.
- **Behaviour on real data.** Nothing was executed, so the share of valid candidates in the
  materials fixture and the effect of finding 3 on real equities are unknown.
- **The README's research claims.** Verdicts 31, 34, 35 and 40 rest on them; the supporting
  analysis code is not in the repo.
- **Notebook callers.** `notebooks/` was not searched, so "no caller" means none in `src/`,
  `tests/`, `scripts/`, `run_me.py` or `config/`.
- **`found.md`,** cited by several legacy docs, is not under `docs/`.
- **Simulation scope.** It skips the residual step and uses the generator's parameters, so
  it supports findings 2 and 3 as mechanisms, not as measured legacy results.
