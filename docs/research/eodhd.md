# EODHD facts: plans, licence, data format, delistings

Research for [#75](https://github.com/alphachain-trading/windtunnel/issues/75),
part of the map [#3](https://github.com/alphachain-trading/windtunnel/issues/3). It
supplies facts for choosing a source with delisted instruments. It makes no
recommendation.

- **Retrieved:** 2026-11-16.
- **Method:** reading of EODHD's own pricing, help centre and API documentation pages
  (sources below). **Nothing was downloaded or run.** Findings marked *inferred* are
  conclusions from that reading, not statements made by a source. Recheck prices and
  terms before buying.

## Summary

| Criterion | EODHD | Status |
| --- | --- | --- |
| Delisted instruments | Listed per exchange with `delisted=1`, queried through the same endpoints as active ones | Met |
| Splits and dividends for delisted instruments | Only for instruments delisted in 2018 or later; before 2018 EOD only | Partly met |
| Raw OHLC plus split events | EOD OHLC is raw; split and dividend endpoints exist | Met |
| Permanent instrument ID | None documented; tickers are reused after delisting; ISIN only "if available" | Not met |
| Ticker renames | Symbol change history, US exchanges only | Met for US |
| Download volume | 100,000 calls per day; full history of one ticker is 1 call | Not a bottleneck |
| Keeping data after cancelling | Allowed for private, non-commercial use; no deletion duty | Met |
| Data or derived results in a public repository | Redistribution prohibited; publishing derived results needs clarification with sales | Not allowed / unclear |
| Historical index membership | Not covered here; obtained from another source | Out of scope |

## Plans and prices (personal plans)

| Plan | Monthly | Yearly | Relevant content |
| --- | --- | --- | --- |
| Free (Sandbox) | $0 | – | EOD 1 year, splits and dividends, 20 calls per day |
| Historian (EOD Historical All-World) | $19.99 | $199.00 | EOD 30+ years, splits and dividends |
| Active Trader (EOD + Intraday All-World Extended) | $29.99 | $299.90 | adds intraday |
| Equity Analyst (Fundamentals Data Feed) | $59.99 | $599.90 | fundamentals, **no** EOD prices |
| ALL-IN-ONE | $99.99 | $999.90 | everything |

- All plans include 500 bonus calls.
- Monthly plans have a one-month minimum; payments are final and non-refundable.
- *Inferred:* Historian covers windtunnel's daily-bar needs (EOD, splits, dividends,
  delisted instruments).
- The pricing page does not state per plan whether delisted data is included.

## Limits

- Paid plans: 100,000 API calls per day, 1,000 requests per minute; the daily limit
  resets at midnight GMT. Free plan: 20 calls per day.
- The full history of one ticker from the End-of-Day API costs 1 call. A whole exchange
  for a single day from the Bulk API costs 100 calls.
- Systematic downloading during a subscription has no extra restrictions within the
  limits.
- *Inferred:* every US ticker × (EOD, dividends, splits) fits in about one day of calls.

## Licence (personal plans)

The Terms and Conditions, section "Personal and Commercial Use of Information", are the
only governing document for personal plans.

**Allowed**

- Use by one individual for their own investments with their own capital.
- Private research, backtesting, paper trading and own software that runs only for the
  subscriber.
- Storing, transforming and analysing the data locally, including databases and backups.
- Keeping data downloaded during the subscription after cancelling, for private,
  non-commercial use; the Terms contain no deletion requirement and no deadline. New data
  needs an active plan.
- Keeping provenance records (source values, tickers, dates, retrieval timestamps,
  hashes) and derived research outputs indefinitely, for own use.

**Prohibited**

- Redistributing, displaying to others or reselling the data, in original or repackaged
  form, including screenshots; this continues after cancelling.
- Sharing the account or API key with anyone.
- Use for a business, clients or work, including before a launch.

**Unclear; ask sales (sales@eodhistoricaldata.com) first**

- Publishing derived results (rankings, signals, backtest statistics): transforming or
  aggregating the source values does not automatically permit publication.
- Open-source projects that use the data: the help centre has no answer.

**Consequences for windtunnel** (*inferred*; the repository is meant to become public)

- No EODHD data in the repository, including test fixtures and golden-run snapshots.
- An importer test fixture in EODHD's response format is hand-built, not a recorded
  response.
- Publishing performance results computed on EODHD data needs clarification first.

## Data format (End-of-Day API)

- `open`, `high`, `low`, `close` are raw prices of the regular session, adjusted for
  neither splits nor dividends.
- `adjusted_close` is adjusted for splits and dividends (CRSP methodology).
- `volume` is adjusted for splits only, so it does not match raw OHLC.
- Split-adjusted OHLC is available from the Technical API with
  `function=splitadjusted`.
- *Inferred:* raw OHLC plus split events allow both price bases of
  [ADR 0002](/docs/adr/0002-snapshot.md), `split_adjusted` now and `raw` later.

## Delisted instruments

- Two steps: `exchange-symbol-list/{EXCHANGE}?delisted=1` returns only the inactive
  symbols (1 call); the End-of-Day, Fundamentals, Dividends, Splits and Intraday
  endpoints then work as for active tickers.
- Coverage by delisting date:
  - before 2018: EOD only (no splits, dividends or fundamentals);
  - 2018 or later: EOD, fundamentals, dividends, splits;
  - 2021 or later: also intraday.
- *Inferred:* for instruments delisted before 2018 a split-adjusted series cannot be
  built from raw OHLC; only `adjusted_close`, which mixes splits and dividends, remains.
  This affects the 2008 financial crisis.
- Last bar: the documented ATVI.US example ends with one bar where open, high, low and
  close are equal and volume is 0. No delisting reason field is documented;
  Fundamentals `General.IsDelisted` confirms a delisting.
- A ticker that seems delisted may have been renamed; the symbol change history
  (`old_symbol`, `new_symbol`, `effective`) covers US exchanges only.

## Instrument identity

- Tickers are reused: after a delisting, the code is free for a newly listed company.
- The symbol list carries an `Isin` field "if available"; the documented example shows
  `null` for one ticker.
- How EODHD distinguishes a reused ticker's two histories is not documented.

## Open questions for a spike on the free plan

1. Does the free plan return delisted symbols and their EOD within its one-year window?
2. How are reused tickers coded, and how complete is the ISIN coverage?
3. How often do placeholder bars end a delisted series, and how can they be detected?
4. How to handle instruments delisted before 2018 (EOD only)?
5. Format of split and dividend records (ratio, ex-date, currency).

## Sources

- [Pricing](https://eodhd.com/pricing)
- [API limits and bulk downloads](https://eodhd.com/help/limits)
- [API limits: daily calls, rate limits and costs](https://eodhd.com/financial-apis/api-limits)
- [Personal use and licensing](https://eodhd.com/help/personal-use)
- [Storage, retention and cancellation](https://eodhd.com/help/storage)
- [Data methodology](https://eodhd.com/help/methodology)
- [Delisted stock companies data](https://eodhd.com/financial-apis/delisted-stock-companies-data-2)
- [Review: delisted stock companies data](https://eodhd.com/financial-apis/review-delisted-stock-companies-data)
