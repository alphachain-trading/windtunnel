"""Writing and reading run results (ADR 0006, Layout and writing).

`manifest.json` (result schema version, run ID, run config ID, snapshot ID,
`reproducible`, the fingerprint and the per-table digests), `run_config.json`,
`provenance.json` (#63), `run_metadata.json` and `tables/*.parquet` (Stage 1 subset of
the result tables: #53, the audit trail of #59 and the dividend lines of #58). The fingerprint is
`windtunnel.persistence.fingerprint`.

Persistence never rounds: every `Decimal` is checked against its column's scale and
precision before anything is written, and an off-scale value writes nothing.
"""

from __future__ import annotations

import dataclasses
import errno
import functools
import json
import logging
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, cast

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    AuditLegRow,
    AuditRecordRow,
    CostKind,
    CostLineRow,
    DividendLineRow,
    ExpiryReason,
    FateKind,
    FillRow,
    Instrument,
    JsonValue,
    LedgerCashRow,
    LedgerPositionRow,
    Lifecycle,
    OrderRow,
    OrderStatus,
    PriceField,
    ResultTables,
    RunOutcome,
    RunResult,
    Session,
    canonical_run_config,
)
from windtunnel.persistence.canonical_json import canonical_json
from windtunnel.persistence.errors import (
    FingerprintMismatchError,
    OffScaleDecimalError,
    PersistenceError,
)
from windtunnel.persistence.fingerprint import fingerprint, table_digest

RESULT_SCHEMA_VERSION: Final = 5
MANIFEST_FILE: Final = "manifest.json"
RUN_CONFIG_FILE: Final = "run_config.json"
PROVENANCE_FILE: Final = "provenance.json"
RUN_METADATA_FILE: Final = "run_metadata.json"
TABLES_DIR: Final = "tables"
MISMATCH_DIR: Final = ".mismatch"

_logger = logging.getLogger(__name__)

_PRECISION: Final = 38
_CASH: Final[pa.DataType] = pa.decimal128(_PRECISION, 2)
_PRICE: Final[pa.DataType] = pa.decimal128(_PRECISION, 6)


def _schema(fields: list[tuple[str, pa.DataType]]) -> pa.Schema:
    return pa.schema(fields)


# Result schema version 5, Stage 1 tables (ADR 0006, Result tables; amended precision;
# the audit trail of #59; the dividend lines of #58; the exit reason of #224).
SCHEMAS: Final = {
    "ledger_cash": _schema([("session", pa.date32()), ("cash", _CASH)]),
    "ledger_positions": _schema(
        [
            ("session", pa.date32()),
            ("instrument", pa.string()),
            ("quantity", pa.int64()),
            ("mark_price", _PRICE),
            ("mark_stale", pa.bool_()),
        ]
    ),
    "cost_lines": _schema(
        [
            ("session", pa.date32()),
            ("instrument", pa.string()),
            ("kind", pa.string()),
            ("fill_id", pa.int64()),
            ("amount", _CASH),
        ]
    ),
    "dividend_lines": _schema(
        [
            ("session", pa.date32()),
            ("instrument", pa.string()),
            ("quantity", pa.int64()),
            ("cash_per_share", _PRICE),
            ("amount", _CASH),
        ]
    ),
    "orders": _schema(
        [
            ("order_id", pa.int64()),
            ("decision_session", pa.date32()),
            ("instrument", pa.string()),
            ("quantity", pa.int64()),
            ("fill_session", pa.date32()),
            ("price_field", pa.string()),
            ("status", pa.string()),
            ("expiry_reason", pa.string()),
        ]
    ),
    "fills": _schema(
        [
            ("fill_id", pa.int64()),
            ("order_id", pa.int64()),
            ("session", pa.date32()),
            ("instrument", pa.string()),
            ("quantity", pa.int64()),
            ("reference_price", _PRICE),
            ("fill_price", _PRICE),
        ]
    ),
    "audit_records": _schema(
        [
            ("strategy_id", pa.string()),
            ("intent_id", pa.string()),
            ("session", pa.date32()),
            ("lifecycle", pa.string()),
            ("strength", pa.float64()),
            ("strategy_reference", pa.string()),
            ("fate", pa.string()),
            ("factor", pa.float64()),
            ("reason", pa.string()),
            ("exit_reason", pa.string()),
        ]
    ),
    "audit_legs": _schema(
        [
            ("strategy_id", pa.string()),
            ("intent_id", pa.string()),
            ("session", pa.date32()),
            ("instrument", pa.string()),
            ("weight", pa.float64()),
            ("target", pa.int64()),
            ("proposed_order", pa.int64()),
            ("end_state", pa.int64()),
        ]
    ),
    "allocations": _schema(
        [
            ("strategy_id", pa.string()),
            ("intent_id", pa.string()),
            ("session", pa.date32()),
            ("instrument", pa.string()),
            ("kind", pa.string()),
            ("quantity", pa.int64()),
            ("order_id", pa.int64()),
            ("fill_session", pa.date32()),
            ("outcome", pa.string()),
            ("expiry_reason", pa.string()),
            ("price", _PRICE),
            ("commission_share", _CASH),
        ]
    ),
}

