"""Snapshot request and the generator parameters of the synthetic source (ADR 0002).

Instruments are `Instrument` and sessions `Session` (kernel types, #53). Both are
validated here, at the entry point, not by a constructor.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from types import MappingProxyType

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot.errors import SnapshotRequestError


def _check_session(value: object, name: str) -> None:
    # datetime is a subclass of date; a session is a calendar label, never an instant.
    if not isinstance(value, date) or isinstance(value, datetime):
        raise SnapshotRequestError(f"{name} must be a datetime.date, got {value!r}")


def _check_instrument(value: object, name: str) -> None:
    if not isinstance(value, str) or not value:
        raise SnapshotRequestError(f"{name} must be a non-empty str, got {value!r}")


def _finite_float(value: float | None, name: str, *, nullable: bool) -> float | None:
    if value is None:
        if nullable:
            return None
        raise SnapshotRequestError(f"{name} must not be None")
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise SnapshotRequestError(f"{name} must be a number, got {value!r}")
    result = float(value)
    if not math.isfinite(result):
        raise SnapshotRequestError(f"{name} must be finite, got {value!r}; a missing value is None")
    return result


@dataclass(frozen=True)
class Bar:
    """One daily bar given literally; a missing field is None, never NaN."""

    instrument: Instrument
    session: Session
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None

    def __post_init__(self) -> None:
        _check_instrument(self.instrument, "bar instrument")
        _check_session(self.session, "bar session")
        for field in ("open", "high", "low", "close", "volume"):
            value = _finite_float(getattr(self, field), f"bar {field}", nullable=True)
            object.__setattr__(self, field, value)


@dataclass(frozen=True)
class Dividend:
    """One cash dividend given literally, in the price basis."""

    instrument: Instrument
    ex_session: Session
    cash_per_share: float

    def __post_init__(self) -> None:
        _check_instrument(self.instrument, "dividend instrument")
        _check_session(self.ex_session, "dividend ex_session")
        value = _finite_float(self.cash_per_share, "dividend cash_per_share", nullable=False)
        object.__setattr__(self, "cash_per_share", value)


@dataclass(frozen=True)
class Split:
    """One split given literally."""

    instrument: Instrument
    ex_session: Session
    ratio: float

    def __post_init__(self) -> None:
        _check_instrument(self.instrument, "split instrument")
        _check_session(self.ex_session, "split ex_session")
        object.__setattr__(self, "ratio", _finite_float(self.ratio, "split ratio", nullable=False))


@dataclass(frozen=True)
class CalendarParameters:
    """A trading calendar given literally: sessions with one local open and close time.

    `timezone` is the exchange's IANA time zone name; the generator converts the local
    times to UTC instants.
    """

    sessions: tuple[Session, ...]
    open_time: time
    close_time: time
    timezone: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "sessions", tuple(self.sessions))
        for session in self.sessions:
            _check_session(session, "calendar session")
        for name in ("open_time", "close_time"):
            value = getattr(self, name)
            if not isinstance(value, time) or value.tzinfo is not None:
                raise SnapshotRequestError(f"calendar {name} must be a naive local time")
        if not self.open_time < self.close_time:
            raise SnapshotRequestError("calendar open_time must be before close_time")
        if not isinstance(self.timezone, str) or not self.timezone:
            raise SnapshotRequestError("calendar timezone must be an IANA time zone name")


@dataclass(frozen=True)
class ExplicitParameters:
    """Generator parameters of the `explicit` generator: every value given literally.

    `instrument_attributes` maps each instrument of the `instruments` table to its
    attributes (name to string value); an instrument missing here has no row there.
    """

    calendar: CalendarParameters
    bars: tuple[Bar, ...]
    dividends: tuple[Dividend, ...]
    splits: tuple[Split, ...]
    instrument_attributes: Mapping[Instrument, Mapping[str, str]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "bars", tuple(self.bars))
        object.__setattr__(self, "dividends", tuple(self.dividends))
        object.__setattr__(self, "splits", tuple(self.splits))
        attributes: dict[Instrument, Mapping[str, str]] = {}
        for instrument, attrs in self.instrument_attributes.items():
            _check_instrument(instrument, "instrument_attributes key")
            for key, value in attrs.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    raise SnapshotRequestError(
                        f"attributes of {instrument!r} must map str to str, got {key!r}: {value!r}"
                    )
            attributes[instrument] = MappingProxyType(dict(attrs))
        object.__setattr__(self, "instrument_attributes", MappingProxyType(attributes))


@dataclass(frozen=True)
class SnapshotRequest:
    """The specification a snapshot is built from (glossary: Snapshot request).

    Stage 1 knows only the source `synthetic` with the generator `explicit`; any other
    source or generator fails when the snapshot is built. `seed` is required although
    the `explicit` generator draws no random numbers. Instruments are stored sorted.
    """

    source: str
    instruments: tuple[Instrument, ...]
    period_start: Session
    period_end: Session
    exchange: str
    generator: str
    seed: int
    generator_parameters: ExplicitParameters

    def __post_init__(self) -> None:
        instruments = tuple(self.instruments)
        for instrument in instruments:
            _check_instrument(instrument, "requested instrument")
        if not instruments:
            raise SnapshotRequestError("a snapshot request needs at least one instrument")
        duplicates = sorted({i for i in instruments if instruments.count(i) > 1})
        if duplicates:
            raise SnapshotRequestError(f"duplicate requested instruments: {duplicates}")
        object.__setattr__(self, "instruments", tuple(sorted(instruments)))
        _check_session(self.period_start, "period_start")
        _check_session(self.period_end, "period_end")
        if self.period_start > self.period_end:
            raise SnapshotRequestError("period_start must not be after period_end")
        for name in ("source", "exchange", "generator"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise SnapshotRequestError(f"{name} must be a non-empty str")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise SnapshotRequestError(f"seed must be an int, got {self.seed!r}")
