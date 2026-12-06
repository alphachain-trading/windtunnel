# 0002. Snapshot

## Status

Proposed

Date: 2026-11-10

Amended: 2026-11-13 ([#10](https://github.com/alphachain-trading/windtunnel/issues/10),
[ADR 0006](0006-run-result-contract.md)): the manifest's `schema_version` becomes
`snapshot_schema_version`.

Amended: 2026-11-15 ([PR #71](https://github.com/alphachain-trading/windtunnel/pull/71)): the snapshot store and the download cache live in
fixed subdirectories of one runtime data root, the environment variable
`WINDTUNNEL_DATA`.

Amended: 2026-11-16 ([#72](https://github.com/alphachain-trading/windtunnel/issues/72)): new
paragraph "Time representation"; `available_at` and the calendar's open and close are stored
as `timestamp[ns, UTC]`; the manifest gets `calendar_timezone`.

Amended: 2026-11-16 ([#52](https://github.com/alphachain-trading/windtunnel/issues/52)): the
instrument identifier is opaque; `manifest.json` is stored in its canonical form, so the
snapshot ID is the SHA-256 of the file's bytes; the manifest gets `creation_nonce`; "every
requested instrument present" is defined; new paragraph "Reading"; the writer's guard list
adds calendar sessions unique, key columns non-null, a valid `calendar_timezone`, the
requested period covered by the calendar, and nothing beyond the request.

Amended: 2026-11-17 ([#83](https://github.com/alphachain-trading/windtunnel/issues/83)): the
data root gets the fixed subdirectory `logs/` for per-run log files.

Amended: 2026-11-18 ([#86](https://github.com/alphachain-trading/windtunnel/issues/86)): the
data root has a default, the platform user data directory from `platformdirs`, created on
first use; the precedence is argument, then `WINDTUNNEL_DATA`, then the default; Run logs
the data root and its source; the resolution is public API.

Amended: 2026-11-19 ([#84](https://github.com/alphachain-trading/windtunnel/issues/84)): the data root layout (`snapshots/`, `runs/`, `logs/`) is public through `ResolvedDataRoot`. Until repeat runs ([#64](https://github.com/alphachain-trading/windtunnel/issues/64)), each demo uses its own nested data root `demo-data/<demo>/` and clears its `runs/` and `logs/` at start; afterwards demos use the normal data root.

Amended: 2026-11-20 ([#68](https://github.com/alphachain-trading/windtunnel/issues/68)): `splits.ratio` is the number of new shares per old share: a 2-for-1 split has ratio 2, a 1-for-10 reverse split has ratio 0.1. Every importer maps its source to this meaning.

Amended: 2026-11-21 ([#64](https://github.com/alphachain-trading/windtunnel/issues/64)): demos use the
normal data root; the per-demo data root of #84 is removed.

Amended: 2026-11-23 ([#54](https://github.com/alphachain-trading/windtunnel/issues/54)): the
reader, not Run, verifies the snapshot's integrity; it rejects an unknown
`snapshot_schema_version` before parsing the rest of the manifest.

Amended: 2026-11-24 ([#67](https://github.com/alphachain-trading/windtunnel/issues/67)): golden-run
storage is no longer an open point; it is decided in
[ADR 0007](0007-validation-approach.md#golden-run).

Amended: 2026-11-24 ([#127](https://github.com/alphachain-trading/windtunnel/issues/127)):
the writer stores a data-quality report, `data_quality.json`, in every snapshot (new
paragraph "Data-quality report") and refuses non-finite floats; the snapshot derives no
market data; a search by snapshot request skips snapshots of another
`snapshot_schema_version`; data-quality checks are no longer an open point.

Amended: 2026-11-29 ([#165](https://github.com/alphachain-trading/windtunnel/issues/165)):
Run fails before the first step when the run's instruments have a finding in
`non_positive_price`, `negative_volume` or `inconsistent_ohlc` from `history_start` to
`period_end`; other findings there are logged as warnings. Whether a run fails on the
data-quality report is no longer an open point.

Amended: 2026-12-06 ([#200](https://github.com/alphachain-trading/windtunnel/issues/200)):
the writer refuses a dividend `cash_per_share` or a split `ratio` not greater than 0.

## Context

Every run is bound to a frozen market-data snapshot, and no live data enters a run or a
test ([map #3](https://github.com/alphachain-trading/windtunnel/issues/3)).
[#4](https://github.com/alphachain-trading/windtunnel/issues/4) requires that a snapshot
is never modified and is safe for concurrent readers, because parallel runs in separate
processes read the same snapshot. [ADR 0001](0001-causality-contract.md) requires that
snapshot timestamps mean "available at", that missing prices stay missing, and that the
snapshot chooses a price basis, which decides how StatArb's short-leg dividends are
paid.

Neither candidate backend helps: NautilusTrader's Parquet catalog has no snapshot ID,
content hash or immutability ([NautilusTrader v2 facts](../research/nautilustrader-v2.md)),
and zipline-reloaded converts data into its own bundle format
([engine fallback facts](../research/engine-fallbacks.md)).

The legacy statarb_sim snapshot downloads from yfinance with `auto_adjust=True` and
`actions=False`: total-return-adjusted prices with no corporate-action events, stored
wide (ticker × field) with a date index that means "refers to". It already uses a temp
directory, an atomic rename, read-only permissions and per-file SHA-256 hashes.

The snapshot touches the Engine and every backend, Portfolio accounting, the run
config ([#8](https://github.com/alphachain-trading/windtunnel/issues/8)), the
Strategy interface ([#9](https://github.com/alphachain-trading/windtunnel/issues/9)),
the run result ([#10](https://github.com/alphachain-trading/windtunnel/issues/10)) and
every importer. Terms are used as defined in [GLOSSARY.md](../../GLOSSARY.md).

## Decision

**Content.** A snapshot holds market data for a set of instruments over a period, from
one source and one exchange, with that exchange's trading calendar frozen inside. It
holds no groups, universes or other strategy configuration; those belong to the run
config. Snapshots are meant to be supersets (many instruments, long periods) shared
by many runs and strategies, not one snapshot per run. The instrument identifier is
opaque: no code assumes ticker semantics, and there is no separate symbol field. In
Stage 1 its value is the ticker symbol.

**Format and layout.** We will store each snapshot as one directory of long-format
Parquet tables plus a manifest and a data-quality report:

| File | Content |
|---|---|
| `manifest.json` | file hashes, snapshot request, `source`, `price_basis`, `snapshot_schema_version`, `calendar_timezone`, importer and library versions, creation metadata: creation time and `creation_nonce` (a random UUID4) |
| `data_quality.json` | the data-quality report, in canonical JSON (see Data-quality report) |
| `bars` | instrument, session (`date32`), available_at (`timestamp[ns, UTC]`), open, high, low, close, volume (in the price basis) |
| `dividends` | instrument, ex_session (`date32`), available_at (`timestamp[ns, UTC]`), cash_per_share (in the price basis) |
| `splits` | instrument, ex_session (`date32`), available_at (`timestamp[ns, UTC]`), ratio (new shares per old share) |
| `instruments` | instrument, fetched_at and per-instrument attributes |
| `calendar` | sessions (`date32`) with open and close times (`timestamp[ns, UTC]`) |

The format is source-neutral; each source has its own importer that maps to it.

**Availability time.** Every timestamp in a snapshot is an availability time. A bar's
`available_at` is the close of its session from the calendar; the data view filters on
`available_at`, never on `session`. A dividend or split is available at its
ex-session's open, because the source gives no declaration date. A session's bar is
never written while that session is still open.

**Time representation.** Every point in time (`available_at`, calendar open and close,
decision time, fills, creation times) is a timezone-aware UTC instant. Ordering, causality
and simultaneity are decided on UTC instants only, never on local times. A session is a
label of its calendar: a `date`, the exchange's local trading date. It is looked up in the
snapshot's calendar, never computed from a timestamp; neither the UTC nor the local date of
an instant is its session. Local time zones appear only at two edges: the importer
(exchange time to UTC) and presentation (UTC to a display time zone). The display time zone
is a presentation setting and never part of a run config, a run result or an ID. In
storage, `available_at` and the calendar's open and close are Parquet `timestamp[ns, UTC]`,
and the manifest holds `calendar_timezone`, the exchange's IANA time zone name (e.g.
`America/New_York`).

**Missing values.** A session without a bar for an instrument (halt, not yet listed,
delisted) has no row; a single missing field is null. The snapshot never fills or
interpolates, and derives no market data; the data-quality report only describes the
stored bars. The stale rule of the mark-to-market (ADR 0001) is a runtime valuation rule
in Portfolio accounting and stores nothing; the strategy sees a gap as a gap.

**Data-quality report.** The writer computes a report on `bars`, deterministic from the
snapshot's tables, and stores it as `data_quality.json` in the canonical form. It only
reports: it never fills, corrects or rejects. It holds `outlier_threshold` and, under
`instruments`, per instrument `bars` (the number of bars) and every category, zeros
included. A category holds `count` and `example_sessions`, the first 5 sessions in
ascending order. The categories are `gaps` (calendar sessions without a bar between the
instrument's first and last bar); `nulls`, per column; `non_positive_price` (a price ≤ 0);
`negative_volume`; `zero_volume`; `inconsistent_ohlc` (high below open or close, low above
open or close, or low above high); and `outliers`. A bar counts at most once per category,
and once per column in `nulls`. A comparison with a null operand is skipped; a bar with a
null field is not a gap. An outlier is a bar with `abs(close / previous_close - 1) >
outlier_threshold` (0.3), where `previous_close` is the close of the instrument's last
earlier bar with a non-null close > 0, across gaps. Split ex_sessions are not skipped:
under `split_adjusted` a correctly adjusted split shows no jump, so a jump there is a
finding. `outliers` also holds `returns`, the number of returns computed, and the signed
`min` and `max` of the outlier returns, null without outliers. All-zero volume
(`zero_volume` equal to `bars`) usually means that the source has no volume for the
instrument. The report never rejects a snapshot; Run refuses a run on some of its
categories (see Validation before the first step).

**Price basis.** The manifest's `price_basis` is `split_adjusted` now, and the snapshot schema
allows `raw` later. Prices and dividends are split-adjusted, not dividend-adjusted;
splits are kept as events for auditability and a later raw reconstruction. A
split-adjusted series changes with every new split, so an importer takes each
instrument's bars, dividends and splits from one source response and records its fetch
time as `fetched_at`; the snapshot ends before the earliest `fetched_at`.

**Identity.** The snapshot ID is the SHA-256 of the canonical `manifest.json`, which
lists the SHA-256 of the bytes of every other file. The canonical form follows the rules of
[ADR 0004](0004-run-config-and-provenance.md), Canonical form: JSON with sorted keys, no
whitespace, UTF-8, floats in their shortest round-trip form, ISO dates and instants, and
no NaN or infinity. `manifest.json` is written to disk in exactly this form, so the ID is
the SHA-256 of the file's bytes. Because the manifest includes creation metadata, every
build gets a new ID, even for identical data; `creation_nonce` makes this hold regardless
of the clock's resolution. Reuse means referencing an
existing snapshot ID, not rebuilding and relying on deduplication. The run config
holds the full snapshot ID and no path; the run result records it.

**Immutability, guaranteed rather than promised.** The writer builds a snapshot in a
temporary directory, then renames it atomically to `<store>/<snapshot-id>/`. It refuses
to write to an existing ID and makes the tree read-only. The reader verifies every file
hash against the manifest, and the manifest against the ID, on every read and fails on any
mismatch, so a run fails before its first step. Readers take no locks; parallel runs are
safe because nothing writes after the rename. Permissions only guard against accidents;
the hash check is the guarantee.

**Data root.** All runtime data lives under one data root, a local directory outside the
code repository, with the fixed subdirectories `snapshots/` (snapshot store), `runs/` (run
result base directory, [ADR 0004](0004-run-config-and-provenance.md)), `logs/` (per-run log
files) and `download_cache/`. The resolution lives in the Run layer and is public API
(`resolve_data_root`), so Run, a later CLI, scripts and demos resolve the data root the same
way. The order is: an explicit argument, then the environment variable `WINDTUNNEL_DATA`,
then the default. The default is the platform's user data directory from `platformdirs` (on
Linux `$XDG_DATA_HOME/windtunnel`, i.e. `~/.local/share/windtunnel`). There is one default
for everything; no default is relative to the repository, a script or the working
directory. The default is created on first use. An explicit data root (argument or
variable) that does not exist fails fast with a message naming its source, so a typo never
creates a new data root. Run logs the data root and its source at the start of every run.
The snapshot reader and writer and Persistence receive explicit paths, so tests pass
`tmp_path` and never depend on the variable or the default. The data root is never part of
the run config.

**Reading.** The reader loads a snapshot by ID from a snapshot store into an immutable
in-memory snapshot: its ID, the typed manifest, the typed data-quality report and one
Arrow table per table (`bars`, `dividends`, `splits`, `instruments`, `calendar`), in the
long format of the files. It verifies the manifest and every file hash and rejects an
unknown `snapshot_schema_version` (see Immutability, Schema evolution). It does not pivot
or convert; building the dense data view is the Engine's job.

**Snapshot store.** The snapshot store is the `snapshots/` subdirectory of the data root,
shared by all runs on the machine. It is not a git repository. The download cache
(`download_cache/`), holding raw source responses, is separate, mutable and never read by
a run. The log directory (`logs/`) holds one log file per run, `<run ID>-<started at>.log`;
it is outside every run result, mutable and never read by a run.

**Validation before the first step.** Run fails fast if the run config's
instruments or period are not contained in the snapshot, or if the snapshot's price
basis differs from the one the strategy declares. It also fails if the run's instruments
have a finding in `non_positive_price`, `negative_volume` or `inconsistent_ohlc` from
`history_start` to `period_end`, both included: values no market can produce. The range
starts at `history_start` because a refit reads data before the period. The error names
each instrument and category with its count and first session. The stored report counts
over each instrument's whole span and keeps only the first sessions, so Run recomputes the
report on the bars of the run's instruments in that range with the writer's function.
The other categories do not fail the run: gaps and nulls are handled by fixed Engine rules
or by the strategy (ADR 0005), zero volume and large moves are real market events. Each of
them with a count above zero in that range is logged as a warning in the run log, with
the instrument, the count and the first session.

**Trading calendar.** A run's trading calendar is the snapshot's calendar, limited by
the run's period. It is fully determined by the snapshot ID, so it is explicit without
being a separate field of the run config.

**Creation.** A snapshot is built from a snapshot request by the source's importer. Its
creation is reproducible as a procedure, not in its bytes, because sources revise their
data. Before writing, the writer checks only structure and single values: unique
(instrument, session), sessions present in the calendar, calendar sessions unique,
`available_at` consistent with the calendar, column types, key columns non-null, float
columns finite (no NaN or infinity), dividend `cash_per_share` and split `ratio` greater
than 0, `calendar_timezone` a valid IANA time zone name, every requested instrument
present, the requested period covered by the calendar, and nothing beyond the request. An
instrument is present when it has a row in `instruments` and at least one bar within the
requested period. Nothing beyond the request means that `bars`, `dividends`, `splits` and
`instruments` hold rows only for requested instruments, and every session and ex-session
lies within the requested period; the calendar is exempt, because the period-covered check
needs a session at or before the period start (e.g. when the period starts on a weekend).
The writer refuses on any failed check. It then computes the data-quality report; a report
that the canonical form cannot hold (an infinite outlier return) is refused too.

**Synthetic snapshots.** Synthetic data is a source (`synthetic`, with generator
parameters and seed in the snapshot request) and goes through the same writer. Tests
build synthetic snapshots into a temporary store and do not depend on their IDs. A
snapshot a golden run references is committed as frozen files under
`tests/fixtures/snapshots/<snapshot-id>/`, kept small and regenerated only deliberately,
because its ID must stay stable and Parquet bytes are not guaranteed to be identical
across library versions.

**Schema evolution.** A loader rejects an unknown `snapshot_schema_version`. A search for
a snapshot by its snapshot request skips snapshots of another version, reading the version
before the rest of the manifest. There is no in-place migration; a new snapshot schema
means building a new snapshot.

**Stage 1 source.** The tracer bullet and all tests run on synthetic snapshots. A real
snapshot from yfinance through its importer is a separate Stage 1 issue. The legacy
snapshot is not imported: its prices are total-return-adjusted and it stores no events.

## Consequences

- A run is pinned to its data by one ID, verifiable on every run; corrupted or edited
  snapshots fail loudly instead of changing results.
- Short-leg dividends are booked explicitly by Portfolio accounting at the ex-session's
  mark-to-market (ADR 0001); split events are not booked under `split_adjusted`.
- Split-adjusted price levels contain look-ahead: a level at t already reflects later
  splits. Strategies must not rely on absolute price levels until a `raw` snapshot
  exists; a source with raw prices and split events can produce both bases.
- Dividends become visible to the strategy later than in reality (at the ex-session
  open), which is conservative.
- Identical data built twice gives two IDs; golden runs need committed snapshot
  fixtures.
- The run config needs no calendar field and no snapshot path (#8); strategies
  declare a price basis (#9); the run result shows dividends as their own line (#10).
- Rules out: filled or derived market data in a snapshot, editing a snapshot in place,
  snapshots spanning several sources or exchanges, and using the download cache in a
  run.
- Open points, not decided here: several sources or mixing sources within one
  snapshot; intraday data; the `raw` price basis with split booking; permanent
  instrument IDs and survivorship bias;
  several exchanges or calendars (preferred direction, not a decision: a snapshot stays
  single-exchange; multi-market runs use several snapshots); several currencies (Stage 1 assumes USD); sharing
  snapshots across machines (rsync, object storage); dividend declaration dates for an
  earlier availability time.
