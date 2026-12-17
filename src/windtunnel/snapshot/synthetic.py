"""The synthetic source (ADR 0002, Synthetic snapshots).

The source has one generator, `explicit`: every value is given literally in the generator
parameters. The generator derives each `available_at` from the calendar (bar: its
session's close; dividend and split: their ex-session's open) and stamps `fetched_at`
with the build time. A value whose session is not in the calendar gets a null
`available_at`, which the writer refuses.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pyarrow as pa

from windtunnel.snapshot import schema
from windtunnel.snapshot.content import SnapshotContent
from windtunnel.snapshot.errors import SnapshotRequestError
from windtunnel.snapshot.request import SnapshotRequest, SyntheticParameters

SOURCE = SyntheticParameters.SOURCE
GENERATORS = ("explicit",)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def generate(request: SnapshotRequest) -> SnapshotContent:
    """Build the snapshot content of a synthetic snapshot request."""
    parameters = request.source_parameters
    if not isinstance(parameters, SyntheticParameters):
        raise SnapshotRequestError(f"not a synthetic snapshot request: source {request.source!r}")
    if parameters.generator not in GENERATORS:
        raise SnapshotRequestError(
            f"unknown synthetic generator {parameters.generator!r}; known: {list(GENERATORS)}"
        )
    return _explicit(parameters)


def _explicit(parameters: SyntheticParameters) -> SnapshotContent:
    params = parameters.generator_parameters
    calendar = params.calendar
    try:
        zone = ZoneInfo(calendar.timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise SnapshotRequestError(f"unknown IANA time zone {calendar.timezone!r}") from exc

    opens: dict[date, datetime] = {}
    closes: dict[date, datetime] = {}
    for session in calendar.sessions:
        local_open = datetime.combine(session, calendar.open_time, tzinfo=zone)
        local_close = datetime.combine(session, calendar.close_time, tzinfo=zone)
        opens[session] = local_open.astimezone(UTC)
        closes[session] = local_close.astimezone(UTC)

    bars = pa.table(
        {
            "instrument": [b.instrument for b in params.bars],
            "session": [b.session for b in params.bars],
            "available_at": [closes.get(b.session) for b in params.bars],
            "open": [b.open for b in params.bars],
            "high": [b.high for b in params.bars],
            "low": [b.low for b in params.bars],
            "close": [b.close for b in params.bars],
            "volume": [b.volume for b in params.bars],
        },
        schema=schema.BARS,
    )
    dividends = pa.table(
        {
            "instrument": [d.instrument for d in params.dividends],
            "ex_session": [d.ex_session for d in params.dividends],
            "available_at": [opens.get(d.ex_session) for d in params.dividends],
            "cash_per_share": [d.cash_per_share for d in params.dividends],
        },
        schema=schema.DIVIDENDS,
    )
    splits = pa.table(
        {
            "instrument": [s.instrument for s in params.splits],
            "ex_session": [s.ex_session for s in params.splits],
            "available_at": [opens.get(s.ex_session) for s in params.splits],
            "ratio": [s.ratio for s in params.splits],
        },
        schema=schema.SPLITS,
    )
    calendar_table = pa.table(
        {
            "session": list(calendar.sessions),
            "open": [opens[s] for s in calendar.sessions],
            "close": [closes[s] for s in calendar.sessions],
        },
        schema=schema.CALENDAR,
    )

    fetched_at = _utc_now()
    attributes = params.instrument_attributes
    instruments = list(attributes)
    attribute_names = sorted({name for attrs in attributes.values() for name in attrs})
    instruments_schema = pa.schema(
        [
            *schema.INSTRUMENTS_LEADING,
            *((name, schema.INSTRUMENT_ATTRIBUTE_TYPE) for name in attribute_names),
        ]
    )
    instruments_table = pa.table(
        {
            "instrument": instruments,
            "fetched_at": [fetched_at] * len(instruments),
            **{name: [attributes[i].get(name) for i in instruments] for name in attribute_names},
        },
        schema=instruments_schema,
    )

    return SnapshotContent(
        bars=bars,
        dividends=dividends,
        splits=splits,
        instruments=instruments_table,
        calendar=calendar_table,
        calendar_timezone=calendar.timezone,
        importer=f"{SOURCE}.{parameters.generator}",
    )
