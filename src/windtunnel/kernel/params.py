"""Shared validation of component parameters (ADR 0008, kernel row; #104).

Each component's `normalize_params` uses these for its form: the exact set of keys and
the type of each value. Ranges and rules specific to a component stay in the component.
Every refusal is a `ValueError`, which Run reports as invalid parameters of the component.
"""

from __future__ import annotations

from collections.abc import Mapping, Set
from decimal import Decimal, InvalidOperation

from windtunnel.kernel.run_config import ParamValue


def check_param_keys(params: Mapping[str, ParamValue], expected: Set[str]) -> None:
    """Refuse `params` unless its keys are exactly `expected`: none missing, none unknown."""
    if set(params) != expected:
        raise ValueError(f"parameters must be exactly {sorted(expected)}, got {sorted(params)}")


def decimal_param(value: ParamValue, name: str) -> Decimal:
    """`value` as a finite `Decimal`; it must be a `Decimal` or a str, never a float or bool.

    A `Decimal` is returned unchanged and a str is converted exactly, so the normalized
    parameter is the value written in the run config.
    """
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, str):
        try:
            result = Decimal(value)
        except InvalidOperation:
            raise ValueError(f"{name} is not a decimal number: {value!r}") from None
    else:
        raise ValueError(f"{name} must be a Decimal or a str, got {value!r}")
    if not result.is_finite():
        raise ValueError(f"{name} must be finite, got {value!r}")
    return result


def int_param(value: ParamValue, name: str) -> int:
    """`value` as an int; a bool is refused, although Python counts it as an int."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int, got {value!r}")
    return value
