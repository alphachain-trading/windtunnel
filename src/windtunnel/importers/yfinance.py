"""The yfinance importer (ADR 0002, Stage 1 source and Price basis; #68).

`build_yfinance_snapshot` builds a snapshot from one yfinance response per instrument:

- **Calendar.** The exchange's trading calendar comes from `exchange_calendars`, named by
  the snapshot request's `exchange` as an ISO 10383 MIC (e.g. `XNYS`). Sessions with
  their open and close (including early closes) are frozen into the snapshot; the
  calendar is never derived from the bars. A calendar with breaks fails explicitly.
- **Prices.** yfinance's `Open`, `High`, `Low`, `Close` and `Volume` with
  `auto_adjust=False` are split-adjusted, not dividend-adjusted, which is the price basis
  `split_adjusted`. `Adj Close` (dividend-adjusted) is not used.
- **Corporate actions.** `Dividends` (split-adjusted cash per share) and `Stock Splits`
  (new shares per old share, the snapshot's meaning of `ratio`); 0 means no event.
- **Download.** A download that fails with an `OSError` (every transport failure of
  curl_cffi is one) is attempted up to 3 times in total, waiting 1 s and then 2 s; each
  failed attempt is logged as a warning (#128). A rate limit (`YFRateLimitError`), an
  error that may mean "no data" (yfinance reports HTTP 5xx and missing data alike) and
  any other exception are not retried, nor is a mapping error. Retries are not recorded
  in the snapshot.
- **Consistency.** A source row on a date that is not a session fails the import. A
  session in the requested period where no instrument has a bar is logged as one
  warning listing those sessions, not a failure.
- **fetched_at.** Each instrument's response is fetched once and its fetch time is
  recorded as `fetched_at`. The snapshot ends before the earliest `fetched_at`: the
  import fails unless the last requested session closed before now (checked before
  downloading) and before the earliest `fetched_at` of all responses, cached ones
  included (checked before writing; `refresh=True` downloads again).
- **Download cache.** Raw responses that passed mapping are kept in the download cache
  under `yfinance/<instrument>/<period start>_<period end>.parquet`, with their fetch
  time. A response is cached only after it has been mapped, so a malformed response
  leaves no entry (#128). An import reuses a cached response, mapping it again, unless
  `refresh` is set. No run reads the cache.

Tests and the real entry point differ only in `yfinance.Ticker`, which tests replace.
"""

from __future__ import annotations

import logging
import math
import os
import time
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.importers.errors import SourceResponseError
from windtunnel.kernel import Instrument
from windtunnel.snapshot import (
    SnapshotContent,
    SnapshotRequest,
    SnapshotRequestError,
    YfinanceParameters,
    schema,
    write_snapshot,
)

try:
    import exchange_calendars  # type: ignore[import-untyped]  # no stubs or py.typed
    import pandas as pd
    import yfinance  # type: ignore[import-untyped]  # no stubs or py.typed
except ImportError as exc:  # pragma: no cover - depends on the installed extras
    raise ImportError(
        "windtunnel.importers.yfinance needs the extra: pip install 'windtunnel[yfinance]'"
    ) from exc

SOURCE = YfinanceParameters.SOURCE
CACHE_SUBDIR = SOURCE
_FETCHED_AT_KEY = b"windtunnel.fetched_at"

_PRICE_COLUMNS = ("Open", "High", "Low", "Close", "Volume")
_REQUIRED_COLUMNS = frozenset({*_PRICE_COLUMNS, "Dividends", "Stock Splits"})
# Columns a response may carry that the importer does not use. `Capital Gains` (funds) is
# accepted only when it is zero everywhere; anything else fails explicitly.
_UNUSED_COLUMNS = frozenset({"Adj Close"})
_CAPITAL_GAINS = "Capital Gains"
_MAX_EXAMPLES = 5
# Waits between the attempts of a download that fails with an OSError; one more attempt
# than waits.
_BACKOFF_SECONDS = (1.0, 2.0)

_logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _wait(seconds: float) -> None:
    time.sleep(seconds)


def build_yfinance_snapshot(
    store: Path, download_cache: Path, request: SnapshotRequest, *, refresh: bool = False
) -> str:
    """Build a snapshot from yfinance into a snapshot store; returns its snapshot ID.

    `store` is the snapshot store and `download_cache` the download cache, e.g.
    `resolve_data_root().snapshot_store` and `.download_cache`. With `refresh`, every
    response is downloaded again and replaces its cache entry.

    Raises `SnapshotRequestError` for a request this importer cannot serve,
    `SourceResponseError` when yfinance fails (after its retries) or its response cannot
    be mapped, and the writer's `SnapshotWriteError` when a structural or single-value
    check fails.
    """
    if not isinstance(request.source_parameters, YfinanceParameters):
        raise SnapshotRequestError(f"not a yfinance snapshot request: source {request.source!r}")
    calendar = _calendar(request)
    last = calendar.last_session_in(request)
    now = _utc_now()
    if not calendar.closes[last] < now:
        raise SnapshotRequestError(
            f"the requested period ends with session {last}, which closes at "
            f"{calendar.closes[last].isoformat()}, not before now ({now.isoformat()})"
        )

    bars: list[dict[str, object]] = []
    dividends: list[dict[str, object]] = []
    splits: list[dict[str, object]] = []
    fetched: dict[Instrument, datetime] = {}
    for instrument in request.instruments:
        mapped, fetched_at = _response(
            download_cache, instrument, request, calendar, refresh=refresh
        )
        fetched[instrument] = fetched_at
        bars += mapped.bars
        dividends += mapped.dividends
        splits += mapped.splits

    # ADR 0002, Price basis: the snapshot ends before the earliest fetched_at. Enforced
    # here, not only by the check before downloading, because a cached response may come
    # from any earlier fetch: the download cache is mutable.
    earliest = min(fetched.values())
    if not calendar.closes[last] < earliest:
        stale = sorted(i for i, at in fetched.items() if at <= calendar.closes[last])
        raise SnapshotRequestError(
            f"the requested period ends with session {last}, which closes at "
            f"{calendar.closes[last].isoformat()}, not before the earliest fetched_at "
            f"({earliest.isoformat()}) of {stale}; build with refresh=True to download again"
        )

    _warn_sessions_without_bars(request, calendar, bars)
    content = SnapshotContent(
        bars=pa.Table.from_pylist(bars, schema=_schema("bars")),
        dividends=pa.Table.from_pylist(dividends, schema=_schema("dividends")),
        splits=pa.Table.from_pylist(splits, schema=_schema("splits")),
        instruments=pa.Table.from_pylist(
            [{"instrument": i, "fetched_at": at} for i, at in fetched.items()],
            schema=_schema("instruments"),
        ),
        calendar=calendar.table(),
        calendar_timezone=calendar.timezone,
        importer=SOURCE,
        library_versions={
            "exchange_calendars": version("exchange_calendars"),
            "pandas": version("pandas"),
            "yfinance": version("yfinance"),
        },
    )
    return write_snapshot(store, request, content)


def _schema(table: str) -> pa.Schema:
    schemas = {
        "bars": schema.BARS,
        "dividends": schema.DIVIDENDS,
        "splits": schema.SPLITS,
        "instruments": schema.INSTRUMENTS_LEADING,
    }
    return schemas[table]


# --- calendar ----------------------------------------------------------------------------


