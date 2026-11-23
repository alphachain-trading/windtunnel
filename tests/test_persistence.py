"""Persistence at its entry points (ADR 0006, Layout and writing, Fingerprint).

An off-scale `Decimal` and a duplicate key cannot arise through Run, because every amount
is quantized before booking and the pipeline assigns unique keys; so these guards are
tested on `write_run_result` itself. The canonical encoding is a pure formula, tested on
Persistence (ADR 0007).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pytest

from tests.cost_configs import ZERO_BORROW, ZERO_COMMISSION, ZERO_SLIPPAGE
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    AuditLegRow,
    AuditRecordRow,
    ComponentConfig,
    CostKind,
    CostLineRow,
    Distribution,
    DividendLineRow,
    Environment,
    ExpiryReason,
    FateKind,
    FillConvention,
    FillRow,
    InitialCapital,
    InstallSource,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    Lifecycle,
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
    RunMetadata,
    RunOutcome,
    RunResult,
    Session,
    SourceKind,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.persistence import (
    RESULT_SCHEMA_VERSION,
    DuplicateKeyError,
    FingerprintMismatchError,
    OffScaleDecimalError,
    PersistenceError,
    read_run_result,
    write_run_result,
)
from windtunnel.persistence.fingerprint import table_digest
from windtunnel.persistence.run_result_store import (
    KEYS,
    MANIFEST_KEYS,
    RUN_DIR_FILES,
    SCHEMAS,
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
    dividend_lines=(DividendLineRow(S2, AAA, 10, Decimal("0.250000"), Decimal("2.50")),),
    orders=(OrderRow(1, S1, AAA, 10, S2, PriceField.OPEN, OrderStatus.FILLED, None),),
    fills=(FillRow(1, 1, S2, AAA, 10, Decimal("10.000000"), Decimal("10.000000")),),
    audit_records=(
        AuditRecordRow("s", "x", S1, Lifecycle.OPEN, 1.0, None, FateKind.PASSED, None, None),
    ),
    audit_legs=(AuditLegRow("s", "x", S1, AAA, 1.0, 10, 10, 10),),
    allocations=(
        AllocationRow(
            "s",
            "x",
            S1,
            AAA,
            AllocationKind.MARKET,
            10,
            1,
            S2,
            AllocationOutcome.FILLED,
            None,
            Decimal("10.000000"),
            Decimal("1.00"),
        ),
    ),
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
    run_metadata=RunMetadata("20261121T101500.123456Z", 1.25, "host", "6.8.0-1-generic"),
)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def table_digests(run_dir: Path) -> dict[str, str]:
    digests: dict[str, str] = json.loads((run_dir / "manifest.json").read_bytes())["table_digests"]
    return digests


def test_round_trip(tmp_path: Path) -> None:
    run_dir = write_run_result(tmp_path / "runs", RESULT).run_dir

    assert run_dir == tmp_path / "runs" / RUN_ID
    assert sorted(p.name for p in run_dir.iterdir()) == [
        "manifest.json",
        "provenance.json",
        "run_config.json",
        "run_metadata.json",
        "tables",
    ]
    manifest = json.loads((run_dir / "manifest.json").read_bytes())
    digests = manifest.pop("table_digests")
    fingerprint = manifest.pop("fingerprint")
    assert manifest == {
        "result_schema_version": 4,
        "run_id": RUN_ID,
        "run_config_id": "b" * 64,
        "snapshot_id": "a" * 64,
        "reproducible": True,
    }
    assert sorted(digests) == [
        "allocations",
        "audit_legs",
        "audit_records",
        "cost_lines",
        "dividend_lines",
        "fills",
        "ledger_cash",
        "ledger_positions",
        "orders",
    ]
    assert fingerprint == sha256(
        '{"result_schema_version":4,"tables":['
        + ",".join(f'["{name}","{digests[name]}"]' for name in sorted(digests))
        + "]}"
    )
    assert json.loads((run_dir / "run_metadata.json").read_bytes()) == {
        "started_at": "20261121T101500.123456Z",
        "duration_seconds": 1.25,
        "hostname": "host",
        "os_kernel_release": "6.8.0-1-generic",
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
    run_dir = write_run_result(tmp_path / "runs", replace(RESULT, tables=tables)).run_dir
    assert read_run_result(run_dir).tables.ledger_cash[0].cash == Decimal("1000.00")


def files_of(directory: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(directory)): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def test_an_equal_repeat_is_reproduced_and_the_existing_result_stays(tmp_path: Path) -> None:
    base = tmp_path / "runs"
    first = write_run_result(base, RESULT)
    before = files_of(first.run_dir)
    repeat = replace(
        RESULT, run_metadata=RunMetadata("20261121T111500.000001Z", 9.0, "other", "7.0")
    )

    second = write_run_result(base, repeat)

    assert (first.outcome, second.outcome) == (RunOutcome.NEW, RunOutcome.REPRODUCED)
    assert second.run_dir == first.run_dir
    assert second.fingerprint == first.fingerprint
    assert files_of(first.run_dir) == before
    assert [p.name for p in base.iterdir()] == [RUN_ID]


def test_a_differing_repeat_goes_to_the_mismatch_directory(tmp_path: Path) -> None:
    base = tmp_path / "runs"
    run_dir = write_run_result(base, RESULT).run_dir
    before = files_of(run_dir)
    repeat = replace(RESULT, tables=CHANGED_TABLES["fills"])

    with pytest.raises(FingerprintMismatchError) as caught:
        write_run_result(base, repeat)

    mismatch_dir = base / ".mismatch" / f"{RUN_ID}-20261121T101500.123456Z"
    assert caught.value.differing_tables == ("fills",)
    assert (caught.value.existing, caught.value.mismatch_dir) == (run_dir, mismatch_dir)
    assert files_of(run_dir) == before
    assert sorted(files_of(mismatch_dir)) == sorted(before)
    assert table_digests(mismatch_dir)["fills"] != table_digests(run_dir)["fills"]
    assert sorted(p.name for p in base.iterdir()) == [".mismatch", RUN_ID]


def store_with_version(base: Path, version: int) -> Path:
    """A stored run result whose manifest claims another result schema version."""
    run_dir = write_run_result(base, RESULT).run_dir
    manifest = json.loads((run_dir / "manifest.json").read_bytes())
    (run_dir / "manifest.json").write_text(
        json.dumps({**manifest, "result_schema_version": version})
    )
    return run_dir


OLD_VERSION_MESSAGE = r"result_schema_version 1, the current one is 4; re-run it on current code"


def test_a_repeat_against_another_result_schema_version_is_refused(tmp_path: Path) -> None:
    base = tmp_path / "runs"
    run_dir = store_with_version(base, 1)
    before = files_of(run_dir)

    with pytest.raises(PersistenceError, match=OLD_VERSION_MESSAGE):
        write_run_result(base, RESULT)

    assert [p.name for p in base.iterdir()] == [RUN_ID]
    assert files_of(run_dir) == before


def test_another_result_schema_version_is_rejected(tmp_path: Path) -> None:
    run_dir = store_with_version(tmp_path / "runs", 1)
    with pytest.raises(PersistenceError, match=OLD_VERSION_MESSAGE):
        read_run_result(run_dir)


# --- fingerprint (ADR 0006, Fingerprint) -------------------------------------------------


def test_the_table_digest_is_the_canonical_encoding(tmp_path: Path) -> None:
    # Two brokerage lines on one key prefix: the null fill_id sorts first, although it
    # was created last.
    tables = replace(
        TABLES,
        cost_lines=(
            CostLineRow(S2, AAA, CostKind.BROKERAGE, 1, Decimal("1.00")),
            CostLineRow(S2, AAA, CostKind.BROKERAGE, None, Decimal("0.05")),
        ),
    )
    digests = table_digests(
        write_run_result(tmp_path / "runs", replace(RESULT, tables=tables)).run_dir
    )

    assert digests["cost_lines"] == sha256(
        '["2026-03-03","AAA","brokerage",null,"0.05"]\n'
        '["2026-03-03","AAA","brokerage","1","1.00"]\n'
    )
    assert digests["ledger_positions"] == sha256('["2026-03-03","AAA","10","10.000000",false]\n')
    assert digests["ledger_cash"] == sha256('["2026-03-02","1000.00"]\n["2026-03-03","900.00"]\n')
    assert digests["orders"] == sha256(
        '["1","2026-03-02","AAA","10","2026-03-03","open","filled",null]\n'
    )
    # Floats in their shortest round-trip form, nulls as null.
    assert digests["audit_records"] == sha256(
        '["s","x","2026-03-02","open","1.0",null,"passed",null,null]\n'
    )
    assert digests["audit_legs"] == sha256('["s","x","2026-03-02","AAA","1.0","10","10","10"]\n')
    assert digests["allocations"] == sha256(
        '["s","x","2026-03-02","AAA","market","10","1","2026-03-03","filled",null,'
        '"10.000000","1.00"]\n'
    )


def test_the_digests_do_not_depend_on_row_order(tmp_path: Path) -> None:
    reversed_tables = ResultTables(
        ledger_cash=TABLES.ledger_cash[::-1],
        ledger_positions=TABLES.ledger_positions[::-1],
        cost_lines=TABLES.cost_lines[::-1],
        dividend_lines=TABLES.dividend_lines[::-1],
        orders=TABLES.orders[::-1],
        fills=TABLES.fills[::-1],
        audit_records=TABLES.audit_records[::-1],
        audit_legs=TABLES.audit_legs[::-1],
        allocations=TABLES.allocations[::-1],
    )
    first = write_run_result(tmp_path / "a", RESULT).run_dir
    second = write_run_result(tmp_path / "b", replace(RESULT, tables=reversed_tables)).run_dir
    assert (first / "manifest.json").read_bytes() == (second / "manifest.json").read_bytes()


CHANGED_TABLES = {
    "ledger_cash": replace(
        TABLES, ledger_cash=(LedgerCashRow(S1, Decimal("1000.00")), LedgerCashRow(S2, Decimal("0")))
    ),
    "ledger_positions": replace(
        TABLES, ledger_positions=(LedgerPositionRow(S2, AAA, 10, Decimal("10.000000"), True),)
    ),
    "cost_lines": replace(
        TABLES, cost_lines=(CostLineRow(S2, AAA, CostKind.BROKERAGE, 1, Decimal("1.00")),)
    ),
    "dividend_lines": replace(
        TABLES,
        dividend_lines=(DividendLineRow(S2, AAA, 10, Decimal("0.250000"), Decimal("2.51")),),
    ),
    "orders": replace(
        TABLES, orders=(OrderRow(1, S1, AAA, 11, S2, PriceField.OPEN, OrderStatus.FILLED, None),)
    ),
    "fills": replace(
        TABLES, fills=(FillRow(1, 1, S2, AAA, 10, Decimal("10.000000"), Decimal("10.000001")),)
    ),
    "audit_records": replace(
        TABLES,
        audit_records=(
            AuditRecordRow(
                "s", "x", S1, Lifecycle.OPEN, 1.0000000000000002, None, FateKind.PASSED, None, None
            ),
        ),
    ),
    "audit_legs": replace(TABLES, audit_legs=(AuditLegRow("s", "x", S1, AAA, 1.0, 10, 10, 9),)),
    "allocations": replace(
        TABLES,
        allocations=(replace(TABLES.allocations[0], commission_share=Decimal("1.01")),),
    ),
}


@pytest.mark.parametrize("changed", sorted(CHANGED_TABLES))
def test_a_changed_table_changes_its_digest_and_the_fingerprint(
    tmp_path: Path, changed: str
) -> None:
    base = write_run_result(tmp_path / "a", RESULT).run_dir
    other = write_run_result(
        tmp_path / "b", replace(RESULT, tables=CHANGED_TABLES[changed])
    ).run_dir
    before, after = table_digests(base), table_digests(other)
    assert [name for name in sorted(before) if before[name] != after[name]] == [changed]
    fingerprints = [
        json.loads((d / "manifest.json").read_bytes())["fingerprint"] for d in (base, other)
    ]
    assert fingerprints[0] != fingerprints[1]


def test_a_duplicate_key_writes_nothing(tmp_path: Path) -> None:
    tables = replace(
        TABLES,
        ledger_cash=(LedgerCashRow(S1, Decimal("1000.00")), LedgerCashRow(S1, Decimal("900.00"))),
    )
    base = tmp_path / "runs"
    with pytest.raises(DuplicateKeyError, match=r"ledger_cash: key \(session\) is not unique"):
        write_run_result(base, replace(RESULT, tables=tables))
    assert not base.exists() or list(base.iterdir()) == []


def test_a_column_type_without_an_encoding_fails() -> None:
    # No result table has a binary column; the encoding refuses any unhandled type.
    table = pa.table({"x": pa.array([b"1"], pa.binary())})
    with pytest.raises(PersistenceError, match="has no canonical encoding"):
        table_digest("t", table, ("x",))


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_a_non_finite_float_writes_nothing(tmp_path: Path, value: float) -> None:
    row = replace(TABLES.audit_records[0], strength=value)
    base = tmp_path / "runs"
    with pytest.raises(PersistenceError, match="has no canonical encoding"):
        write_run_result(base, replace(RESULT, tables=replace(TABLES, audit_records=(row,))))
    assert not base.exists() or [p for p in base.iterdir() if not p.name.startswith(".")] == []


# --- result schema pin (ADR 0006, Result schema and versioning) --------------------------


def schema_digest() -> str:
    """SHA-256 of the declarative result schema: tables, keys, manifest keys, files."""
    declared = {
        "tables": {
            name: [
                [
                    field.name,
                    str(field.type),
                    getattr(field.type, "precision", None),
                    getattr(field.type, "scale", None),
                    field.nullable,
                ]
                for field in schema
            ]
            for name, schema in SCHEMAS.items()
        },
        "keys": {name: list(key) for name, key in KEYS.items()},
        "manifest_keys": list(MANIFEST_KEYS),
        "run_dir_files": list(RUN_DIR_FILES),
    }
    return sha256(json.dumps(declared, sort_keys=True, separators=(",", ":")))


# Every column type with a non-null and, where nullable in practice, a null value;
# both decimal scales, negative amounts, both booleans.
REFERENCE_TABLES = ResultTables(
    ledger_cash=(
        LedgerCashRow(S1, Decimal("1000.00")),
        LedgerCashRow(S2, Decimal("-12.34")),
    ),
    ledger_positions=(
        LedgerPositionRow(S2, AAA, 10, Decimal("10.123456"), False),
        LedgerPositionRow(S2, Instrument("BBB"), -5, Decimal("0.000001"), True),
    ),
    cost_lines=(
        CostLineRow(S2, AAA, CostKind.BROKERAGE, 1, Decimal("1.00")),
        CostLineRow(S2, AAA, CostKind.BORROW, None, Decimal("0.05")),
    ),
    dividend_lines=(
        DividendLineRow(S2, AAA, 10, Decimal("0.111250"), Decimal("1.11")),
        DividendLineRow(S2, Instrument("BBB"), -5, Decimal("0.072900"), Decimal("-0.36")),
    ),
    orders=(
        OrderRow(1, S1, AAA, 10, S2, PriceField.OPEN, OrderStatus.FILLED, None),
        OrderRow(
            2, S2, AAA, -3, None, PriceField.OPEN, OrderStatus.EXPIRED, ExpiryReason.MISSING_PRICE
        ),
    ),
    fills=(FillRow(1, 1, S2, AAA, 10, Decimal("10.000000"), Decimal("10.010000")),),
    audit_records=(
        AuditRecordRow("s", "x", S1, Lifecycle.OPEN, 1.5, "cand-1", FateKind.PASSED, None, None),
        AuditRecordRow("s", "x", S2, Lifecycle.UPDATE, 0.1, None, FateKind.SCALED, 0.75, "cap"),
        AuditRecordRow("s", "y", S2, Lifecycle.CLOSE, None, None, FateKind.PASSED, None, None),
    ),
    audit_legs=(
        AuditLegRow("s", "x", S1, AAA, 1.0, 10, 10, 10),
        AuditLegRow("s", "x", S2, AAA, None, 0, -10, 0),
        AuditLegRow("s", "z", S2, AAA, -2.5, None, None, 0),
    ),
    allocations=(
        AllocationRow(
            "s",
            "x",
            S1,
            AAA,
            AllocationKind.MARKET,
            10,
            1,
            S2,
            AllocationOutcome.FILLED,
            None,
            Decimal("10.010000"),
            Decimal("1.00"),
        ),
        AllocationRow(
            "s",
            "x",
            S2,
            AAA,
            AllocationKind.MARKET,
            -3,
            2,
            None,
            AllocationOutcome.EXPIRED,
            ExpiryReason.AFTER_END_OF_PERIOD,
            None,
            Decimal("0.00"),
        ),
    ),
)


def test_the_result_schema_is_pinned_to_its_version(tmp_path: Path) -> None:
    stored = write_run_result(tmp_path / "runs", replace(RESULT, tables=REFERENCE_TABLES))

    assert (RESULT_SCHEMA_VERSION, schema_digest(), stored.fingerprint) == (
        4,
        "7c2f111ea04b001eafe34c4afce9f3e24ce3b8ebcab58f03543c8973310db89c",
        "1389fa50fed7b52157c3903a1ce10d8973055a319382afebe05795d88d500fa3",
    ), (
        "result schema changed: bump RESULT_SCHEMA_VERSION (ADR 0006, Result schema and "
        "versioning) and update the pins"
    )
