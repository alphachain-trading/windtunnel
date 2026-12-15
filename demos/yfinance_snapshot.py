"""yfinance snapshot: build a snapshot of real market data, no run.

Run it directly (`python demos/yfinance_snapshot.py`, or Ctrl+F5 in PyCharm). It builds
a snapshot of AAPL and MSFT on the XNYS calendar for 2024 from yfinance once, reuses it
on later starts, and prints the snapshot ID and path, the number of sessions, the calendar
time zone and, per instrument, the bar, dividend and split counts and `fetched_at`. It
needs the extra `windtunnel[yfinance]` and network on the first start.
`demos/first_run.py` shows a run.

To adapt it, copy the file and change the snapshot request. The request parameters:

- `instruments`: the tickers as Yahoo knows them (e.g. `AAPL`).
- `period_start`, `period_end`: the first and last session to cover, both included. The
  period must lie in the past: the last session must have closed before the download.
- `exchange`: the ISO 10383 MIC of the exchange whose trading calendar the snapshot uses
  (e.g. `XNYS`). The calendar's sessions and time zone must fit every ticker; the listing
  venue does not matter (D1 on #185). AAPL and MSFT are listed on Nasdaq, which shares the
  XNYS sessions and time zone. The importer checks part of the fit: a response in another
  time zone, or with a row on a day that is not a session, fails the import; the snapshot's
  data-quality report counts a session without a bar between an instrument's first and
  last bar as a gap. The listing venue is not checked. The calendar must have no breaks;
  an exchange with a lunch break is refused.
- `source_parameters`: `YfinanceParameters()` is empty on purpose. The importer fixes
  daily bars, split-adjusted prices (not dividend-adjusted) and Dividends and Stock
  Splits as corporate actions.

Not a switch in this demo: `build_yfinance_snapshot(..., refresh=True)` downloads every
response again instead of reading the download cache. After a refresh the old snapshot
must be deleted first, because `find_snapshot` refuses two snapshots for one request.

Daily bars only, because the snapshot format is session-based (ADR 0002). Yahoo data
stays local and is for personal use only; do not share or publish it.

The demo uses the normal data root (ADR 0002, Data root). Its snapshot and its download
cache are kept.
Everything here uses only the public windtunnel API.
"""

from __future__ import annotations

from datetime import date

from windtunnel.importers import build_yfinance_snapshot
from windtunnel.kernel import Instrument, Session
from windtunnel.run import configure_console_logging, resolve_data_root
from windtunnel.snapshot import (
    SnapshotRequest,
    YfinanceParameters,
    find_snapshot,
    read_snapshot,
)


def snapshot_request() -> SnapshotRequest:
    return SnapshotRequest(
        instruments=(Instrument("AAPL"), Instrument("MSFT")),
        period_start=Session(date(2024, 1, 2)),
        period_end=Session(date(2024, 12, 31)),
        exchange="XNYS",
        source_parameters=YfinanceParameters(),
    )


def main() -> None:
    configure_console_logging()
    data_root = resolve_data_root()
    data_root.snapshot_store.mkdir(exist_ok=True)

    request = snapshot_request()
    snapshot_id = find_snapshot(data_root.snapshot_store, request)
    if snapshot_id is None:
        snapshot_id = build_yfinance_snapshot(
            data_root.snapshot_store, data_root.download_cache, request
        )

    snapshot = read_snapshot(data_root.snapshot_store, snapshot_id)
    print(f"snapshot ID: {snapshot_id}")
    print(f"snapshot path: {data_root.snapshot_store / snapshot_id}")
    print(f"sessions: {snapshot.calendar.num_rows}")
    print(f"calendar time zone: {snapshot.manifest.calendar_timezone}")
    for row in snapshot.instruments.to_pylist():
        instrument = row["instrument"]
        counts = {
            name: sum(1 for r in table.to_pylist() if r["instrument"] == instrument)
            for name, table in (
                ("bars", snapshot.bars),
                ("dividends", snapshot.dividends),
                ("splits", snapshot.splits),
            )
        }
        print(
            f"{instrument}: {counts['bars']} bars, {counts['dividends']} dividends, "
            f"{counts['splits']} splits, fetched_at {row['fetched_at'].isoformat()}"
        )


if __name__ == "__main__":
    main()
