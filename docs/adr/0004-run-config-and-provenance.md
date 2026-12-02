# 0004. Run config and provenance

## Status

Proposed

Date: 2026-11-10

Amended: 2026-11-13 ([#10](https://github.com/alphachain-trading/windtunnel/issues/10),
[ADR 0006](0006-run-result-contract.md)): a repeat run compares fingerprints, not whole
results; the run config's `schema_version` becomes `config_schema_version`.

Amended: 2026-11-15 ([#16](https://github.com/alphachain-trading/windtunnel/issues/16)):
the refit schedule is justified by the Engine evaluating it, not by "two time loops".

Amended: 2026-11-15 ([#17](https://github.com/alphachain-trading/windtunnel/issues/17),
[ADR 0006](0006-run-result-contract.md)): fill prices are quantized to scale 6 with
`ROUND_HALF_EVEN`.

Amended: 2026-11-15 ([PR #71](https://github.com/alphachain-trading/windtunnel/pull/71)):
the run result base directory is the `runs/` subdirectory of the data root, the
environment variable `WINDTUNNEL_DATA` ([ADR 0002](0002-snapshot.md)).

Amended: 2026-11-16 ([#53](https://github.com/alphachain-trading/windtunnel/issues/53)):
the strategy does not receive its strategy ID ([ADR 0005](0005-strategy-interface.md)).

Amended: 2026-11-17 ([#83](https://github.com/alphachain-trading/windtunnel/issues/83)):
the per-run log file is a run option; its location is stated.

Amended: 2026-11-18 ([#86](https://github.com/alphachain-trading/windtunnel/issues/86)):
the run options paragraph refers to the data root of ADR 0002 instead of `WINDTUNNEL_DATA`,
because the data root now has a default.

Amended: 2026-11-20 ([#56](https://github.com/alphachain-trading/windtunnel/issues/56)):
the refit schedule rules are over the snapshot's calendar, not the trading calendar; the
run's period only selects the sessions on which the refit is called.

Amended: 2026-11-20 ([#57](https://github.com/alphachain-trading/windtunnel/issues/57),
[ADR 0001](0001-causality-contract.md)): the borrow basis is the net short position at the
end of the previous session valued at its mark price, not the short market value at the
previous mark-to-market.

Amended: 2026-11-21 ([#62](https://github.com/alphachain-trading/windtunnel/issues/62)):
the strategy ID has the format `[a-z][a-z0-9_]*`; the canonical form is compositional, Run
normalizes component parameters before the run config ID is computed, and `Decimal`
normalization is exact.

Amended: 2026-11-21 ([#100](https://github.com/alphachain-trading/windtunnel/issues/100)):
checks that need only the run config, including the backend and its support of the fill
convention, fail before the run ID; checks that need the state of the data root, and
component construction, run after it.

Amended: 2026-11-21 ([#63](https://github.com/alphachain-trading/windtunnel/issues/63)):
the run ID derives from content, not git: run config ID, code identity and environment.
Git commit and state are retrieval metadata only. Strict mode, `allow_unreproducible`
and started at in the run ID are dropped; `reproducible` means retrievable; Run fails
when local modules are loaded during the run.

Amended: 2026-11-21 ([#64](https://github.com/alphachain-trading/windtunnel/issues/64)):
the run option `on_existing_run` (`fail`, `skip`, `verify`, default `verify`) decides what
a repeat run does; a run option may have a default; a mismatched result is kept in a
mismatch directory ([ADR 0006](0006-run-result-contract.md)).

Amended: 2026-11-22 ([#90](https://github.com/alphachain-trading/windtunnel/issues/90),
[ADR 0008](0008-architecture.md)): a built-in component is named by the public path of
its kind package, `windtunnel.components.<kind>:<Class>`; Run rejects deeper paths under
`windtunnel.components.`; the path is canonical as written; kind package paths are public
API.

Amended: 2026-11-24 ([#67](https://github.com/alphachain-trading/windtunnel/issues/67)):
the golden-run policy is no longer open; it is decided in ADR 0007.

Amended: 2026-11-29 ([#161](https://github.com/alphachain-trading/windtunnel/issues/161)):
the check of the strategy's required instruments against the universe runs after the run
ID, with component construction.

Amended: 2026-11-29 ([#96](https://github.com/alphachain-trading/windtunnel/issues/96),
[ADR 0001](0001-causality-contract.md)): the period no longer only selects the refit
sessions; ADR 0001 adds the refit at `period_start`.

Amended: 2026-11-29 ([#165](https://github.com/alphachain-trading/windtunnel/issues/165),
[ADR 0002](0002-snapshot.md)): Run also fails before the first step on data-quality findings
that ADR 0002 makes fatal, from `history_start` to `period_end`.

Amended: 2026-12-02 ([#220](https://github.com/alphachain-trading/windtunnel/issues/220)):
the run option trace selection replaces trace mode; it is checked after the run ID; a
trace selection with `skip` is refused.

## Context

[#8](https://github.com/alphachain-trading/windtunnel/issues/8) asks what identifies a
run, how it gets a stable identity and what repeating a run must guarantee. Earlier
tickets fixed parts of the answer:

- [#4](https://github.com/alphachain-trading/windtunnel/issues/4): a run is replayable
  with identical results and side-effect free: its result depends only on its
  specification and its snapshot, with no global RNG, system time, environment variables
  or network. Persistence writes to a location derived from the run's identity. The
  specification is serializable, so runs can be dispatched to worker processes.
- [#5](https://github.com/alphachain-trading/windtunnel/issues/5),
  [ADR 0001](0001-causality-contract.md): no implicit defaults; the fill convention and
  the refit schedule are required fields.
- [#6](https://github.com/alphachain-trading/windtunnel/issues/6),
  [ADR 0002](0002-snapshot.md): the full snapshot ID and no path; instruments and period
  a subset of the snapshot; an explicit history start; the trading calendar comes from
  the snapshot.
- [#7](https://github.com/alphachain-trading/windtunnel/issues/7),
  [ADR 0003](0003-decision-pipeline.md): Portfolio construction and Risk manager named
  with all their parameters; monetary amounts as `Decimal`.

The legacy statarb_sim `SimulatorConfig` hashes its whole configuration (blake2b over
`json.dumps(..., default=str)`) and mixes in what does not affect the result: output
names and directories (`run.name`, `persistence.output_dir`,
`performance.report_output_dir`, `data_path`), progress output (`run.progress`), data
download switches (`force_download`) and report switches. Toggling the progress bar
changes its hash. It also keeps silent defaults (e.g. `share_rounding="nearest"`,
`annualization_factor=252`) and mixes the cost model into an `ExecutionConfig`. It
records no code version or environment.

The run config touches Run, Persistence, the Engine and every backend, every component
interface ([#9](https://github.com/alphachain-trading/windtunnel/issues/9)) and the run
result ([#10](https://github.com/alphachain-trading/windtunnel/issues/10)). Terms are
used as defined in [GLOSSARY.md](../../GLOSSARY.md); the term "run config" replaces
"run definition" (cf. NautilusTrader's `BacktestRunConfig`).

## Decision

### Run config

**Boundary.** The run config fully determines a run's result, given the code and
environment recorded in its provenance, and contains nothing that does not affect the
result. One run config describes exactly one run. Parameter sweeps produce many run
configs and belong to Experiments; nothing here builds or rules them out.

**Model.** The run config is an immutable, validated model. Every field is required;
there are no defaults anywhere, including inside components.

**Content.**

| Field | Content |
|---|---|
| `config_schema_version` | version of the config schema (the run config format); a loader rejects an unknown one |
| `snapshot_id` | full snapshot ID (ADR 0002) |
| `instruments` | a set of the snapshot's instruments; duplicates are rejected |
| `history_start`, `period_start`, `period_end` | sessions, see Period |
| `fill_convention` | (bar offset, price field) (ADR 0001) |
| `backend` | the backend that runs the Engine; Stage 1: `native` |
| `initial_capital` | amount (`Decimal`) and currency; Stage 1 accepts only `USD` |
| `strategies` | list of strategy entries; exactly one in Stage 1 |
| `portfolio_construction`, `risk_manager` | components (ADR 0003) |
| `commission`, `borrow`, `slippage` | components, see Costs |

A component is named by its import path (`module:Class`) plus its parameters. Each
implementation validates and normalizes its own parameters, with no defaults. A strategy
entry also has `id` and `refit_schedule`.

A built-in component is exported from the `__init__` of its kind package and named by that
public path, `windtunnel.components.<kind>:<Class>` (e.g.
`windtunnel.components.portfolio_construction:EqualSize`). Run rejects any other import
path under `windtunnel.components.`, naming the public path, so internal modules can move
without changing run config IDs. The import path is canonical as written; it is not
resolved through the class's `__module__`. Kind package paths are public API: renaming one
changes run config IDs and is a breaking change. Components outside `windtunnel.components`
are unaffected.

**Strategy ID.** The user chooses each strategy's ID: readable (e.g. `statarb_fast`,
`statarb_slow`) and unique within the run, with no hash suffix. It keys intents and the
audit trail (ADR 0003) and stays the same when parameters change, so runs of a sweep can
be aligned. A fingerprint of a component's parameters, if ever needed, is derived from
the run config, not embedded in the ID. Its format is `[a-z][a-z0-9_]*`; the run config
rejects any other.

**Refit schedule.** Each strategy entry has a required `refit_schedule`. It is not a
strategy parameter, because the Engine evaluates the refit schedule (ADR 0001). Stage 1 rules
over the snapshot's calendar: `every_session`, `last_session_of_iso_week`,
`last_session_of_month` and `never`, which a strategy without fitted state states
explicitly. The run's period selects the refit sessions on which the refit is called;
unless the rule is `never`, the Engine also calls it at `period_start` (ADR 0001).

**Period.** `history_start`, `period_start` and `period_end` are sessions of the
snapshot's calendar; Run fails on any other date, so two spellings of one period cannot
give two IDs. `history_start ≤ period_start ≤ period_end`; both ends of the period are
included. The strategy decides on every session of the period; the data view starts at
`history_start`. An order whose fill slot lies after `period_end` (e.g. under (1, open)
from the decision on `period_end`) expires with the reason "after end of period". There
is no forced liquidation: the final mark-to-market at close `period_end` values the open
positions. Run fails before the first step if `[history_start, period_end]` is not
inside the snapshot's sessions, an instrument is not in the snapshot, or an instrument
has a data-quality finding in `[history_start, period_end]` that ADR 0002 makes fatal.
Missing bars inside the period are gaps, not errors (ADR 0002).

**Seeds.** A component that uses randomness has `seed` as an ordinary required
parameter, validated by the component and part of the ID; it builds its own generator
from it. A component without randomness has no seed. Framework steps (pipeline, netting)
are deterministic and have none. A backend that uses randomness gets a seed parameter
the same way. There is no global seeding. A single root seed for Monte Carlo sweeps is
left to Experiments.

### Costs

Commission and borrow are two separate components, so variants combine without N×M
classes ([#4](https://github.com/alphachain-trading/windtunnel/issues/4): the Cost
model is pure formulas). Slippage is a third component, applied by the backend to the
reference price (ADR 0003). All parameters are required `Decimal` values written as
strings; 0 is allowed (e.g. fee holidays).

**Commission, Stage 1: `IbkrFixed`** (US stocks, IBKR Pro Fixed), per fill of a net
order (after netting, ADR 0003), with quantity q and trade value v = |q| · fill price
after slippage:

- Brokerage, with `per_share`, `min_per_order`, `max_pct_of_trade_value`:
  `min(max(per_share · |q|, min_per_order), max_pct_of_trade_value · v)`. When the cap
  is below the minimum, the cap wins. This is the legacy rule (statarb_sim
  `ExecutionEngine._compute_commission`, "IBKR rule for penny stocks"); IBKR's
  published page does not state it.
- Regulatory fees, passed through under Fixed as well ("transaction fees are passed
  through on all stock sales"):
  - SEC fee: `sec_fee_rate_on_sale_value` · v, on sells only;
  - FINRA TAF: `min(taf_rate_per_share_sold · |q|, taf_max_per_trade)`, on sells only;
  - CAT fee: `cat_rate_per_share` · |q|, on buys and sells.
- Each fee line is rounded to the cent with `ROUND_HALF_EVEN`. This is an assumption;
  IBKR does not publish its rounding.
- Each fee line of a net order is split pro rata onto its market allocations by the rule
  of ADR 0003. Internal crosses carry no fees.

**Borrow, Stage 1: `FlatBorrow`**, with `borrow_rate_annual` (a fraction, e.g. `0.003`)
and `day_count` (`ACT/360` or `ACT/365`). Per instrument with a net short position:

borrow = |net short position at the end of the previous session| · its mark price ·
`borrow_rate_annual` · calendar days since the previous session / day-count denominator,

booked in arrears at the mark-to-market (ADR 0001), rounded to the cent with
`ROUND_HALF_EVEN`. The position at the end of the previous session includes its
(0, close) fills; its mark price is the stale mark if its close is missing. Weekends and
holidays count through the calendar days.

**Slippage, Stage 1: `FixedBpsSlippage`**, with `bps`. It always works against the
trade: a buy fills at reference price · (1 + bps / 10⁴), a sell at reference price ·
(1 − bps / 10⁴). The fill price is quantized to scale 6 with
`ROUND_HALF_EVEN` ([ADR 0006](0006-run-result-contract.md), float/Decimal boundary).

### Format and identity

**File format.** A run config is written in TOML (comments; no null, which fits "no
defaults"; read by the standard library's `tomllib`). Python code as a run config is
excluded, because it cannot be serialized canonically. Example:

```toml
config_schema_version = 1
snapshot_id = "<64 hex characters>"
instruments = ["AAA", "BBB"]
history_start = 2020-01-02
period_start = 2021-01-04
period_end = 2023-12-29
fill_convention = { bar_offset = 1, price_field = "open" }
backend = "native"
initial_capital = { amount = "1000000", currency = "USD" }

[[strategies]]
id = "statarb_fast"
component = "<package>.strategies.pairs:PairMeanReversion"
refit_schedule = "last_session_of_iso_week"
params = { entry_z = 1.75, exit_z = 0.0 }

[portfolio_construction]
component = "<package>.portfolio_construction:EqualSize"
params = { gross_notional = "100000" }

[risk_manager]
component = "<package>.risk:PassThrough"
params = {}

[commission]
component = "<package>.costs:IbkrFixed"
params = { per_share = "0.005", min_per_order = "1.00", max_pct_of_trade_value = "0.01", sec_fee_rate_on_sale_value = "0", taf_rate_per_share_sold = "0", taf_max_per_trade = "0", cat_rate_per_share = "0" }

[borrow]
component = "<package>.costs:FlatBorrow"
params = { borrow_rate_annual = "0.003", day_count = "ACT/360" }

[slippage]
component = "<package>.costs:FixedBpsSlippage"
params = { bps = "2" }
```

**Canonical form.** The run config ID is computed from the validated, normalized model,
not from the file's bytes: JSON with sorted keys, no whitespace, UTF-8; `Decimal` as a
normalized string, normalized exactly and never rounded (`"1E+6"` and `"1000000"` give
the same ID); dates in ISO format; floats in their shortest round-trip form; instruments
sorted; `config_schema_version` included. Run normalizes each component's parameters
through the component's own validation before hashing, so a run config read from TOML
and one built in Python give the same ID. The canonical form is compositional: each
component config (import path and parameters) has its own canonical form, and the run
config's canonical form nests them, one per component kind. In a strategy entry, the
strategy's configuration (import path, parameters and refit schedule) is one such unit,
with the strategy ID beside it. The run result stores this canonical JSON.

**Run config ID.** SHA-256 of the canonical form, analogous to the snapshot ID. The same
run config always gives the same ID.

### Provenance and run ID

**Provenance.** At run start, after the components are loaded, Run records, separately
from the run config and not part of its ID:

- the **code identity**: SHA-256 over the local code loaded at that moment. A module in
  `sys.modules` is local unless its file lies under the standard library or under the
  directory of a distribution installed from an accepted source; this is decided by
  path, not by reading each distribution's `RECORD`. windtunnel is local code when it
  runs from a checkout or an editable install. Each local module's raw file bytes are
  hashed, without normalization (the source file, or the `.pyc` or extension file of a
  module without source); the code identity is the SHA-256 of the list of (module name,
  file hash) sorted by module name. Provenance stores this list, so per-component
  identities can later be derived from stored runs
  ([#106](https://github.com/alphachain-trading/windtunnel/issues/106)). Modules without
  a file (built-in, namespace packages) have no code of their own and are skipped;
- the **environment**: the distributions installed from an accepted source, from
  `importlib.metadata`, with normalized name, version and install source, sorted by
  name; the full Python version and build; the platform: OS, libc version, CPU
  architecture and CPU model;
- **retrieval metadata**: per local module, the commit of the git repository holding it
  and its path in that repository, and why the run is not reproducible, if it is not
  (below). Retrieval metadata never enters the run ID. Run works without git and
  outside a checkout.

The install source is read from the distribution's `direct_url.json` (PEP 610). Accepted
sources: a package index; a VCS install with a commit (provenance records URL and
commit); an archive with a hash (provenance records URL and hash; a `file://` URL by its
file name only). A local directory install without `-e` and an archive without a hash
are rejected: their loaded modules count as local code. An editable install is local
code, not a distribution.

Provenance is stored in the run result. The full distribution list is stored, not only a
hash; the list describes the environment truthfully and is enough to recreate it. There
is no lockfile in the Run contract and no lockfile comparison at run start.

**Run ID.** SHA-256 of the canonical tuple (run config ID, code identity, environment):
JSON with sorted keys, no whitespace, UTF-8. Persistence derives the run's location from
it. Changed local code or a changed environment gives a new run ID; a new commit that
leaves the loaded code unchanged does not. A repeat run with an existing run ID is, by default, a reproducibility check:
Persistence compares the fingerprints of the two run results and fails on any
difference; it never overwrites. The new result of a failed check is kept in a mismatch
directory, not discarded. The run option `on_existing_run` can instead fail the run up
front or return the stored run result without running
([ADR 0006](0006-run-result-contract.md), Repeat runs). Wall-clock times
(e.g. started at) are run metadata (#10), not provenance, so they do not change the run
ID.

**Checks before and after the run ID.** Checks that need only the run config fail before
the run ID: its structure, its components (import path and interface members), their
parameters, the backend and whether the backend supports the fill convention. Such a run
config is invalid: it has no run config ID and yields no run ID, no run log and no run
result. A non-empty trace selection with `on_existing_run` `"skip"` is refused the same
way, before the run ID, because `skip` does not run. Checks that need the state of the
data root (the snapshot in the store, the history start, the minimum history, an existing
run result under `on_existing_run` `"fail"`) and component construction, with the checks
of the strategy's required instruments against the universe and of the trace selection
against the declared trace kinds, run after the run ID; their failures are written to the
run log. Resolving the data root and recording provenance also precede the run ID; they
are not checks of the run config. Recording provenance fails when a local module's file
cannot be read or a component's module has no file. After the run and before the run
result is written, Run fails if local modules were loaded during the run that were not
loaded at its start, because the code identity does not cover them; the failure is written
to the run log.

**Reproducible.** A run is reproducible, i.e. its code is retrievable, when every loaded
local file is byte-identical to the committed blob in the recorded commit of its
repository and every distribution comes from an accepted source. Otherwise provenance
records each reason: a local module outside a git repository, untracked or changed; git
unavailable; a rejected distribution with its source. Such a run still runs and is
stored, with `reproducible` false in the manifest
([ADR 0006](0006-run-result-contract.md)). Golden runs require `reproducible` true
([ADR 0007](0007-validation-approach.md)).

**Known limits.** Data files that components read themselves are not covered; the
snapshot has its own ID. Code without a module file (created or executed dynamically) is
not covered. A file changed after its import and before the first run in a process is
hashed as it is on disk. A file under a distribution's directory that belongs to no
distribution counts as that distribution's. Raw bytes are hashed, so a comment change
gives a new run ID; this errs in the harmless direction. Distributions installed during
a process are not seen until it restarts. All local code loaded in the process counts,
including the calling script and modules unrelated to the components; this errs in the
harmless direction (the same run config run from two different scripts gets two run
IDs).

**Component location.** Component implementations may live in this repository, in
another repository or in a copied script. The code identity covers them by content;
retrieval metadata records each repository's commit.

### Run options

Run options do not affect the result and are part of neither the run config nor the
run ID: the trace selection (the trace kinds a run stores, empty by default;
[ADR 0005](/docs/adr/0005-strategy-interface.md), Trace), progress output, parallelism,
the per-run log file (on by default, can be switched off per call) and `on_existing_run`
(`fail`, `skip` or `verify`, default
`verify`; [ADR 0006](0006-run-result-contract.md), Repeat runs). Unlike the run config, a
run option may have a default, because it does not affect the result. The output location is not an
option: Persistence derives it from the run ID under the base directory `runs/` of the
data root ([ADR 0002](0002-snapshot.md)), which the entry point
passes to it explicitly. The per-run log file is not part of the run result and not an
option's location either: Run writes it to `<data root>/logs/<run ID>-<started at>.log`
and keeps it when the run fails.

### Reproducibility claim

The run config, its provenance and the snapshot in the store reproduce a run
bit-identically on a platform that matches the provenance (OS, libc, CPU architecture
and model, Python build, distributions). Across platforms, results agree only within
tolerance: CPython's `math` uses the system libm, and BLAS libraries pick kernels by CPU
model and sum in thread-dependent order.

No result may depend on the iteration order of sets (string hashing varies with
`PYTHONHASHSEED`). A test runs one golden run in two subprocesses with different
`PYTHONHASHSEED` values and compares the fingerprints of the results.

## Consequences

- A run is identified by what determines it and nothing else; a progress bar or an
  output directory cannot change an ID, and a repeat run checks itself.
- Every result-affecting choice is visible in one file, including costs and seeds;
  verbose run configs are the price, and templates at the Experiments level are the
  expected answer.
- Same config with changed loaded code or environment is a new run; a new commit that
  leaves the loaded code unchanged is the same run, and repeating it checks it.
- Tests and development need no option; runs from changed or untracked code are flagged
  not reproducible and never serve as golden runs.
- Golden runs compare bit-identically only on a matching platform; elsewhere they need a
  tolerance. The golden-run policy is in
  [ADR 0007, Golden run](0007-validation-approach.md#golden-run).
- Constraints: every component interface takes a parameter model that validates and
  normalizes its parameters with no defaults; the framework sets the strategy ID from
  the run config entry; the strategy does not receive it (ADR 0005; #9). The run result
  stores the canonical run config, its ID,
  provenance, the run ID, started at, the reproducible flag and each fee line
  separately; its layout is ADR 0006 (#10). The native backend applies slippage and seeds any randomness from
  its parameters (#16).
- `IbkrFixed` is checked against IBKR's published Fixed examples (interactivebrokers.com,
  Commissions, Stocks, United States, retrieved 2026-11-10), brokerage only with
  regulatory fees set to 0: 100 shares at 25.00 → 1.00; 1,000 shares at 25.00 → 5.00;
  1,000 shares at 0.25 → 2.50. The fixtures leave room for cases from real IBKR
  statements.
- A lockfile for the development environment is good practice but not part of Run; its
  tooling is a separate chore.
- Rules out: defaults in the run config or in components, paths or result-neutral
  settings in the run config, Python code as a run config, global seeding, and a run ID
  that depends on git.
- Open points, not decided here: whether the IBKR cap really wins over the minimum
  (verify against a real IBKR statement); IBKR Tiered (volume tiers, pass-through
  exchange and clearing fees, 0.5% cap); versioned fee schedules with validity dates for
  backtests that span rate changes; borrow rates per instrument or from a borrow-rate
  source; a percentage-of-value commission model; per-component code identities
  ([#106](https://github.com/alphachain-trading/windtunnel/issues/106)); a single root seed for Monte Carlo sweeps; several
  currencies.
