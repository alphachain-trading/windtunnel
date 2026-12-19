# 0006. Run-result contract

## Status

Proposed

Date: 2026-11-13

Amended: 2026-11-15 ([#17](https://github.com/alphachain-trading/windtunnel/issues/17)):
the float/Decimal boundary and the rounding of prices, fill prices and cash amounts are
decided.

Amended: 2026-11-16 ([#53](https://github.com/alphachain-trading/windtunnel/issues/53)):
the decimal columns have precision 38.

Amended: 2026-11-21 ([#63](https://github.com/alphachain-trading/windtunnel/issues/63)):
`reproducible` means retrievable (ADR 0004); run IDs differ across code changes, not
across commits.

Amended: 2026-11-21 ([#64](https://github.com/alphachain-trading/windtunnel/issues/64)):
run metadata adds the OS kernel release; started at has one format; the canonical
encoding names every column type and refuses duplicate keys; the run option
`on_existing_run` decides repeat runs; a mismatch goes to
`<base>/.mismatch/<run ID>-<started at>/`; no copy of the run log enters the run
directory.

Amended: 2026-11-21 ([#78](https://github.com/alphachain-trading/windtunnel/issues/78)):
`intent_id` is the strategy's string, as in ADR 0005, not an `int64`.

Amended: 2026-11-21 ([#59](https://github.com/alphachain-trading/windtunnel/issues/59)): audit-row rules;
adding `audit_records`, `audit_legs` and `allocations` bumps `result_schema_version` to 3.

Amended: 2026-11-22 ([#60](https://github.com/alphachain-trading/windtunnel/issues/60)): per-intent PnL uses the intent
book's arithmetic.

Amended: 2026-11-22 ([#61](https://github.com/alphachain-trading/windtunnel/issues/61)):
fee lines are split by the largest-remainder method instead of half-even with the last
allocation taking the difference, which could give a negative share.

Amended: 2026-11-22 ([#65](https://github.com/alphachain-trading/windtunnel/issues/65)):
the files and manifest of an artifact version; the formats of `per_intent_pnl` v1 and
`performance_metrics` v1; a stale artifact is refused, never regenerated, and no version
is deleted; a missing current version is written; an existing version is reused only if
its manifest and values equal the recomputed ones.

Amended: 2026-11-22 ([#65](https://github.com/alphachain-trading/windtunnel/issues/65), retro):
"Primary and derived data" calls derived data recomputable, not regenerable; no behaviour
change.

Amended: 2026-11-29 ([#176](https://github.com/alphachain-trading/windtunnel/issues/176)):
artifact tables may hold `date32` sessions and a ratio at scale 12; the format of
`equity_curve` v1.

Amended: 2026-11-29 ([#177](https://github.com/alphachain-trading/windtunnel/issues/177)):
reports are derived views under `<run dir>/reports/`, not artifacts.

Amended: 2026-12-02 ([#220](https://github.com/alphachain-trading/windtunnel/issues/220)):
trace records are stored next to the run result, outside the result tables and the
fingerprint; `audit_records` gains `exit_reason`; `result_schema_version` 5.

Amended: 2026-12-19 ([#188](https://github.com/alphachain-trading/windtunnel/issues/188)):
the format of `trades` v1; the trade list attributes borrow and dividends to intents,
per-intent PnL still does not; artifact tables may hold `bool`; Run passes Analysis the
last session's marks and the period's cash dividends from the snapshot for the trade list.

## Context

[#10](https://github.com/alphachain-trading/windtunnel/issues/10) asks what a run result
contains. It is the boundary between execution, persistence, artifacts and analysis.
Earlier tickets left constraints on it:

- [#4](https://github.com/alphachain-trading/windtunnel/issues/4): commission and borrow
  arrive as separate cost lines; run metadata belongs to the run result and is written by
  Run; the run result has the same content whichever backend produced it and holds no
  backend types; Analysis reads stored run results only; Persistence writes to a location
  derived from the run's identity. Per-candidate PnL is not part of Portfolio accounting.
- [#6](https://github.com/alphachain-trading/windtunnel/issues/6),
  [ADR 0002](0002-snapshot.md): dividend bookings are their own line.
- [#7](https://github.com/alphachain-trading/windtunnel/issues/7),
  [ADR 0003](0003-decision-pipeline.md): the run result holds the blotter and the audit
  trail in normal mode, names the Portfolio construction and Risk manager that ran with
  their parameters, and keeps monetary amounts as `Decimal`.
- [#8](https://github.com/alphachain-trading/windtunnel/issues/8),
  [ADR 0004](0004-run-config-and-provenance.md): the run result stores the canonical run
  config, its ID, the provenance, the run ID and started-at; Persistence never overwrites;
  runs that are not reproducible are flagged; fee lines and borrow are separate
  cost lines; open positions are reported at the final mark because nothing is
  liquidated.
- [#9](https://github.com/alphachain-trading/windtunnel/issues/9),
  [ADR 0005](0005-strategy-interface.md): the audit trail is keyed by (strategy ID, intent
  ID) plus session; trace records are separate and stored by
  [#41](https://github.com/alphachain-trading/windtunnel/issues/41), not in Stage 1.

The contract spans Run (writes), Persistence (stores) and Analysis (reads). The golden
runs of [#11](https://github.com/alphachain-trading/windtunnel/issues/11) need more than
one number. Terms are used as defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

### Primary and derived data

**Run result.** The run result holds only what the run itself produces and what cannot
be recomputed. Everything recomputable from a run result plus its snapshot (per-intent
PnL, the trade list, open-trade trajectories, performance metrics, the equity curve,
reports and plots) is derived data; it is recomputable and never part of the
fingerprint. Derived tables
are **artifacts**: Analysis produces them and stores them apart from the run result.
Reports and plots are derived views, not artifacts (see Reports).
Trace records are produced by the run but are diagnostics, not results; they are stored
next to the run result, not in it (see Trace records).

**Deterministic part and run metadata.** A run result has:

- a deterministic part: identity (run config, run config ID, run ID, snapshot ID,
  provenance), and the **result tables**: ledger, cost lines, dividend lines, blotter
  and audit trail;
- run metadata: started at, duration, hostname and the OS kernel release
  (`platform.release()`, for diagnosis only). It is documentary and not part of any ID,
  of the provenance or of the fingerprint.

Stage 1 delivers the whole deterministic part and the run metadata.

### Result tables

Sessions are `date32`: within one snapshot, i.e. one calendar, a date identifies the
session. Sessions that span midnight, and several calendars, would need a
`result_schema_version` bump; both are out of scope
([map #3](https://github.com/alphachain-trading/windtunnel/issues/3)).

| Table | Key | Columns |
|---|---|---|
| `ledger_cash` | `session` | `cash` |
| `ledger_positions` | `session`, `instrument` | `quantity`, `mark_price`, `mark_stale` |
| `cost_lines` | (`session`, `instrument`, `kind`, `fill_id`) | `amount` |
| `dividend_lines` | `session`, `instrument` | `quantity`, `cash_per_share`, `amount` |
| `orders` | `order_id` | `decision_session`, `instrument`, `quantity`, `fill_session`, `price_field`, `status`, `expiry_reason` |
| `fills` | `fill_id` | `order_id`, `session`, `instrument`, `quantity`, `reference_price`, `fill_price` |
| `audit_records` | `strategy_id`, `intent_id`, `session` | `lifecycle`, `strength`, `strategy_reference`, `fate`, `factor`, `reason`, `exit_reason` |
| `audit_legs` | `strategy_id`, `intent_id`, `session`, `instrument` | `weight`, `target`, `proposed_order`, `end_state` |
| `allocations` | `strategy_id`, `intent_id`, `session`, `instrument`, `kind` | `quantity`, `order_id`, `fill_session`, `outcome`, `expiry_reason`, `price`, `commission_share` |

**Ledger.** `ledger_cash` has one row per session from period start to period end;
`ledger_positions` holds the state at the end of the session, after the mark-to-market.
It has rows only for nonzero positions; `mark_stale` flags a stale mark (ADR 0001).
Market value and equity are not stored: they are `quantity × mark_price` and a sum, so
they are derived. **Open positions at the final mark** are the rows of the last session;
there is no separate section, because nothing is liquidated.

**Cost lines and dividend lines.** `cost_lines` has one row per fee line or borrow
booking: `kind` is `brokerage`, `sec_fee`, `finra_taf`, `cat_fee` or `borrow`; `fill_id`
is null for borrow; `amount` is a positive cost. Borrow stores no basis, because the
short value and the calendar days are derivable from the ledger and the calendar.
`dividend_lines` is keyed by the ex-session; `quantity` is the position the dividend was
booked on, so the line is hand-checkable; `amount` is negative for a short position,
which pays.

**Blotter.** `orders` and `fills` together form the blotter. Fills are their own table
although Stage 1 has one fill per order, so partial fills
([#42](https://github.com/alphachain-trading/windtunnel/issues/42)) need no result schema change.
`fills` carries the reference price and the fill price after slippage.

**Audit trail.** `audit_records` has one row per strategy record (`open`, `update`,
`close`) with its fate. `lifecycle` is the record's type; `strength` is null for a
`close`; `strategy_reference` is set only on the `open` row, `exit_reason` only on the
`close` row: the strategy's exit reason ([ADR 0005](/docs/adr/0005-strategy-interface.md),
Intents), distinct from `reason`, the fate's reason. `fate` is `passed`,
`scaled`, `vetoed` or `rejected_unsizable`; `factor` is set only for `scaled`, `reason`
is null only for `passed`. A `close` and a reducing `update` are `passed`. A veto
because a leg with a nonzero target rounds to zero is `vetoed` with the fixed reason
"end state rounds to zero on a leg with a nonzero target" and no factor. `audit_legs`
has one row per leg in the union of the record's legs and the intent's legs with nonzero
filled quantity, with the target, proposed order and end state: a leg the record does not
carry (a dropped leg, every leg of a `close`) has weight null, target 0, proposed order
the negative filled quantity and end state 0, and a `close` of an intent without
holdings has no leg rows. For `vetoed` and `rejected_unsizable` the end state is the
filled quantity (holdings unchanged); for `rejected_unsizable` target and proposed order
are null. Reconstruction never depends on recomputation. `allocations` has one row per
crossed or market allocation with its outcome, `filled` or `expired`; for an expired
allocation `price` is null and `commission_share` is 0.00. `allocations.order_id` joins to `orders` (null for a crossed allocation);
`fill_session` is stored on the allocation because a crossed allocation has no order;
`price` is the fill price or the cross's reference price. Orders join to `fills`, and
`cost_lines.fill_id` joins to `fills`.

**Commission shares.** Commission shares are stored on the allocation, because otherwise
Analysis would have to re-implement the pro-rata rule. ADR 0003 originally split "the
commission" with the last allocation taking the difference, while ADR 0004 splits each fee
line onto the market allocations. We resolve this: each fee line of a net order is split
pro rata by quantity in cents by the largest-remainder method of ADR 0003 (Netting);
`commission_share` is the sum over the fee lines of an allocation's shares. The shares of
an order's allocations therefore add up to its fee lines exactly, and none is negative.

**Column types.** Money is decimal128 with precision 38 and a fixed scale per column:
cash, cost amounts, dividend amounts and commission shares at scale 2
(`decimal128(38, 2)`); prices (`mark_price`, `cash_per_share`, `reference_price`,
`fill_price`, `price`) at scale 6 (`decimal128(38, 6)`). Persistence checks every
`Decimal` against its column's scale and precision before writing anything. Shares
(`quantity`, `target`, `proposed_order`, `end_state`) are `int64`. `weight`, `strength`
and `factor` are `float64`. `strategy_id` and `intent_id` are strings (the intent ID is
the strategy's, [ADR 0005](0005-strategy-interface.md)); `order_id` and `fill_id` are
`int64` assigned in a deterministic creation order. Enumerations (`lifecycle`, `fate`,
`kind`, `status`, `outcome`, `price_field`) are strings from a closed set per
`result_schema_version`. `strategy_reference` and `exit_reason` are the strategy's
strings, not closed sets.

**Persistence never rounds.** A `Decimal` that is not exactly representable at its
column's scale is an error and the run result is not written. Every amount is quantized
to its column's scale before it is booked.

**Float/Decimal boundary.** Snapshot, data view and strategies stay `float64`. A float
becomes a `Decimal` where a price enters a monetary computation, through one kernel
function ([ADR 0008](0008-architecture.md)): the exact `Decimal` of the float,
quantized to scale 6 with `ROUND_HALF_EVEN`. Every such conversion uses it: the
reference price, the mark price, `cash_per_share` and EqualSize's sizing. The fill
price after slippage is quantized to scale 6, and every cash amount (trade value, fee
lines, borrow, dividend amounts, commission shares) to scale 2, both with
`ROUND_HALF_EVEN`. The global `decimal` context is not changed; every quantization is
explicit.

### Layout and writing

A run result is one directory `<base>/<run ID>/` under the base directory that is
environment configuration (ADR 0004):

| Path | Content |
|---|---|
| `manifest.json` | `result_schema_version`, run ID, run config ID, snapshot ID, `reproducible`, the fingerprint and the per-table digests; fully deterministic |
| `run_config.json` | the canonical run config |
| `provenance.json` | the provenance |
| `run_metadata.json` | `started_at`, `duration_seconds`, `hostname`, `os_kernel_release` |
| `tables/<name>.parquet` | one file per result table |
| `artifacts/<kind>/v<n>/` | written after the run result by Analysis through Persistence (see Artifacts); not part of the fingerprint |
| `reports/` | written on request by the report module, never by Run (see Reports); not part of the run result or of the fingerprint |
| `trace/strategy/<strategy ID>/<kind>/` | trace records of one trace kind, written by Run through Persistence after the run result (see Trace records); not part of the run result or of the fingerprint |

JSON holds config, provenance, manifest and metadata; Parquet holds the tables. There is
no database; later cross-run queries can run DuckDB over the Parquet files.

**Started at.** One value per run, taken when the run ID is known: the UTC instant in
compact form with microseconds, `%Y%m%dT%H%M%S.%fZ` (e.g. `20261121T101500.123456Z`).
The same string names the run log (`<run ID>-<started at>.log`, ADR 0004) and the
mismatch directory and is stored in `run_metadata.json`, so the run metadata leads to the
run log.

**No run log in the run directory.** The run directory is deterministic apart from
`run_metadata.json`, `reports/` and which trace kinds it holds; the run log is never
copied into it. The run logs of a run ID are `<data root>/logs/<run ID>-*.log`, which is
also the execution history of that run ID.

**Atomic write.** Persistence writes to `<base>/.tmp-<run ID>-<pid>/` and renames it to
`<run ID>/` when complete; the manifest is written last. A run that fails leaves no run
result. Leftover temporary directories are ignored and may be cleaned.

**Reproducibility flag.** `reproducible` is a top-level boolean in the manifest, so
Analysis can filter without reading the provenance. It is false exactly when the
provenance records a reason why the run is not reproducible (ADR 0004, Reproducible);
the provenance enforces that invariant on construction, before anything is written. The
fingerprint is still computed. Runs that are not reproducible never serve as references.

### Fingerprint

**Scope.** The fingerprint covers the result tables and the `result_schema_version`. It
does not cover the run config, any ID, the snapshot ID, provenance, run metadata,
artifacts or trace records. Golden runs compare across commits, where the run IDs differ
because the code identity differs, so identity cannot be part of it; for a repeat run with
an existing run ID the identity is equal by construction. A result schema version bump
changes every fingerprint on purpose.

**Computation.** Parquet bytes are not stable across library versions, so the fingerprint
is a canonical content hash:

- per table: rows sorted by the table's key, which must be unique (Persistence refuses a
  duplicate key, because the row order would otherwise depend on creation order); each
  row a JSON array of its columns in result schema order; decimals as fixed-scale
  strings; integers as decimal strings; floats as strings in their shortest round-trip
  form, NaN and infinity refused; dates as ISO strings; strings as JSON strings; booleans
  as `true` and `false`; nulls as `null`, sorting first; one canonical JSON line per row,
  ended by `\n`, UTF-8; digest SHA-256;
- overall: SHA-256 of the canonical JSON
  `{"result_schema_version": <n>, "tables": [[<name>, <digest>], …]}`, pairs sorted by
  table name.

The manifest stores the fingerprint and the per-table digests, so a mismatch names the
differing tables.

**Platform caveat.** Float columns, and decimals quantized from float arithmetic, can
differ in the last bit on another CPU, libc or library version (ADR 0004). A fingerprint
comparison is therefore meaningful only on a platform matching the provenance; across
platforms [#11](https://github.com/alphachain-trading/windtunnel/issues/11) needs a
table-wise comparison within tolerance.

### Repeat runs

A repeat run is a run whose run ID already has a run result `<base>/<run ID>/`. The run
option `on_existing_run` (ADR 0004, Run options) decides what happens; its default is
`verify`:

- `fail`: Run fails after the run ID is known and before the first step; the failure is
  written to the run log.
- `skip`: Run returns the stored run result without running; a non-empty trace selection
  is refused (see Trace records).
- `verify`: Run runs in full and Persistence compares fingerprints; this refines ADR
  0004's "compares results and fails on any difference".

Only `fail` and `skip` check for an existing run result up front. `verify` does not:
Persistence always writes to `.tmp-<run ID>-<pid>/`, and a rename that fails because
`<run ID>/` exists leads to the comparison. One path thus covers a repeat run and the
loser of two processes racing on one run ID. The comparison takes the new fingerprint and
per-table digests against those in the stored `manifest.json`; the stored tables are not
re-hashed.

- If they match, the new result and its run metadata are discarded and the run is
  reported as reproduced; the existing result stays byte-identical.
- If they differ, the run fails; the existing `<run ID>/` stays untouched and readable by
  Analysis. The new result goes complete (tables, manifest, run config, provenance, run
  metadata) to `<base>/.mismatch/<run ID>-<started at>/`. It is not a valid run result
  and Analysis never reads it, but it stays available to diff against the existing one.
  The error states that the results under this run ID are non-deterministic and that
  neither can be trusted, and names the differing tables, both paths and the run log;
  the run log records the same message.

The result Run returns carries a run outcome: `new`, `reproduced` or `skipped`; for
`reproduced` and `skipped` its run directory is the existing one. The run log records the
run outcome, the fingerprint and the run directory. There is no `overwrite`: under one
run ID a different result is a determinism bug, and overwriting would destroy the
evidence.

### Result schema and versioning

The **result schema** is the layout of a run result: its tables, columns, types, decimal
scales and keys, the manifest format and the canonical encoding of the fingerprint. One
integer, `result_schema_version`, in the manifest versions it. It is bumped on any change
to the layout, including an additive column. The run config has its own
`config_schema_version` (ADR 0004) and the snapshot its `snapshot_schema_version` (ADR
0002), and trace records have `trace_schema_version` (see Trace records); the four are
independent.

**Reading policy.** Until Stage 3, Analysis reads only the current
`result_schema_version` and rejects any other. After a bump, old run results are re-run
on the current code; there are no migrations and no readers for old versions. This is
revisited when runs become expensive, e.g. in large sweeps.

### Artifacts

Artifacts are derived data (see above). They live in the run directory, apart from the
immutable run result, as `<run dir>/artifacts/<kind>/v<n>/`. A kind is one derivation,
e.g. `per_intent_pnl` or `performance_metrics`; `n` is an integer in the code, bumped when
that kind's computation changes. Each version directory holds `data.parquet`, one table,
and `manifest.json` with exactly `kind`, `version` (`n`) and `fingerprint` (that of the
run result it was derived from), in the canonical JSON of the run result's manifest. The
table uses the run result's column types (Column types): decimal128 with precision 38,
strings, `int64`, `bool` for a flag and `date32` for sessions; a ratio is
decimal128(38, 12).
Persistence writes a version to a temporary directory
`artifacts/<kind>/.tmp-v<n>-*/`, the manifest last, and renames it to `v<n>/`; a version
directory is never overwritten. Readers ignore `.tmp-*` entries; leftovers of a crash are
not cleaned up.

**Stale.** An artifact is stale if `n` is not the current version of its kind or if its
recorded fingerprint differs from the run result's. A stale artifact is never used:
Analysis owns the current version of each kind and reads only that one. After every run,
also `reproduced` and `skipped`, Analysis computes each kind from the stored run result
and Persistence writes it; if `v<n>/` already exists, because an earlier or a concurrent
run wrote it, it is reused when its manifest and rows equal the new ones, and the run
fails otherwise. A run result is immutable, so a different fingerprint is not reachable
on the normal path; there is no regeneration and no deletion path, and older versions
stay.

**Known limits.** The golden test over artifact values (#11) catches an unbumped change
only in values the golden run covers, and a library upgrade can change values without a
bump. A repeat run also fails on an unbumped change in the values of an existing version.

**Per-intent PnL.** It is not stored in the run result. After persisting, Run calls
Analysis on the *stored* run result, which computes and stores the `per_intent_pnl` kind;
runs from disk and fresh runs thus take one path, and runs can be analysed offline. Per
intent and leg it reports filled quantity, average entry price, realized PnL and
commission (`Decimal`) from the audit trail, allocations and fills, with the arithmetic of
the intent book (ADR 0005, Intent book); borrow and dividends
are not attributed to intents here, only in the trade list. The arithmetic lives in
`windtunnel.intent_pnl` ([ADR 0008](0008-architecture.md)), shared with the intent book.
`per_intent_pnl` v1 has one row per strategy ID, intent ID and instrument with at least
one filled allocation,
keyed in that order: `strategy_id`, `intent_id`, `instrument` (strings),
`filled_quantity` (`int64`), `average_entry_price` (decimal128(38, 6), null at zero
filled quantity), `realized_pnl` and `commission` (decimal128(38, 2)). An intent without
a filled allocation has no row; a leg filled and later closed keeps its row with filled
quantity 0. It is written only on the run path (Run calls Analysis, which writes through
Persistence); Analysis has a public reader.

**Trade list.** A trade is one intent with its legs; the industry's round trip
(pyfolio round trips, vectorbt trade records, backtrader's TradeAnalyzer), here per
intent, not per instrument. Analysis computes the kind `trades` on the run path from the
stored run result and two inputs Run takes from the snapshot: the marks of the last
session, by the session loop's mark rule (stale marks included), and the cash per share of
every dividend with an ex-session in the period. Analysis does not read the snapshot
(ADR 0008); it has a public reader. `trades` v1 has
one row per strategy ID and intent ID with at least one filled allocation, keyed by
`strategy_id`, `intent_id` (strings), with:

- `entry_session` (`date32`): the fill session of the intent's first filled allocation;
- `exit_session` (`date32`): the fill session of its last filled allocation if every
  leg is flat at the period end, else null;
- `open` (`bool`): true if a leg is not flat at the period end; an open trade is valued
  at the last session's marks that Run passes, stale marks included;
- `holding_sessions` (`int64`): the number of `ledger_cash` sessions after the entry
  session up to and including the exit session, for an open trade the last session;
- `gross_notional_at_entry` (decimal128(38, 6)): Σ |quantity| × price of its filled
  allocations in the entry session;
- `commission` (decimal128(38, 2)): the sum of its allocations' commission shares;
- `dividends` (decimal128(38, 2)): its shares of the dividend lines, negative where it
  is short;
- `borrow` (decimal128(38, 2)): its shares of the borrow lines, a positive cost;
- `pnl` (decimal128(38, 6)): trading PnL − `commission` + `dividends` − `borrow`. Trading
  PnL is, over its legs, −Σ quantity × price of its filled allocations plus the filled
  quantity at the period end × the last session's mark, computed exactly; the price is
  the fill price or the cross's reference price. It does not use the rounded average
  entry price of the intent book, so it can differ from per-intent PnL by cents;
- `return` (decimal128(38, 12)): `pnl` / `gross_notional_at_entry`, computed exactly as
  a fraction and rounded once to scale 12 with `ROUND_HALF_EVEN`.

**Attribution of borrow and dividends.** Portfolio accounting books both on the net
positions of the last closed ledger rows. A trade's share uses its filled quantity per
leg after every filled allocation with a fill session up to that ledger session. A
dividend line is split over the intents with a nonzero quantity in its instrument by
their exact shares, quantity × `cash_per_share` (negative for a short leg). A dividend in
the period without a dividend line, because the intents holding its instrument net to
zero, is split the same way with a total of zero. A borrow line
is split, by convention, over the intents short in its instrument, pro rata to their
short quantity: internal netting against long intents saves borrow, and the convention
gives that saving to the short intents; a long intent that offsets part of the short
bears none. Both are apportioned in cents by the largest-remainder method of ADR 0003
(Netting): each exact share rounded down to the cent, the remaining cents one at a time
to the largest fractional parts, ties in key order; the shares add up to each line
exactly.

**Reconciliation.** Every net position is the sum of its intents' filled quantities,
crosses cancel, and commission, borrow and dividend shares add up to their lines. So
Σ `pnl` = total net PnL + Σ over fills (trade value rounded to cents − exact trade
value). Analysis checks this identity exactly and fails otherwise. Analysis also checks
that the marks Run passes equal the ledger's marks of the last session where the ledger
has a row, and that every dividend line has a passed dividend with the same cash per
share.

**Stage 1 metric.** Total net PnL (`Decimal`) = cash of the last session +
Σ(`quantity` × `mark_price`) of the last session − initial capital, computed by Analysis
from the stored tables and hand-verifiable. Costs, borrow and dividends are already in
cash, so it is net of everything. It is the first entry of the kind `performance_metrics`
(version 1). Every run will later produce a full performance-metrics package (max
drawdown, Calmar, Sharpe, …) as that kind; this decision fixes only its placement, not
the list. `performance_metrics` v1 is a one-row table with `total_net_pnl` as
decimal128(38, 6): the market value is a product of whole shares and marks at scale 6, so
the total is exact at that scale and is not rounded.

**Equity curve.** `equity_curve` v1 has one row per session of `ledger_cash`, keyed by
`session` (`date32`): `equity` = `cash` + Σ(`quantity` × `mark_price`) of that session's
`ledger_positions` rows, stale marks included, as decimal128(38, 6), exact like total net
PnL; and `daily_return` = `equity` / previous `equity` − 1 as decimal128(38, 12), where
the previous equity of the first session is the initial capital. The quotient is computed
exactly as a fraction and rounded once to scale 12 with `ROUND_HALF_EVEN`; no `decimal`
context takes part. Run does not stop when equity falls to or below zero (there is no
margin model); `daily_return` is null where the previous equity is ≤ 0, and every
consumer of the returns handles null explicitly.

**Library inputs.** The inputs that common analysis libraries expect are derivable from
the result tables without a result schema change: daily returns are the `equity_curve`
artifact (there are no external cash flows), positions come from `ledger_positions` plus
cash, and transactions from `fills` (commission joins through `fill_id`). The report
adapts dates to timestamps. A benchmark is only ever a series from the snapshot, never a
ticker a library would download.

### Trace records

Trace records ([ADR 0005](/docs/adr/0005-strategy-interface.md), Trace) are stored in the
run directory, apart from the run result, one directory per component and trace kind:
`<run dir>/trace/strategy/<strategy ID>/<kind>/` for a strategy's. Each holds
`data.parquet`, one table, and `manifest.json` with exactly `trace_schema_version`,
`component_kind`, `component` and `kind`, in the canonical JSON of the run result's
manifest. The table has the columns `session` (`date32`), `intent_id` (string) and the
kind's fields in declared order, as `bool`, `int64`, `float64`, string or `date32`; every
column is nullable; rows are in the order the component wrote them. `trace_schema_version`
versions this layout, and the reader rejects any other. A kind's schema has no version of
its own: the code and the run config fix it, and the run ID covers both.

Trace records are not part of the run result and not of the fingerprint; a run result is
complete without them. Run writes the selected kinds after Persistence has stored the run
result with the run outcome `new` or `reproduced`, never after a mismatch. A kind
directory is written like an artifact version (temporary directory, manifest last,
rename) and never overwritten: an existing one is reused if its manifest and rows equal
the new ones, and the run fails otherwise. Stored kinds that are not selected stay
untouched. A kind missing from a stored run is added by a repeat run under `verify` whose
selection names it; `skip` with a non-empty selection is refused, because it does not
run. Persistence has a public reader for one stored kind.

### Reports

A report is a derived view of one stored run result for people to read, e.g. an HTML file
with plots and a metrics table. It is not an artifact: an artifact is one table in
`data.parquet`, a report is not. The report module ([ADR 0008](0008-architecture.md))
writes it on request, never on the run path, to `<run dir>/reports/`, from current
artifacts that Analysis reads; writing again replaces it. A report is recomputable, never
part of the fingerprint, and its bytes are not compared between runs. A `Decimal` becomes
a `float` only at the report boundary, never in an artifact. A report passes its benchmark
and risk-free rate to the library explicitly; a benchmark is a series from the snapshot or
none. A report refuses a run whose equity falls to or below zero, shown by a null return
or a return of −1 or less (see Equity curve), instead of passing it on.

## Consequences

- A repeat run needs a hash comparison, not a table diff; a mismatch names its tables and
  keeps the evidence.
- Golden runs compare the fingerprint across commits, and a layout change forces them to
  be regenerated by design. A fingerprint comparison is meaningful only on a platform
  matching the provenance; across platforms #11 needs a table-wise comparison within
  tolerance.
- Analysis has one input path (stored run results) and can recompute every artifact.
- Every table is joinable on keys the pipeline already assigns; a spread position's
  history is rebuilt from `audit_records`, `audit_legs`, `allocations` and `fills`.
- Constraints:
  - [#11](https://github.com/alphachain-trading/windtunnel/issues/11): the golden run
    compares the fingerprint (identity excluded) and `result_schema_version`; a bump
    regenerates golden runs; unreproducible runs are never golden.
  - [#16](https://github.com/alphachain-trading/windtunnel/issues/16): the architecture ADR
    references this ADR instead of restating it.
  - [#17](https://github.com/alphachain-trading/windtunnel/issues/17): quantize before
    every booking; Persistence rejects off-scale values; Run calls Analysis on the stored
    result after persisting.
  - [#38](https://github.com/alphachain-trading/windtunnel/issues/38): a `source` column
    for framework-created exits is added when that decision is made, with a
    `result_schema_version` bump; nothing is reserved now.
- Rules out: a database for run results, per-intent PnL in the run result, identity inside
  the fingerprint, migrations of old result schemas, silent use of stale artifacts, trace
  records in the run result or the fingerprint.
- Open points, not decided here: the list of stored performance metrics and the library
  that computes them (the Experiments epic,
  [#174](https://github.com/alphachain-trading/windtunnel/issues/174)); cross-run
  queries and a run catalog; the trade's exit reason
  ([#188](https://github.com/alphachain-trading/windtunnel/issues/188), R2) and MAE/MFE
  ([#190](https://github.com/alphachain-trading/windtunnel/issues/190)).
