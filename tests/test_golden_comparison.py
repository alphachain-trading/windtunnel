"""The golden run's choice of the comparison mode (ADR 0007, Comparison; D6 (a) on #67)
and the tolerance comparison of a JSON strategy reference (D2 on #166).

The mode is a pure function of two provenance records, tested with constructed records, so
neither mode depends on the platform the suite runs on. The strategy reference is tested
with the tolerance mode forced, on copies of the reference of `stage1` that hold a
constructed value.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import golden_run as gr
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from windtunnel.kernel import (
    Distribution,
    Environment,
    InstallSource,
    LocalModule,
    NotReproducibleReason,
    Platform,
    Provenance,
    PythonBuild,
    ReasonKind,
    SourceKind,
)

INDEX = InstallSource(SourceKind.INDEX, None, None, None, None)
PROVENANCE = Provenance(
    code_identity="c" * 64,
    local_modules=(LocalModule("m", "a" * 64, "1" * 40, "m.py"),),
    environment=Environment(
        distributions=(Distribution("numpy", "2.4.0", INDEX),),
        python=PythonBuild("CPython", "3.14.3", ("main", "Mar 15 2026"), "GCC 13.3.0", ""),
        platform=Platform("Linux", "", "glibc 2.39", "x86_64", "cpu A"),
    ),
    reproducible=True,
    not_reproducible=(),
)

# A changed value per matched field; the keys must be exactly the matched fields.
CHANGED: dict[str, Any] = {
    "environment.distributions": [],
    "environment.python.implementation": "PyPy",
    "environment.python.version": "3.12.3",
    "environment.python.build": ["main", "Mar 16 2026"],
    "environment.python.compiler": "Clang 18",
    "environment.python.abiflags": "t",
    "environment.platform.os": "Darwin",
    "environment.platform.os_release": "26.0",
    "environment.platform.libc": "glibc 2.40",
    "environment.platform.machine": "aarch64",
    "environment.platform.cpu_model": "cpu B",
}


def record(provenance: Provenance = PROVENANCE) -> dict[str, Any]:
    """A provenance as its stored record: the JSON of `provenance.json`."""
    value: dict[str, Any] = json.loads(json.dumps(dataclasses.asdict(provenance)))
    return value


def changed(path: str, value: Any) -> dict[str, Any]:
    result = record()
    *parents, name = path.split(".")
    target = result
    for parent in parents:
        target = target[parent]
    assert target[name] != value
    target[name] = value
    return result


def test_equal_records_are_compared_bit_exact() -> None:
    assert gr.comparison_mode(record(), record()) is gr.ComparisonMode.BIT_EXACT


def test_the_changed_values_cover_the_matched_fields() -> None:
    assert set(CHANGED) == {p for p, m in gr.CLASSIFICATION.items() if m is gr.Match.MATCHED}


@pytest.mark.parametrize("path", CHANGED)
def test_a_differing_matched_field_is_compared_within_tolerance(path: str) -> None:
    actual = changed(path, CHANGED[path])
    assert gr.comparison_mode(record(), actual) is gr.ComparisonMode.TOLERANCE
    assert gr.differing_fields(record(), actual) == (path,)


def test_a_matched_field_absent_from_the_reference_differs() -> None:
    reference = record()
    del reference["environment"]["platform"]["libc"]
    assert gr.comparison_mode(reference, record()) is gr.ComparisonMode.TOLERANCE
    assert gr.differing_fields(reference, record()) == ("environment.platform.libc",)


@pytest.mark.parametrize(
    "change",
    [
        {"code_identity": "d" * 64},
        {"local_modules": ()},
        {
            "reproducible": False,
            "not_reproducible": (NotReproducibleReason(ReasonKind.CHANGED, "m", "m.py"),),
        },
    ],
    ids=["code identity", "local modules", "not reproducible"],
)
def test_ignored_fields_stay_bit_exact(change: dict[str, Any]) -> None:
    actual = record(dataclasses.replace(PROVENANCE, **change))
    assert actual != record()
    assert gr.comparison_mode(record(), actual) is gr.ComparisonMode.BIT_EXACT


def test_an_unclassified_provenance_field_fails() -> None:
    extended = dataclasses.make_dataclass(
        "Extended", [("gpu", str)], bases=(Provenance,), frozen=True
    )
    with pytest.raises(gr.GoldenRunError, match=r"unclassified fields \['gpu'\]"):
        gr.check_classification(extended, gr.CLASSIFICATION)


def test_an_unclassified_nested_provenance_field_fails() -> None:
    platform = dataclasses.make_dataclass(
        "Extended", [("gpu", str)], bases=(Platform,), frozen=True
    )
    nested = dataclasses.make_dataclass("Nested", [("platform", platform)])
    with pytest.raises(gr.GoldenRunError, match=r"unclassified fields \[.*'platform\.gpu'"):
        gr.check_classification(nested, gr.CLASSIFICATION)


def test_a_classified_field_that_does_not_exist_fails() -> None:
    stale: Mapping[str, gr.Match] = {**gr.CLASSIFICATION, "gone": gr.Match.IGNORED}
    with pytest.raises(gr.GoldenRunError, match=r"not in the provenance \['gone'\]"):
        gr.check_classification(Provenance, stale)


def test_the_comparison_mode_checks_the_classification(monkeypatch: pytest.MonkeyPatch) -> None:
    incomplete = {p: m for p, m in gr.CLASSIFICATION.items() if p != "code_identity"}
    monkeypatch.setattr(gr, "CLASSIFICATION", incomplete)
    with pytest.raises(gr.GoldenRunError, match=r"unclassified fields \['code_identity'\]"):
        gr.comparison_mode(record(), record())
    # The report and update reason 4 use the differing fields without choosing a mode.
    with pytest.raises(gr.GoldenRunError, match=r"unclassified fields \['code_identity'\]"):
        gr.differing_fields(record(), record())


# --- a JSON strategy reference in the tolerance mode (D2 on #166) -----------------------

STAGE1 = gr.GoldenFiles(Path(__file__).resolve().parents[1], "stage1")
HEDGE_RATIO = 0.6594232328145385
FIT: dict[str, Any] = {
    "hedge_ratio": HEDGE_RATIO,
    "mean": -0.012345678901234,
    "refit_session": "2026-02-13",
    "standard_deviation": 0.0089,
}
ONE_ULP = math.nextafter(HEDGE_RATIO, 1.0)


def as_json(fit: Mapping[str, Any]) -> str:
    """The canonical form of a strategy reference (D6 on #161)."""
    return json.dumps(fit, sort_keys=True, separators=(",", ":"))


def with_value(target: Path, column: str, value: str) -> Path:
    """A copy of the reference of `stage1` with `value` in `column` of the audit record of
    the open of the intent `pair`."""
    gr.copy_files(STAGE1.reference, target)
    path = target / "tables/audit_records.parquet"
    table = pq.read_table(path)
    rows = table.to_pylist()
    (row,) = [r for r in rows if r["intent_id"] == "pair" and r["lifecycle"] == "open"]
    row[column] = value
    pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
    return target


def compared(tmp_path: Path, column: str, expected: str, actual: str) -> gr.Comparison:
    reference = with_value(tmp_path / "reference", column, expected)
    return gr.compare(
        "stage1",
        reference,
        with_value(tmp_path / "actual", column, actual),
        gr.ComparisonMode.TOLERANCE,
    )


def test_a_number_differing_by_one_ulp_in_a_json_strategy_reference_passes(
    tmp_path: Path,
) -> None:
    actual = as_json(FIT | {"hedge_ratio": ONE_ULP})
    assert actual != as_json(FIT)
    comparison = compared(tmp_path, "strategy_reference", as_json(FIT), actual)
    assert comparison.passed, comparison.report()
    # The deviation is there and reported.
    assert comparison.differences.deviations == {
        "audit_records.strategy_reference": ONE_ULP - HEDGE_RATIO
    }


CHANGED_REFERENCES = {
    "another key": as_json({("median" if k == "mean" else k): v for k, v in FIT.items()}),
    "another non-number": as_json(FIT | {"refit_session": "2026-02-20"}),
    "a number beyond the tolerance": as_json(FIT | {"hedge_ratio": HEDGE_RATIO + 1e-11}),
    "a number for a string": as_json(FIT | {"refit_session": 20260213}),
    "a missing key": as_json({k: v for k, v in FIT.items() if k != "mean"}),
}


@pytest.mark.parametrize("case", CHANGED_REFERENCES)
def test_a_changed_json_strategy_reference_fails(tmp_path: Path, case: str) -> None:
    comparison = compared(tmp_path, "strategy_reference", as_json(FIT), CHANGED_REFERENCES[case])
    (cell,) = comparison.differences.cells
    assert cell.startswith("audit_records.strategy_reference (scripted, pair, 2026-03-03): ")
    assert not comparison.passed


def test_a_strategy_reference_that_is_not_json_compares_exactly(tmp_path: Path) -> None:
    comparison = compared(tmp_path, "strategy_reference", "pair-1", "pair-2")
    assert comparison.differences.cells == [
        "audit_records.strategy_reference (scripted, pair, 2026-03-03): "
        "actual pair-2, expected pair-1"
    ]


def test_json_in_another_string_column_compares_exactly(tmp_path: Path) -> None:
    actual = as_json(FIT | {"hedge_ratio": ONE_ULP})
    comparison = compared(tmp_path, "reason", as_json(FIT), actual)
    (cell,) = comparison.differences.cells
    assert cell.startswith("audit_records.reason (scripted, pair, 2026-03-03): ")