# The key of each result table (ADR 0006, Result tables); the fingerprint sorts by it.
KEYS: Final[dict[str, tuple[str, ...]]] = {
    "ledger_cash": ("session",),
    "ledger_positions": ("session", "instrument"),
    "cost_lines": ("session", "instrument", "kind", "fill_id"),
    "dividend_lines": ("session", "instrument"),
    "orders": ("order_id",),
    "fills": ("fill_id",),
    "audit_records": ("strategy_id", "intent_id", "session"),
    "audit_legs": ("strategy_id", "intent_id", "session", "instrument"),
    "allocations": ("strategy_id", "intent_id", "session", "instrument", "kind"),
}

# The keys of `manifest.json`; the writer writes exactly these.
MANIFEST_KEYS: Final = (
    "result_schema_version",
    "run_id",
    "run_config_id",
    "snapshot_id",
    "reproducible",
    "fingerprint",
    "table_digests",
)

# The files of a run directory, relative to it, in writing order: the manifest last.
RUN_DIR_FILES: Final = (
    *(f"{TABLES_DIR}/{name}.parquet" for name in SCHEMAS),
    RUN_CONFIG_FILE,
    PROVENANCE_FILE,
    RUN_METADATA_FILE,
    MANIFEST_FILE,
)


@dataclass(frozen=True, slots=True)
class StoredRun:
    """Where a written run result is and how it got there.

    `outcome` is `new` (stored now) or `reproduced` (a run result with an equal
    fingerprint already existed; the new one was discarded and `run_dir` is the existing
    one).
    """

    outcome: RunOutcome
    run_dir: Path
    fingerprint: str


@dataclass(frozen=True, slots=True)
class StoredRunResult:
    """A run result as loaded back from its directory.

    `run_config` is the canonical run config exactly as stored in `run_config.json`;
    component parameters do not round-trip to a typed `RunConfig` (dates are ISO
    strings there), so it stays JSON. `provenance` is `provenance.json` as stored.
    `fingerprint` is the one stored in the manifest, not recomputed.
    """

    result_schema_version: int
    run_id: str
    run_config_id: str
    snapshot_id: str
    reproducible: bool
    fingerprint: str
    run_config: Mapping[str, JsonValue]
    provenance: Mapping[str, JsonValue]
    tables: ResultTables


def _check_decimal(value: Decimal, scale: int, where: str) -> None:
    """Exactly representable as decimal128(38, scale); never relies on the context."""
    _sign, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        raise OffScaleDecimalError(f"{where}: {value} is not finite")
    significant = list(digits)
    while exponent < -scale and significant and significant[-1] == 0:
        significant.pop()
        exponent += 1
    if exponent < -scale:
        raise OffScaleDecimalError(f"{where}: {value} is not representable at scale {scale}")
    if len(significant) + exponent + scale > _PRECISION and any(significant):
        raise OffScaleDecimalError(f"{where}: {value} exceeds precision {_PRECISION}")