@dataclass(frozen=True)
class _Calendar:
    """The exchange calendar from the session at or before the period start to the
    session at or after the period end, so the writer's period-covered check holds."""

    sessions: tuple[date, ...]
    opens: dict[date, datetime]
    closes: dict[date, datetime]
    timezone: str

    def last_session_in(self, request: SnapshotRequest) -> date:
        inside = [s for s in self.sessions if request.period_start <= s <= request.period_end]
        if not inside:
            raise SnapshotRequestError(
                f"the requested period {request.period_start} to {request.period_end} "
                f"holds no session of {request.exchange}"
            )
        return inside[-1]

    def table(self) -> pa.Table:
        return pa.table(
            {
                "session": list(self.sessions),
                "open": [self.opens[s] for s in self.sessions],
                "close": [self.closes[s] for s in self.sessions],
            },
            schema=schema.CALENDAR,
        )


def _calendar(request: SnapshotRequest) -> _Calendar:
    # A margin around the period, so the sessions at or before its start and at or after
    # its end exist in the calendar's bounds.
    margin = timedelta(days=31)
    try:
        exchange = exchange_calendars.get_calendar(
            request.exchange,
            start=request.period_start - margin,
            end=request.period_end + margin,
        )
        first = exchange.date_to_session(pd.Timestamp(request.period_start), direction="previous")
        last = exchange.date_to_session(pd.Timestamp(request.period_end), direction="next")
    except exchange_calendars.errors.InvalidCalendarName as exc:
        raise SnapshotRequestError(
            f"exchange {request.exchange!r} is not an ISO 10383 MIC known to exchange_calendars"
        ) from exc
    except (exchange_calendars.errors.CalendarError, ValueError) as exc:
        # DateOutOfBounds is a ValueError, not a CalendarError.
        raise SnapshotRequestError(
            f"no calendar of {request.exchange!r} covers the requested period: {exc}"
        ) from exc
    schedule = exchange.schedule.loc[first:last]
    has_breaks = schedule["break_start"].notna() | schedule["break_end"].notna()
    if has_breaks.any():
        with_breaks = [ts.date().isoformat() for ts in schedule.index[has_breaks]]
        raise SnapshotRequestError(
            f"calendar {request.exchange} has breaks on {_examples(with_breaks)}; "
            "the snapshot format has no breaks"
        )
    sessions = tuple(ts.date() for ts in schedule.index)
    opens = {s: ts.to_pydatetime() for s, ts in zip(sessions, schedule["open"], strict=True)}
    closes = {s: ts.to_pydatetime() for s, ts in zip(sessions, schedule["close"], strict=True)}
    return _Calendar(sessions=sessions, opens=opens, closes=closes, timezone=exchange.tz.key)


# --- download and download cache -------------------------------------------------------


def _cache_path(download_cache: Path, instrument: Instrument, request: SnapshotRequest) -> Path:
    # The instrument is opaque (ADR 0002); quoting keeps any value a single path segment.
    name = f"{request.period_start.isoformat()}_{request.period_end.isoformat()}.parquet"
    return download_cache / CACHE_SUBDIR / quote(instrument, safe="") / name


def _response(
    download_cache: Path,
    instrument: Instrument,
    request: SnapshotRequest,
    calendar: _Calendar,
    *,
    refresh: bool,
) -> tuple[_Mapped, datetime]:
    path = _cache_path(download_cache, instrument, request)
    if path.is_file() and not refresh:
        frame, fetched_at = _read_cache_entry(path)
        return _map_response(instrument, frame, calendar), fetched_at
    frame = _download(instrument, request)
    fetched_at = _utc_now()
    # Mapped before it is cached: a response that fails mapping must not stay in the cache,
    # where every later import would reuse it until `refresh` (#128).
    mapped = _map_response(instrument, frame, calendar)
    _write_cache_entry(path, frame, fetched_at)
    return mapped, fetched_at


def _download(instrument: Instrument, request: SnapshotRequest) -> pd.DataFrame:
    frame = _history_with_retries(instrument, request)
    if not isinstance(frame, pd.DataFrame):
        raise SourceResponseError(
            f"yfinance returned {type(frame).__name__} for {instrument!r}, not a DataFrame"
        )
    return frame


