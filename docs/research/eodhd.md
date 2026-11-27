# EODHD facts: plans, licence, data format, delistings

Research for [#75](https://github.com/alphachain-trading/windtunnel/issues/75),
part of the map [#3](https://github.com/alphachain-trading/windtunnel/issues/3). It
supplies facts for choosing a source with delisted instruments. It makes no
recommendation.

- **Retrieved:** 2026-11-16 (documentation); spike on the free plan 2026-11-25.
- **Method:** reading of EODHD's own pricing, help centre and API documentation pages
  (sources below), then a spike on the free plan: 17 API calls on 2026-11-25 (the two
  symbol lists, EOD for 7 delisted tickers, dividends for 3 delisted and 1 active ticker,
  splits for 3 delisted and 1 active ticker), all HTTP 200. Findings are marked
  *verified* (observed in the spike), *inferred* (a conclusion from the reading or from
  the spike sample, not a statement made by a source) or *not testable on the free
  plan*. The spike sample is small (7 EOD series); counts are exact for the two symbol
  lists only. This document records no EODHD price, volume or other data value. Recheck
  prices and terms before buying.

## Summary

| Criterion | EODHD | Status |
| --- | --- | --- |
| Delisted instruments | Listed per exchange with `delisted=1`, queried through the same endpoints as active ones; works on the free plan within its one-year EOD window (*verified*) | Met |
| Splits and dividends for delisted instruments | Returned for 2026 delistings (*verified*); documented as only for instruments delisted in 2018 or later, before 2018 EOD only (*not testable on the free plan*) | Partly met |
| Raw OHLC plus split events | EOD OHLC is raw; split and dividend endpoints exist | Met |
| Permanent instrument ID | None; tickers are reused after delisting and the delisted entry gets an `_old`, `_old1` … suffix (*verified* in the lists, stability of the numbering unknown); ISIN on 31.5 % of delisted entries (*verified*) | Not met |
| Ticker renames | Symbol change history, US exchanges only | Met for US |
| Download volume | 100,000 calls per day; full history of one ticker is 1 call | Not a bottleneck |
| Keeping data after cancelling | Allowed for private, non-commercial use; no deletion duty | Met |
| Data or derived results in a public repository | Redistribution prohibited; publishing derived results needs clarification with sales | Not allowed / unclear |
| Historical index membership | Not covered here; obtained from another source | Out of scope |

## Plans and prices (personal plans)

| Plan | Monthly | Yearly | Relevant content |
| --- | --- | --- | --- |
| Free (Sandbox) | $0 | – | EOD 1 year (*verified*: exactly 365 days), splits and dividends without that cap (*verified*), both symbol lists, 20 calls per day (not checked, see Limits) |
| Historian (EOD Historical All-World) | $19.99 | $199.00 | EOD 30+ years, splits and dividends |
| Active Trader (EOD + Intraday All-World Extended) | $29.99 | $299.90 | adds intraday |
| Equity Analyst (Fundamentals Data Feed) | $59.99 | $599.90 | fundamentals, **no** EOD prices |
| ALL-IN-ONE | $99.99 | $999.90 | everything |

- All plans include 500 bonus calls.
- Monthly plans have a one-month minimum; payments are final and non-refundable.
- *Inferred:* Historian covers windtunnel's daily-bar needs (EOD, splits, dividends,
  delisted instruments).
- The pricing page does not state per plan whether delisted data is included; the free plan returns the delisted symbol list and delisted EOD (*verified*).

## Limits

- Paid plans: 100,000 API calls per day, 1,000 requests per minute; the daily limit
  resets at midnight GMT. Free plan: 20 calls per day (documented; the spike made 17
  calls without a refusal and did not read a call counter, so the limit and its reset
  are *not verified*).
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
- Bars (*verified*): objects with `date` (string, `YYYY-MM-DD`), `open`, `high`, `low`,
  `close`, `adjusted_close` (numbers; whole values come as JSON integers, so a type
  check must accept both) and `volume` (integer), sorted ascending without duplicate
  dates. Weekdays without a bar were exactly the US market holidays in all 7 series.
- Splits, `/splits/{T}.US` (*verified*): objects with `date` (string) and `split`
  (string `<new>/<old>` with six decimals: `2.000000/1.000000` is a 2:1 split,
  `1.000000/15.000000` a 1:15 reverse split). No currency and no separate ex-date,
  effective-date or declaration-date field. Same fields for active and delisted tickers.
  Whether `date` is the ex-date or the first split-adjusted session is *not established*:
  against the companies' announced dates two matched and two were one day later.
- Dividends, `/div/{T}.US` (*verified*): objects with `date`, `declarationDate`,
  `recordDate`, `paymentDate` (strings), `period` (string, seen: `Quarterly`, `Other`),
  `value` and `unadjustedValue` (numbers) and `currency` (string, `USD` throughout).
  `recordDate` and `period` can be `null`. `value` differs from `unadjustedValue` for
  a ticker with past splits (split-adjusted); which of the two matches a split-adjusted
  price basis was not checked. Announced future dividends are included (one record dated
  after the retrieval date). Same fields for active and delisted tickers.
- The free plan does not cap splits and dividends to its one-year EOD window: records
  from 2000 (splits) and 2005 to 2023 (first dividend, by ticker) were returned
  (*verified*).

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
  close are equal and volume is 0. In the spike 3 of 7 delisted series end with such a
  run, and the run is 1 to 3 bars long (see question 3). No delisting reason field is
  documented or present in the symbol list (*verified*); Fundamentals `General.IsDelisted`
  confirms a delisting.
- A ticker that seems delisted may have been renamed; the symbol change history
  (`old_symbol`, `new_symbol`, `effective`) covers US exchanges only.

## Instrument identity

- Tickers are reused: after a delisting, the code is free for a newly listed company.
- The symbol list carries an `Isin` field "if available"; missing values are `null`.
  Coverage in the spike: 36,261 of 50,441 active entries (71.9 %) and 19,033 of 60,510
  delisted entries (31.5 %) (*verified*).
- A reused ticker's older history is coded on the delisted entry with a suffix on the
  code: `_old`, `_old1` … `_old4` (*verified* in the list; the documentation does not
  describe it). Whether the numbering stays stable across later reuses is unknown.

## Spike findings (free plan, 2026-11-25)

Answers to the open questions of the first version of this document. Request paths carry
`fmt=json` and no token; all calls returned HTTP 200.

1. **Delisted symbols and EOD on the free plan.** *Verified.* Yes to both.
   `/exchange-symbol-list/US?delisted=1` returned 60,510 entries (active list: 50,441).
   `/eod/{T}.US` returned data for all 7 delisted tickers tested (acquisitions,
   take-privates and one bankruptcy, last bars between 2026-02-04 and 2026-11-10); every
   series starts 365 days before the call date, whatever its listing age.
2. **Reused tickers and ISIN coverage.** *Verified* (counts from the two lists); the
   reading of the suffix as the reuse coding is *inferred*.
   - The two lists share no code and neither has a duplicate code. The delisted entry of
     a reused ticker carries the suffix `_old`, `_old1` … `_old4`: 2,039 entries (`_old`
     1,865; `_old1` 113; `_old2` 56; `_old3` 4; `_old4` 1). 1,420 have the base code on
     the active list; 99 bases have more than one `_old*` entry. 619 have no active base
     (cause unknown).
   - Both lists have the same fields: `Code`, `Name`, `Country`, `Exchange`, `Currency`,
     `Type`, `Isin`. Of the 1,420 `_old*` entries with an active base: same `Exchange`
     for 773; both ISINs present for 501, different for 438 and equal for 63.
   - ISIN coverage: active 71.9 % (36,261 of 50,441), delisted 31.5 % (19,033 of 60,510);
     common stock only 66.0 % (11,548 of 17,508) and 25.1 % (8,398 of 33,452).
   - An ISIN is not unique per entry: 503 ISINs occur on 2 to 4 delisted entries, and
     810 ISINs appear in both lists.
   - Not tested: whether `/eod/{CODE}_old.US` resolves and returns the older history.
3. **Placeholder bars.** *Verified* for the 7 series; the detection rule is *inferred*.
   - 3 of 7 series end with a run of 1 to 3 bars with open = high = low = close and
     volume 0, and close equal to the previous bar's close. The run starts on the first
     non-trading day and continues on consecutive weekdays. 3 of 5 acquisitions and
     take-privates have a run, the bankruptcy has none.
   - Flat bars are not always placeholders: one series ends with a flat bar with
     non-zero volume, and one has a flat bar with non-zero volume mid-series.
   - Identification besides the OHLC values: volume 0, close equal to the previous
     bar's close (all 6 placeholder bars), a trailing position, a date on or after the
     delisting. The list carries no delisting date to anchor on (question 4).
4. **Instruments delisted before 2018.** *Not testable on the free plan*, because its
   EOD window is one year. Only checked: the symbol list has no delisting date or any
   other date field (*verified*).
5. **Split and dividend format.** *Verified* for fields and types, *inferred* for date
   semantics; see Data format. Delisted tickers (KPTI, MRSN, GBIO for splits; KVUE, KW,
   JHG for dividends) and an active control (APH) have the same fields. No call
   returned an empty array.

### Observed free-plan limits against the first version of this document

| Item | First version | Observed |
| --- | --- | --- |
| Delisted symbol list | open | returned, full list in one call |
| EOD history | 1 year | exactly 365 days back from the call date |
| Splits and dividends | "splits and dividends", window unclear | full history, not capped to the window |
| Delisted splits and dividends | 2018 or later delistings | returned for 2026 delistings; earlier not testable |
| Calls per day | 20 | 17 calls made, none refused; counter not read, limit not verified |
| Last bar of a delisted series | one flat bar, volume 0 | a run of 1 to 3 such bars in 3 of 7 series |
| Reused tickers | not documented | `_old`, `_old1` … suffix on the delisted entry |

"Active" in the symbol list means a current listing anywhere: a name delisted from an
exchange that now trades over the counter can appear on the active list (*verified* for
one name).

### Relevance for halts versus delistings (#40)

- The weekdays missing inside the 7 series were exactly the US market holidays; no
  unexplained gap before a series ended and no halt was visible (*verified*, small
  sample). Whether a halt shows as a gap or as a flat bar was not observed.
- A trailing placeholder run can extend a series up to 3 bars past the last real
  session. With no delisting date in the symbol list, the last real session has to be
  inferred from the bars (*inferred*).

## Sources

- [Pricing](https://eodhd.com/pricing)
- [API limits and bulk downloads](https://eodhd.com/help/limits)
- [API limits: daily calls, rate limits and costs](https://eodhd.com/financial-apis/api-limits)
- [Personal use and licensing](https://eodhd.com/help/personal-use)
- [Storage, retention and cancellation](https://eodhd.com/help/storage)
- [Data methodology](https://eodhd.com/help/methodology)
- [Delisted stock companies data](https://eodhd.com/financial-apis/delisted-stock-companies-data-2)
- [Review: delisted stock companies data](https://eodhd.com/financial-apis/review-delisted-stock-companies-data)
