"""The run config's canonical form, the float → price conversion and the run config's
validation (ADR 0004, ADR 0006, ADR 0008).

Pure formulas are tested on the function itself (ADR 0007).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE, slippage
from windtunnel.kernel import (
    ComponentConfig,
    FillConvention,
    InitialCapital,
    Instrument,
    PriceField,
    RefitSchedule,
    RunConfig,
    RunConfigError,
    RunMetadata,
    Session,
    StrategyEntry,
    canonical_json,
    canonical_run_config,
    price_from_float,
)

SNAPSHOT_ID = "ab" * 32


def make_config(**changes: Any) -> RunConfig:
    config = RunConfig(
        config_schema_version=1,
        snapshot_id=SNAPSHOT_ID,
        instruments=(Instrument("BBB"), Instrument("AAA")),
        history_start=Session(date(2026, 3, 2)),
        period_start=Session(date(2026, 3, 3)),
        period_end=Session(date(2026, 3, 6)),
        fill_convention=FillConvention(1, PriceField.OPEN),
        backend="native",
        initial_capital=InitialCapital(Decimal("1000000"), "USD"),
        strategies=(
            StrategyEntry(
                id="scripted",
                component="tests.components.scripted:ScriptedStrategy",
                refit_schedule=RefitSchedule.NEVER,
                params={"schedule": ({"session": date(2026, 3, 3), "weight": 0.5},)},
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "100000"},
        ),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:PassThrough", {}),
        commission=ZERO_COMMISSION,
        borrow=ZERO_BORROW,
        slippage=ZERO_SLIPPAGE,
    )
    return replace(config, **changes) if changes else config


class TestPriceFromFloat:
    def test_uses_the_exact_decimal_of_the_float(self) -> None:
        # 2.5e-06 is stored as 2.50000000000000010...e-06, above the tie, so it rounds
        # up; rounding its shortest repr "2.5e-06" half-even would give 0.000002.
        assert price_from_float(2.5e-06) == Decimal("0.000003")
        assert price_from_float(10.0) == Decimal("10.000000")
        assert price_from_float(10.0).as_tuple().exponent == -6

    @pytest.mark.parametrize(
        ("value", "expected"),
        # k/128 is exact in binary and has a 5 in the 7th decimal place: an exact tie.
        [(1 / 128, "0.007812"), (3 / 128, "0.023438"), (-3 / 128, "-0.023438")],
    )
    def test_exact_ties_round_half_even(self, value: float, expected: str) -> None:
        assert price_from_float(value) == Decimal(expected)

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
    def test_non_finite_is_an_error(self, value: float) -> None:
        with pytest.raises(ValueError, match="finite"):
            price_from_float(value)


class TestCanonicalJson:
    def test_canonical_json_sorts_keys_compacts_and_writes_utf8_unescaped(self) -> None:
        # "é" is U+00E9: raw UTF-8 bytes C3 A9, not the escape \u00e9 and not Latin-1 E9.
        assert (
            canonical_json({"b": "é", "a": [1, 0.5, None]}) == b'{"a":[1,0.5,null],"b":"\xc3\xa9"}'
        )


class TestCanonicalForm:
    def test_shape_sorted_compact_utf8(self) -> None:
        raw = canonical_run_config(make_config())
        decoded = json.loads(raw)
        assert raw == json.dumps(decoded, sort_keys=True, separators=(",", ":")).encode()
        assert decoded["instruments"] == ["AAA", "BBB"]
        assert decoded["history_start"] == "2026-03-02"
        assert decoded["fill_convention"] == {"bar_offset": 1, "price_field": "open"}
        assert decoded["initial_capital"] == {"amount": "1E+6", "currency": "USD"}
        # The strategy's configuration is a unit of its own, with the ID beside it.
        assert decoded["strategies"] == [
            {
                "id": "scripted",
                "strategy": {
                    "component": "tests.components.scripted:ScriptedStrategy",
                    "params": {"schedule": [{"session": "2026-03-03", "weight": 0.5}]},
                    "refit_schedule": "never",
                },
            }
        ]
        assert decoded["config_schema_version"] == 1
        assert decoded["borrow"] == {
            "component": "windtunnel.components.borrow:FlatBorrow",
            "params": {"borrow_rate_annual": "0", "day_count": "ACT/360"},
        }
        assert {"commission", "slippage"} <= decoded.keys()

    def test_equal_configs_written_differently_have_equal_ids(self) -> None:
        a = make_config()
        b = make_config(
            instruments=(Instrument("AAA"), Instrument("BBB")),
            initial_capital=InitialCapital(Decimal("1E+6"), "USD"),
        )
        assert (
            hashlib.sha256(canonical_run_config(a)).digest()
            == hashlib.sha256(canonical_run_config(b)).digest()
        )

    @pytest.mark.parametrize(
        ("a", "b"),
        [("1E+6", "1000000"), ("1.00", "1"), ("-0", "0"), ("0.000", "0E+3")],
    )
    def test_decimal_params_are_encoded_exactly_and_without_trailing_zeros(
        self, a: str, b: str
    ) -> None:
        def form(value: str) -> bytes:
            return canonical_run_config(
                make_config(slippage=ComponentConfig("a.b:C", {"bps": Decimal(value)}))
            )

        assert form(a) == form(b)

    def test_a_result_affecting_change_changes_the_form(self) -> None:
        a = make_config()
        b = make_config(fill_convention=FillConvention(1, PriceField.CLOSE))
        assert canonical_run_config(a) != canonical_run_config(b)

    def test_a_cost_change_changes_the_form(self) -> None:
        a = make_config()
        b = make_config(slippage=slippage("2"))
        assert canonical_run_config(a) != canonical_run_config(b)


class TestRunConfigValidation:
    @pytest.mark.parametrize(
        ("changes", "message"),
        [
            ({"config_schema_version": 2}, "config_schema_version"),
            ({"config_schema_version": True}, "config_schema_version"),
            ({"snapshot_id": "AB" * 32}, "snapshot_id"),
            ({"instruments": ()}, "must not be empty"),
            ({"instruments": (Instrument("AAA"), Instrument("AAA"))}, "duplicate"),
            ({"instruments": (Instrument(""),)}, "non-empty"),
            ({"period_start": Session(date(2026, 3, 1))}, "history_start <= period_start"),
            ({"period_end": Session(date(2026, 3, 2))}, "period_start <= period_end"),
            ({"history_start": datetime(2026, 3, 2)}, "datetime.date"),  # noqa: DTZ001  # a naive datetime is the case under test
            ({"backend": ""}, "backend"),
            ({"strategies": ()}, "exactly one strategy"),
            ({"commission": None}, "commission must be a ComponentConfig"),
            ({"borrow": {"component": "a.b:C", "params": {}}}, "borrow must be a ComponentConfig"),
            ({"slippage": "a.b:C"}, "slippage must be a ComponentConfig"),
        ],
    )
    def test_invalid_fields_are_rejected(self, changes: dict[str, Any], message: str) -> None:
        with pytest.raises(RunConfigError, match=message):
            make_config(**changes)

    def test_instruments_are_stored_sorted(self) -> None:
        assert make_config().instruments == ("AAA", "BBB")

    @pytest.mark.parametrize(
        ("amount", "currency", "message"),
        [
            (Decimal("100.005"), "USD", "more than 2 decimal places"),
            (Decimal("NaN"), "USD", "finite"),
            (Decimal("100"), "EUR", "USD"),
            (Decimal("0"), "USD", "must be positive"),
            (Decimal("0.00"), "USD", "must be positive"),
            (Decimal("-0"), "USD", "must be positive"),
            (Decimal("-0.01"), "USD", "must be positive"),
            (Decimal("-1000"), "USD", "must be positive"),
        ],
    )
    def test_initial_capital(self, amount: Decimal, currency: str, message: str) -> None:
        with pytest.raises(RunConfigError, match=message):
            InitialCapital(amount, currency)

    def test_the_smallest_positive_initial_capital_is_accepted(self) -> None:
        assert InitialCapital(Decimal("0.01"), "USD").amount == Decimal("0.01")

    @pytest.mark.parametrize("strategy_id", ["", "Fast", "1x", "a-b", "_a", "a b", "ä"])
    def test_strategy_id_format(self, strategy_id: str) -> None:
        with pytest.raises(RunConfigError, match=r"\[a-z\]\[a-z0-9_\]\*"):
            StrategyEntry(strategy_id, "a.b:C", RefitSchedule.NEVER, {})

    def test_initial_capital_beyond_28_digits_is_checked_exactly(self) -> None:
        # The default context (precision 28) cannot quantize these; the check is exact.
        assert InitialCapital(Decimal("1234567890123456789012345678.90"), "USD")
        with pytest.raises(RunConfigError, match="more than 2 decimal places"):
            InitialCapital(Decimal("1234567890123456789012345678.901"), "USD")

    def test_unknown_refit_schedule(self) -> None:
        with pytest.raises(RunConfigError, match="refit_schedule"):
            StrategyEntry("s", "a.b:C", "weekly", {})  # type: ignore[arg-type]  # invalid on purpose

    def test_component_import_path(self) -> None:
        with pytest.raises(RunConfigError, match="import path"):
            ComponentConfig("a.b.C", {})

    def test_params_are_frozen_and_non_finite_floats_rejected(self) -> None:
        config = ComponentConfig("a.b:C", {"xs": (1, 2), "inner": {"k": "v"}})
        assert config.params["xs"] == (1, 2)
        with pytest.raises(TypeError):
            config.params["new"] = 1  # type: ignore[index]  # immutability under test
        with pytest.raises(RunConfigError, match="finite"):
            ComponentConfig("a.b:C", {"x": float("nan")})
        with pytest.raises(RunConfigError, match="finite"):
            ComponentConfig("a.b:C", {"x": Decimal("Infinity")})


class TestFillConvention:
    @pytest.mark.parametrize(("offset", "field"), [(0, "close"), (1, "open"), (1, "close")])
    def test_supported(self, offset: int, field: str) -> None:
        assert FillConvention(offset, PriceField(field)).bar_offset == offset

    @pytest.mark.parametrize(("offset", "field"), [(0, "open"), (2, "close"), (True, "open")])
    def test_invalid(self, offset: int, field: str) -> None:
        with pytest.raises(ValueError, match=r"before the decision|bar_offset"):
            FillConvention(offset, PriceField(field))


# --- run metadata (ADR 0006, Started at) -------------------------------------------------


def test_run_metadata_takes_the_compact_started_at() -> None:
    metadata = RunMetadata("20261121T101500.123456Z", 1.5, "host", "6.8.0")
    assert metadata.started_at == "20261121T101500.123456Z"


@pytest.mark.parametrize(
    ("started_at", "duration"),
    [
        ("2026-11-21T10:15:00Z", 1.0),
        ("20261121T101500Z", 1.0),
        ("20261121T101500.123456Z", -1.0),
        ("20261121T101500.123456Z", float("nan")),
    ],
)
def test_run_metadata_rejects_another_form(started_at: str, duration: float) -> None:
    with pytest.raises(ValueError, match=r"started_at|duration_seconds"):
        RunMetadata(started_at, duration, "host", "6.8.0")
