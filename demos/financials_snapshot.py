"""Financials snapshot: ten large financial stocks, SPY and XLF, ten years, no run.

This is the M5 snapshot of #317. Run it directly (`python demos/financials_snapshot.py`,
or Ctrl+F5 in PyCharm). It builds the snapshot from yfinance once, reuses it on later
starts, and prints the snapshot ID and path, the number of sessions, the calendar time zone
and, per instrument, the bar, dividend and split counts and `fetched_at`. It needs the
extra `windtunnel[yfinance]` and network on the first start. Yahoo data stays local and is
for personal use only; do not share or publish it. The demo uses the normal data root
(ADR 0002, Data root); its snapshot and its download cache are kept. It runs no strategy.

Selection rule (D2 on #317). The ten largest holdings of the Financial Select Sector SPDR
ETF (XLF) with the filing's asset category `EC` (equity common), by percentage of net
assets, as reported in its Form N-PORT for the period ending 2025-12-31 (SEC EDGAR,
accession 0001410368-26-020016), one line per issuer and share class as reported. Ties
would be broken by the larger market value; none occurs. Tickers are spelled as Yahoo knows
them; the share classes (Berkshire Hathaway class B, Visa and Mastercard class A) are
derived from the CUSIPs, the filing names only the issuers. Berkshire Hathaway class B is
`BRK-B` on Yahoo (`BRK.B` in holdings files). Rank, issuer, share of net assets:

 1. BRK-B  Berkshire Hathaway    11.75 %      6. WFC  Wells Fargo        3.73 %
 2. JPM    JPMorgan Chase        11.18 %      7. GS   Goldman Sachs      3.36 %
 3. V      Visa                   7.55 %      8. MS   Morgan Stanley     2.73 %
 4. MA     Mastercard             5.97 %      9. C    Citigroup          2.66 %
 5. BAC    Bank of America        4.71 %     10. AXP  American Express   2.53 %

Together 56.2 % of XLF's net assets. The next holding, Charles Schwab, has 2.13 %.

Listing and calendar: the ten stocks are listed on NYSE, SPY and XLF on NYSE Arca. All are
requested on the XNYS calendar, whose sessions and time zone NYSE Arca shares (D7 on
#198, D4 on #185). The request's `exchange` names that calendar, not a listing venue: its
sessions and time zone must fit every ticker, wherever it is listed (D1 on #185).

Sessions: 2830, from 2014-10-01 to 2025-12-31. The history is 2014-10-01 to 2016-01-04:
317 sessions, counted as in ADR 0005, that is including the period start. The period is
2016-01-04 to 2025-12-31: ten calendar years, 2514 sessions. These are the dates of the M2
demos (D3 on #198); they do not say that a given strategy configuration fits. A run whose
minimum history exceeds the history fails before its first step (ADR 0005); it then starts
its period later in this snapshot or uses a snapshot with an earlier start.

Two selection biases, accepted for M5 (#317) and an open point of ADR 0002 ("permanent
instrument IDs and survivorship bias"). Results on this snapshot are biased, typically
upward (Brown, Goetzmann, Ibbotson and Ross (1992), "Survivorship bias in performance
studies", Review of Financial Studies 5(4)):

- Survivorship: only companies still listed at the period end can be chosen. Financials
  that failed or were acquired during the period, for example the US banks that failed in
  2023, cannot be in a list drawn at the end.
- Look-ahead in the selection: ranking by size at the period end picks the companies that
  grew most over the period, which was not known at its start.

Limits of XLF as the sector factor for these stocks:

- The ten stocks are XLF's ten largest holdings, 56.2 % of its net assets on 2025-12-31, so
  a large part of the sector factor is the stocks themselves and their XLF loadings are
  inflated.
- XLF's composition changes within the period: real estate left Financials in the GICS
  change of September 2016, and V and MA joined XLF only with the 2023 GICS change (they
  were Information Technology before), so for most of the period two of the ten stocks
  were not in the sector ETF.
- Yahoo records XLF's real-estate distribution of September 2016 as a stock split of 1.231
  on 2016-09-19 (with a dividend of 0.0926 on 2016-09-16). The snapshot therefore holds a
  split event for XLF there, and XLF's split-adjusted prices before it are divided by 1.231.

To adapt it, copy the file and change the snapshot request; the parameters are described in
`demos/yfinance_snapshot.py`. Everything here uses only the public windtunnel API.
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

# The ten stocks in rank order (see the selection rule above), then the market and the
# sector ETF as factors.
INSTRUMENTS = tuple(
    Instrument(ticker)
    for ticker in ["BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "C", "AXP", "SPY", "XLF"]
)


def snapshot_request() -> SnapshotRequest:
    return SnapshotRequest(
        instruments=INSTRUMENTS,
        period_start=Session(date(2014, 10, 1)),
        period_end=Session(date(2025, 12, 31)),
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
