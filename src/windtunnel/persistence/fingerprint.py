"""The canonical encoding of result tables and the fingerprint (ADR 0006, Fingerprint).

Per table: rows sorted by the table's key, which must be unique; each row a JSON array of
its columns in result schema order; decimals as fixed-scale strings, integers as decimal
strings, floats as strings in their shortest round-trip form (NaN and infinity refused),
dates as ISO strings, strings as JSON strings, booleans as `true`/`false`, nulls as
`null` sorting first; one canonical JSON line per row, ended by `\n`, UTF-8; digest
SHA-256. Overall: SHA-256 of the canonical JSON
`{"result_schema_version": <n>, "tables": [[<name>, <digest>], ...]}`, sorted by name.

The encoding works on the Arrow tables that are written, so a decimal arrives at its
column's exact scale. A column type without an encoding here fails with
`PersistenceError`.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Final

import pyarrow as pa

from windtunnel.persistence.errors import DuplicateKeyError, PersistenceError

_MAX_EXAMPLES: Final = 5

type _Encoder = Callable[[Any], object]


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _decimal_encoder(scale: int) -> _Encoder:
    def encode(value: Decimal) -> str:
        return format(value, f".{scale}f")

    return encode


def _float_encoder(name: str) -> _Encoder:
    def encode(value: float) -> str:
        if not math.isfinite(value):
            raise PersistenceError(f"{name}: {value!r} has no canonical encoding")
        # repr is the shortest string that round-trips to the same float.
        return repr(float(value))

    return encode


def _encoder(name: str, field: pa.Field[Any]) -> _Encoder:
    kind = field.type
    if isinstance(kind, pa.Decimal128Type):
        return _decimal_encoder(kind.scale)
    if pa.types.is_float64(kind):
        return _float_encoder(f"{name}.{field.name}")
    if pa.types.is_int64(kind):
        return lambda value: str(int(value))
    if pa.types.is_date32(kind):
        return lambda value: date.isoformat(value)
    if pa.types.is_string(kind):
        return lambda value: str(value)
    if pa.types.is_boolean(kind):
        return lambda value: bool(value)
    raise PersistenceError(f"{name}.{field.name}: column type {kind} has no canonical encoding")


def _sort_key(key: tuple[Any, ...]) -> tuple[tuple[bool, Any], ...]:
    # Nulls sort first; non-null values of one column compare as their Python values.
    return tuple((value is not None, value) for value in key)


def table_digest(name: str, table: pa.Table, key: Sequence[str]) -> str:
    """The SHA-256 of a result table's canonical encoding; a duplicate key is refused."""
    encoders = [_encoder(name, field) for field in table.schema]
    rows = table.to_pylist()
    keys = [tuple(row[column] for column in key) for row in rows]
    duplicates = sorted((k for k, n in Counter(keys).items() if n > 1), key=_sort_key)
    if duplicates:
        shown = ", ".join(repr(d) for d in duplicates[:_MAX_EXAMPLES])
        raise DuplicateKeyError(f"{name}: key ({', '.join(key)}) is not unique: {shown}")
    ordered = sorted(zip(keys, rows, strict=True), key=lambda pair: _sort_key(pair[0]))
    digest = hashlib.sha256()
    for _, row in ordered:
        line = [
            None if row[field.name] is None else encode(row[field.name])
            for field, encode in zip(table.schema, encoders, strict=True)
        ]
        digest.update(_canonical_json(line) + b"\n")
    return digest.hexdigest()


def fingerprint(result_schema_version: int, table_digests: Mapping[str, str]) -> str:
    """The fingerprint over the table digests and the result schema version."""
    return hashlib.sha256(
        _canonical_json(
            {
                "result_schema_version": result_schema_version,
                "tables": [[name, table_digests[name]] for name in sorted(table_digests)],
            }
        )
    ).hexdigest()
