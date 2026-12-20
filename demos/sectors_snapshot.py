"""Sectors snapshot: top ten stocks of each SPDR sector ETF, the ETFs and SPY, 2010 to 2026.

Run it directly (`python demos/sectors_snapshot.py`, or Ctrl+F5 in PyCharm). It builds the
snapshot from yfinance once and reuses it on later starts. It prints the snapshot ID and
path, the number of sessions and the calendar time zone. Per instrument it prints the bar,
dividend and split counts and `fetched_at`. It needs the extra `windtunnel[yfinance]`. The
first start also needs network and downloads 122 responses, one per instrument. If Yahoo
limits the rate, run the demo again: the download cache resumes where it stopped. Yahoo
data stays local and is for personal use only. Do not share or publish it. The demo uses
the normal data root. Its snapshot and its download cache are kept. It runs no strategy.

Selection rule. For each of the 11 SPDR sector ETFs, the ten largest issuers still listed
at the snapshot's end, among the holdings with the filing's asset category `EC` (equity
common), by percentage of net assets, as reported in its Form N-PORT for the period ending
2025-12-31 (SEC EDGAR, the accession in each block below). Each issuer counts once, with
its largest line: Alphabet has two lines in XLC, class A and class C, and only class A
`GOOGL` is chosen. Ties would be broken by the larger market value; none occurs (equal
values at two decimals, for example XLC ranks 6 and 7, differ in the filing's full
precision). Tickers are spelled as Yahoo knows them. The share classes are derived from
the CUSIPs, the filings name only the issuers. Berkshire Hathaway class B is `BRK-B` on
Yahoo (`BRK.B` in holdings files). The fund names are those of the filings, "State Street
<Sector> Select Sector SPDR ETF"; "SPDR sector ETFs" is the collective term here. Per ETF,
the ten tickers in rank order with their
share of net assets in percent:

XLB Materials (accession 0001410368-26-020021):
  LIN 13.81, NEM 7.56, CRH 5.80, SHW 5.18, FCX 5.06,
  ECL 4.64, APD 4.56, CTVA 4.50, MLM 4.37, NUE 4.34.
  Together 59.8 %; next: Vulcan Materials 4.20 %.

XLC Communication Services (accession 0001410368-26-020123):
  META 19.75, GOOGL 10.63, NFLX 5.46, CMCSA 4.82, DIS 4.65,
  TTWO 4.62, TMUS 4.62, VZ 4.53, T 4.53, OMC 3.31.
  Together 66.9 %; next: Live Nation Entertainment 2.89 %.
  Electronic Arts (4.46 %) and Warner Bros. Discovery (4.34 %) rank above OMC but were
  delisted in 2026.

XLE Energy (accession 0001410368-26-019987):
  XOM 23.70, CVX 17.60, COP 7.06, WMB 4.58, SLB 4.09,
  EOG 4.06, KMI 3.83, PSX 3.70, VLO 3.54, MPC 3.48.
  Together 75.6 %; next: ONEOK 3.30 %.

XLF Financials (accession 0001410368-26-020016):
  BRK-B 11.75, JPM 11.18, V 7.55, MA 5.97, BAC 4.71,
  WFC 3.73, GS 3.36, MS 2.73, C 2.66, AXP 2.53.
  Together 56.2 %; next: Charles Schwab 2.13 %.

XLI Industrials (accession 0001410368-26-020174):
  GE 6.81, CAT 5.62, RTX 5.15, GEV 3.72, BA 3.56,
  UBER 3.56, UNP 2.87, HON 2.60, ETN 2.59, DE 2.45.
  Together 38.9 %; next: Parker-Hannifin 2.32 %.

XLK Technology (accession 0001410368-26-020063):
  NVDA 14.93, AAPL 13.23, MSFT 11.84, AVGO 5.38, PLTR 3.49,
  AMD 3.00, ORCL 2.82, MU 2.75, CSCO 2.61, IBM 2.38.
  Together 62.4 %; next: Salesforce 2.17 %.

XLP Consumer Staples (accession 0001410368-26-020132):
  WMT 11.42, COST 8.93, PG 7.83, KO 6.33, PM 5.84,
  PEP 4.59, MDLZ 4.48, MO 4.41, CL 4.38, MNST 3.76.
  Together 62.0 %; next: Target 3.05 %.

XLRE Real Estate (accession 0001410368-26-020128):
  WELL 9.98, PLD 9.29, AMT 6.44, EQIX 5.89, SPG 4.73,
  CBRE 4.59, O 4.45, DLR 4.34, PSA 4.34, CCI 4.23.
  Together 58.3 %; next: Ventas 3.97 %.

XLU Utilities (accession 0001410368-26-020130):
  NEE 12.69, CEG 8.37, SO 7.29, DUK 6.92, AEP 4.68,
  SRE 4.37, VST 3.90, D 3.80, EXC 3.34, XEL 3.32.
  Together 58.7 %; next: Entergy 3.13 %.

XLV Health Care (accession 0001410368-26-019995):
  LLY 15.19, JNJ 8.87, ABBV 7.19, UNH 5.32, MRK 4.65,
  ABT 3.88, TMO 3.87, ISRG 3.57, AMGN 3.14, GILD 2.71.
  Together 58.4 %; next: Danaher 2.56 %.

XLY Consumer Discretionary (accession 0001410368-26-020042):
  AMZN 22.93, TSLA 20.74, HD 5.62, MCD 4.43, BKNG 3.96,
  TJX 3.92, LOW 3.10, SBUX 2.20, DASH 1.94, ORLY 1.77.
  Together 70.6 %; next: General Motors 1.74 %.

Each stock is in exactly one top ten. The 11 ETFs are the sector factors, SPY is the
market factor.

Listing and calendar: the stocks are listed on NYSE or Nasdaq, SPY and the 11 ETFs on NYSE
Arca. Each stock is on NYSE or Nasdaq today. Each was on NYSE or Nasdaq in the first annual
report filed from 2010 on, or from its listing on. For LIN, GOOGL, DIS, XOM, ETN and AVGO
that report is a predecessor registrant's. A few stocks were also listed abroad then, for
example on the London Stock Exchange. The ticker is the US line. Only the two ends of the
range were checked, not the listing history between them. All instruments are requested on
the XNYS calendar. NYSE, Nasdaq and NYSE Arca share its sessions and time zone. The
request's `exchange` names that calendar, not a listing venue. Its sessions and time zone
must fit every ticker, wherever it is listed.

Sessions: 4267, from 2010-01-04 to 2026-12-18, the last session that had closed when the
demo was written. A later end is a new request and builds a new snapshot; edit the date to
extend the range, and the old snapshot stays. XLRE starts on its first session in 2015 and
XLC in 2018. Stocks first listed after 2010-01-04 start later; the snapshot has no rows
before an instrument's first bar.

Known limits:

- Survivorship and look-ahead in the selection. The holdings are those of 2025-12-31 for the
  whole range. Only companies still listed at the end can be chosen, and ranking by size at
  the end picks the companies that grew most over the range, which was not known at its
  start. Results on this snapshot are biased, typically upward (Brown, Goetzmann, Ibbotson
  and Ross (1992), "Survivorship bias in performance studies", Review of Financial Studies
  5(4)).
- Static sector membership. Each stock counts in its 2025 sector for the whole history.
  Real estate was in Financials until the GICS change of September 2016, META and GOOGL,
  for example, were outside Communication Services before September 2018, and V and MA
  were Information Technology before the 2023 GICS change. Sector migration is not
  observable with this snapshot.
- The ten stocks are a large share of their sector factor, from 38.9 % (XLI) to 75.6 %
  (XLE) of net assets on 2025-12-31, so their loadings on it are inflated.
- TMUS and LIN carry a predecessor's history under today's ticker. TMUS's bars before
  2013-05-01 are MetroPCS's, and LIN's bars before 2018-10-31 are Praxair's.
- Yahoo records some distributions as stock splits, 24 in this snapshot, for example
  XLF's real-estate distribution of September 2016 as a split of 1.231 on 2016-09-19. The
  snapshot then holds a split event, and the split-adjusted prices before it are divided
  by that factor. HON's split of 0.9535 on 2026-06-29 combines a distribution with a real
  1-for-2 reverse split on the same day.
- Yahoo records MDLZ's spin-off of Kraft Foods Group on 2012-10-02 as a cash dividend of
  14.173 per share. The prices are not adjusted for it, so MDLZ's close falls 34 % that
  day.

To adapt it, copy the file and change the snapshot request; the parameters are described in
`demos/yfinance_snapshot.py`. Everything here uses only the public windtunnel API.
"""

