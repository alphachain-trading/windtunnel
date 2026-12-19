"""Artifacts through Run: `per_intent_pnl` v1, `performance_metrics` v1 and the stale rule
(#65; ADR 0006, Artifacts, Per-intent PnL, Stage 1 metric).

The hand-checked case is case (a) of #61 (an internal cross and a commission split)
extended by a decision with reducing fills (D6 on #65). All tickers and prices are
invented.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tests.cost_configs import commission, slippage
from tests.schema_pins import arrow_columns, canonical_digest, pin_message
from tests.synthetic_snapshots import build_snapshot
from tests.test_intent_book_feedback import (
    S0,
    S1,
    S2,
    S3,
    SESSIONS,
    bar,
    equal_size,
    make_config,
    open_,
    update,
)
from tests.test_persistence import RESULT as PERSISTED_RESULT
from tests.test_persistence import TABLES as PERSISTED_TABLES
from tests.test_walking_skeleton import LONG_AND_SHORT, moving_bars
from tests.test_walking_skeleton import SESSIONS as SKELETON_SESSIONS
from tests.test_walking_skeleton import make_config as skeleton_config
from windtunnel.analysis import (
    AnalysisError,
    PerIntentPnlRow,
    analyse_run,
    read_equity_curve,
    read_per_intent_pnl,
    read_performance_metrics,
    read_trades,
)
from windtunnel.analysis import equity_curve as equity_curve_module
from windtunnel.analysis import per_intent_pnl as per_intent_pnl_module
from windtunnel.analysis import performance_metrics as performance_metrics_module
from windtunnel.analysis import trades as trades_module
from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    CostKind,
    CostLineRow,
    DividendLineRow,
    ExpiryReason,
    FillRow,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    PriceField,
    RunConfig,
    RunOutcome,
    Session,
)
from windtunnel.persistence import (
    ArtifactColumns,
    PersistenceError,
    read_run_result,
    write_run_result,
)
from windtunnel.run import OnExistingRun, run

AAA, BBB = Instrument("AAA"), Instrument("BBB")
PER_INTENT = Path("artifacts/per_intent_pnl")
METRICS = Path("artifacts/performance_metrics")
EQUITY_CURVE = Path("artifacts/equity_curve")
TRADES = Path("artifacts/trades")


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def d6_config(data_root: Path) -> RunConfig:
    """Case (a) of #61 plus a decision at S2 with reducing fills (D6 on #65).

    N = 800; slippage 10 bps; commission 0.01 per share, minimum 1.00 per order;
    fill convention (1, open), zero borrow, PassThrough.
    """
    aaa = (
        bar("AAA", S0, 10.0, 10.0),
        bar("AAA", S1, 10.0, 10.0),
        bar("AAA", S2, 10.0, 10.5),
        bar("AAA", S3, 11.0, 11.0),
    )
    bbb = (
        bar("BBB", S0, 20.0, 20.0),
        bar("BBB", S1, 20.0, 20.0),
        bar("BBB", S2, 20.0, 21.0),
        bar("BBB", S3, 21.0, 21.0),
    )
    # CCC has no bar at S3, so w's order expires for a missing price.
    ccc = (bar("CCC", S0, 40.0, 40.0), bar("CCC", S1, 40.0, 40.0), bar("CCC", S2, 40.0, 40.0))
    bars = aaa + bbb + ccc
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
    return make_config(
        snapshot_id,
        (AAA, BBB, Instrument("CCC")),
        (
            (
                S1,
                (
                    open_("x", ("AAA", -1.0)),
                    open_("y", ("AAA", 0.75), ("BBB", 0.25)),
                    open_("z", ("AAA", 0.75), ("BBB", -0.25)),
                ),
            ),
            (
                S2,
                (
                    update("x", ("AAA", -1.0)),
                    update("z", ("AAA", -0.75), ("BBB", -0.25)),
                    open_("w", ("CCC", 1.0)),
                ),
            ),
        ),
        (),
        period_end=S3,
        portfolio_construction=equal_size("800"),
        commission=commission(per_share="0.01", min_per_order="1.00", max_pct_of_trade_value="1"),
        slippage=slippage("10"),
    )


def pnl_row(
    intent_id: str, instrument: Instrument, filled: int, average: str, realized: str, fee: str
) -> PerIntentPnlRow:
    return PerIntentPnlRow(
        "scripted", intent_id, instrument, filled, Decimal(average), Decimal(realized), Decimal(fee)
    )


def files_of(directory: Path) -> dict[str, str]:
    """Every file below `directory` by relative path, with the SHA-256 of its bytes."""
    return {
        str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def entries(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def test_per_intent_pnl_is_hand_checked_on_a_cross_a_split_and_reducing_fills(
    data_root: Path,
) -> None:
    # S1 (case (a) of #61): x AAA -80; y AAA +60, BBB +10; z AAA +60, BBB -10. BBB crosses
    #   completely; AAA crosses 80: x -80, y +40, z +40; one order buys 40 (y 20, z 20).
    #   Fills at S2: crosses at 10.000000; the order at 10.00 * 1.001 = 10.010000,
    #   brokerage max(0.40, 1.00) = 1.00 split 20 / 40: y 0.50, z 0.50.
    # S2, closes AAA 10.50, BBB 21.00, CCC 40.00:
    #   update x (AAA -1): -800 / 10.50 = -76.19 -> -76, allocation +4 (reducing).
    #   update z (AAA -0.75, BBB -0.25): AAA -600 / 10.50 -> -57, allocation -117;
    #     BBB -200 / 21.00 -> -9, allocation +1.
    #   open w (CCC 1): 800 / 40 = 20.
    #   AAA: buys 4 (x), sells 117 (z): 4 cross; z market -113, one order sells 113.
    #   BBB: one order buys 1 (z). CCC: one order buys 20, expired (no price at S3).
    #   Fills at S3: the AAA cross at 11.000000; AAA at 11 * 0.999 = 10.989000, brokerage
    #   max(1.13, 1.00) = 1.13; BBB at 21 * 1.001 = 21.021000, brokerage 1.00.
    # x AAA: -80 at 10; +4 crossed at 11 realizes (10 - 11) * 4 = -4.00; average kept.
    # y AAA: (40 * 10 + 20 * 10.01) / 60 = 10.00333... -> 10.003333; commission 0.50.
    # z AAA: 60 at 10.003333; crossed -4 at 11: (10.003333 - 11) * (-4) = 3.986668 -> 3.99;
    #   market -113 at 10.989 reduces 56: (10.003333 - 10.989) * (-56) = 55.197352 ->
    #   55.20, and the remaining -57 opens at 10.989000; realized 59.19; commission
    #   0.50 + 1.13 = 1.63.
    # z BBB: -10 at 20; +1 at 21.021: (20 - 21.021) * 1 = -1.021 -> -1.02; commission 1.00.
    # w never filled, so it has no row.
    # Wrong variants and what they change: market before crossed in one decision -> z AAA
    #   59.14 and 10.989772; all crossed before all market -> z AAA 59.18; realized
    #   quantized once -> z AAA 59.18; sign flipped -> x 4.00, z BBB 1.02; market at the
    #   reference price -> y AAA 10.000000, z BBB -1.00; commission not split -> y AAA
    #   1.00, z AAA 2.13; not summed over decisions -> z AAA 1.13; average not updated ->
    #   y AAA 10.000000; unweighted mean -> y AAA 10.005000; average changed by a reducing
    #   allocation -> x AAA 9.947368; not restarted on a flip -> z AAA 10.003333; expired
    #   counted -> a w row; crosses ignored -> no x and no y BBB row.
    completed = run(d6_config(data_root), data_root=data_root)

    assert read_per_intent_pnl(completed.run_dir) == (
        pnl_row("x", AAA, -76, "10.000000", "-4.00", "0.00"),
        pnl_row("y", AAA, 60, "10.003333", "0.00", "0.50"),
        pnl_row("y", BBB, 10, "20.000000", "0.00", "0.00"),
        pnl_row("z", AAA, -57, "10.989000", "59.19", "1.63"),
        pnl_row("z", BBB, -9, "20.000000", "-1.02", "1.00"),
    )
    # The commission shares add up to the commission lines: AAA 1.00 + 1.13, BBB 1.00.
    lines = read_run_result(completed.run_dir).tables.cost_lines
    assert sum(line.amount for line in lines) == Decimal("3.13")


def test_performance_metrics_v1_is_a_one_row_artifact(data_root: Path) -> None:
    snapshot_id = build_snapshot(data_root / "snapshots", SKELETON_SESSIONS, moving_bars())
    completed = run(skeleton_config(snapshot_id, LONG_AND_SHORT), data_root=data_root)

    version = completed.run_dir / METRICS / "v1"
    assert entries(completed.run_dir / METRICS) == ["v1"]
    assert entries(version) == ["data.parquet", "manifest.json"]
    fingerprint = read_run_result(completed.run_dir).fingerprint
    assert json.loads((version / "manifest.json").read_bytes()) == {
        "fingerprint": fingerprint,
        "kind": "performance_metrics",
        "version": 1,
    }
    table = pq.read_table(version / "data.parquet")
    assert table.schema == pa.schema([("total_net_pnl", pa.decimal128(38, 6))])
    # The hand-derived 90.00 of the walking skeleton, exact at scale 6.
    assert table.to_pylist() == [{"total_net_pnl": Decimal("90.000000")}]
    assert read_performance_metrics(completed.run_dir) == completed.performance_metrics
    # Not mkdtemp's 0700: the same mode as the run result's own directories.
    assert version.stat().st_mode == (completed.run_dir / "tables").stat().st_mode


@pytest.mark.parametrize("on_existing_run", [OnExistingRun.VERIFY, OnExistingRun.SKIP])
def test_a_repeat_run_reuses_the_current_versions(
    data_root: Path, on_existing_run: OnExistingRun
) -> None:
    config = d6_config(data_root)
    first = run(config, data_root=data_root)
    artifacts = first.run_dir / "artifacts"
    before = files_of(artifacts)
    # A leftover of a crashed write, which nothing cleans up and readers ignore.
    (artifacts / "per_intent_pnl" / ".tmp-v1-crashed").mkdir()

    second = run(config, data_root=data_root, on_existing_run=on_existing_run)

    assert second.outcome in (RunOutcome.REPRODUCED, RunOutcome.SKIPPED)
    assert second.run_dir == first.run_dir
    assert files_of(artifacts) == before
    assert entries(artifacts / "per_intent_pnl") == [".tmp-v1-crashed", "v1"]
    assert entries(artifacts / "performance_metrics") == ["v1"]
    assert second.performance_metrics == first.performance_metrics
    assert read_per_intent_pnl(second.run_dir) == read_per_intent_pnl(first.run_dir)


@pytest.mark.parametrize("on_existing_run", [OnExistingRun.VERIFY, OnExistingRun.SKIP])
def test_a_run_without_artifacts_gets_the_current_versions_written(
    data_root: Path, on_existing_run: OnExistingRun
) -> None:
    config = d6_config(data_root)
    first = run(config, data_root=data_root)
    expected = read_per_intent_pnl(first.run_dir)
    before = files_of(first.run_dir / "artifacts")
    # The state of a run result stored before #65.
    shutil.rmtree(first.run_dir / "artifacts")
    with pytest.raises(AnalysisError) as missing:
        read_per_intent_pnl(first.run_dir)
    assert str(missing.value) == (
        f"{first.run_dir / PER_INTENT / 'v1'}: no per_intent_pnl v1; Run writes it"
    )

    second = run(config, data_root=data_root, on_existing_run=on_existing_run)

    assert second.run_dir == first.run_dir
    assert read_per_intent_pnl(second.run_dir) == expected
    assert read_performance_metrics(second.run_dir) == first.performance_metrics
    assert sorted(files_of(second.run_dir / "artifacts")) == sorted(before)


def test_a_bumped_version_is_written_and_the_old_one_is_never_read(
    data_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = d6_config(data_root)
    first = run(config, data_root=data_root)
    expected = read_per_intent_pnl(first.run_dir)
    # Forge v1, so reading it would fail (the forged-manifest test below shows that).
    old = first.run_dir / PER_INTENT / "v1"
    forged = {"fingerprint": "0" * 64, "kind": "per_intent_pnl", "version": 1}
    (old / "manifest.json").write_bytes(json.dumps(forged).encode())
    before = files_of(old)

    monkeypatch.setattr(per_intent_pnl_module, "PER_INTENT_PNL_VERSION", 2)
    run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)

    assert entries(first.run_dir / PER_INTENT) == ["v1", "v2"]
    assert files_of(old) == before
    manifest = json.loads((first.run_dir / PER_INTENT / "v2" / "manifest.json").read_bytes())
    assert manifest["version"] == 2
    assert read_per_intent_pnl(first.run_dir) == expected


def test_a_manifest_with_another_fingerprint_fails_the_run(data_root: Path) -> None:
    config = d6_config(data_root)
    first = run(config, data_root=data_root)
    version = first.run_dir / PER_INTENT / "v1"
    fingerprint = read_run_result(first.run_dir).fingerprint
    forged = {"fingerprint": "0" * 64, "kind": "per_intent_pnl", "version": 1}
    (version / "manifest.json").write_bytes(json.dumps(forged).encode())
    before = files_of(version)
    message = (
        f"{version}: stale artifact: its manifest names per_intent_pnl v1 of fingerprint "
        f"{'0' * 64}, the run result is per_intent_pnl v1 of fingerprint {fingerprint}"
    )

    with pytest.raises(AnalysisError) as caught:
        run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)

    assert str(caught.value) == message
    assert files_of(version) == before
    assert entries(version.parent) == ["v1"]
    with pytest.raises(AnalysisError) as read:
        read_per_intent_pnl(first.run_dir)
    assert str(read.value) == message


def test_stored_values_that_differ_from_the_recomputed_ones_fail_the_run(
    data_root: Path,
) -> None:
    config = d6_config(data_root)
    first = run(config, data_root=data_root)
    version = first.run_dir / PER_INTENT / "v1"
    data = version / "data.parquet"
    table = pq.read_table(data)
    rows = table.to_pylist()
    rows[0]["realized_pnl"] = Decimal("-4.01")
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), data)
    before = files_of(version)

    with pytest.raises(AnalysisError) as caught:
        run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)

    assert str(caught.value) == (
        f"{version}: the stored values differ from the recomputed ones; the computation "
        f"of per_intent_pnl changed without a version bump"
    )
    assert files_of(version) == before
    assert entries(version.parent) == ["v1"]


def test_a_stored_version_with_other_columns_fails_the_run(data_root: Path) -> None:
    config = d6_config(data_root)
    first = run(config, data_root=data_root)
    version = first.run_dir / PER_INTENT / "v1"
    data = version / "data.parquet"
    # Stored by a computation with one more column, which the current one dropped
    # without a version bump; all shared values are equal.
    table = pq.read_table(data)
    pq.write_table(table.append_column("borrow", pa.array([None] * len(table), pa.int64())), data)
    before = files_of(version)

    with pytest.raises(PersistenceError, match=f"^{re.escape(str(version))}: the stored columns"):
        run(config, data_root=data_root, on_existing_run=OnExistingRun.SKIP)

    assert files_of(version) == before
    assert entries(version.parent) == ["v1"]


# --- artifact schema pins (ADR 0006, Artifacts; CODING_STANDARDS.md rule 16) ------------------


def artifact_schema_digest(kind: str, columns: ArtifactColumns) -> str:
    """SHA-256 of an artifact kind's declared columns: names and column types."""
    return canonical_digest({"kind": kind, "columns": [[name, str(t)] for name, t in columns]})


