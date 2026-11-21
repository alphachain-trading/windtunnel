"""Persistence at its entry points (ADR 0006, Layout and writing; amended precision).

An off-scale `Decimal` cannot arise through Run, because every amount is quantized
before booking; so the guard is tested on `write_run_result` itself.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from windtunnel.kernel import (
    ComponentConfig,
    CostKind,
    CostLineRow,
    Distribution,
    Environment,
    FillConvention,
    FillRow,
    InitialCapital,
    InstallSource,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    LocalModule,
    OrderRow,
    OrderStatus,
    Platform,
    PriceField,
    Provenance,
    PythonBuild,
    RefitSchedule,
    ResultTables,
    RunConfig,
    RunResult,
    Session,
    SourceKind,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.persistence import (
    OffScaleDecimalError,
    PersistenceError,
    RunResultExistsError,
    read_run_result,
    write_run_result,
)

AAA = Instrument("AAA")
S1, S2 = Session(date(2026, 3, 2)), Session(date(2026, 3, 3))
RUN_ID = "c" * 64

CONFIG = RunConfig(
    config_schema_version=1,
    snapshot_id="a" * 64,
    instruments=(AAA,),
    history_start=S1,
    period_start=S1,
    period_end=S2,
    fill_convention=FillConvention(1, PriceField.OPEN),
    backend="native",
    initial_capital=InitialCapital(Decimal("1000.00"), "USD"),
    strategies=(StrategyEntry("s", "a.b:C", RefitSchedule.NEVER, {"day": date(2026, 3, 2)}),),
    portfolio_construction=ComponentConfig("a.b:D", {}),
    risk_manager=ComponentConfig("a.b:E", {}),
    commission=ZERO_COMMISSION,
    borrow=ZERO_BORROW,
    slippage=ZERO_SLIPPAGE,
)

TABLES = ResultTables(
    ledger_cash=(LedgerCashRow(S1, Decimal("1000.00")), LedgerCashRow(S2, Decimal("900.00"))),
    ledger_positions=(LedgerPositionRow(S2, AAA, 10, Decimal("10.000000"), False),),
    cost_lines=(
        CostLineRow(S2, AAA, CostKind.BROKERAGE, 1, Decimal("1.00")),
        CostLineRow(S2, AAA, CostKind.BORROW, None, Decimal("0.05")),
    ),
    orders=(OrderRow(1, S1, AAA, 10, S2, PriceField.OPEN, OrderStatus.FILLED, None),),
    fills=(FillRow(1, 1, S2, AAA, 10, Decimal("10.000000"), Decimal("10.000000")),),
)

PROVENANCE = Provenance(
    code_identity="c" * 64,
    local_modules=(LocalModule("strategies.pairs", "e" * 64, "d" * 40, "strategies/pairs.py"),),
    environment=Environment(
        distributions=(
            Distribution("numpy", "2.4.1", InstallSource(SourceKind.INDEX, None, None, None, None)),
        ),
        python=PythonBuild("CPython", "3.14.3", ("main", "Mar 15 2026 11:28:51"), "GCC", ""),
        platform=Platform("Linux", "", "glibc 2.39", "x86_64", "CPU"),
    ),
    reproducible=True,
    not_reproducible=(),
)

RESULT = RunResult(
    run_config=CONFIG,
    run_config_id="b" * 64,
    run_id=RUN_ID,
    provenance=PROVENANCE,
    tables=TABLES,
)


def test_round_trip(tmp_path: Path) -> None:
    run_dir = write_run_result(tmp_path / "runs", RESULT)

    assert run_dir == tmp_path / "runs" / RUN_ID
    assert sorted(p.name for p in run_dir.iterdir()) == [
        "manifest.json",
        "provenance.json",
        "run_config.json",
        "tables",
    ]
    assert json.loads((run_dir / "manifest.json").read_bytes()) == {
        "result_schema_version": 1,
        "run_id": RUN_ID,
        "run_config_id": "b" * 64,
        "snapshot_id": "a" * 64,
        "reproducible": True,
    }
    assert json.loads((run_dir / "provenance.json").read_bytes()) == {
        "code_identity": "c" * 64,
        "local_modules": [
            {
                "module": "strategies.pairs",
                "sha256": "e" * 64,
                "commit": "d" * 40,
                "path": "strategies/pairs.py",
            }
        ],
        "environment": {
            "distributions": [
                {
                    "name": "numpy",
                    "version": "2.4.1",
                    "source": {
                        "kind": "index",
                        "url": None,
                        "vcs": None,
                        "commit": None,
                        "hash": None,
                    },
                }
            ],
            "python": {
                "implementation": "CPython",
                "version": "3.14.3",
                "build": ["main", "Mar 15 2026 11:28:51"],
                "compiler": "GCC",
                "abiflags": "",
            },
            "platform": {
                "os": "Linux",
                "os_release": "",
                "libc": "glibc 2.39",
                "machine": "x86_64",
                "cpu_model": "CPU",
            },
        },
        "reproducible": True,
        "not_reproducible": [],
    }
    assert (run_dir / "run_config.json").read_bytes() == canonical_run_config(CONFIG)
    stored = read_run_result(run_dir)
    assert stored.tables == TABLES
    assert stored.run_config["initial_capital"] == {"amount": "1E+3", "currency": "USD"}
    assert stored.snapshot_id == "a" * 64
    assert stored.reproducible is True
    assert stored.provenance["code_identity"] == "c" * 64


@pytest.mark.parametrize(
    "tables",
    [
        replace(TABLES, ledger_cash=(LedgerCashRow(S1, Decimal("1000.005")),)),
        replace(
            TABLES,
            fills=(FillRow(1, 1, S2, AAA, 10, Decimal("10.0000001"), Decimal("10.000000")),),
        ),
        replace(
            TABLES,
            cost_lines=(CostLineRow(S2, AAA, CostKind.CAT_FEE, 1, Decimal("0.005")),),
        ),
        replace(TABLES, ledger_cash=(LedgerCashRow(S1, Decimal("1E+36")),)),
        replace(TABLES, ledger_cash=(LedgerCashRow(S1, Decimal("NaN")),)),
    ],
    ids=["cash-scale-3", "price-scale-7", "cost-scale-3", "over-precision", "nan"],
)
def test_an_off_scale_decimal_writes_nothing(tmp_path: Path, tables: ResultTables) -> None:
    base = tmp_path / "runs"
    with pytest.raises(OffScaleDecimalError):
        write_run_result(base, replace(RESULT, tables=tables))
    assert not base.exists() or list(base.iterdir()) == []


def test_trailing_zeros_beyond_the_scale_are_exact(tmp_path: Path) -> None:
    tables = replace(TABLES, ledger_cash=(LedgerCashRow(S1, Decimal("1000.0000")),))
    run_dir = write_run_result(tmp_path / "runs", replace(RESULT, tables=tables))
    assert read_run_result(run_dir).tables.ledger_cash[0].cash == Decimal("1000.00")


def test_an_existing_run_directory_fails_and_stays(tmp_path: Path) -> None:
    base = tmp_path / "runs"
    run_dir = write_run_result(base, RESULT)
    before = (run_dir / "manifest.json").read_bytes()
    with pytest.raises(RunResultExistsError):
        write_run_result(base, RESULT)
    assert (run_dir / "manifest.json").read_bytes() == before
    assert [p.name for p in base.iterdir()] == [RUN_ID]


def test_another_result_schema_version_is_rejected(tmp_path: Path) -> None:
    run_dir = write_run_result(tmp_path / "runs", RESULT)
    manifest = json.loads((run_dir / "manifest.json").read_bytes())
    (run_dir / "manifest.json").write_text(json.dumps({**manifest, "result_schema_version": 2}))
    with pytest.raises(PersistenceError, match="result_schema_version"):
        read_run_result(run_dir)