from __future__ import annotations

from collections import Counter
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

# Each sector ETF with its ten tickers in rank order (see the selection rule above). This
# is the demo's own record of which stock belongs to which sector: the snapshot holds no
# groups. The request sorts the instruments.
HOLDINGS: dict[str, tuple[str, ...]] = {
    "XLB": ("LIN", "NEM", "CRH", "SHW", "FCX", "ECL", "APD", "CTVA", "MLM", "NUE"),
    "XLC": ("META", "GOOGL", "NFLX", "CMCSA", "DIS", "TTWO", "TMUS", "VZ", "T", "OMC"),
    "XLE": ("XOM", "CVX", "COP", "WMB", "SLB", "EOG", "KMI", "PSX", "VLO", "MPC"),
    "XLF": ("BRK-B", "JPM", "V", "MA", "BAC", "WFC", "GS", "MS", "C", "AXP"),
    "XLI": ("GE", "CAT", "RTX", "GEV", "BA", "UBER", "UNP", "HON", "ETN", "DE"),
    "XLK": ("NVDA", "AAPL", "MSFT", "AVGO", "PLTR", "AMD", "ORCL", "MU", "CSCO", "IBM"),
    "XLP": ("WMT", "COST", "PG", "KO", "PM", "PEP", "MDLZ", "MO", "CL", "MNST"),
    "XLRE": ("WELL", "PLD", "AMT", "EQIX", "SPG", "CBRE", "O", "DLR", "PSA", "CCI"),
    "XLU": ("NEE", "CEG", "SO", "DUK", "AEP", "SRE", "VST", "D", "EXC", "XEL"),
    "XLV": ("LLY", "JNJ", "ABBV", "UNH", "MRK", "ABT", "TMO", "ISRG", "AMGN", "GILD"),
    "XLY": ("AMZN", "TSLA", "HD", "MCD", "BKNG", "TJX", "LOW", "SBUX", "DASH", "ORLY"),
}

# The market factor, the 11 sector factors, then the 110 stocks.
INSTRUMENTS = tuple(
    Instrument(ticker)
    for ticker in ("SPY", *HOLDINGS, *(stock for stocks in HOLDINGS.values() for stock in stocks))
)


def snapshot_request() -> SnapshotRequest:
    return SnapshotRequest(
        instruments=INSTRUMENTS,
        period_start=Session(date(2010, 1, 4)),
        period_end=Session(date(2026, 12, 18)),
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
    # One pass per table. Scanning every table per instrument made the demo test time out
    # after 120 s (157 s measured, 72.9 s with one pass).
    per_table = {
        name: Counter(table.column("instrument").to_pylist())
        for name, table in (
            ("bars", snapshot.bars),
            ("dividends", snapshot.dividends),
            ("splits", snapshot.splits),
        )
    }
    for row in snapshot.instruments.to_pylist():
        instrument = row["instrument"]
        counts = {name: counter[instrument] for name, counter in per_table.items()}
        print(
            f"{instrument}: {counts['bars']} bars, {counts['dividends']} dividends, "
            f"{counts['splits']} splits, fetched_at {row['fetched_at'].isoformat()}"
        )


if __name__ == "__main__":
    main()