def _history_with_retries(instrument: Instrument, request: SnapshotRequest) -> object:
    attempts = len(_BACKOFF_SECONDS) + 1
    for attempt in range(1, attempts + 1):
        try:
            # yfinance's `end` is exclusive.
            return yfinance.Ticker(instrument).history(
                start=request.period_start.isoformat(),
                end=(request.period_end + timedelta(days=1)).isoformat(),
                interval="1d",
                auto_adjust=False,
                actions=True,
                raise_errors=True,
            )
        except OSError as exc:  # transport failure: transient (#128)
            _logger.warning(
                "yfinance download for %r failed on attempt %d of %d: %s",
                instrument,
                attempt,
                attempts,
                exc,
            )
            if attempt == attempts:
                raise SourceResponseError(
                    f"yfinance failed for {instrument!r} after {attempts} attempts: {exc}"
                ) from exc
            _wait(_BACKOFF_SECONDS[attempt - 1])
        except yfinance.exceptions.YFRateLimitError as exc:
            raise SourceResponseError(
                f"yfinance is rate-limiting the download for {instrument!r}; re-run later: "
                "the download cache resumes with the instruments already fetched"
            ) from exc
        except Exception as exc:  # any other yfinance failure fails the import, with its cause
            raise SourceResponseError(f"yfinance failed for {instrument!r}: {exc}") from exc
    raise AssertionError("unreachable: the last attempt returns or raises")  # pragma: no cover


def _write_cache_entry(path: Path, frame: pd.DataFrame, fetched_at: datetime) -> None:
    table = pa.Table.from_pandas(frame, preserve_index=True)
    metadata = {**(table.schema.metadata or {}), _FETCHED_AT_KEY: fetched_at.isoformat().encode()}
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written to a temporary file and renamed, so a reader never sees half an entry.
    tmp = path.with_name(f".tmp-{uuid.uuid4()}-{os.getpid()}")
    try:
        pq.write_table(table.replace_schema_metadata(metadata), tmp)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_cache_entry(path: Path) -> tuple[pd.DataFrame, datetime]:
    table = pq.read_table(path)
    metadata = table.schema.metadata or {}
    if _FETCHED_AT_KEY not in metadata:
        raise SourceResponseError(f"download cache entry {path} has no fetch time")
    fetched_at = datetime.fromisoformat(metadata[_FETCHED_AT_KEY].decode())
    return table.to_pandas(), fetched_at


# --- mapping ------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Mapped:
    bars: list[dict[str, object]]
    dividends: list[dict[str, object]]
    splits: list[dict[str, object]]


def _examples(values: list[str]) -> str:
    shown = ", ".join(values[:_MAX_EXAMPLES])
    more = f" and {len(values) - _MAX_EXAMPLES} more" if len(values) > _MAX_EXAMPLES else ""
    return shown + more


def _check_columns(instrument: Instrument, frame: pd.DataFrame) -> None:
    columns = {str(c) for c in frame.columns}
    missing = sorted(_REQUIRED_COLUMNS - columns)
    if missing:
        raise SourceResponseError(f"response for {instrument!r} lacks the columns {missing}")
    unexpected = sorted(columns - _REQUIRED_COLUMNS - _UNUSED_COLUMNS - {_CAPITAL_GAINS})
    if unexpected:
        raise SourceResponseError(
            f"response for {instrument!r} has columns the importer does not map: {unexpected}"
        )
    if _CAPITAL_GAINS in columns and (frame[_CAPITAL_GAINS].fillna(0.0) != 0.0).any():
        raise SourceResponseError(
            f"response for {instrument!r} has capital gains, which the snapshot cannot hold"
        )


