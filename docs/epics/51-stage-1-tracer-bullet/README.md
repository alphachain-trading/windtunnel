# Stage 1: tracer bullet

Epic: [#51](https://github.com/alphachain-trading/windtunnel/issues/51). Cut decided in
[#17](https://github.com/alphachain-trading/windtunnel/issues/17). Status lives on
GitHub; this brief holds the cut, its order, the mapping of every obligation to one
issue and the decisions behind it. ADR content is linked, not copied.

## Goal

The Stage 1 tracer bullet of [map #3](https://github.com/alphachain-trading/windtunnel/issues/3):
frozen snapshot → Engine → Scripted strategy → stored run result. A walking skeleton runs
end to end first; every later issue widens exactly one aspect and is tested through Run
([ADR 0007](../../adr/0007-validation-approach.md)).

## Cut

| Issue | Widens |
|---|---|
| [#52 Snapshot writer and reader](https://github.com/alphachain-trading/windtunnel/issues/52) | the input: synthetic source, writer with its guards, reader |
| [#53 Walking skeleton](https://github.com/alphachain-trading/windtunnel/issues/53) | first end-to-end run under (1, open), zero costs, `never` refit |
| [#54 Run preconditions](https://github.com/alphachain-trading/windtunnel/issues/54) | Run's checks before the first step |
| [#55 Fill conventions, expiry and session step order](https://github.com/alphachain-trading/windtunnel/issues/55) | all three fill conventions, expiry, stale mark |
| [#56 Refit schedule](https://github.com/alphachain-trading/windtunnel/issues/56) | refit rules and the `refit` call |
| [#57 Cost components](https://github.com/alphachain-trading/windtunnel/issues/57) | commission, borrow, slippage |
| [#58 Corporate actions](https://github.com/alphachain-trading/windtunnel/issues/58) | dividends, splits, events in the data view |
| [#59 Intent lifecycle and Risk manager paths](https://github.com/alphachain-trading/windtunnel/issues/59) | `update`, `close`, statuses, scaling and veto, audit trail |
| [#60 Intent book and feedback](https://github.com/alphachain-trading/windtunnel/issues/60) | what the strategy sees of its intents |
| [#61 Internal crosses and commission split](https://github.com/alphachain-trading/windtunnel/issues/61) | crossed allocations, pro-rata commission |
| [#62 Run config file and run config ID](https://github.com/alphachain-trading/windtunnel/issues/62) | TOML, full validation, canonical form |
| [#63 Provenance, run ID and reproducibility flag](https://github.com/alphachain-trading/windtunnel/issues/63) | provenance, run ID, reproducibility flag |
| [#64 Fingerprint and repeat runs](https://github.com/alphachain-trading/windtunnel/issues/64) | fingerprint, repeat-run check, quarantine |
| [#65 Artifacts, per_intent_pnl v1 and versioning](https://github.com/alphachain-trading/windtunnel/issues/65) | artifact versioning, `per_intent_pnl` |
| [#66 Causality contract test](https://github.com/alphachain-trading/windtunnel/issues/66) | Probe strategy, contract test |
| [#67 Golden run](https://github.com/alphachain-trading/windtunnel/issues/67) | golden run, regeneration script, tolerances |
| [#68 yfinance importer](https://github.com/alphachain-trading/windtunnel/issues/68) | a real source through the writer |

## Order

The order is given by the native blocked-by relations between the sub-issues of
[#51](https://github.com/alphachain-trading/windtunnel/issues/51); GitHub is authoritative. One rationale is not
visible there: [#62](https://github.com/alphachain-trading/windtunnel/issues/62) waits for
[#56](https://github.com/alphachain-trading/windtunnel/issues/56) and
[#57](https://github.com/alphachain-trading/windtunnel/issues/57), so that the run config model is not
changed in parallel and the TOML loader validates the complete run config.

## Decisions of #17

- **Vertical cut.** Walking skeleton first (#53); each later issue widens one aspect and
  is tested through Run. #52 produces only the skeleton's input, so the vertical property
  holds. #53 is one PR with stacked commits per layer. Anything an issue does not
  implement fails the run explicitly.
- **Skeleton scope.** Fill convention (1, open); `refit_schedule` only `never` (#56 adds
  the other rules); no cost fields in the run config until #57; the run config as a
  Python object until #62; Run preconditions in #54.
- **Type location.** The run config and run result types live in `windtunnel.kernel`
  ([ADR 0008](../../adr/0008-architecture.md), amended). The kernel's exception for
  pure, I/O-free canonical-form and construction functions covers exactly two: the run
  config's canonical form and float → price.
- **Float/Decimal boundary and rounding.** Recorded in
  [ADR 0006](../../adr/0006-run-result-contract.md) (amended, section Result tables);
  ADR 0003 and ADR 0004 point to it.
- **Python signatures** are fixed in code by #53, constrained by the ADR 0008 obligations
  checklist; no signature ADR up front (decision comment on #17).
- **Tolerance values** for the cross-platform golden comparison are decided in #67.
- **Module structure** below the top-level packages: only what the import-linter
  contracts of #49 need; the rest emerges in the code issues.
- **Result tables** land with the issue that produces their data; #64 adds only the
  fingerprint, the repeat-run check, quarantine and the remaining JSON files.
- **Test components.** Scripted strategy (#53), Scripted risk manager (#59), Probe strategy
  (#66), all in `tests/components/`, guarded by an import-linter contract (#53). The
  Scripted strategy may carry expectations (refit sessions, feedback, intent book) and
  raises with expected and actual values on a mismatch (#56, #60).
- **Refit rules** are tested directly on the public pure function in `windtunnel.engine`
  (holiday week, month end, ISO year change, ISO week 53) plus one Run test.
- **Risk manager guard.** The pipeline fails fast when a Risk manager scales or vetoes a
  `close` or a reducing `update` (#59).
- **yfinance** is an optional extra; #68 runs no run on a real snapshot.
- **Reference strategies.** Nothing in the cut is pair-specific: EqualSize, netting and
  feedback serve one leg (MA crossover), a basket `update` (momentum) and spreads
  (StatArb). #59 tests an `update` that adds and drops legs, the core case of momentum.

## Mapping: every obligation to exactly one issue

Two ADR 0008 checklist items are split into halves a and b, each mapped once.

### Test obligations of #11 (comment on [#17](https://github.com/alphachain-trading/windtunnel/issues/17))

| Obligation | Issue |
|---|---|
| 1 Scripted strategy; test-component constraints | #53 |
| 1 Probe strategy | #66 |
| 1 Scripted risk manager (added in #17) | #59 |
| 2 Known-answer runs constant, linear with gap, step; long and short leg; three conventions | #55 |
| 2 Known-answer runs split, dividend | #58 |
| 2 Linear run with all costs non-zero | #57 |
| 3 `IbkrFixed` examples; `FlatBorrow` over a weekend (on the component) | #57 |
| 3 ADR 0003 required test 1 (opposite intents) | #61 |
| 3 ADR 0003 required test 2 (scaled ratio-changing `update`) | #59 |
| 3 Split and dividend cases | #58 |
| 3 Expiry on a missing fill-slot price with allocation outcome and feedback | #60 |
| 3 Stale mark; (0, close) booking in the next step | #55 |
| 3 Pro-rata commission split | #61 |
| Risk manager guard on `close` and reducing `update` (added in #17) | #59 |
| `update` that adds and drops legs (added in #17) | #59 |
| 4 Causality contract test | #66 |
| 5 Golden run and `scripts/regenerate_golden.py` | #67 |
| 6 `PYTHONHASHSEED` test | #67 |
| 7 Tolerance values | #67 |

### Constraints of #7, #8, #9, #10 and #16 (comments on #17)

| Constraint | Issue |
|---|---|
| #7 Portfolio construction and Risk manager interfaces, EqualSize, PassThrough | #53 |
| #7 Netting into allocations and orders (market) | #53 |
| #7 Internal crosses at the reference price, pro-rata commission shares | #61 |
| #7 Blotter, Order management | #53 |
| #7 Audit trail | #59 |
| #7 One reference-price function | #53 |
| #7 `Decimal` accounting | #53 |
| #7 Float/Decimal boundary | decided in #17 (ADR 0006) |
| #8 TOML loader, validation, canonical JSON, run config ID, one strategy, `USD` | #62 |
| #8 `IbkrFixed`, `FlatBorrow`, `FixedBpsSlippage` | #57 |
| #8 Provenance, run ID, strict mode, `allow_unreproducible`, no lockfile | #63 (strict mode and `allow_unreproducible` superseded on #63) |
| #8 Reproducibility check on a repeat run ID | #64 |
| #9 Strategy protocol `decide`, `price_basis` and `min_history` declared | #53 |
| #9 `refit` | #56 |
| #9 Checks of `price_basis` and `min_history` | #54 |
| #9 Fail-fast validation of intents | #59 |
| #9 Data view core (read-only arrays, fixed cutoff) | #53 |
| #9 NaN for missing bars | #55 |
| #9 Events and attributes in the data view | #58 |
| #9 Lifecycle, statuses, target scaling, no-op trace sink | #59 |
| #9 Intent book and feedback | #60 |
| #10 (1) Quantize before booking, Persistence rejects off-scale | #53 |
| #10 (2) Run calls Analysis on the stored run result | #53 |
| #10 (3) Ledger, blotter | #53 |
| #10 (3) `mark_stale` | #55 |
| #10 (3) Cost lines | #57 |
| #10 (3) Dividend lines | #58 |
| #10 (3) Audit trail tables (market) | #59 |
| #10 (3) Crossed allocations | #61 |
| #10 (3) Manifest with fingerprint, `run_metadata.json` | #64 |
| #10 (3) `performance_metrics` v1: total net PnL from the stored run result | #53 |
| #10 (3) `performance_metrics` v1 written as an artifact | #65 |
| #10 (3) `per_intent_pnl` v1 | #65 |
| #10 (4) Atomic write, no result on failure | #53 |
| #10 (4) Quarantine on a fingerprint mismatch | #64 |
| #16 Shared functions: data view construction, reference price, reference session loop | #53 |
| #16 Shared function: refit-schedule evaluation | #56 |
| #16 Blocked-by relation to #49 | #52 (the first code issue) |
| #16 Python signatures | #53 (decision comment on #17) |
| #16 Module structure; type location | decided in #17 |
| ADR 0002 yfinance importer | #68 |
| ADR 0006 Artifact versioning and stale rule | #65 |

### ADR 0008 Engine and backend obligations ([checklist](../../adr/0008-architecture.md#engine-and-backend-obligations))

| Obligation | Issue |
|---|---|
| Step order of ADR 0001 | #55 |
| Declare fill conventions; Run fails on an unsupported one | #54 |
| a Data view through the shared function | #53 |
| b Refit schedule through the shared function | #56 |
| Decision pipeline at decision time, orders with order IDs, no intents | #53 |
| Fill price before slippage = reference price | #53 |
| Slippage applied, always adverse | #57 |
| Fill only at the fill slot, otherwise expiry with reason | #55 |
| No own rejections; backend commission zero | #53 |
| One complete fill per order | #53 |
| a Fills and expiries by order ID in step 1 | #55 |
| b Buffered into the next decision's feedback | #60 |
| Named by `backend`; randomness only from `seed` | #53 |
| A repeat run gives the same fingerprint | #64 |
| No backend types in the run result | #53 |
| Causality contract test through Run | #66 |

## Out of scope

Partial fills ([#42](https://github.com/alphachain-trading/windtunnel/issues/42)), exits
by the Risk manager or Engine ([#38](https://github.com/alphachain-trading/windtunnel/issues/38)),
serializable state ([#39](https://github.com/alphachain-trading/windtunnel/issues/39)),
halts vs delistings ([#40](https://github.com/alphachain-trading/windtunnel/issues/40)),
trace storage ([#41](https://github.com/alphachain-trading/windtunnel/issues/41)), the
import-linter contracts and CI themselves
([#49](https://github.com/alphachain-trading/windtunnel/issues/49)), Stage 2 and Stage 3.
