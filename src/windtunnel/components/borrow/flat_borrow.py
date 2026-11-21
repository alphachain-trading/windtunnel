"""FlatBorrow, Stage 1's borrow (ADR 0004, Costs): one annual rate for every instrument."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Final

from windtunnel.kernel import ParamValue

# Day-count base -> denominator of the year fraction (calendar days / denominator).
DAY_COUNTS: Final[Mapping[str, int]] = {"ACT/360": 360, "ACT/365": 365}


def _rate(params: Mapping[str, ParamValue]) -> Decimal:
    raw = params["borrow_rate_annual"]
    if isinstance(raw, Decimal):
        rate = raw
    elif isinstance(raw, str):
        try:
            rate = Decimal(raw)
        except InvalidOperation:
            raise ValueError(f"borrow_rate_annual is not a decimal number: {raw!r}") from None
    else:
        raise ValueError(f"borrow_rate_annual must be a Decimal written as a str, got {raw!r}")
    if not rate.is_finite() or rate < 0:
        raise ValueError(f"borrow_rate_annual must be finite and >= 0, got {raw!r}")
    return rate


class FlatBorrow:
    """Implements `Borrow`: |short value| * `borrow_rate_annual` * calendar days / base.

    `borrow_rate_annual` is a fraction, a `Decimal` (a str in TOML, e.g. "0.003"),
    `day_count` is "ACT/360" or "ACT/365". Weekends and holidays count through the
    calendar days. The exact amount is rounded once to the cent with ROUND_HALF_EVEN.
    """

    @classmethod
    def normalize_params(cls, params: Mapping[str, ParamValue]) -> Mapping[str, ParamValue]:
        expected = {"borrow_rate_annual", "day_count"}
        if set(params) != expected:
            raise ValueError(f"FlatBorrow takes exactly {sorted(expected)}, got {sorted(params)}")
        day_count = params["day_count"]
        if not isinstance(day_count, str) or day_count not in DAY_COUNTS:
            raise ValueError(f"day_count must be one of {sorted(DAY_COUNTS)}, got {day_count!r}")
        return {"borrow_rate_annual": _rate(params), "day_count": day_count}

    def __init__(self, params: Mapping[str, ParamValue]) -> None:
        normalized = self.normalize_params(params)
        self._rate = _rate(normalized)
        self._denominator = DAY_COUNTS[str(normalized["day_count"])]

    def borrow(self, short_value: Decimal, calendar_days: int) -> Decimal:
        if isinstance(calendar_days, bool) or not isinstance(calendar_days, int):
            raise ValueError(f"calendar_days must be an int, got {calendar_days!r}")
        if calendar_days < 1:
            raise ValueError(f"calendar_days must be >= 1, got {calendar_days}")
        if not short_value.is_finite() or short_value < 0:
            raise ValueError(f"short_value must be finite and >= 0, got {short_value}")
        # Exact rational arithmetic; round() on a Fraction rounds half to even.
        exact = Fraction(short_value) * Fraction(self._rate) * calendar_days / self._denominator
        cents = round(exact * 100)
        return Decimal(cents).scaleb(-2)