def _columns(table: str, rows: Sequence[object]) -> dict[str, list[Any]]:
    schema = SCHEMAS[table]
    columns: dict[str, list[Any]] = {name: [] for name in schema.names}
    for index, row in enumerate(rows):
        for field in schema:
            value = getattr(row, field.name)
            if isinstance(field.type, pa.Decimal128Type) and value is not None:
                _check_decimal(value, field.type.scale, f"{table}[{index}].{field.name}")
            columns[field.name].append(str(value) if isinstance(value, str) else value)
    return columns


def _arrow_tables(tables: ResultTables) -> dict[str, pa.Table]:
    rows: dict[str, Sequence[object]] = {
        "ledger_cash": tables.ledger_cash,
        "ledger_positions": tables.ledger_positions,
        "cost_lines": tables.cost_lines,
        "dividend_lines": tables.dividend_lines,
        "orders": tables.orders,
        "fills": tables.fills,
        "audit_records": tables.audit_records,
        "audit_legs": tables.audit_legs,
        "allocations": tables.allocations,
    }
    # Check every table before building any, so an off-scale value writes nothing.
    columns = {name: _columns(name, table_rows) for name, table_rows in rows.items()}
    return {
        name: pa.Table.from_pydict(table_columns, schema=SCHEMAS[name])
        for name, table_columns in columns.items()
    }


def _write_table(table: pa.Table, path: Path) -> None:
    pq.write_table(table, path)


def _bytes_writer(content: bytes) -> Callable[[Path], object]:
    return lambda path: path.write_bytes(content)


def stored_run_dir(base: Path, run_id: str) -> Path | None:
    """The directory of the stored run result of `run_id` under `base`, if there is one."""
    run_dir = base / run_id
    return run_dir if run_dir.is_dir() else None


def write_run_result(base: Path, result: RunResult) -> StoredRun:
    """Write atomically to `<base>/<run ID>/` (ADR 0006, Layout and writing, Repeat runs).

    Writes to `<base>/.tmp-<run ID>-<pid>/`, the manifest last, then renames. An
    off-scale `Decimal` or a duplicate key is an error and nothing is written. There is
    no up-front check for an existing run result: a rename that fails because
    `<run ID>/` exists, after a repeat run or as the loser of a race, leads to the
    comparison with the fingerprint and per-table digests in the stored manifest. Equal:
    the new result is discarded and the outcome is `reproduced`. Different: the new
    result goes to `<base>/.mismatch/<run ID>-<started at>/` and
    `FingerprintMismatchError` is raised; the existing run result stays untouched. A
    stored run result of another result schema version is never compared: the same
    `PersistenceError` as from `read_run_result`, and the new result is discarded.
    """
    arrow_tables = _arrow_tables(result.tables)
    # Digests before anything is written, so a duplicate key writes nothing.
    table_digests = {
        name: table_digest(name, table, KEYS[name]) for name, table in arrow_tables.items()
    }
    new_fingerprint = fingerprint(RESULT_SCHEMA_VERSION, table_digests)
    manifest_values: dict[str, JsonValue] = {
        "result_schema_version": RESULT_SCHEMA_VERSION,
        "run_id": result.run_id,
        "run_config_id": result.run_config_id,
        "snapshot_id": result.run_config.snapshot_id,
        "reproducible": result.provenance.reproducible,
        "fingerprint": new_fingerprint,
        "table_digests": cast(JsonValue, table_digests),
    }
    manifest: JsonValue = {key: manifest_values[key] for key in MANIFEST_KEYS}
    # asdict keeps enums as str subclasses and tuples, which encode as JSON lists.
    provenance = cast(JsonValue, dataclasses.asdict(result.provenance))
    run_metadata = cast(JsonValue, dataclasses.asdict(result.run_metadata))
    writers: dict[str, Callable[[Path], object]] = {
        **{
            f"{TABLES_DIR}/{name}.parquet": functools.partial(_write_table, table)
            for name, table in arrow_tables.items()
        },
        RUN_CONFIG_FILE: _bytes_writer(canonical_run_config(result.run_config)),
        PROVENANCE_FILE: _bytes_writer(canonical_json(provenance)),
        RUN_METADATA_FILE: _bytes_writer(canonical_json(run_metadata)),
        MANIFEST_FILE: _bytes_writer(canonical_json(manifest)),
    }
    final = base / result.run_id
    base.mkdir(parents=True, exist_ok=True)
    temporary = base / f".tmp-{result.run_id}-{os.getpid()}"
    temporary.mkdir()
    try:
        for relative in RUN_DIR_FILES:
            path = temporary / relative
            path.parent.mkdir(exist_ok=True)
            writers[relative](path)
        try:
            temporary.rename(final)
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise PersistenceError(f"cannot rename to {final}: {error}") from error
            return _compare(result, final, temporary, new_fingerprint, table_digests)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    _logger.info("run result stored: %s", final)
    return StoredRun(RunOutcome.NEW, final, new_fingerprint)


