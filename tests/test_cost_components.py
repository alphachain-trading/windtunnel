"""The Stage 1 cost components, tested on the component (ADR 0007, Hand-verifiable cases).

Pure formulas are tested here; booking and the run-level behaviour are in
`tests/test_costs.py`. Every expected value is derived by hand in the comments.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from windtunnel.components.borrow.flat_borrow import FlatBorrow
from windtunnel.components.commission.ibkr_fixed import IbkrFixed
from windtunnel.components.slippage.fixed_bps import FixedBpsSlippage
from windtunnel.kernel import CostKind, Fill, Instrument, PriceField, Session

B, SEC, TAF, CAT = CostKind.BROKERAGE, CostKind.SEC_FEE, CostKind.FINRA_TAF, CostKind.CAT_FEE

IBKR_PARAMS = {
    "per_share": "0.005",
    "min_per_order": "1.00",
    "max_pct_of_trade_value": "0.01",
    "sec_fee_rate_on_sale_value": "0",
    "taf_rate_per_share_sold": "0",
    "taf_max_per_trade": "0",
    "cat_rate_per_share": "0",
}


def fill(quantity: int, price: str) -> Fill:
    return Fill(
        fill_id=1,
        order_id=1,
        instrument=Instrument("AAA"),
        session=Session(date(2026, 3, 3)),
        price_field=PriceField.OPEN,
        quantity=quantity,
        reference_price=Decimal(price),
        fill_price=Decimal(price),
    )


def lines(params: dict[str, str], quantity: int, price: str) -> dict[CostKind, Decimal]:
    return dict(IbkrFixed(params).commission_lines(fill(quantity, price)))


@dataclass(frozen=True)
class IbkrCase:
    """One commission case with its source; real IBKR statements join as further rows."""

    source: str
    quantity: int
    price: str
    brokerage: str


# ADR 0004, Consequences: IBKR's published Fixed examples, brokerage only (retrieved
# 2026-11-10). Rows from real IBKR statements are added here with their statement source.
IBKR_PUBLISHED = "interactivebrokers.com, Commissions, Stocks, United States (Fixed)"
IBKR_CASES = [
    # 100 * 0.005 = 0.50 < minimum 1.00; cap 0.01 * 2,500 = 25 -> 1.00
    IbkrCase(IBKR_PUBLISHED, 100, "25.00", "1.00"),
    # 1,000 * 0.005 = 5.00; cap 0.01 * 25,000 = 250 -> 5.00
    IbkrCase(IBKR_PUBLISHED, 1000, "25.00", "5.00"),
    # 1,000 * 0.005 = 5.00 > cap 0.01 * 250 = 2.50 -> 2.50
    IbkrCase(IBKR_PUBLISHED, 1000, "0.25", "2.50"),
]


class TestIbkrFixed:
    @pytest.mark.parametrize("case", IBKR_CASES, ids=lambda c: f"{c.quantity}@{c.price}")
    def test_the_published_examples(self, case: IbkrCase) -> None:
        zero = Decimal("0.00")
        assert lines(IBKR_PARAMS, case.quantity, case.price) == {
            B: Decimal(case.brokerage),
            SEC: zero,
            TAF: zero,
            CAT: zero,
        }

    def test_the_cap_wins_over_the_minimum(self) -> None:
        # 100 * 0.005 = 0.50 -> minimum 1.00; cap 0.01 * 50.00 = 0.50 -> 0.50
        assert lines(IBKR_PARAMS, 100, "0.50")[B] == Decimal("0.50")

    def test_regulatory_fees_on_a_sell(self) -> None:
        params = IBKR_PARAMS | {
            "sec_fee_rate_on_sale_value": "0.0000278",
            "taf_rate_per_share_sold": "0.000166",
            "taf_max_per_trade": "8.30",
            "cat_rate_per_share": "0.000035",
        }
        # Sell 1,000 at 20.00, v = 20,000: brokerage 5.00; SEC 0.556 -> 0.56;
        # TAF 0.166 -> 0.17; CAT 0.035 -> half-even 0.04 (3.5 cents, 3 odd, up).
        assert lines(params, -1000, "20.00") == {
            B: Decimal("5.00"),
            SEC: Decimal("0.56"),
            TAF: Decimal("0.17"),
            CAT: Decimal("0.04"),
        }

    def test_the_taf_maximum_per_trade(self) -> None:
        params = IBKR_PARAMS | {"taf_rate_per_share_sold": "0.000166", "taf_max_per_trade": "8.30"}
        # 100,000 * 0.000166 = 16.60 > maximum 8.30
        assert lines(params, -100_000, "1.00")[TAF] == Decimal("8.30")

    def test_sec_fee_and_taf_only_on_sells(self) -> None:
        params = IBKR_PARAMS | {
            "sec_fee_rate_on_sale_value": "0.0000278",
            "taf_rate_per_share_sold": "0.000166",
            "taf_max_per_trade": "8.30",
            "cat_rate_per_share": "0.000035",
        }
        # Buy 1,000 at 20.00: brokerage 5.00; no SEC fee, no TAF; CAT 0.035 -> 0.04.
        assert lines(params, 1000, "20.00") == {
            B: Decimal("5.00"),
            SEC: Decimal("0.00"),
            TAF: Decimal("0.00"),
            CAT: Decimal("0.04"),
        }

    @pytest.mark.parametrize(
        ("changes", "quantity", "price", "kind", "expected"),
        [
            # 117 * 0.005 = 0.585, no minimum, cap 100 % -> half-even 0.58 (half-up 0.59)
            (
                {"min_per_order": "0", "max_pct_of_trade_value": "1"},
                117,
                "10.00",
                B,
                "0.58",
            ),
            # Sell 100 at 10.00: 1,000 * 0.000025 = 0.025 -> 0.02 (half-up 0.03)
            ({"sec_fee_rate_on_sale_value": "0.000025"}, -100, "10.00", SEC, "0.02"),
            # Sell 100: 100 * 0.00045 = 0.045 -> 0.04 (half-up 0.05)
            (
                {"taf_rate_per_share_sold": "0.00045", "taf_max_per_trade": "8.30"},
                -100,
                "10.00",
                TAF,
                "0.04",
            ),
            # 100 * 0.00025 = 0.025 -> 0.02 (half-up 0.03)
            ({"cat_rate_per_share": "0.00025"}, -100, "10.00", CAT, "0.02"),
        ],
        ids=["brokerage", "sec_fee", "finra_taf", "cat_fee"],
    )
    def test_each_line_is_rounded_to_the_cent_half_even(
        self, changes: dict[str, str], quantity: int, price: str, kind: CostKind, expected: str
    ) -> None:
        assert lines(IBKR_PARAMS | changes, quantity, price)[kind] == Decimal(expected)

    def test_the_fee_base_is_the_exact_trade_value(self) -> None:
        # Decision 3 on #57: v = 200 * 5.000020 = 1,000.004, not the booked 1,000.00.
        # SEC 1,000.004 * 0.000025 = 0.0250001 -> 0.03; on 1,000.00 it would be 0.02.
        params = IBKR_PARAMS | {"sec_fee_rate_on_sale_value": "0.000025"}
        assert lines(params, -200, "5.000020")[SEC] == Decimal("0.03")

    @pytest.mark.parametrize(
        ("params", "message"),
        [
            ({k: v for k, v in IBKR_PARAMS.items() if k != "per_share"}, "takes exactly"),
            (IBKR_PARAMS | {"extra": "0"}, "takes exactly"),
            (IBKR_PARAMS | {"per_share": 0.005}, "written as a str"),
            (IBKR_PARAMS | {"per_share": "abc"}, "not a decimal number"),
            (IBKR_PARAMS | {"per_share": "-0.005"}, ">= 0"),
            (IBKR_PARAMS | {"per_share": "NaN"}, ">= 0"),
            (IBKR_PARAMS | {"per_share": "Infinity"}, ">= 0"),
        ],
        ids=["missing", "extra", "float", "not-decimal", "negative", "nan", "infinite"],
    )
    def test_invalid_parameters_are_rejected(self, params: Any, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            IbkrFixed(params)


def flat_borrow(rate: str, day_count: str) -> FlatBorrow:
    return FlatBorrow({"borrow_rate_annual": rate, "day_count": day_count})


class TestFlatBorrow:
    @pytest.mark.parametrize(
        ("day_count", "calendar_days", "expected"),
        [
            # Friday to Monday, charged in arrears at Monday's mark: 3 calendar days.
            # 100,000 * 0.003 * 3 / 360 = 2.50
            ("ACT/360", 3, "2.50"),
            # 100,000 * 0.003 * 3 / 365 = 2.4657... -> 2.47
            ("ACT/365", 3, "2.47"),
            # One night: 100,000 * 0.003 / 360 = 0.8333... -> 0.83
            ("ACT/360", 1, "0.83"),
            # 100,000 * 0.003 / 365 = 0.8219... -> 0.82
            ("ACT/365", 1, "0.82"),
        ],
        ids=["weekend-360", "weekend-365", "night-360", "night-365"],
    )
    def test_charged_in_arrears_across_a_weekend_gap(
        self, day_count: str, calendar_days: int, expected: str
    ) -> None:
        amount = flat_borrow("0.003", day_count).borrow(Decimal("100000.000000"), calendar_days)
        assert amount == Decimal(expected)
        assert amount.as_tuple().exponent == -2

    def test_rounded_once_half_even(self) -> None:
        # 1,000 * 0.003 * 3 / 360 = 0.025 -> 0.02 (half-up 0.03)
        assert flat_borrow("0.003", "ACT/360").borrow(Decimal("1000"), 3) == Decimal("0.02")

    def test_a_tie_after_division_rounds_half_even(self) -> None:
        # 1,010 * 0.18 * 1 / 360 = 0.505 exactly -> 0.50 (half-up 0.51)
        assert flat_borrow("0.18", "ACT/360").borrow(Decimal("1010"), 1) == Decimal("0.50")

    def test_a_zero_rate_charges_nothing(self) -> None:
        assert flat_borrow("0", "ACT/360").borrow(Decimal("100000"), 3) == Decimal("0.00")

    @pytest.mark.parametrize(
        ("params", "message"),
        [
            ({"borrow_rate_annual": "0.003"}, "takes exactly"),
            ({"borrow_rate_annual": 0.003, "day_count": "ACT/360"}, "written as a str"),
            ({"borrow_rate_annual": "-0.003", "day_count": "ACT/360"}, ">= 0"),
            ({"borrow_rate_annual": "NaN", "day_count": "ACT/360"}, ">= 0"),
            ({"borrow_rate_annual": "0.003", "day_count": "30/360"}, "day_count"),
        ],
        ids=["missing", "float", "negative", "nan", "unknown-day-count"],
    )
    def test_invalid_parameters_are_rejected(self, params: Any, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            FlatBorrow(params)


class TestFixedBpsSlippage:
    @pytest.mark.parametrize(
        ("bps", "quantity", "reference", "expected"),
        [
            # 10.00 * 1.0002 = 10.002; 10.00 * 0.9998 = 9.998
            ("2", 100, "10.000000", "10.002000"),
            ("2", -100, "10.000000", "9.998000"),
            # 12.345678 * 1.00025 = 12.3487644195 -> 12.348764
            ("2.5", 1, "12.345678", "12.348764"),
            # 12.345678 * 0.99975 = 12.3425915805 -> 12.342592
            ("2.5", -1, "12.345678", "12.342592"),
            # 1.000000 * 1.0000005 = 1.0000005 -> half-even 1.000000 (half-up 1.000001)
            ("0.005", 1, "1.000000", "1.000000"),
            # bps 0: the fill price is the reference price
            ("0", -7, "3.141593", "3.141593"),
        ],
        ids=["buy", "sell", "buy-quantized", "sell-quantized", "tie-half-even", "zero"],
    )
    def test_always_adverse_and_quantized_to_scale_6(
        self, bps: str, quantity: int, reference: str, expected: str
    ) -> None:
        price = FixedBpsSlippage({"bps": bps}).fill_price(quantity, Decimal(reference))
        assert price == Decimal(expected)
        assert price.as_tuple().exponent == -6

    @pytest.mark.parametrize(
        ("params", "message"),
        [
            ({}, "takes exactly"),
            ({"bps": 2}, "written as a str"),
            ({"bps": "-1"}, "0 <= bps"),
            ({"bps": "10000"}, "0 <= bps"),
            ({"bps": "NaN"}, "0 <= bps"),
        ],
        ids=["missing", "int", "negative", "whole-price", "nan"],
    )
    def test_invalid_parameters_are_rejected(self, params: Any, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            FixedBpsSlippage(params)


@pytest.mark.parametrize(
    ("component", "params", "expected"),
    [
        (
            IbkrFixed,
            IBKR_PARAMS | {"per_share": Decimal("0.0050")},
            {k: Decimal(v) for k, v in IBKR_PARAMS.items()},
        ),
        (
            FlatBorrow,
            {"borrow_rate_annual": "0.0030", "day_count": "ACT/365"},
            {"borrow_rate_annual": Decimal("0.003"), "day_count": "ACT/365"},
        ),
        (FixedBpsSlippage, {"bps": "2.0"}, {"bps": Decimal(2)}),
    ],
    ids=["ibkr-fixed", "flat-borrow", "fixed-bps"],
)
def test_normalize_params_yields_decimals_and_is_idempotent(
    component: Any, params: Any, expected: Any
) -> None:
    # Decision 2 on #62: on the class, no instance; a Decimal parameter is accepted as a
    # str or a Decimal and normalized to a Decimal; normalizing twice changes nothing.
    normalized = component.normalize_params(params)
    assert normalized == expected
    assert all(isinstance(v, Decimal) for k, v in normalized.items() if k != "day_count")
    assert component.normalize_params(normalized) == normalized
