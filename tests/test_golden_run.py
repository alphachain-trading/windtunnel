"""The golden runs (ADR 0007, Golden run; #67, #166).

Each golden run's reference is the run result of
`tests/fixtures/golden/<name>/run_config.toml` on a committed snapshot;
`scripts/regenerate_golden.py` creates it. A fresh run through Run is compared with it,
bit-exact on a platform matching the reference provenance, otherwise within the
tolerance. The tests of the reference and the golden test run for every golden run; the
scenario of `stage1` and both comparisons are tested on `stage1`, the comparisons with the
mode forced, against altered copies of its reference (D6 (b) on #67), so neither depends
on the platform the suite runs on.

The golden test records its comparison mode, and in the tolerance mode the differing
provenance fields, for the terminal summary (#148).
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple

import golden_run as gr
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from golden_snapshot import SNAPSHOT_REQUESTS

from windtunnel.kernel import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    CostKind,
    CostLineRow,
    DividendLineRow,
    ExpiryReason,
    Instrument,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.persistence import RESULT_SCHEMA_VERSION, StoredRunResult, read_run_result
from windtunnel.persistence.fingerprint import fingerprint, table_digest
from windtunnel.persistence.run_result_store import KEYS
from windtunnel.run import load_run_config, run_config_id
from windtunnel.snapshot import read_snapshot

REPO_ROOT = Path(__file__).resolve().parents[1]
NAMES = gr.golden_names(REPO_ROOT)
FILES = gr.GoldenFiles(REPO_ROOT, "stage1")
REFERENCE = FILES.reference
BIT_EXACT, TOLERANCE = gr.ComparisonMode.BIT_EXACT, gr.ComparisonMode.TOLERANCE
AAA, BBB, CCC = Instrument("AAA"), Instrument("BBB"), Instrument("CCC")


def day(number: int) -> Session:
    return Session(date(2026, 3, number))


# --- the golden test ------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_the_golden_run_matches_the_reference(
    tmp_path: Path,
    name: str,
    record_comparison_mode: Callable[[str, gr.ComparisonMode, Sequence[str]], None],
) -> None:
    files = gr.GoldenFiles(REPO_ROOT, name)
    actual = gr.execute(files.run_config, files.snapshots, tmp_path)
    provenance = (
        gr.read_json(files.reference / "provenance.json"),
        gr.read_json(actual / "provenance.json"),
    )
    mode = gr.comparison_mode(*provenance)
    record_comparison_mode(name, mode, gr.differing_fields(*provenance))
    comparison = gr.compare(name, files.reference, actual, mode)
    print(comparison.report())
    assert comparison.passed, comparison.report()


_FORCED_SCRIPT = """
import sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/scripts"]
import golden_run as gr
import pytest
fields = tuple(f for f in sys.argv[2].split(",") if f)
gr.differing_fields = lambda reference, actual: fields
compare = gr.compare
def forced(*args):
    comparison = compare(*args)
    if sys.argv[3] == "pass":
        # the summary is under test, not the comparison, whose result depends on the platform
        comparison.differences.structure.clear()
        comparison.differences.cells.clear()
    if sys.argv[3] == "fail":
        comparison.differences.structure.append("forced: a failing comparison")
    return comparison
gr.compare = forced
if sys.argv[3] == "raise":
    def raising(*args):
        raise gr.GoldenRunError("forced: a raising comparison")
    gr.compare = raising