def _compare(
    result: RunResult,
    existing: Path,
    temporary: Path,
    new_fingerprint: str,
    table_digests: dict[str, str],
) -> StoredRun:
    """Compare a new run result with the stored one; the stored tables are not re-hashed.

    A stored run result of another result schema version is refused by the same check as
    in `read_run_result`, before any comparison; the caller discards the new result.
    """
    stored = _read_manifest(existing)
    stored_fingerprint: str = stored["fingerprint"]
    stored_digests: dict[str, str] = stored["table_digests"]
    if stored_fingerprint == new_fingerprint:
        shutil.rmtree(temporary)
        return StoredRun(RunOutcome.REPRODUCED, existing, new_fingerprint)
    differing = [
        name
        for name in sorted(set(stored_digests) | set(table_digests))
        if stored_digests.get(name) != table_digests.get(name)
    ]
    mismatch_dir = (
        existing.parent / MISMATCH_DIR / f"{result.run_id}-{result.run_metadata.started_at}"
    )
    mismatch_dir.parent.mkdir(exist_ok=True)
    temporary.rename(mismatch_dir)
    raise FingerprintMismatchError(result.run_id, existing, mismatch_dir, tuple(differing))


def _session(value: object) -> Session:
    return Session(cast(date, value))


def _optional_session(value: object) -> Session | None:
    return None if value is None else _session(value)