def artifact_content_digest(version_dir: Path) -> str:
    """SHA-256 of a stored artifact version: its Arrow columns and rows as read back."""
    table = pq.read_table(version_dir / "data.parquet")
    return canonical_digest({"columns": arrow_columns(table.schema), "rows": table.to_pylist()})


def pin_run_dir(tmp_path: Path) -> Path:
    """The reference input of the artifact pins (D8 on #109): a fixed run result written
    directly, no engine run, so a change in fills, costs or dividends cannot move a pin.

    Intent x trades AAA 10 in and out (negative PnL, closed: no average entry price), y
    holds AAA long and BBB short, an expired allocation of z has no row. The last session
    has a non-zero total net PnL. The tables are consistent with each other, so the trade
    list reconciles with the total net PnL (ADR 0006, Trade list; T1 on #188):

    - d1 decides x AAA +10, y AAA +5, y BBB -4, filled at d2: one AAA order of 15 at
      10.000000 (brokerage 1.00, 0.50 each), one BBB order of -4 at 20.000000 (0.50).
      d2 cash 1000.00 - 150.00 + 80.00 - 1.50 = 928.50.
    - d2 decides x AAA -10, filled at d3 at 9.000000 (0.50). d3 books borrow 0.03 on the
      BBB short of d2 and a dividend of 0.250000 on the AAA 15 of d2 (3.75).
      d3 cash 928.50 + 90.00 - 0.50 - 0.03 + 3.75 = 1021.72.
    - z decides CCC +3 at d3, its fill slot after the period end.
    """
    d1, d2, d3 = (Session(date(2026, 3, day)) for day in (2, 3, 4))
    next_session = {d1: d2, d2: d3}  # the fill slot of a decision

    def allocation(
        intent: str,
        session: Session,
        instrument: Instrument,
        quantity: int,
        price: str | None,
        order_id: int | None,
    ) -> AllocationRow:
        filled = price is not None
        return AllocationRow(
            strategy_id="s",
            intent_id=intent,
            session=session,
            instrument=instrument,
            kind=AllocationKind.MARKET,
            quantity=quantity,
            order_id=order_id,
            fill_session=next_session[session] if filled else None,
            outcome=AllocationOutcome.FILLED if filled else AllocationOutcome.EXPIRED,
            expiry_reason=None if filled else ExpiryReason.AFTER_END_OF_PERIOD,
            price=Decimal(price) if price else None,
            commission_share=Decimal("0.50") if filled else Decimal("0.00"),
        )

    def order(order_id: int, session: Session, instrument: Instrument, quantity: int) -> OrderRow:
        return OrderRow(
            order_id,
            session,
            instrument,
            quantity,
            next_session[session],
            PriceField.OPEN,
            OrderStatus.FILLED,
            None,
        )

    def fill(
        order_id: int, session: Session, instrument: Instrument, quantity: int, price: str
    ) -> FillRow:
        return FillRow(
            order_id, order_id, session, instrument, quantity, Decimal(price), Decimal(price)
        )

    tables = replace(
        PERSISTED_TABLES,
        ledger_cash=(
            LedgerCashRow(d1, Decimal("1000.00")),
            LedgerCashRow(d2, Decimal("928.50")),
            LedgerCashRow(d3, Decimal("1021.72")),
        ),
        ledger_positions=(
            LedgerPositionRow(d2, AAA, 15, Decimal("9.500000"), False),
            LedgerPositionRow(d2, BBB, -4, Decimal("20.000000"), False),
            LedgerPositionRow(d3, AAA, 5, Decimal("9.876543"), False),
            LedgerPositionRow(d3, BBB, -4, Decimal("20.123456"), False),
        ),
        cost_lines=(
            CostLineRow(d2, AAA, CostKind.BROKERAGE, 1, Decimal("1.00")),
            CostLineRow(d2, BBB, CostKind.BROKERAGE, 2, Decimal("0.50")),
            CostLineRow(d3, AAA, CostKind.BROKERAGE, 3, Decimal("0.50")),
            CostLineRow(d3, BBB, CostKind.BORROW, None, Decimal("0.03")),
        ),
        dividend_lines=(DividendLineRow(d3, AAA, 15, Decimal("0.250000"), Decimal("3.75")),),
        orders=(order(1, d1, AAA, 15), order(2, d1, BBB, -4), order(3, d2, AAA, -10)),
        fills=(
            fill(1, d2, AAA, 15, "10.000000"),
            fill(2, d2, BBB, -4, "20.000000"),
            fill(3, d3, AAA, -10, "9.000000"),
        ),
        allocations=(
            allocation("x", d1, AAA, 10, "10.000000", 1),
            allocation("x", d2, AAA, -10, "9.000000", 3),
            allocation("y", d1, AAA, 5, "10.000000", 1),
            allocation("y", d1, BBB, -4, "20.000000", 2),
            allocation("z", d3, Instrument("CCC"), 3, None, None),
        ),
    )
    stored = write_run_result(tmp_path / "runs", replace(PERSISTED_RESULT, tables=tables))
    # What Run would pass from the snapshot: the marks of d3 and the dividend of d3.
    analyse_run(
        stored.run_dir,
        {AAA: Decimal("9.876543"), BBB: Decimal("20.123456")},
        {(d3, AAA): Decimal("0.250000")},
    )
    return stored.run_dir


