"""The Probe strategy (glossary: Probe strategy; ADR 0007, Causality contract test).

Its leg weights and strength are derived from a SHA-256 digest of every visible value
(D1 on #66), so a single future value that reaches the data view changes its decision.
On every call it checks the cutoff itself (D3 on #66) and raises on a violation.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, time, timedelta
from typing import ClassVar, Final
from zoneinfo import ZoneInfo

import numpy as np

from windtunnel.kernel import Instrument, ParamValue, Session
from windtunnel.strategy_interface import (
    BarField,
    DataView,
    DecisionContext,
    DividendEvent,
    Intent,
    Leg,
    OpenIntent,
    PriceBasis,
    RefitContext,
    SplitEvent,
    UpdateIntent,
)

INTENT_ID: Final = "probe"
# The sign of each leg weight by position (D1 on #66).
SIGNS: Final = (1.0, 1.0, -1.0)
# Bits per derived value: 1 + u with u < 1 on a 2**-52 grid is an exact float in [1, 2).
_BITS: Final = 52
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)


class ProbeViolationError(AssertionError):
    """The data view handed to the Probe strategy breaks the causality contract."""


def _length_prefixed(data: bytes) -> bytes:
    return len(data).to_bytes(8, "big") + data


def _text(value: str) -> bytes:
    return _length_prefixed(value.encode())


def _count(n: int) -> bytes:
    return n.to_bytes(8, "big")


def _microseconds(instant: datetime) -> bytes:
    micros = (instant - _EPOCH) // timedelta(microseconds=1)
    return micros.to_bytes(8, "big", signed=True)


def _float(value: float) -> bytes:
    return np.array([value], dtype=">f8").tobytes()


def _event(event: DividendEvent | SplitEvent) -> bytes:
    value = event.cash_per_share if isinstance(event, DividendEvent) else event.ratio
    return (
        _text(event.instrument)
        + _text(event.ex_session.isoformat())
        + _microseconds(event.available_at)
        + _float(value)
    )


def canonical_bytes(view: DataView) -> bytes:
    """Every visible value of `view` in a canonical byte encoding (D1 on #66).

    Sessions, instruments, each bar field (shape, values with NaN as 0.0 in big-endian
    float64, then the missing mask as one byte per cell), dividends, splits and the
    instrument attributes sorted by instrument and name; every variable-length part is
    length-prefixed and every list count-prefixed, so no two views share an encoding.
    """
    parts = [_count(len(view.sessions)), *(_text(s.isoformat()) for s in view.sessions)]
    parts += [_count(len(view.instruments)), *(_text(i) for i in view.instruments)]
    for field in BarField:
        values = view.bars(field)
        mask = np.isnan(values)
        parts += [
            _count(values.shape[0]),
            _count(values.shape[1]),
            np.where(mask, 0.0, values).astype(">f8").tobytes(),
            mask.astype(np.uint8).tobytes(),
        ]
    for events in (view.dividends(), view.splits()):
        parts += [_count(len(events)), *(_event(e) for e in events)]
    attributes = view.instrument_attributes()
    parts.append(_count(len(attributes)))
    for instrument in sorted(attributes):
        names = attributes[instrument]
        parts += [_text(instrument), _count(len(names))]
        parts += [_text(n) + _text(names[n]) for n in sorted(names)]
    return b"".join(parts)


def weights_and_strength(digest: bytes) -> tuple[tuple[float, ...], float]:
    """Leg weights with signs `SIGNS` and magnitudes in [1, 2), and a strength in
    (0, 1], each from its own 52 bits of `digest` (D1 on #66); every value is exact."""
    x = [int.from_bytes(digest[8 * i : 8 * i + 8], "big") >> (64 - _BITS) for i in range(4)]
    weights = tuple(sign * (1 + x[i] / 2**_BITS) for i, sign in enumerate(SIGNS))
    return weights, (x[3] + 1) / 2**_BITS


def _string(value: ParamValue, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{where} must be a non-empty string, got {value!r}")
    return value


class ProbeStrategy:
    """Opens intent `probe` at its first decision and updates it every later session.

    Parameters, all required:

    - `instruments`: array of three tickers, the legs in order; their signs are `SIGNS`;
    - `close_time`: the calendar's local close time as an ISO string, e.g. "16:00:00";
    - `timezone`: the calendar's IANA time zone name.

    `close_time` and `timezone` give the close instant of the decision session, against
    which every visible event's `available_at` is checked. A data view that does not end
    at the decision session, or shows an event available after that close, raises
    `ProbeViolationError`. The refit schedule must be `never`: `refit` raises.
    """

    KEYS: ClassVar[frozenset[str]] = frozenset({"instruments", "close_time", "timezone"})

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        if set(params) != cls.KEYS:
            raise ValueError(
                f"ProbeStrategy takes exactly {sorted(cls.KEYS)}, got {sorted(params)}"
            )
        instruments = params["instruments"]
        if not isinstance(instruments, tuple) or len(instruments) != len(SIGNS):
            raise ValueError(f"instruments must be an array of {len(SIGNS)}, got {instruments!r}")
        tickers = tuple(_string(i, f"instruments[{n}]") for n, i in enumerate(instruments))
        if len(set(tickers)) != len(tickers):
            raise ValueError(f"instruments must be distinct, got {tickers}")
        close_time = _string(params["close_time"], "close_time")
        try:
            parsed = time.fromisoformat(close_time)
        except ValueError:
            raise ValueError(f"close_time is not an ISO time: {close_time!r}") from None
        timezone = _string(params["timezone"], "timezone")
        ZoneInfo(timezone)  # raises on an unknown zone
        return {"instruments": tickers, "close_time": parsed.isoformat(), "timezone": timezone}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        tickers = normalized["instruments"]
        assert isinstance(tickers, tuple)  # normalize_params yields a tuple
        self._instruments = tuple(Instrument(str(i)) for i in tickers)
        self._close_time = time.fromisoformat(str(normalized["close_time"]))
        self._zone = ZoneInfo(str(normalized["timezone"]))

    @property
    def price_basis(self) -> PriceBasis:
        return PriceBasis.SPLIT_ADJUSTED

    @property
    def min_history(self) -> int:
        return 1

    def refit(self, ctx: RefitContext) -> None:
        raise NotImplementedError("ProbeStrategy has no refit; use refit schedule never")

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        view = ctx.data_view
        self._check_cutoff(ctx.session, view)
        weights, strength = weights_and_strength(hashlib.sha256(canonical_bytes(view)).digest())
        legs = tuple(Leg(i, w) for i, w in zip(self._instruments, weights, strict=True))
        if INTENT_ID in ctx.intent_book:
            return (UpdateIntent(INTENT_ID, legs, strength),)
        return (OpenIntent(INTENT_ID, legs, strength, None),)

    def _check_cutoff(self, session: Session, view: DataView) -> None:
        last = view.sessions[-1] if view.sessions else None
        if last != session:
            raise ProbeViolationError(
                f"decide on {session}: the data view ends at {last}, expected {session}"
            )
        close = datetime.combine(session, self._close_time, tzinfo=self._zone).astimezone(UTC)
        events: list[DividendEvent | SplitEvent] = [*view.dividends(), *view.splits()]
        late = [e for e in events if e.available_at > close]
        if late:
            raise ProbeViolationError(
                f"decide on {session}: events available after its close {close}: {late}"
            )