def _sessions_of(instrument: Instrument, frame: pd.DataFrame, calendar: _Calendar) -> list[date]:
    """The session label of each row: the exchange's local trading date of its index."""
    index = frame.index
    if not isinstance(index, pd.DatetimeIndex) or index.tz is None:
        raise SourceResponseError(
            f"response for {instrument!r} has no timezone-aware date index: {index.dtype}"
        )
    if str(index.tz) != calendar.timezone:
        raise SourceResponseError(
            f"response for {instrument!r} is in time zone {index.tz}, but the calendar of the "
            f"requested exchange is in {calendar.timezone}"
        )
    not_midnight = [ts.isoformat() for ts in index if ts != ts.normalize()]
    if not_midnight:
        raise SourceResponseError(
            f"response for {instrument!r} is not daily: index {_examples(not_midnight)}"
        )
    labels = [ts.date() for ts in index]
    counts = Counter(labels)
    repeated = sorted(d for d, n in counts.items() if n > 1)
    if repeated:
        raise SourceResponseError(
            f"response for {instrument!r} has several rows for the sessions "
            f"{_examples([d.isoformat() for d in repeated])}"
        )
    known = set(calendar.sessions)
    not_sessions = sorted({d for d in labels if d not in known})
    if not_sessions:
        raise SourceResponseError(
            f"response for {instrument!r} has rows on dates that are not sessions of the "
            f"calendar: {_examples([d.isoformat() for d in not_sessions])}"
        )
    return labels


def _value(raw: object) -> float | None:
    """A source value as a float; a missing value (NaN) is None, never filled."""
    if raw is None or pd.isna(raw):  # type: ignore[call-overload]  # scalar from a row
        return None
    return float(raw)  # type: ignore[arg-type]  # pandas scalar


def _finite(instrument: Instrument, column: str, session: date, value: float | None) -> None:
    if value is not None and not math.isfinite(value):
        raise SourceResponseError(
            f"response for {instrument!r} has a non-finite {column} on {session}"
        )


def _map_response(instrument: Instrument, frame: pd.DataFrame, calendar: _Calendar) -> _Mapped:
    _check_columns(instrument, frame)
    sessions = _sessions_of(instrument, frame, calendar)
    mapped = _Mapped(bars=[], dividends=[], splits=[])
    for session, (_, row) in zip(sessions, frame.iterrows(), strict=True):
        prices = {c: _value(row[c]) for c in _PRICE_COLUMNS}
        for column, price in prices.items():
            _finite(instrument, column, session, price)
        # A row with only an event and no price is no bar: a gap stays a gap.
        if any(v is not None for v in prices.values()):
            mapped.bars.append(
                {
                    "instrument": instrument,
                    "session": session,
                    "available_at": calendar.closes[session],
                    "open": prices["Open"],
                    "high": prices["High"],
                    "low": prices["Low"],
                    "close": prices["Close"],
                    "volume": prices["Volume"],
                }
            )
        cash = _value(row["Dividends"])
        _finite(instrument, "Dividends", session, cash)
        if cash is not None and cash != 0.0:
            if cash < 0.0:
                raise SourceResponseError(
                    f"response for {instrument!r} has a negative dividend on {session}"
                )
            mapped.dividends.append(
                {
                    "instrument": instrument,
                    "ex_session": session,
                    "available_at": calendar.opens[session],
                    "cash_per_share": cash,
                }
            )
        ratio = _value(row["Stock Splits"])
        _finite(instrument, "Stock Splits", session, ratio)
        if ratio is not None and ratio != 0.0:
            if ratio < 0.0:
                raise SourceResponseError(
                    f"response for {instrument!r} has a negative split ratio on {session}"
                )
            mapped.splits.append(
                {
                    "instrument": instrument,
                    "ex_session": session,
                    "available_at": calendar.opens[session],
                    "ratio": ratio,
                }
            )
    return mapped


def _warn_sessions_without_bars(
    request: SnapshotRequest, calendar: _Calendar, bars: list[dict[str, object]]
) -> None:
    with_bars = {b["session"] for b in bars}
    empty = [
        s
        for s in calendar.sessions
        if request.period_start <= s <= request.period_end and s not in with_bars
    ]
    if empty:
        _logger.warning(
            "sessions of %s without a bar for any instrument: %s",
            request.exchange,
            ", ".join(s.isoformat() for s in empty),
        )
