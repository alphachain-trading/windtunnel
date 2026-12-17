"""ExposureLimits through Run (#320): a gross exposure cap and a per-intent cap.

Expected values are derived by hand (EqualSize N = 1000, constant prices AAA 10, BBB 20,
CCC 25; OneShare where a test needs unit quantities). All values are invented.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_intent_lifecycle import (
    AAA,
    BBB,
    CCC,
    ONE_SHARE,
    S0,
    S1,
    S2,
    S3,
    S4,
    SESSIONS,
    close,
    make_config,
    open_,
    positions,
    run_tables,
    schedule,
    update,
)
from windtunnel.components.risk_manager import ExposureLimits
from windtunnel.kernel import ComponentConfig, FateKind, ResultTables, RunConfigError, Session
from windtunnel.persistence import read_run_result
from windtunnel.run import run, run_config_id
from windtunnel.snapshot import Bar

PASSED, VETOED = FateKind.PASSED, FateKind.VETOED


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


X = open_("x", ("AAA", 1.0), ("BBB", -1.0))  # EqualSize: AAA 50, BBB -25; gross notional 1000
P = open_("p", ("AAA", 1.0), ("BBB", -3.0))  # AAA 25, BBB -37; 990
Q = open_("q", ("AAA", 1.0), ("CCC", -2.0))  # AAA 33, CCC -26; 980
R = open_("r", ("BBB", 1.0), ("CCC", -1.0))  # BBB 25, CCC -20; 1000


def limits(gross: str, intent: str) -> ComponentConfig:
    return ComponentConfig(
        "windtunnel.components.risk_manager:ExposureLimits",
        {"max_gross_exposure": gross, "max_intent_gross_notional": intent},
    )


def fates(tables: ResultTables, session: Session) -> dict[str, tuple[FateKind, str | None]]:
    return {r.intent_id: (r.fate, r.reason) for r in tables.audit_records if r.session == session}


def intent_reason(value: str, limit: str) -> str:
    return f"intent gross notional {value} exceeds max_intent_gross_notional {limit}"


def gross_reason(value: str, limit: str) -> str:
    return f"gross exposure {value} after this intent exceeds max_gross_exposure {limit}"


# --- T1 ---------------------------------------------------------------------------------


def test_the_per_intent_cap_vetoes_above_it_and_passes_at_it(data_root: Path) -> None:
    tables = run_tables(
        data_root,
        schedule((S1, (X, P, Q))),
        risk_manager=limits("1000000", "990"),
    )
    assert fates(tables, S1) == {
        "x": (VETOED, intent_reason("1000.000000", "990")),
        "p": (PASSED, None),
        "q": (PASSED, None),
    }
    assert positions(tables, S2) == {AAA: 58, BBB: -37, CCC: -26}


# --- T2 ---------------------------------------------------------------------------------


def test_gross_exposure_accumulates_on_net_positions_over_and_within_decisions(
    data_root: Path,
) -> None:
    tables = run_tables(
        data_root,
        schedule((S1, (X,)), (S2, (P, Q, R))),
        risk_manager=limits("1990", "1000000"),
    )
    assert fates(tables, S1) == {"x": (PASSED, None)}
    assert fates(tables, S2) == {
        "p": (PASSED, None),
        "q": (VETOED, gross_reason("2970.000000", "1990")),
        "r": (PASSED, None),
    }
    assert positions(tables, S3) == {AAA: 75, BBB: -37, CCC: -20}


# --- T3 ---------------------------------------------------------------------------------


def test_closes_and_reducing_updates_count_before_the_records_that_need_a_decision(
    data_root: Path,
) -> None:
    tables = run_tables(
        data_root,
        schedule(
            (S1, (X,)),
            (S2, (open_("y", ("CCC", 1.0)), update("x", ("AAA", 1.0)))),
            (S3, (open_("z", ("AAA", 1.0)), close("x"))),
        ),
        portfolio_construction=ONE_SHARE,
        risk_manager=limits("35", "100"),
    )
    assert fates(tables, S1) == {"x": (PASSED, None)}
    assert fates(tables, S2)["y"] == (PASSED, None)
    assert fates(tables, S3)["z"] == (PASSED, None)
    assert positions(tables, S4) == {AAA: 1, CCC: 1}


# --- T4 ---------------------------------------------------------------------------------


def no_close(instruments: str) -> str:
    return f"no close for {instruments} at decision time"


@pytest.mark.parametrize(
    ("missing", "entries", "expected"),
    [
        pytest.param(
            {"BBB": (S3,)},
            (open_("y", ("CCC", 1.0)), open_("w", ("BBB", 1.0))),
            {"y": (VETOED, no_close("BBB")), "w": (VETOED, no_close("BBB"))},
            id="a-gap-needed-by-the-gross-check-and-by-a-leg",
        ),
        pytest.param(
            {"BBB": (S3,)},
            (close("x"), open_("y", ("CCC", 1.0))),
            {"x": (PASSED, None), "y": (PASSED, None)},
            id="b-a-gap-in-an-instrument-closed-to-zero",
        ),
        pytest.param(
            {},
            (open_("y", ("CCC", 1.0)), open_("w", ("BBB", 1.0))),
            {"y": (PASSED, None), "w": (PASSED, None)},
            id="c-positive-control-without-a-gap",
        ),
        pytest.param(
            {"AAA": (S3,), "BBB": (S3,)},
            (open_("y", ("CCC", 1.0)),),
            {"y": (VETOED, no_close("AAA, BBB"))},
            id="d-two-gaps-sorted",
        ),
        pytest.param(
            {"AAA": (S3,), "BBB": (S3,)},
            (open_("w", ("BBB", 1.0), ("AAA", -1.0)),),
            {"w": (VETOED, no_close("AAA, BBB"))},
            id="e-two-gaps-in-legs-listed-in-reverse",
        ),
    ],
)
def test_a_missing_close_vetoes_only_where_the_check_needs_it(
    data_root: Path,
    missing: dict[str, tuple[Session, ...]],
    entries: tuple[Any, ...],
    expected: dict[str, tuple[FateKind, str | None]],
) -> None:
    tables = run_tables(
        data_root,
        schedule((S1, (X,)), (S3, entries)),
        missing=missing,
        portfolio_construction=ONE_SHARE,
        risk_manager=limits("1000", "1000"),
    )
    assert fates(tables, S3) == expected


# --- T5 ---------------------------------------------------------------------------------


def test_a_record_over_both_limits_gets_the_intent_reason(data_root: Path) -> None:
    tables = run_tables(
        data_root,
        schedule((S1, (X, P))),
        risk_manager=limits("995", "990"),
    )
    assert fates(tables, S1) == {
        "x": (VETOED, intent_reason("1000.000000", "990")),
        "p": (PASSED, None),
    }


# --- T6 ---------------------------------------------------------------------------------


def moving_bars() -> tuple[Bar, ...]:
    def aaa(session: Session, open_: float, high: float, low: float, close_: float) -> Bar:
        return Bar(AAA, session, open_, high, low, close_, 1000.0)

    return (
        aaa(S0, 10.0, 10.0, 10.0, 10.0),
        aaa(S1, 10.0, 10.0, 10.0, 10.0),
        aaa(S2, 13.0, 14.0, 13.0, 14.0),
        aaa(S3, 14.0, 14.0, 14.0, 14.0),
        aaa(S4, 14.0, 14.0, 14.0, 14.0),
        *constant("BBB", SESSIONS, 20.0),
        *constant("CCC", SESSIONS, 25.0),
    )


@pytest.mark.parametrize(
    ("gross", "intent", "reason"),
    [
        pytest.param("27", "100", gross_reason("28.000000", "27"), id="a-gross"),
        pytest.param("1000", "13.5", intent_reason("14.000000", "13.5"), id="b-intent"),
    ],
)
def test_the_price_is_the_close_of_the_decision_session(
    data_root: Path,
    gross: str,
    intent: str,
    reason: str,
) -> None:
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, moving_bars())
    entries = schedule((S1, (open_("x", ("AAA", 1.0)),)), (S2, (open_("y", ("AAA", 1.0)),)))
    config = make_config(
        snapshot_id, entries, portfolio_construction=ONE_SHARE, risk_manager=limits(gross, intent)
    )
    completed = run(config, data_root=data_root)
    tables = read_run_result(completed.run_dir).tables
    assert fates(tables, S1) == {"x": (PASSED, None)}
    assert fates(tables, S2) == {"y": (VETOED, reason)}


def test_sizing_and_the_caps_price_at_the_decision_close_through_price_from_float(
    data_root: Path,
) -> None:
    # The price of AAA is 10.123456 (the float lies above 10.1234564; half-even to 6 places).
    # EqualSize: 101.23456 / 10.123456 = 10 shares; the intent's gross notional is
    # 10 * 10.123456 = 101.234560, over the cap of 101.
    bars = (
        constant("AAA", SESSIONS, 10.1234564)
        + constant("BBB", SESSIONS, 20.0)
        + constant("CCC", SESSIONS, 25.0)
    )
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    config = make_config(
        snapshot_id,
        schedule((S1, (open_("x", ("AAA", 1.0)),))),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "101.23456"},
        ),
        risk_manager=limits("1000000", "101"),
    )
    completed = run(config, data_root=data_root)
    tables = read_run_result(completed.run_dir).tables
    assert fates(tables, S1) == {"x": (VETOED, intent_reason("101.234560", "101"))}


# --- T7 ---------------------------------------------------------------------------------


def test_the_parameters_are_normalized_to_decimals() -> None:
    normalized = ExposureLimits.normalize_params(
        {"max_gross_exposure": "2000.0", "max_intent_gross_notional": Decimal("990")}
    )
    assert normalized == {
        "max_gross_exposure": Decimal("2000.0"),
        "max_intent_gross_notional": Decimal("990"),
    }
    assert str(normalized["max_gross_exposure"]) == "2000.0"
    assert ExposureLimits.normalize_params(normalized) == normalized


VALID = {"max_gross_exposure": "2000", "max_intent_gross_notional": "990"}
KEYS = "parameters must be exactly \\['max_gross_exposure', 'max_intent_gross_notional'\\]"


@pytest.mark.parametrize(
    ("params", "message"),
    [
        pytest.param({"max_gross_exposure": "2000"}, KEYS, id="missing-key"),
        pytest.param({**VALID, "extra": "1"}, KEYS, id="extra-key"),
        *(
            pytest.param(
                {**VALID, name: value},
                f"{name} must be positive, got '{value}'",
                id=f"{name}={value}",
            )
            for name in VALID
            for value in ("0", "-1")
        ),
        pytest.param(
            {**VALID, "max_gross_exposure": 1000.0}, "must be a Decimal or a str", id="float"
        ),
        pytest.param({**VALID, "max_gross_exposure": "NaN"}, "must be finite", id="nan"),
    ],
)
def test_invalid_parameters_fail_the_run_config(
    params: dict[str, Any],
    message: str,
) -> None:
    config = make_config(
        "0" * 64,
        schedule((S1, ())),
        risk_manager=ComponentConfig("windtunnel.components.risk_manager:ExposureLimits", params),
    )
    with pytest.raises(RunConfigError, match=message):
        run_config_id(config)


# --- T8 ---------------------------------------------------------------------------------


def test_the_intent_check_uses_the_target_not_the_change(data_root: Path) -> None:
    tables = run_tables(
        data_root,
        schedule(
            (S1, (X,)),
            (S2, (update("x", ("AAA", 1.0), ("BBB", -1.0), ("CCC", 1.0)),)),
        ),
        portfolio_construction=ONE_SHARE,
        risk_manager=limits("1000", "50"),
    )
    assert fates(tables, S1) == {"x": (PASSED, None)}
    assert fates(tables, S2) == {"x": (VETOED, intent_reason("55.000000", "50"))}
    assert positions(tables, S3) == {AAA: 1, BBB: -1}
