# 0007. Validation approach

## Status

Proposed

Date: 2026-11-14

Amended: 2026-11-15 ([#17](https://github.com/alphachain-trading/windtunnel/issues/17)):
Stage 1 is cut into epic [#51](https://github.com/alphachain-trading/windtunnel/issues/51); the Scripted strategy is Stage 1's trivial
strategy ([#53](https://github.com/alphachain-trading/windtunnel/issues/53)), and the concrete tolerance values are decided in
[#67](https://github.com/alphachain-trading/windtunnel/issues/67).

Amended: 2026-11-21 ([#63](https://github.com/alphachain-trading/windtunnel/issues/63)):
test components are covered by the code identity instead of strict mode; the golden
run's test side may be not reproducible without an option.

Amended: 2026-11-23 ([#66](https://github.com/alphachain-trading/windtunnel/issues/66)):
the probe strategy derives its leg weights and strength from a digest of every visible
value instead of sums and counts, and opens its intent before updating it.

Amended: 2026-11-24 ([#67](https://github.com/alphachain-trading/windtunnel/issues/67)):
the tolerance values are fixed; the reference lies in `reference/`; the golden snapshot's
snapshot request is versioned; the first reference, the expectations of update reasons 1, 3
and 4, the scope of reason 4 and the snapshot rebuild are stated.

Amended: 2026-11-29 ([#163](https://github.com/alphachain-trading/windtunnel/issues/163)):
a known answer for a statistical estimate may run on seeded random paths, with a
tolerance derived by a Monte Carlo over seeds.

Amended: 2026-11-29 ([#176](https://github.com/alphachain-trading/windtunnel/issues/176)):
update reason 3 also covers a new artifact kind.

Amended: 2026-11-30 (#166):
golden runs are named and meet one scope rule; integer, decimal and string columns
compare exactly, except numbers inside a JSON `strategy_reference`, which compare with
the float tolerance; the hash-seed test runs each golden run config; golden runs beyond
Stage 1 are no longer open.

Amended: 2026-12-01 ([#213](https://github.com/alphachain-trading/windtunnel/issues/213)):
update reason 5 also covers a component's parameters restated in a new form with the same
behaviour.

Amended: 2026-12-02 ([#220](https://github.com/alphachain-trading/windtunnel/issues/220)):
the trace equivalence test is a repeat run; golden runs hold no trace records.

Amended: 2026-12-13 ([#307](https://github.com/alphachain-trading/windtunnel/issues/307)):
the expectations of update reasons 3 and 5 name the check that no matched provenance
field differs, which the regeneration script enforces since #305.

Amended: 2026-12-21 ([#408](https://github.com/alphachain-trading/windtunnel/issues/408)):
the event perturbation changes splits after t by a compensating pair, so the cumulative
split factor up to t is unchanged.

## Context

windtunnel has no oracle: nothing has to match statarb_sim, and no external engine is
the reference ([map #3](https://github.com/alphachain-trading/windtunnel/issues/3)).
The map's standing rule names three kinds of evidence: synthetic data with known
answers, small hand-verifiable cases, and golden runs of windtunnel itself as regression
protection. [#11](https://github.com/alphachain-trading/windtunnel/issues/11) decides
what they are for Stage 1, including the causality contract test through the real entry
point.

Earlier tickets left binding inputs:

- [#8](https://github.com/alphachain-trading/windtunnel/issues/8),
  [ADR 0004](0004-run-config-and-provenance.md): `IbkrFixed` is checked against IBKR's
  published Fixed examples; a test runs one golden run in two subprocesses with
  different `PYTHONHASHSEED` values; results are bit-identical only on a platform
  matching the provenance, elsewhere within tolerance.
- [#9](https://github.com/alphachain-trading/windtunnel/issues/9),
  [ADR 0005](0005-strategy-interface.md), [ADR 0003](0003-decision-pipeline.md): two
  required hand-checked pipeline tests; causality by construction, guarded by the
  contract test of [ADR 0001](0001-causality-contract.md) through Run; three reference
  strategies as interface test cases; the trace equivalence test belongs to
  [#41](https://github.com/alphachain-trading/windtunnel/issues/41).
- [#10](https://github.com/alphachain-trading/windtunnel/issues/10),
  [ADR 0006](0006-run-result-contract.md): golden runs compare the fingerprint (identity
  excluded) and use the per-table digests to name a difference; a
  `result_schema_version` bump regenerates them; unreproducible runs never serve as
  references; a golden test over artifact values guards the artifact versions.
- [ADR 0002](0002-snapshot.md): a snapshot a golden run references is committed under
  `tests/fixtures/snapshots/<snapshot-id>/`; tests otherwise build synthetic snapshots
  into a temporary store.

Considered from statarb_sim: its synthetic generator stays rated a weak test helper
([#14](https://github.com/alphachain-trading/windtunnel/issues/14)); its golden helper
(`tests/_golden.py`) contributes only the idea of a capped, path-wise difference list,
while its `UPDATE_GOLDEN=1` switch is rejected; its perturb-the-future test
(`test_asof_level_no_lookahead.py`) confirms the mechanism at component level, which the
contract test through Run supersedes. No code is taken.

Terms are used as defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

### Kinds of evidence and test level

We will validate Stage 1 with four kinds of tests: known-answer runs on synthetic
paths, hand-verifiable cases, one golden run, and the causality contract test. Pure
formulas (`IbkrFixed`, `FlatBorrow`) are tested on the component directly; everything
else runs through Run, the real entry point (CONTRIBUTING.md), and asserts on the
stored run result and its artifacts. Accounting invariants are checked by Run before
writing (ADR 0006); there is no property-based testing in Stage 1.

### Test components

Two test-only strategies make runs controllable:

- **Scripted strategy**: emits intents (`open`, `update`, `close`, legs, strength) from
  a per-session schedule in its parameters and ignores its data view. It drives the
  known-answer runs, the hand-verifiable cases through Run and a golden run.
- **Probe strategy**: its intents depend on every value in its data view, so a leak
  changes a decision (see the causality contract test).

Both live in `tests/components/`, named by import path in run configs; they are
local code, covered by the code identity (ADR 0004). So that a later
move is a pure file move:

- test components have no runtime dependency on pytest, and none on test cases or
  fixtures in `tests/`;
- they move to `src/windtunnel/testing/` before the first pip-installable release, or as
  soon as component code lives in another repository, whichever comes first.

### Known-answer runs on synthetic paths

Deterministic, hand-shaped price paths are built as synthetic snapshots. Each runs
through Run with the scripted strategy holding one long and one short leg, under each of
the three fill conventions, with commission, borrow and slippage at 0, so the expected
total net PnL is a closed-form expression in the test, one per convention. Bars are
built with open_t ≠ close_{t−1}, so the conventions give different answers.

- constant: total net PnL 0;
- linear trend with a fixed overnight gap: one formula per convention;
- step: a jump between close t and open t+1 exactly at a decision session, separating
  (0, close) from the offset-1 conventions;
- split: the result equals that of the split-free twin path, and nothing is booked
  (`split_adjusted`, ADR 0002);
- dividend: ±q·d on the long and the short leg at the ex-session.

One further case runs the linear path with all three cost components non-zero. Seeded
random paths are used for smoke and determinism tests and for known answers of
statistical estimates, never for known answers with a closed-form expected value. A
known answer of a statistical estimate (e.g. a fitted hedge ratio) runs on a fixed seed;
its tolerance is derived by a Monte Carlo over seeds of the same generator, with the
script in the issue or PR that adds the test.

### Hand-verifiable cases

Each case carries a table of derived expected values in the test.

- On the component: the `IbkrFixed` examples of ADR 0004 (brokerage only, regulatory
  fees 0), leaving room for fixtures from real IBKR statements; `FlatBorrow` charged in
  arrears across a weekend gap.
- Through Run: the two required tests of ADR 0003 (opposite intents on one instrument in
  one decision; an `update` that changes leg ratios and is scaled by the Risk manager);
  one split event and one reverse split event, with `IbkrFixed` charging its per-share
  lines on q ÷ F before each and on q after the last; one dividend event; an order that
  expires because the price at its fill slot is missing, with the allocation outcome and
  the feedback; a stale mark; the pro-rata commission split by the largest-remainder
  method (ADR 0003, ADR 0006); a (0, close) fill booked in the next step with cash
  identical to booking it immediately (ADR 0001).

### Causality contract test

**Mechanism.** A baseline run; then, for a cut point t, the test copies the snapshot,
perturbs all data after t, writes the copy through the snapshot writer (so it gets its
own snapshot ID), reruns the same run config on it and compares. The assertion is the
one of ADR 0001: every result-table row keyed by a session at or before t, every order
from a decision at or before t (instrument, quantity, fill slot), and every fill whose
fill slot is at or before close t are identical. Fills, prices and outcomes at fill
slots after close t may differ, including the fill of decision t under (1, open) and
(1, close).

**Perturbations**, each aimed at a leak class:

- every bar field after t is scaled by a factor that varies per instrument and session
  (off-by-one slicing);
- the amounts of dividend events with `available_at` after t are changed, and one such
  event is added; one split with `available_at` after t has its ratio multiplied by
  k ≠ 1, and a split with ratio 1/k is added at a later ex-session (an event filter keyed
  on `session` instead of `available_at`). The compensating pair leaves the cumulative
  split factor F (ADR 0001) unchanged at every session up to t, so the adjusted and the
  actual history up to t stay unchanged, as they do for a real later split; changing one
  ratio alone would change the commission charged at or before t.
- some bars after t are set missing, with the calendar unchanged (leaks through
  missing-data handling).

The calendar is not changed, because that would move fill slots. A leak through
`view.sessions` is caught by the probe strategy instead.

**Probe strategy.** It opens one fixed intent of two or three instruments at its first
decision and emits an `update` on it every later session. Its leg weights and its
strength are functions of a digest of every visible value (bar fields with missing
values, events, instrument attributes, `view.sessions`). A leak therefore reaches
targets, orders and fills, not only
`audit_records.strength`. It trades every session, so every fill slot is exercised. On
every call it also asserts that `view.sessions[-1]` is the decision session and that
every visible event has `available_at` at or before the cutoff; a violation raises and
fails the run.

**Sensitivity survives rounding.** Leg quantities are rounded toward zero to whole
units, and strength and weights are stored as `float64` (ADR 0006), so a leak of a
single future value could vanish: absorbed in a large floating-point sum or lost in the
rounding of a quantity. Perturbation factors and the probe's formula are chosen so that
a change of any single visible value changes the stored strength and at least one whole
unit of a leg quantity, e.g. weights derived from a digest of every visible value, which
reacts to each value individually, not only to their sum.

**Fill conventions.** The test is parametrized over (0, close), (1, open) and
(1, close). One rule covers all three, but their code paths differ, e.g. the (0, close)
fill booked in the next step.

**Cut points.** In Stage 1 the test runs every t while its runtime stays small. When it
does not, it switches to a selection: the first and last session, the refit boundaries
and a few seeded random t. The switch is a test change, not an amendment of this ADR.

**Why this suffices, and its limit.** Components receive only the data view, never the
snapshot (ADR 0001, by construction), so a leak can come only from a wrongly cut view or
from bypassing the view. The probe strategy makes the view's correctness observable;
bypassing it is excluded by construction, not by this test. No test is airtight: the
perturbations cover the leak classes named above, and a leak that leaves every
perturbed value without effect on the probe's decisions would pass.

**Obligation.** Every new backend, and every component that receives data of its own
(e.g. a future Risk manager or Portfolio construction model with data access), passes
the same causality contract test through Run.

### Trace equivalence

A run's result does not depend on its trace selection. The guard is the repeat run
([ADR 0006](/docs/adr/0006-run-result-contract.md)): a test runs a run config without a
trace selection, then repeats it under `verify` with every trace kind its components
declare, and expects `reproduced`; and the reverse order. Components do not see the
selection ([ADR 0005](/docs/adr/0005-strategy-interface.md), Trace), so the test guards
the framework's side.

### Golden run

**What it is.** A golden run is a test in the pytest suite. It is not a gate on research
runs: runs never check or trigger it and are never aborted by it. Research runs rely on
provenance and the repeat-run fingerprint check (ADR 0004, ADR 0006).

**Scope.** Each golden run has a name and its own directory (Storage). It runs a small
committed synthetic snapshot with fill convention (1, open), PassThrough and all cost
components non-zero. Its schedule makes every result table and every artifact kind
non-empty, so every digest guards something, and places each behaviour the golden run
guards at a session its scenario tests assert. Where a decision depends on an estimate,
the schedule places a threshold so that a plausible wrong estimate moves a decision
session, not only a recorded value. Every threshold decision and every rounding to whole
shares keeps a margin far beyond the float tolerance, so that a platform difference
cannot move it.

**Two sides.** The stored reference must be generated from a reproducible run
(`reproducible: true`). The test side may be not reproducible (changed or untracked code
during development); it is only compared and never becomes a reference.
"Unreproducible runs never serve as references" (ADR 0004, ADR 0006) applies to the
reference side only.

**Storage.** `tests/fixtures/golden/<name>/` holds the source `run_config.toml` and, as
`reference/`, the reference run result directory exactly as Persistence wrote it:
`manifest.json` with the fingerprint and per-table digests, `run_config.json`,
`provenance.json`, `run_metadata.json`, `tables/` and `artifacts/`; golden runs run with
an empty trace selection, so it holds no trace records. There is no second format. The
provenance is needed to choose the comparison mode. The snapshot is committed under
`tests/fixtures/snapshots/<snapshot-id>/` (ADR 0002); each golden run's snapshot request
is versioned in `scripts/golden_snapshot.py` under its name.

**Comparison.** The test decides the mode from the provenance fields OS, libc, CPU
architecture and model, Python build and installed distributions; the code identity and
the retrieval metadata are not part of the match.

- Matching platform: the fingerprints must be equal; on a mismatch the per-table digests
  name the differing tables. The artifacts are compared exactly.
- Other platform: a table-wise comparison of result tables and artifacts. Keys, row
  sets, integer, decimal and string columns and enumerations stay exact, except numbers
  inside a `strategy_reference` that is JSON on both sides; tolerance applies only to
  float columns and to those numbers, and is kept tight. The test reports which
  provenance fields differ and the maximum deviation per table and column, and lists the
  first differing cells with actual against expected. Float columns compare with
  `math.isclose(rel_tol=1e-12, abs_tol=1e-12)`. Float arithmetic reaches an integer or
  decimal column only through a rounding to whole shares or a threshold decision, so a
  difference there is a changed share or decision, never a deviation within a tolerance.

**Hash-seed independence.** The test of ADR 0004 runs each golden run config in two
subprocesses with different `PYTHONHASHSEED` values and compares their fingerprints with
each other.

**Update policy.** The reference is regenerated only for one of these reasons:

1. a bump of `result_schema_version`, `config_schema_version` or
   `snapshot_schema_version`;
2. an intended behaviour change in a result-affecting component or step;
3. a new artifact kind or an artifact kind's version bump: only the artifacts change, the
   fingerprint must be unchanged;
4. a change of the reference platform's environment (any provenance field the comparison
   matches, e.g. Python, distributions, libc or the machine) whose run passes the tolerance
   comparison against the old reference, so that the bit-exact mode stays the normal mode;
5. a component referenced by the golden run config is moved or renamed, or its parameters
   are restated in a new form with the same behaviour: the fingerprint must be unchanged,
   only the stored config and identity are replaced.

An unexplained difference, or a refactor that changes numbers, is not a reason; it is a
bug to find. Regeneration runs only through a script (`scripts/regenerate_golden.py`)
started by a human. The script refuses a dirty tree and a run that is not reproducible,
takes the reason, enforces the reason's expectation and prints the comparison report
against the old reference. The expectations are: for 1, at least one of the three schema
versions differs from the old reference; for 3, no matched provenance field differs, the
fingerprint is unchanged, at least one artifact kind is new or its version differs, no
kind is removed, and the kinds whose version did not change have equal rows;
for 4, at least one matched provenance field differs and the tolerance comparison
passes; for 5, no matched provenance field differs, and the fingerprint and the
artifacts are unchanged; 2 has none. When
`snapshot_schema_version` differs, the script rebuilds the snapshot from its snapshot
request and writes the new snapshot ID into `run_config.toml`. The PR states the reason
and contains that report.

The first reference is created by the same script with `--initial`, allowed only when no
reference exists. This is an addition to the five reasons, not a sixth one; the PR states
it.

### Where test obligations land

This ADR holds the approach and the policies. The concrete list of required tests,
mapped to Stage 1 work, is a constraint on #17, which creates the Stage 1 issues. The
required tests of ADR 0003 and ADR 0004 are referenced there, not restated.

## Consequences

- Correctness rests on evidence that needs no external reference: closed-form answers,
  hand-derived tables, a self-referential golden run and a structural causality test.
- The causality contract test can now pass on a correct engine under every fill
  convention; ADR 0001 is amended in place for that.
- Two test components exist from Stage 1 on; the Scripted strategy is Stage 1's trivial
  strategy ([#53](https://github.com/alphachain-trading/windtunnel/issues/53)).
- A golden run regeneration is a reviewed, reasoned change with a report, never a side
  effect of running tests.
- Moving the test components into the package before a public release changes the
  golden run config; update reason 5 covers it.
- Constraints:
  - Stage 1 issues: the test list, the test components with their two constraints, the
    regeneration script and the concrete tolerance values are mapped to issues in epic
    [#51](https://github.com/alphachain-trading/windtunnel/issues/51).
  - [#16](https://github.com/alphachain-trading/windtunnel/issues/16) and every later
    backend: pass the causality contract test through Run.
- Rules out: golden runs as gates on research runs, regeneration by an environment
  switch or from a dirty tree, a reference from an unreproducible run, property-based
  testing in Stage 1, calendar perturbation in the causality test.