_ROW_READERS: Final[dict[str, Callable[[dict[str, Any]], object]]] = {
    "ledger_cash": lambda r: LedgerCashRow(session=_session(r["session"]), cash=r["cash"]),
    "ledger_positions": lambda r: LedgerPositionRow(
        session=_session(r["session"]),
        instrument=Instrument(r["instrument"]),
        quantity=r["quantity"],
        mark_price=r["mark_price"],
        mark_stale=r["mark_stale"],
    ),
    "cost_lines": lambda r: CostLineRow(
        session=_session(r["session"]),
        instrument=Instrument(r["instrument"]),
        kind=CostKind(r["kind"]),
        fill_id=r["fill_id"],
        amount=r["amount"],
    ),
    "dividend_lines": lambda r: DividendLineRow(
        session=_session(r["session"]),
        instrument=Instrument(r["instrument"]),
        quantity=r["quantity"],
        cash_per_share=r["cash_per_share"],
        amount=r["amount"],
    ),
    "orders": lambda r: OrderRow(
        order_id=r["order_id"],
        decision_session=_session(r["decision_session"]),
        instrument=Instrument(r["instrument"]),
        quantity=r["quantity"],
        fill_session=_optional_session(r["fill_session"]),
        price_field=PriceField(r["price_field"]),
        status=OrderStatus(r["status"]),
        expiry_reason=None if r["expiry_reason"] is None else ExpiryReason(r["expiry_reason"]),
    ),
    "fills": lambda r: FillRow(
        fill_id=r["fill_id"],
        order_id=r["order_id"],
        session=_session(r["session"]),
        instrument=Instrument(r["instrument"]),
        quantity=r["quantity"],
        reference_price=r["reference_price"],
        fill_price=r["fill_price"],
    ),
    "audit_records": lambda r: AuditRecordRow(
        strategy_id=r["strategy_id"],
        intent_id=r["intent_id"],
        session=_session(r["session"]),
        lifecycle=Lifecycle(r["lifecycle"]),
        strength=r["strength"],
        strategy_reference=r["strategy_reference"],
        fate=FateKind(r["fate"]),
        factor=r["factor"],
        reason=r["reason"],
        exit_reason=r["exit_reason"],
    ),
    "audit_legs": lambda r: AuditLegRow(
        strategy_id=r["strategy_id"],
        intent_id=r["intent_id"],
        session=_session(r["session"]),
        instrument=Instrument(r["instrument"]),
        weight=r["weight"],
        target=r["target"],
        proposed_order=r["proposed_order"],
        end_state=r["end_state"],
    ),
    "allocations": lambda r: AllocationRow(
        strategy_id=r["strategy_id"],
        intent_id=r["intent_id"],
        session=_session(r["session"]),
        instrument=Instrument(r["instrument"]),
        kind=AllocationKind(r["kind"]),
        quantity=r["quantity"],
        order_id=r["order_id"],
        fill_session=_optional_session(r["fill_session"]),
        outcome=AllocationOutcome(r["outcome"]),
        expiry_reason=None if r["expiry_reason"] is None else ExpiryReason(r["expiry_reason"]),
        price=r["price"],
        commission_share=r["commission_share"],
    ),
}


def _read_rows(run_dir: Path, name: str) -> tuple[Any, ...]:
    table = pq.read_table(run_dir / TABLES_DIR / f"{name}.parquet", schema=SCHEMAS[name])
    return tuple(_ROW_READERS[name](row) for row in table.to_pylist())


def _read_manifest(run_dir: Path) -> dict[str, Any]:
    """The stored manifest; the one check of the result schema version (ADR 0006)."""
    manifest: dict[str, Any] = json.loads((run_dir / MANIFEST_FILE).read_bytes())
    version = manifest.get("result_schema_version")
    if version != RESULT_SCHEMA_VERSION:
        raise PersistenceError(
            f"{run_dir}: the stored run result has result_schema_version {version!r}, the "
            f"current one is {RESULT_SCHEMA_VERSION}; re-run it on current code"
        )
    return manifest


def read_run_result(run_dir: Path) -> StoredRunResult:
    """Load a stored run result; any other result schema version is rejected."""
    manifest = _read_manifest(run_dir)
    return StoredRunResult(
        result_schema_version=manifest["result_schema_version"],
        run_id=manifest["run_id"],
        run_config_id=manifest["run_config_id"],
        snapshot_id=manifest["snapshot_id"],
        reproducible=manifest["reproducible"],
        fingerprint=manifest["fingerprint"],
        run_config=json.loads((run_dir / RUN_CONFIG_FILE).read_bytes()),
        provenance=json.loads((run_dir / PROVENANCE_FILE).read_bytes()),
        tables=ResultTables(
            ledger_cash=_read_rows(run_dir, "ledger_cash"),
            ledger_positions=_read_rows(run_dir, "ledger_positions"),
            cost_lines=_read_rows(run_dir, "cost_lines"),
            dividend_lines=_read_rows(run_dir, "dividend_lines"),
            orders=_read_rows(run_dir, "orders"),
            fills=_read_rows(run_dir, "fills"),
            audit_records=_read_rows(run_dir, "audit_records"),
            audit_legs=_read_rows(run_dir, "audit_legs"),
            allocations=_read_rows(run_dir, "allocations"),
        ),
    )
