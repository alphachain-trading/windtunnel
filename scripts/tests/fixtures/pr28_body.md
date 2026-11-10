Decides wayfinder ticket #6: what a frozen market-data snapshot is, how it is identified and kept immutable, its format, and where the Stage 1 snapshot comes from. Full decision in [ADR 0002](docs/adr/0002-snapshot.md).

## Decision summary

- **Content:** one source, one exchange, calendar frozen inside; instruments and their data only (groups and universes belong to the run definition). Snapshots are supersets shared by many runs. Stage 1 instrument identity is the ticker.
- **Format:** one directory per snapshot, long-format Parquet: `manifest.json`, `bars`, `dividends`, `splits`, `instruments`, `calendar`. Source-neutral; one importer per source.
- **Identity:** snapshot ID = SHA-256 of `manifest.json`, which lists every file's byte hash, the snapshot request, `source`, `price_basis`, `schema_version`, importer and library versions and creation time. Every build gets a new ID; reuse means referencing an existing ID.
- **Immutability:** temp directory, atomic rename to `<store>/<snapshot-id>/`, writes to an existing ID refused, tree read-only; Run verifies all hashes before the first step. No reader locks.
- **Snapshot store:** configured local directory outside the repo, shared per machine, not a git repo, location is environment configuration. The download cache is separate, mutable and never read by a run.
- **Fail fast:** Run checks that instruments and period lie inside the snapshot and that the price basis matches the strategy's declared basis.
- **Availability time:** every row has `session` and `available_at`; the data view filters on `available_at`. Corporate actions are available at their ex-session open. Unsettled bars are never written.
- **Missing values:** no bar → no row; missing field → null. The snapshot never fills anything; the stale mark is a runtime valuation rule.
- **Price basis:** `split_adjusted` now, schema allows `raw`. Each instrument's bars, dividends and splits come from one source response (`fetched_at` per instrument).
- **Dividends:** booked by Portfolio accounting at the ex-session's daily mark (ADR 0001 step 2); splits are not booked under `split_adjusted`. Split-adjusted price levels contain look-ahead, documented in ADR 0001.
- **Creation:** from a snapshot request by the source's importer; reproducible as a procedure, not in bytes; structural checks only. Unknown `schema_version` rejected, no migration.
- **Stage 1 source:** synthetic snapshots for the tracer bullet and all tests (`source: synthetic`, same writer). Golden-run snapshots are committed under `tests/fixtures/snapshots/<id>/`. A real yfinance snapshot is a separate Stage 1 issue; the legacy snapshot is not imported.
- **Trading calendar:** the snapshot's calendar, limited by the run's period; supersedes the #5 constraint that it is a separate run-definition field.

## Glossary and ADR changes

- `GLOSSARY.md` (own commit): new terms Snapshot, Snapshot ID, Snapshot store, Snapshot request, Source, Download cache, Availability time, Price basis, Corporate action.
- ADR 0001 amended (own commit, still Proposed): step 2 books dividends; new "Dividends" paragraph; trading calendar from the snapshot; snapshot consequence updated; price-level look-ahead consequence added.
- ADR 0002 "Snapshot" added (Proposed).

## Comments to post after merge

**On #8:**

> Constraints from [#6 Snapshot](https://github.com/alphachain-trading/windtunnel/issues/6) ([ADR 0002](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0002-snapshot.md)):
>
> - The run definition holds the full snapshot ID as a required field and no path; the snapshot store's location is environment configuration.
> - A run may use a subset of a snapshot's instruments and period.
> - Lookback history: the run definition has an explicit field for the history the data view may contain before the trading start (e.g. `history_start`), no default.
> - The trading calendar is the snapshot's calendar; this supersedes the earlier constraint from #5 that it is a separate required field of the run definition. The run's period limits it.

**On #9:**

> Constraint from [#6 Snapshot](https://github.com/alphachain-trading/windtunnel/issues/6) ([ADR 0002](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0002-snapshot.md)): a strategy declares the price basis it requires (now `split_adjusted`); Run fails before the first step if the snapshot's price basis differs.

**On #10:**

> Constraint from [#6 Snapshot](https://github.com/alphachain-trading/windtunnel/issues/6) ([ADR 0002](https://github.com/alphachain-trading/windtunnel/blob/main/docs/adr/0002-snapshot.md)): dividend bookings appear as their own line in the run result, like commission and borrow.

## Map updates after merge

"Decisions so far" line:

> - [Snapshot](https://github.com/alphachain-trading/windtunnel/issues/6): content-addressed, read-only, hash-verified on every run; long-format Parquet with split-adjusted bars plus dividend and split events, availability-time stamps, no filling; calendar frozen inside; Stage 1 runs on synthetic snapshots; ADR 0002 proposed.

"Not yet specified" additions (from #6): data-quality checks (OHLC consistency, outliers); several sources or mixing sources within one snapshot; intraday data; the `raw` price basis with split booking; permanent instrument IDs and survivorship bias; several exchanges or calendars; several currencies (Stage 1 assumes USD); sharing snapshots across machines; dividend declaration dates for an earlier availability time.

Fixes #6

🤖 Generated with [Claude Code](https://claude.com/claude-code)

