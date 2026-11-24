"""The snapshot manifest and its canonical form (ADR 0002, Identity; ADR 0004, Canonical form).

The canonical form is JSON with sorted keys, no whitespace, UTF-8, floats in their
shortest round-trip form, ISO dates and instants, and no NaN or infinity.
`manifest.json` is written in exactly this form, so the snapshot ID is the SHA-256 of
the file's bytes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from types import MappingProxyType
from typing import Any
from uuid import UUID

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import schema
from windtunnel.snapshot.errors import SnapshotError
from windtunnel.snapshot.request import (
    Bar,
    CalendarParameters,
    Dividend,
    ExplicitParameters,
    SnapshotRequest,
    SourceParameters,
    Split,
    SyntheticParameters,
    YfinanceParameters,
)

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


@dataclass(frozen=True)
class Manifest:
    """The typed content of `manifest.json` (ADR 0002, Format and layout).

    `file_hashes` maps the name of every other file of the snapshot to the SHA-256 of its
    bytes. `created_at` and `creation_nonce` are the creation metadata that give every
    build its own snapshot ID.
    """

    snapshot_schema_version: int
    source: str
    price_basis: str
    calendar_timezone: str
    snapshot_request: SnapshotRequest
    file_hashes: Mapping[str, str]
    importer: str
    library_versions: Mapping[str, str]
    created_at: datetime
    creation_nonce: UUID

    def __post_init__(self) -> None:
        object.__setattr__(self, "file_hashes", MappingProxyType(dict(self.file_hashes)))
        object.__setattr__(self, "library_versions", MappingProxyType(dict(self.library_versions)))
        if self.created_at.utcoffset() is None:
            raise ValueError("created_at must be timezone-aware")
        object.__setattr__(self, "created_at", self.created_at.astimezone(UTC))


def canonical_bytes(value: JsonValue) -> bytes:
    """Encode a JSON value in the canonical form."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def snapshot_id_of(manifest_bytes: bytes) -> str:
    """The snapshot ID: the SHA-256 of the canonical manifest bytes."""
    return hashlib.sha256(manifest_bytes).hexdigest()


def manifest_bytes(manifest: Manifest) -> bytes:
    """The canonical bytes of a manifest, exactly as stored in `manifest.json`."""
    return canonical_bytes(_manifest_to_json(manifest))


def has_current_schema_version(data: bytes) -> bool:
    """Whether the bytes of `manifest.json` are of the current snapshot schema version;
    nothing else of the manifest is read."""
    return _is_current(json.loads(data.decode("utf-8")).get("snapshot_schema_version"))


def _is_current(version: object) -> bool:
    return version == schema.SNAPSHOT_SCHEMA_VERSION


def parse_manifest(data: bytes) -> Manifest:
    """Parse the bytes of `manifest.json` into a typed manifest.

    An unknown `snapshot_schema_version` raises `SnapshotError` before the rest of the
    manifest is read (ADR 0002, Schema evolution).
    """
    raw = json.loads(data.decode("utf-8"))
    version = raw.get("snapshot_schema_version")
    if not _is_current(version):
        raise SnapshotError(
            f"unknown snapshot_schema_version {version!r}; "
            f"supported: {schema.SNAPSHOT_SCHEMA_VERSION}"
        )
    return Manifest(
        snapshot_schema_version=int(raw["snapshot_schema_version"]),
        source=str(raw["source"]),
        price_basis=str(raw["price_basis"]),
        calendar_timezone=str(raw["calendar_timezone"]),
        snapshot_request=_request_from_json(raw["snapshot_request"]),
        file_hashes={str(k): str(v) for k, v in raw["file_hashes"].items()},
        importer=str(raw["importer"]),
        library_versions={str(k): str(v) for k, v in raw["library_versions"].items()},
        created_at=datetime.fromisoformat(raw["created_at"]),
        creation_nonce=UUID(raw["creation_nonce"]),
    )


def _manifest_to_json(manifest: Manifest) -> JsonValue:
    return {
        "snapshot_schema_version": manifest.snapshot_schema_version,
        "source": manifest.source,
        "price_basis": manifest.price_basis,
        "calendar_timezone": manifest.calendar_timezone,
        "snapshot_request": request_to_json(manifest.snapshot_request),
        "file_hashes": dict(manifest.file_hashes),
        "importer": manifest.importer,
        "library_versions": dict(manifest.library_versions),
        "created_at": manifest.created_at.isoformat(),
        "creation_nonce": str(manifest.creation_nonce),
    }


