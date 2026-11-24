"""Shared helpers of the schema pin tests (CODING_STANDARDS.md rule 16; #109).

A pin test asserts `(VERSION, schema_digest, reference_value)` against pinned literals,
through the real entry point of the stored format. A failure means the layout changed
without a version bump: bump the version constant named in the message, then update the
pins.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import types
import typing
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

import pyarrow as pa


def canonical_digest(declared: Any) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no whitespace) of a declaration.

    Dates and instants, which JSON has no form for, enter as their `str`.
    """
    text = json.dumps(declared, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def arrow_columns(schema: pa.Schema) -> list[list[Any]]:
    """Each column as `[name, type, precision, scale, nullable]`."""
    return [
        [
            field.name,
            str(field.type),
            getattr(field.type, "precision", None),
            getattr(field.type, "scale", None),
            field.nullable,
        ]
        for field in schema
    ]


def pin_message(what: str, version_name: str, adr: str) -> str:
    """The failure message of a pin test."""
    return f"{what} changed: bump {version_name} ({adr}) and update the pins"


def encode_declared(value: object, where: str) -> Any:
    """A declared constant as JSON-able data; fails on a value it cannot represent.

    Arrow schemas become their columns, Arrow types their text, sequences lists, sets
    sorted lists, mappings dicts. Anything else raises, so a new kind of constant is
    handled here on purpose and never skipped.
    """
    if isinstance(value, pa.Schema):
        return arrow_columns(value)
    if isinstance(value, pa.DataType):
        return str(value)
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, tuple | list):
        return [encode_declared(v, f"{where}[{i}]") for i, v in enumerate(value)]
    if isinstance(value, frozenset | set):
        return sorted(encode_declared(v, where) for v in value)
    if isinstance(value, dict):
        return {str(k): encode_declared(v, f"{where}[{k!r}]") for k, v in value.items()}
    raise TypeError(f"{where}: cannot encode {type(value).__name__} for a schema digest")


def declared_constants(module: types.ModuleType, exclude: tuple[str, ...]) -> dict[str, Any]:
    """Every public upper-case constant of `module` except `exclude`, encoded."""
    return {
        name: encode_declared(getattr(module, name), f"{module.__name__}.{name}")
        for name in sorted(vars(module))
        if name.isupper() and not name.startswith("_") and name not in exclude
    }


_SCALARS: tuple[type, ...] = (bool, int, float, str, Decimal, date, datetime)


def type_tree(tp: Any, seen: tuple[str, ...] = ()) -> Any:
    """The type tree of an annotation as JSON-able data.

    Dataclasses give their fields (resolved with `typing.get_type_hints`), enums their
    member names and values, generics their resolved arguments, `NewType`s and `type`
    aliases what they stand for (a recursive alias is cut at its second visit). A type
    that is none of these and no known scalar raises.
    """
    if tp is None or tp is type(None):
        return "None"
    if tp is Ellipsis:
        return "..."
    if isinstance(tp, typing.TypeAliasType):
        if tp.__name__ in seen:
            return {"alias": tp.__name__, "recursive": True}
        return {"alias": tp.__name__, "of": type_tree(tp.__value__, (*seen, tp.__name__))}
    if isinstance(tp, typing.NewType):
        return {"newtype": tp.__name__, "of": type_tree(tp.__supertype__, seen)}
    origin = typing.get_origin(tp)
    if origin is not None:
        is_union = origin is typing.Union or origin is types.UnionType
        name = "union" if is_union else origin.__qualname__
        return {"generic": name, "args": [type_tree(a, seen) for a in typing.get_args(tp)]}
    if isinstance(tp, type) and issubclass(tp, Enum):
        return {"enum": tp.__qualname__, "members": [[m.name, m.value] for m in tp]}
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        hints = typing.get_type_hints(tp)
        fields = [[f.name, type_tree(hints[f.name], seen)] for f in dataclasses.fields(tp)]
        return {"dataclass": tp.__qualname__, "fields": fields}
    if tp in _SCALARS:
        return tp.__qualname__
    raise TypeError(f"cannot represent {tp!r} in a type tree")