def test_the_per_intent_pnl_schema_is_pinned_to_its_version(tmp_path: Path) -> None:
    run_dir = pin_run_dir(tmp_path)
    module = per_intent_pnl_module

    assert (
        module.PER_INTENT_PNL_VERSION,
        artifact_schema_digest(module.PER_INTENT_PNL_KIND, module.COLUMNS),
        artifact_content_digest(run_dir / PER_INTENT / "v1"),
    ) == (
        1,
        "bb32137efd72274d5df00fd3ca3b19dafede410115e35f1bfad25659f78a7f6e",
        "33e110fa2008499b6336574da54d4b346fb55353c94b7f205371967728b5a1d6",
    ), pin_message("per_intent_pnl", "PER_INTENT_PNL_VERSION", "ADR 0006, Artifacts")
    # The input stays non-trivial: a closed intent, a negative PnL, several instruments.
    rows = read_per_intent_pnl(run_dir)
    assert any(r.average_entry_price is None for r in rows)
    assert any(r.realized_pnl < 0 for r in rows)
    assert len({r.instrument for r in rows}) > 1


def test_the_performance_metrics_schema_is_pinned_to_its_version(tmp_path: Path) -> None:
    run_dir = pin_run_dir(tmp_path)
    module = performance_metrics_module

    assert (
        module.PERFORMANCE_METRICS_VERSION,
        artifact_schema_digest(module.PERFORMANCE_METRICS_KIND, module.COLUMNS),
        artifact_content_digest(run_dir / METRICS / "v1"),
    ) == (
        1,
        "db194e153019dadf75db6eeb93d313d12b02965c834573505fe1e808dba27c61",
        "c4179b1b534ee4e4fde4b642f2af1889f3eb5d6240b607b087808d645ee8b5db",
    ), pin_message("performance_metrics", "PERFORMANCE_METRICS_VERSION", "ADR 0006, Artifacts")
    # The input stays non-trivial: 1021.72 + 5 * 9.876543 - 4 * 20.123456 - 1000.00 != 0.
    assert read_performance_metrics(run_dir).total_net_pnl != 0