sys.exit(pytest.main(["-q", "--color=no", "-p", "no:cacheprovider", "--basetemp", *sys.argv[4:]]))
"""

GOLDEN_TEST = f"{Path(__file__)}::{test_the_golden_run_matches_the_reference.__name__}"
FIELDS = "environment.python.version, environment.platform.cpu_model"
CPU_MODEL = "environment.platform.cpu_model"


class SummaryCase(NamedTuple):
    forced_fields: str
    outcome: str
    target: str
    exit_code: int
    expected_lines: list[str]


SUMMARY_CASES = {
    "bit-exact": SummaryCase(
        "",
        "pass",
        GOLDEN_TEST,
        0,
        ["golden run stage1: bit-exact", "golden run stage2: bit-exact"],
    ),
    "tolerance": SummaryCase(
        FIELDS,
        "pass",
        GOLDEN_TEST,
        0,
        [f"golden run stage1: tolerance ({FIELDS})", f"golden run stage2: tolerance ({FIELDS})"],
    ),
    "failing": SummaryCase(
        CPU_MODEL,
        "fail",
        GOLDEN_TEST + "[stage2]",
        1,
        [f"golden run stage2: tolerance ({CPU_MODEL})"],
    ),
    "raising": SummaryCase(
        CPU_MODEL,
        "raise",
        GOLDEN_TEST + "[stage1]",
        1,
        [f"golden run stage1: tolerance ({CPU_MODEL})"],
    ),
    "no golden test": SummaryCase(
        "", "pass", f"{Path(__file__)}::test_an_unaltered_copy_passes", 0, []
    ),
}


@pytest.mark.parametrize("case", SUMMARY_CASES)
def test_the_terminal_summary_shows_each_golden_run_comparison_mode(
    tmp_path: Path, case: str
) -> None:
    forced_fields, outcome, target, exit_code, expected = SUMMARY_CASES[case]
    # The caller's pytest settings, every PYTEST_* variable, stay out of the inner run (#313,
    # D7 on #148, D1 on #357; pytest's own Pytester discards PYTEST_ADDOPTS, the broader scope
    # is this repo's decision); the inner script puts the repo root and scripts/ on sys.path
    # itself, so every other variable is passed on unchanged.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            _FORCED_SCRIPT,
            str(REPO_ROOT),
            forced_fields.replace(", ", ","),
            outcome,
            str(tmp_path / "basetemp"),
            target,
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == exit_code, completed.stdout + completed.stderr
    out = completed.stdout.splitlines()
    titles = [i for i, line in enumerate(out) if line.strip("= ") == "golden run comparison modes"]
    section = []
    for i in titles:
        section += list(
            itertools.takewhile(lambda line: line.startswith("golden run "), out[i + 1 :])
        )
    assert len(titles) == (1 if expected else 0), completed.stdout
    assert section == expected, completed.stdout


def test_the_callers_pytest_settings_do_not_reach_the_inner_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Either variable, passed on, changes the inner run: no terminal report, or a plugin that
    # cannot be loaded (exit 4).
    monkeypatch.setenv("PYTEST_ADDOPTS", "-p no:terminal")
    monkeypatch.setenv("PYTEST_PLUGINS", "no_such_plugin")
    test_the_terminal_summary_shows_each_golden_run_comparison_mode(tmp_path, "raising")


# --- the reference --------------------------------------------------------------------


@pytest.fixture(scope="module")
def reference() -> StoredRunResult:
    return read_run_result(REFERENCE)


def stored_digests(run_dir: Path) -> dict[str, str]:
    return {
        name: table_digest(name, pq.read_table(run_dir / "tables" / f"{name}.parquet"), key)
        for name, key in KEYS.items()
    }


@pytest.mark.parametrize("name", NAMES)
def test_the_reference_is_a_reproducible_run_of_the_run_config(name: str) -> None:
    files = gr.GoldenFiles(REPO_ROOT, name)
    reference = read_run_result(files.reference)
    manifest = gr.read_json(files.reference / "manifest.json")
    digests = stored_digests(files.reference)
    assert manifest["table_digests"] == digests
    assert reference.fingerprint == fingerprint(RESULT_SCHEMA_VERSION, digests)
    assert reference.reproducible is True
    assert reference.run_config_id == run_config_id(load_run_config(files.run_config))


@pytest.mark.parametrize("name", NAMES)
def test_the_committed_snapshot_is_built_from_the_snapshot_request(name: str) -> None:
    files = gr.GoldenFiles(REPO_ROOT, name)
    snapshot_id = read_run_result(files.reference).snapshot_id
    manifest = read_snapshot(files.snapshots, snapshot_id).manifest
    assert manifest.snapshot_request == SNAPSHOT_REQUESTS[name]


def test_every_golden_run_has_a_snapshot_request_and_every_snapshot_a_golden_run() -> None:
    assert tuple(sorted(SNAPSHOT_REQUESTS)) == NAMES
    references = [read_run_result(gr.GoldenFiles(REPO_ROOT, n).reference) for n in NAMES]
    assert {p.name for p in FILES.snapshots.iterdir()} == {r.snapshot_id for r in references}


# --- the scope of ADR 0007, Golden run -----------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_every_result_table_and_artifact_is_non_empty(name: str) -> None:
    reference = gr.GoldenFiles(REPO_ROOT, name).reference
    tables = {
        p.stem: pq.read_table(p).num_rows for p in sorted((reference / "tables").glob("*.parquet"))
    }
    assert set(tables) == set(KEYS)
    assert all(tables.values()), tables
    versions = gr.artifact_versions(reference)
    assert set(versions) == set(gr.ARTIFACT_KEYS)
    for kind, version in versions.items():
        data = reference / "artifacts" / kind / f"v{version}" / "data.parquet"
        assert pq.read_table(data).num_rows > 0, kind


@pytest.mark.parametrize("name", NAMES)
def test_every_cost_component_is_non_zero(name: str) -> None:
    tables = read_run_result(gr.GoldenFiles(REPO_ROOT, name).reference).tables
    assert {r.kind for r in tables.cost_lines} == set(CostKind)
    for fill in tables.fills:
        worse = fill.fill_price > fill.reference_price
        assert fill.fill_price != fill.reference_price
        assert worse is (fill.quantity > 0), fill


# --- the scenario of stage1 -----------------------------------------------------------


def test_a_short_over_a_weekend_with_a_dividend_on_the_short_leg(
    reference: StoredRunResult,
) -> None:
    tables = reference.tables
    # Friday's short: 10000 * 0.8 / 1.8 / 30.00 -> 148 shares.
    friday = LedgerPositionRow(day(6), BBB, -148, Decimal("29.600000"), False)
    assert friday in tables.ledger_positions
    # 148 * 29.60 * 0.05 * 3 / 360 = 1.8253; one calendar day would give 0.61.
    assert [r for r in tables.cost_lines if r.session == day(9)] == [
        CostLineRow(day(9), BBB, CostKind.BORROW, None, Decimal("1.83"))
    ]
    # 148 * 0.234568 = 34.716064; rounded down it would be 34.71.
    assert [r for r in tables.dividend_lines if r.quantity < 0] == [
        DividendLineRow(day(9), BBB, -148, Decimal("0.234568"), Decimal("-34.72"))
    ]


def test_one_internal_cross_from_opposite_intents(reference: StoredRunResult) -> None:
    def crossed(intent_id: str, quantity: int) -> AllocationRow:
        return AllocationRow(
            "scripted",
            intent_id,
            day(10),
            CCC,
            AllocationKind.CROSSED,
            quantity,
            None,
            day(11),
            AllocationOutcome.FILLED,
            None,
            Decimal("81.150000"),
            Decimal("0.00"),
        )

    # Buys 123 and 86, sells 73: 73 * 123 / 209 = 42.96 and 30.04 -> 43 and 30.
    rows = [r for r in reference.tables.allocations if r.kind is AllocationKind.CROSSED]
    assert rows == [crossed("cross_x", 43), crossed("cross_y", -73), crossed("cross_z", 30)]


def test_one_missing_bar_causes_an_expiry_and_a_stale_mark(reference: StoredRunResult) -> None:
    tables = reference.tables
    missing = ExpiryReason.MISSING_PRICE
    expired = [r for r in tables.orders if r.expiry_reason is missing]
    assert expired == [
        OrderRow(7, day(16), CCC, -64, day(17), PriceField.OPEN, OrderStatus.EXPIRED, missing)
    ]
    allocations = [r for r in tables.allocations if r.expiry_reason is missing]
    assert [(r.intent_id, r.order_id, r.quantity) for r in allocations] == [("cross_z", 7, -64)]
    assert [r for r in tables.ledger_positions if r.mark_stale] == [
        LedgerPositionRow(day(17), CCC, 136, Decimal("81.100000"), True)
    ]


# --- both comparisons with the mode forced, on altered copies of the reference -----------


type Rows = list[dict[str, Any]]


def altered_table(path: Path, change: Callable[[Rows], None]) -> pa.Table:
    """Change the rows of a stored Parquet table; returns the new table."""
    table = pq.read_table(path)
    rows: Rows = table.to_pylist()
    change(rows)
    altered = pa.Table.from_pylist(rows, schema=table.schema)
    assert not altered.equals(table)
    pq.write_table(altered, path)
    return altered


def altered_result(target: Path, name: str, change: Callable[[Rows], None]) -> Path:
    """A copy of the reference with a changed result table, its digest and the fingerprint
    recomputed as Persistence would have written them."""
    gr.copy_files(REFERENCE, target)
    altered_table(target / "tables" / f"{name}.parquet", change)
    manifest = gr.read_json(target / "manifest.json")
    manifest["table_digests"] = stored_digests(target)
    manifest["fingerprint"] = fingerprint(RESULT_SCHEMA_VERSION, manifest["table_digests"])
    (target / "manifest.json").write_text(json.dumps(manifest))
    return target


def add(column: str, value: Any, **where: Any) -> Callable[[Rows], None]:
    """Add `value` to `column` of the one row with the values `where`."""

    def change(rows: Rows) -> None:
        (row,) = [r for r in rows if all(r[k] == v for k, v in where.items())]
        row[column] += value

    return change


def flip_stale(rows: Rows) -> None:
    rows[0]["mark_stale"] = not rows[0]["mark_stale"]


def remove_last(rows: Rows) -> None:
    rows.pop()


def set_status(rows: Rows) -> None:
    rows[0]["status"] = "expired"


def fill_null(rows: Rows) -> None:
    rows[0]["factor"] = 1e-13


# The weight 1.3 and the strength 0.35 tell the two bounds apart: at 1.3 the relative one
# (1.3e-12) is the larger, at 0.35 the absolute one (1e-12).
WEIGHT = {"intent_id": "cross_x", "weight": 1.3}
STRENGTH = {"intent_id": "cross_z", "strength": 0.35}
FIRST_FILL = {"fill_id": 1}

INSIDE = {
    "weight, relative bound": ("audit_legs", add("weight", 1.2e-12, **WEIGHT)),
    "strength, absolute bound": ("audit_records", add("strength", 0.9e-12, **STRENGTH)),
}
OUTSIDE = {
    "weight": ("audit_legs", add("weight", 1.4e-12, **WEIGHT), "audit_legs.weight"),
    "weight below": ("audit_legs", add("weight", -1.4e-12, **WEIGHT), "audit_legs.weight"),
    "strength": (
        "audit_records",
        add("strength", 1.1e-12, **STRENGTH),
        "audit_records.strength",
    ),
    "null": ("audit_records", fill_null, "audit_records.factor"),
    "cash": (
        "ledger_cash",
        add("cash", Decimal("0.01"), session=day(27)),
        "ledger_cash.cash",
    ),
    "price": ("fills", add("fill_price", Decimal("0.000001"), **FIRST_FILL), "fills.fill_price"),
    "integer": ("orders", add("quantity", 1, order_id=1), "orders.quantity"),
    "enumeration": ("orders", set_status, "orders.status"),
    "flag": ("ledger_positions", flip_stale, "ledger_positions.mark_stale"),
    "row": ("cost_lines", remove_last, "cost_lines: row"),
    "key": ("dividend_lines", add("instrument", "X", session=day(9)), "dividend_lines: row"),
}


@pytest.mark.parametrize("mode", gr.ComparisonMode)
def test_an_unaltered_copy_passes(tmp_path: Path, mode: gr.ComparisonMode) -> None:
    gr.copy_files(REFERENCE, tmp_path / "copy")
    assert gr.compare("stage1", REFERENCE, tmp_path / "copy", mode).passed


@pytest.mark.parametrize("case", INSIDE)
def test_the_tolerance_passes_a_float_deviation_just_inside(tmp_path: Path, case: str) -> None:
    name, change = INSIDE[case]
    comparison = gr.compare(
        "stage1", REFERENCE, altered_result(tmp_path / "copy", name, change), TOLERANCE
    )
    assert comparison.passed, comparison.report()
    # The deviation is there and reported.
    (where,) = comparison.differences.deviations
    assert where.startswith(f"{name}.")


@pytest.mark.parametrize("case", OUTSIDE)
def test_the_tolerance_fails_everything_else(tmp_path: Path, case: str) -> None:
    name, change, message = OUTSIDE[case]
    comparison = gr.compare(
        "stage1", REFERENCE, altered_result(tmp_path / "copy", name, change), TOLERANCE
    )
    assert not comparison.passed
    found = comparison.differences
    lines = [*found.structure, *found.cells]
    assert all(line.startswith(message) for line in lines), lines
    assert message in comparison.report()


@pytest.mark.parametrize("case", [*INSIDE, *OUTSIDE])
def test_bit_exact_names_the_differing_table_by_its_digest(tmp_path: Path, case: str) -> None:
    name, change = (INSIDE | OUTSIDE)[case][:2]
    copy = altered_result(tmp_path / "copy", name, change)
    comparison = gr.compare("stage1", REFERENCE, copy, BIT_EXACT)
    expected = stored_digests(REFERENCE)
    digests = [line for line in comparison.differences.structure if ": digest " in line]
    assert comparison.report().splitlines()[0].endswith(f"comparison: FAILED in {name}")
    assert digests == [f"{name}: digest {stored_digests(copy)[name]}, expected {expected[name]}"]
    assert not comparison.passed


@pytest.mark.parametrize("value", [10**15, Decimal("1000000000000000.00")], ids=["int", "decimal"])
def test_a_deviation_within_the_relative_bound_fails_on_integers_and_decimals(
    value: int | Decimal,
) -> None:
    # At the reference's magnitudes one quantum exceeds the tolerance anyway; here it is
    # 1e-15 or less of the value, so only an exact comparison fails it.
    step = 1 if isinstance(value, int) else Decimal("0.01")
    kind = pa.int64() if isinstance(value, int) else pa.decimal128(38, 2)
    schema = pa.schema([("k", pa.string()), ("value", kind)])
    tables = [
        pa.Table.from_pylist([{"k": "a", "value": v}], schema=schema) for v in (value, value + step)
    ]
    found = gr.Differences()
    gr.compare_table("t", ("k",), tables[0], tables[1], TOLERANCE, found)
    assert found.cells == [f"t.value (a): actual {value + step}, expected {value}"]
    found = gr.Differences()
    gr.compare_table("t", ("k",), tables[0], tables[0], TOLERANCE, found)
    assert not found.found


@pytest.mark.parametrize(
    ("key", "message"),
    [
        (("k",), "t: key (k) is not unique, rows not compared"),
        (("gone",), "t: no shared key (gone), rows not compared"),
    ],
)
def test_a_key_the_old_table_does_not_have_is_reported(key: tuple[str, ...], message: str) -> None:
    # A bump may change a key; the report against the old reference must still be printed.
    table = pa.table({"k": ["a", "a"], "value": [1, 2]})
    found = gr.Differences()
    gr.compare_table("t", key, table, table, TOLERANCE, found)
    assert found.structure == [message]


ARTIFACT_CHANGES: dict[str, tuple[str, str, Callable[[Rows], None]]] = {
    "realized PnL": (
        "per_intent_pnl",
        "realized_pnl",
        add("realized_pnl", Decimal("0.01"), intent_id="pair", instrument=BBB),
    ),
    "filled quantity": (
        "per_intent_pnl",
        "filled_quantity",
        add("filled_quantity", 1, intent_id="cross_x"),
    ),
    "total net PnL": (
        "performance_metrics",
        "total_net_pnl",
        add("total_net_pnl", Decimal("0.000001")),
    ),
}


@pytest.mark.parametrize("mode", gr.ComparisonMode)
@pytest.mark.parametrize("case", ARTIFACT_CHANGES)
def test_a_changed_artifact_value_fails_in_both_modes(
    tmp_path: Path, case: str, mode: gr.ComparisonMode
) -> None:
    kind, column, change = ARTIFACT_CHANGES[case]
    copy = tmp_path / "copy"
    gr.copy_files(REFERENCE, copy)
    altered_table(copy / "artifacts" / kind / "v1" / "data.parquet", change)
    comparison = gr.compare("stage1", REFERENCE, copy, mode)
    (cell,) = comparison.differences.cells
    assert cell.startswith(f"{kind}.{column} ")
    assert comparison.differences.structure == []


@pytest.mark.parametrize("mode", gr.ComparisonMode)
@pytest.mark.parametrize("kind", gr.ARTIFACT_KEYS)
def test_a_missing_artifact_kind_fails_in_both_modes(
    tmp_path: Path, kind: str, mode: gr.ComparisonMode
) -> None:
    copy = tmp_path / "copy"
    gr.copy_files(REFERENCE, copy)
    (copy / "artifacts" / kind).rename(tmp_path / "moved")
    for pair in ((REFERENCE, copy), (copy, REFERENCE)):
        (line,) = gr.compare("stage1", *pair, mode).differences.structure
        assert line.startswith("artifact kinds: declared ")


@pytest.mark.parametrize("mode", gr.ComparisonMode)
def test_an_unknown_artifact_kind_fails_in_both_modes(
    tmp_path: Path, mode: gr.ComparisonMode
) -> None:
    copy = tmp_path / "copy"
    gr.copy_files(REFERENCE, copy)
    gr.copy_files(copy / "artifacts/per_intent_pnl", copy / "artifacts/new_kind")
    for pair in ((REFERENCE, copy), (copy, REFERENCE), (copy, copy)):
        (line,) = gr.compare("stage1", *pair, mode).differences.structure
        assert "new_kind" in line


@pytest.mark.parametrize("mode", gr.ComparisonMode)
def test_another_artifact_version_fails_in_both_modes(
    tmp_path: Path, mode: gr.ComparisonMode
) -> None:
    copy = tmp_path / "copy"
    gr.copy_files(REFERENCE, copy)
    (copy / "artifacts/per_intent_pnl/v1").rename(copy / "artifacts/per_intent_pnl/v2")
    assert gr.compare("stage1", REFERENCE, copy, mode).differences.structure == [
        "per_intent_pnl: version differs: reference 1, actual 2"
    ]


@pytest.mark.parametrize("mode", gr.ComparisonMode)
def test_changed_columns_and_tables_fail_in_both_modes(
    tmp_path: Path, mode: gr.ComparisonMode
) -> None:
    # A layout change without regeneration: the digests are those of the old layout.
    copy = tmp_path / "copy"
    gr.copy_files(REFERENCE, copy)
    manifest = gr.read_json(copy / "manifest.json")
    manifest["result_schema_version"] += 1
    manifest["fingerprint"] = "0" * 64
    (copy / "manifest.json").write_text(json.dumps(manifest))
    cash = copy / "tables/ledger_cash.parquet"
    pq.write_table(pq.read_table(cash).append_column("extra", pa.array([1] * 19)), cash)
    (copy / "tables/fills.parquet").unlink()
    structure = gr.compare("stage1", REFERENCE, copy, mode).differences.structure
    assert any(line.startswith("result_schema_version: reference ") for line in structure)
    assert any(line.startswith("ledger_cash: columns differ") for line in structure)
    assert any(line.startswith("fills: in the result schema True") for line in structure)


def test_the_report_names_provenance_fields_deviations_and_first_cells(tmp_path: Path) -> None:
    def shift(rows: Rows) -> None:
        for row in rows:
            row["cash"] += Decimal("0.50") if row["session"] == day(27) else Decimal("0.25")

    copy = altered_result(tmp_path / "copy", "ledger_cash", shift)
    provenance = gr.read_json(copy / "provenance.json")
    provenance["environment"]["platform"]["cpu_model"] = "another CPU"
    provenance["environment"]["distributions"].pop()
    (copy / "provenance.json").write_text(json.dumps(provenance))
    report = gr.compare("stage1", REFERENCE, copy, TOLERANCE).report().splitlines()
    assert report[0] == "golden run stage1, tolerance comparison: FAILED in ledger_cash"
    assert "differing provenance fields:" in report
    assert any(
        line.startswith("  environment.platform.cpu_model: actual another CPU") for line in report
    )
    # Of the distributions only the one that differs.
    (distributions,) = [x for x in report if x.startswith("  environment.distributions:")]
    assert distributions.startswith("  environment.distributions: actual [], reference [{")
    assert distributions.count("'version'") == 1
    assert "  ledger_cash.cash: 0.50" in report
    assert report[-11] == "differing cells: 19, first 10:"
    assert report[-10] == ("  ledger_cash.cash (2026-03-03): actual 100000.25, expected 100000.00")


# --- hash-seed independence (ADR 0004, Reproducibility claim) -----------------------------

_RUN_SCRIPT = """
import sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/scripts"]
import golden_run as gr
files = gr.GoldenFiles(Path(sys.argv[1]), sys.argv[3])
run_dir = gr.execute(files.run_config, files.snapshots, Path(sys.argv[2]))
print(gr.read_json(run_dir / "manifest.json")["fingerprint"])
print(hash("AAA"))
"""


def _run_with_hash_seed(seed: str, data_root: Path, name: str) -> tuple[str, str]:
    data_root.mkdir()
    completed = subprocess.run(
        [sys.executable, "-c", _RUN_SCRIPT, str(REPO_ROOT), str(data_root), name],
        env={**os.environ, "PYTHONHASHSEED": seed},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result, string_hash = completed.stdout.splitlines()
    return result, string_hash


@pytest.mark.parametrize("name", NAMES)
def test_the_result_does_not_depend_on_the_hash_seed(tmp_path: Path, name: str) -> None:
    first = _run_with_hash_seed("0", tmp_path / "first", name)
    second = _run_with_hash_seed("2", tmp_path / "second", name)
    # Positive control: the seeds took effect (D13 on #67).
    assert first[1] != second[1]
    assert first[0] == second[0]