def request_to_json(request: SnapshotRequest) -> JsonValue:
    """The snapshot request as a JSON value, recorded in full in the manifest.

    The JSON is flat: the common fields, `source` as the tag, and the source's own
    parameters as further keys. The flat form is part of the snapshot schema.
    """
    common: dict[str, JsonValue] = {
        "source": request.source,
        "instruments": list(request.instruments),
        "period_start": request.period_start.isoformat(),
        "period_end": request.period_end.isoformat(),
        "exchange": request.exchange,
    }
    return {**common, **_source_parameters_to_json(request.source_parameters)}


def _source_parameters_to_json(parameters: SourceParameters) -> dict[str, JsonValue]:
    match parameters:
        case SyntheticParameters():
            return _synthetic_to_json(parameters)
        case YfinanceParameters():
            return {}


def _synthetic_to_json(parameters: SyntheticParameters) -> dict[str, JsonValue]:
    params = parameters.generator_parameters
    calendar = params.calendar
    return {
        "generator": parameters.generator,
        "seed": parameters.seed,
        "generator_parameters": {
            "calendar": {
                "sessions": [s.isoformat() for s in calendar.sessions],
                "open_time": calendar.open_time.isoformat(),
                "close_time": calendar.close_time.isoformat(),
                "timezone": calendar.timezone,
            },
            "bars": [
                {
                    "instrument": b.instrument,
                    "session": b.session.isoformat(),
                    "open": b.open,
                    "high": b.high,
                    "low": b.low,
                    "close": b.close,
                    "volume": b.volume,
                }
                for b in params.bars
            ],
            "dividends": [
                {
                    "instrument": d.instrument,
                    "ex_session": d.ex_session.isoformat(),
                    "cash_per_share": d.cash_per_share,
                }
                for d in params.dividends
            ],
            "splits": [
                {
                    "instrument": s.instrument,
                    "ex_session": s.ex_session.isoformat(),
                    "ratio": s.ratio,
                }
                for s in params.splits
            ],
            "instrument_attributes": {
                instrument: dict(attrs)
                for instrument, attrs in params.instrument_attributes.items()
            },
        },
    }


def _request_from_json(raw: Any) -> SnapshotRequest:
    return SnapshotRequest(
        instruments=tuple(Instrument(i) for i in raw["instruments"]),
        period_start=Session(date.fromisoformat(raw["period_start"])),
        period_end=Session(date.fromisoformat(raw["period_end"])),
        exchange=raw["exchange"],
        source_parameters=_source_parameters_from_json(raw),
    )


def _source_parameters_from_json(raw: Any) -> SourceParameters:
    source = raw["source"]
    if source == SyntheticParameters.SOURCE:
        return _synthetic_from_json(raw)
    if source == YfinanceParameters.SOURCE:
        return YfinanceParameters()
    raise SnapshotError(f"manifest names an unknown source {source!r}")


def _synthetic_from_json(raw: Any) -> SyntheticParameters:
    params = raw["generator_parameters"]
    calendar = params["calendar"]
    return SyntheticParameters(
        generator=raw["generator"],
        seed=raw["seed"],
        generator_parameters=ExplicitParameters(
            calendar=CalendarParameters(
                sessions=tuple(Session(date.fromisoformat(s)) for s in calendar["sessions"]),
                open_time=time.fromisoformat(calendar["open_time"]),
                close_time=time.fromisoformat(calendar["close_time"]),
                timezone=calendar["timezone"],
            ),
            bars=tuple(
                Bar(
                    instrument=Instrument(b["instrument"]),
                    session=Session(date.fromisoformat(b["session"])),
                    open=b["open"],
                    high=b["high"],
                    low=b["low"],
                    close=b["close"],
                    volume=b["volume"],
                )
                for b in params["bars"]
            ),
            dividends=tuple(
                Dividend(
                    instrument=Instrument(d["instrument"]),
                    ex_session=Session(date.fromisoformat(d["ex_session"])),
                    cash_per_share=d["cash_per_share"],
                )
                for d in params["dividends"]
            ),
            splits=tuple(
                Split(
                    instrument=Instrument(s["instrument"]),
                    ex_session=Session(date.fromisoformat(s["ex_session"])),
                    ratio=s["ratio"],
                )
                for s in params["splits"]
            ),
            instrument_attributes={
                Instrument(k): v for k, v in params["instrument_attributes"].items()
            },
        ),
    )