def test_the_equity_curve_schema_is_pinned_to_its_version(tmp_path: Path) -> None:
    run_dir = pin_run_dir(tmp_path)
    module = equity_curve_module

    assert (
        module.EQUITY_CURVE_VERSION,
        artifact_schema_digest(module.EQUITY_CURVE_KIND, module.COLUMNS),
        artifact_content_digest(run_dir / EQUITY_CURVE / "v1"),
    ) == (
        1,
        "c57e4e62324e056d05afaeafbb73306d93dcd4dcc5eb9522ff831038f8ac9e0c",
        "bb3300a3efd8bff2f733271c7c4cec3f9943921784d156cc313b5b9dc8802816",
    ), pin_message("equity_curve", "EQUITY_CURVE_VERSION", "ADR 0006, Artifacts")
    # The input stays non-trivial: three sessions, non-zero returns,
    # 928.50 + 15 * 9.50 - 4 * 20.00 = 991.00 against 1000.00, then
    # 1021.72 + 5 * 9.876543 - 4 * 20.123456 = 990.608891 against 991.00.
    rows = read_equity_curve(run_dir)
    assert [r.daily_return for r in rows] == [
        Decimal("0E-12"),
        Decimal("-0.009000000000"),
        Decimal("-0.000394660949"),
    ]


def test_the_trades_schema_is_pinned_to_its_version(tmp_path: Path) -> None:
    run_dir = pin_run_dir(tmp_path)
    module = trades_module

    assert (
        module.TRADES_VERSION,
        artifact_schema_digest(module.TRADES_KIND, module.COLUMNS),
        artifact_content_digest(run_dir / TRADES / "v1"),
    ) == (
        1,
        "428bee2a1b7b68bec13d2f7f730d56ee2c11d5d3cd6291821980da99389e6ef4",
        "1de3761ccbaafe41ddc856af1f90adfe20e54802473f26fb5ae241a825667045",
    ), pin_message("trades", "TRADES_VERSION", "ADR 0006, Artifacts")
    # The input stays non-trivial: a closed and an open trade, dividends, borrow, a
    # negative PnL.
    rows = read_trades(run_dir)
    assert {r.open for r in rows} == {True, False}
    assert all(r.dividends != 0 for r in rows)
    assert any(r.borrow != 0 for r in rows)
    assert any(r.pnl < 0 for r in rows)
