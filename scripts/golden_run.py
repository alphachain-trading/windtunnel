"""The golden runs: their files, their execution, the comparison mode and the comparison.

ADR 0007, Golden run; D1, D6, D9, D14 on #67. Used by `scripts/regenerate_golden.py` and by
the golden tests; it imports nothing from `tests/`. The run config names a test component
by import path, so the repository root must be on `sys.path` when the golden run runs.
"""

from __future__ import annotations

import dataclasses
import json
import math
import shutil
import tomllib
import typing
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import pyarrow as pa
import pyarrow.parquet as pq

from windtunnel.kernel import Provenance
from windtunnel.persistence.run_result_store import KEYS
from windtunnel.run import load_run_config, run

GOLDEN_RUNS: Final = Path("tests/fixtures/golden")

# The tolerance (D1 on #67) of float columns and of the numbers inside a JSON strategy
# reference; all other columns compare exactly.
REL_TOL: Final = 1e-12
ABS_TOL: Final = 1e-12

# The string columns holding a strategy's reference: in the tolerance mode, values that parse
# as JSON on both sides compare structurally, with the tolerance for their numbers (D2 on
# #166).
JSON_COLUMNS: Final = frozenset({("audit_records", "strategy_reference")})

MAX_CELLS: Final = 10

# The key of each artifact kind's table. The kinds must equal those of the reference and
# of the actual run result (D14 on #67).
ARTIFACT_KEYS: Final[Mapping[str, tuple[str, ...]]] = {
    "equity_curve": ("session",),
    "per_intent_pnl": ("strategy_id", "intent_id", "instrument"),
    "performance_metrics": (),
    "trades": ("strategy_id", "intent_id"),
}


class GoldenRunError(Exception):
    """The golden run cannot be executed or compared."""


# --- files and execution --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GoldenFiles:
    """The files of the golden run `name` below a repository root (ADR 0007, Storage)."""

    root: Path
    name: str

    @property
    def run_config(self) -> Path:
        return self.root / GOLDEN_RUNS / self.name / "run_config.toml"

    @property
    def reference(self) -> Path:
        return self.run_config.parent / "reference"

    @property
    def snapshots(self) -> Path:
        return self.root / "tests/fixtures/snapshots"


def golden_names(root: Path) -> tuple[str, ...]:
    """The names of the golden runs below a repository root: the directories that hold a
    run config."""
    return tuple(
        sorted(path.parent.name for path in (root / GOLDEN_RUNS).glob("*/run_config.toml"))
    )


def copy_files(source: Path, target: Path) -> None:
    """Copy a directory's files with ordinary modes.

    The snapshot writer makes snapshots read-only; a copied read-only directory would keep
    git from replacing its files, and git stores no write permissions anyway.
    """
    for path in sorted(source.rglob("*")):
        if path.is_file():
            copy = target / path.relative_to(source)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, copy)


def execute(run_config: Path, snapshots: Path, data_root: Path) -> Path:
    """Run the golden run config with the snapshot it names, taken from `snapshots`, in
    `data_root`; returns the run directory."""
    snapshot_id = str(tomllib.loads(run_config.read_text("utf-8"))["snapshot_id"])
    copy_files(snapshots / snapshot_id, data_root / "snapshots" / snapshot_id)
    return run(load_run_config(run_config), data_root=data_root, log_file=False).run_dir


def read_json(path: Path) -> Any:
    return json.loads(path.read_bytes())


# --- comparison mode ------------------------------------------------------------------


class ComparisonMode(StrEnum):
    """Bit-exact on a platform matching the reference provenance, otherwise tolerance."""

    BIT_EXACT = "bit-exact"
    TOLERANCE = "tolerance"


class Match(StrEnum):
    """Whether a provenance field takes part in the choice of the comparison mode."""

    MATCHED = "matched"
    IGNORED = "ignored"


CLASSIFICATION: Final[Mapping[str, Match]] = {
    "code_identity": Match.IGNORED,
    "local_modules": Match.IGNORED,
    "reproducible": Match.IGNORED,
    "not_reproducible": Match.IGNORED,
    "environment.distributions": Match.MATCHED,
    "environment.python.implementation": Match.MATCHED,
    "environment.python.version": Match.MATCHED,
    "environment.python.build": Match.MATCHED,
    "environment.python.compiler": Match.MATCHED,
    "environment.python.abiflags": Match.MATCHED,
    "environment.platform.os": Match.MATCHED,
    "environment.platform.os_release": Match.MATCHED,
    "environment.platform.libc": Match.MATCHED,
    "environment.platform.machine": Match.MATCHED,
    "environment.platform.cpu_model": Match.MATCHED,
}

_ABSENT: Final = "<absent>"


def provenance_fields(provenance_type: type, prefix: str = "") -> tuple[str, ...]:
    """The dotted paths of a provenance type's fields: nested dataclasses are entered, a
    collection is one field."""
    hints = typing.get_type_hints(provenance_type)
    paths: list[str] = []
    for declared in dataclasses.fields(provenance_type):
        kind = hints[declared.name]
        path = f"{prefix}{declared.name}"
        if isinstance(kind, type) and dataclasses.is_dataclass(kind):
            paths += provenance_fields(kind, f"{path}.")
        else:
            paths.append(path)
    return tuple(paths)


def check_classification(provenance_type: type, classification: Mapping[str, Match]) -> None:
    """Fail unless every provenance field, and nothing else, is classified."""
    declared = set(provenance_fields(provenance_type))
    unclassified = sorted(declared - set(classification))
    unknown = sorted(set(classification) - declared)
    if unclassified or unknown:
        raise GoldenRunError(
            f"provenance classification: unclassified fields {unclassified}, "
            f"classified but not in the provenance {unknown}"
        )


def _field(record: Mapping[str, Any], path: str) -> Any:
    value: Any = record
    for name in path.split("."):
        if not isinstance(value, dict) or name not in value:
            return _ABSENT
        value = value[name]
    return value


def differing_fields(reference: Mapping[str, Any], actual: Mapping[str, Any]) -> tuple[str, ...]:
    """The matched fields that differ between two provenance records (`provenance.json`);
    an unclassified provenance field fails."""
    check_classification(Provenance, CLASSIFICATION)
    return tuple(
        path
        for path, match in CLASSIFICATION.items()
        if match is Match.MATCHED and _field(reference, path) != _field(actual, path)
    )


def comparison_mode(reference: Mapping[str, Any], actual: Mapping[str, Any]) -> ComparisonMode:
    """The comparison mode of two provenance records (ADR 0007, Comparison)."""
    return (
        ComparisonMode.TOLERANCE
        if differing_fields(reference, actual)
        else ComparisonMode.BIT_EXACT
    )


# --- comparison -----------------------------------------------------------------------


@dataclass(slots=True)
class Differences:
    """What differs between two sets of tables. `structure` (columns, tables, rows,
    versions, digests) and `cells` are failures; `deviations` is the largest deviation per
    table and numeric column, also within the tolerance. `subjects` is what the failures
    are about: tables, artifact kinds, or the run result as a whole."""

    structure: list[str] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)
    deviations: dict[str, Any] = field(default_factory=dict)
    subjects: set[str] = field(default_factory=set)

    def add_structure(self, subject: str, what: str) -> None:
        self.subjects.add(subject)
        self.structure.append(f"{subject}: {what}")

    def add_cell(self, table: str, what: str) -> None:
        self.subjects.add(table)
        self.cells.append(f"{table}.{what}")

    @property
    def found(self) -> bool:
        return bool(self.structure or self.cells)


def _close(
    reference: Any, actual: Any, kind: pa.DataType, mode: ComparisonMode, is_json: bool
) -> bool:
    if reference is None or actual is None:
        return reference is actual
    if mode is ComparisonMode.TOLERANCE and pa.types.is_float64(kind):
        return math.isclose(reference, actual, rel_tol=REL_TOL, abs_tol=ABS_TOL)
    if mode is ComparisonMode.TOLERANCE and is_json and reference != actual:
        pairs = _json_number_pairs(reference, actual)
        return pairs is not None and all(
            math.isclose(r, a, rel_tol=REL_TOL, abs_tol=ABS_TOL) for r, a in pairs
        )
    return bool(reference == actual)


def _json_number_pairs(reference: str, actual: str) -> list[tuple[float, float]] | None:
    """The numbers at the same place in two JSON texts; None unless both parse and their
    keys, structure and non-numbers are equal."""
    try:
        return _number_pairs(json.loads(reference), json.loads(actual))
    except json.JSONDecodeError:
        return None


def _number_pairs(reference: Any, actual: Any) -> list[tuple[float, float]] | None:
    def is_json_number(value: Any) -> bool:
        return isinstance(value, int | float) and not isinstance(value, bool)

    if is_json_number(reference) and is_json_number(actual):
        return [(reference, actual)]
    if isinstance(reference, dict) and isinstance(actual, dict):
        if list(reference) != list(actual):
            return None
        reference, actual = list(reference.values()), list(actual.values())
    if isinstance(reference, list) and isinstance(actual, list):
        if len(reference) != len(actual):
            return None
        pairs: list[tuple[float, float]] = []
        for parts in zip(reference, actual, strict=True):
            found = _number_pairs(*parts)
            if found is None:
                return None
            pairs += found
        return pairs
    return [] if type(reference) is type(actual) and reference == actual else None


def _is_number(kind: pa.DataType) -> bool:
    return (
        pa.types.is_float64(kind) or pa.types.is_int64(kind) or isinstance(kind, pa.Decimal128Type)
    )


def _rows(table: pa.Table, key: Sequence[str]) -> dict[tuple[Any, ...], dict[str, Any]] | None:
    """The rows by key; None if the key is not unique, e.g. in an old reference whose key
    was longer."""
    rows = {tuple(row[column] for column in key): row for row in table.to_pylist()}
    return rows if len(rows) == table.num_rows else None


def _shown(key: Sequence[Any]) -> str:
    return "(" + ", ".join(str(part) for part in key) + ")"


def compare_table(
    name: str,
    key: Sequence[str],
    reference: pa.Table,
    actual: pa.Table,
    mode: ComparisonMode,
    result: Differences,
) -> None:
    """Compare two tables by key: columns, row sets and, in both, the shared columns."""
    reference_columns = {f.name: f.type for f in reference.schema}
    actual_columns = {f.name: f.type for f in actual.schema}
    if list(reference_columns.items()) != list(actual_columns.items()):
        result.add_structure(
            name, f"columns differ: reference {reference_columns}, actual {actual_columns}"
        )
    shared = {n: t for n, t in reference_columns.items() if actual_columns.get(n) == t}
    if not set(key) <= set(shared):
        result.add_structure(name, f"no shared key ({', '.join(key)}), rows not compared")
        return
    reference_rows, actual_rows = _rows(reference, key), _rows(actual, key)
    if reference_rows is None or actual_rows is None:
        result.add_structure(name, f"key ({', '.join(key)}) is not unique, rows not compared")
        return
    for k in reference_rows:
        if k not in actual_rows:
            result.add_structure(name, f"row {_shown(k)} is missing")
    for k in actual_rows:
        if k not in reference_rows:
            result.add_structure(name, f"row {_shown(k)} is not in the reference")
    for k in (k for k in reference_rows if k in actual_rows):
        for column, kind in shared.items():
            expected, value = reference_rows[k][column], actual_rows[k][column]
            is_json = (name, column) in JSON_COLUMNS
            if expected is not None and value is not None:
                pairs: Sequence[tuple[Any, Any]] = []
                if _is_number(kind):
                    pairs = [(expected, value)]
                elif is_json:
                    pairs = _json_number_pairs(expected, value) or []
                deviation = max((abs(a - r) for r, a in pairs), default=0)
                where = f"{name}.{column}"
                if deviation and deviation > result.deviations.get(where, 0):
                    result.deviations[where] = deviation
            if not _close(expected, value, kind, mode, is_json):
                result.add_cell(name, f"{column} {_shown(k)}: actual {value}, expected {expected}")


def _read_tables(run_dir: Path) -> dict[str, pa.Table]:
    return {p.stem: pq.read_table(p) for p in sorted((run_dir / "tables").glob("*.parquet"))}


def compare_result_tables(
    reference: Path, actual: Path, mode: ComparisonMode, result: Differences
) -> None:
    """Compare the result tables cell by cell; `mode` decides about float columns."""
    reference_tables, actual_tables = _read_tables(reference), _read_tables(actual)
    for name in sorted(set(reference_tables) | set(actual_tables)):
        if name not in KEYS or name not in reference_tables or name not in actual_tables:
            result.add_structure(
                name,
                f"in the result schema {name in KEYS}, in the reference "
                f"{name in reference_tables}, in the actual result {name in actual_tables}",
            )
            continue
        compare_table(name, KEYS[name], reference_tables[name], actual_tables[name], mode, result)


def artifact_versions(run_dir: Path) -> dict[str, int]:
    """The version of each artifact kind in a run directory, which holds one per kind."""
    return {
        path.parent.name: int(path.name.removeprefix("v"))
        for path in sorted((run_dir / "artifacts").glob("*/v*"))
    }


def compare_artifacts(
    reference: Path, actual: Path, mode: ComparisonMode, result: Differences
) -> None:
    """Compare the artifact kinds, and the versions and rows of every declared kind."""
    reference_versions, actual_versions = artifact_versions(reference), artifact_versions(actual)
    if not set(ARTIFACT_KEYS) == set(reference_versions) == set(actual_versions):
        result.add_structure(
            "artifact kinds",
            f"declared {sorted(ARTIFACT_KEYS)}, reference "
            f"{sorted(reference_versions)}, actual {sorted(actual_versions)}",
        )
    compare_artifact_rows(reference, actual, mode, result, tuple(ARTIFACT_KEYS))


def compare_artifact_rows(
    reference: Path,
    actual: Path,
    mode: ComparisonMode,
    result: Differences,
    kinds: Sequence[str],
) -> None:
    """Compare the versions and rows of `kinds`; a kind missing on either side is skipped."""
    reference_versions, actual_versions = artifact_versions(reference), artifact_versions(actual)
    for kind in kinds:
        if kind not in reference_versions or kind not in actual_versions:
            continue
        versions = reference_versions[kind], actual_versions[kind]
        if versions[0] != versions[1]:
            result.add_structure(
                kind, f"version differs: reference {versions[0]}, actual {versions[1]}"
            )
        tables = [
            pq.read_table(run_dir / "artifacts" / kind / f"v{version}" / "data.parquet")
            for run_dir, version in zip((reference, actual), versions, strict=True)
        ]
        compare_table(kind, ARTIFACT_KEYS[kind], tables[0], tables[1], mode, result)


def _compare_digests(
    reference: Mapping[str, Any], actual: Mapping[str, Any], result: Differences
) -> None:
    for name in sorted(set(reference["table_digests"]) | set(actual["table_digests"])):
        expected = reference["table_digests"].get(name)
        digest = actual["table_digests"].get(name)
        if expected != digest:
            result.add_structure(name, f"digest {digest}, expected {expected}")
    if reference["fingerprint"] != actual["fingerprint"]:
        result.structure.append(
            f"fingerprint {actual['fingerprint']}, expected {reference['fingerprint']}"
        )


@dataclass(frozen=True, slots=True)
class Comparison:
    """The comparison of a run result against the reference of a golden run in one mode."""

    name: str
    mode: ComparisonMode
    provenance: tuple[str, ...]
    differences: Differences

    @property
    def passed(self) -> bool:
        return not self.differences.found

    def report(self) -> str:
        """The comparison report (ADR 0007, Comparison)."""
        found = self.differences
        outcome = "passed" if self.passed else f"FAILED in {', '.join(sorted(found.subjects))}"
        lines = [f"golden run {self.name}, {self.mode} comparison: {outcome}"]
        lines.append("differing provenance fields:" + ("" if self.provenance else " none"))
        lines += [f"  {line}" for line in self.provenance]
        lines += found.structure
        lines.append("maximum deviation per table and column:" + _none_if_empty(found.deviations))
        lines += [f"  {where}: {found.deviations[where]}" for where in sorted(found.deviations)]
        lines.append(f"differing cells: {len(found.cells)}, first {MAX_CELLS}:")
        lines += [f"  {cell}" for cell in found.cells[:MAX_CELLS]]
        return "\n".join(lines)


def _none_if_empty(values: Mapping[str, Any]) -> str:
    return "" if values else " none"


def _provenance_lines(reference: Mapping[str, Any], actual: Mapping[str, Any]) -> tuple[str, ...]:
    lines = []
    for path in differing_fields(reference, actual):
        expected, value = _field(reference, path), _field(actual, path)
        if isinstance(expected, list) and isinstance(value, list):
            # Of two long lists, e.g. the distributions, only what is not in both.
            expected, value = (
                [x for x in expected if x not in value],
                [x for x in value if x not in expected],
            )
        lines.append(f"{path}: actual {value}, reference {expected}")
    return tuple(lines)


def compare(name: str, reference: Path, actual: Path, mode: ComparisonMode) -> Comparison:
    """Compare a run directory against the reference of the golden run `name` in the given
    mode.

    Bit-exact: the fingerprints must be equal; the digests name the differing tables.
    Tolerance: table-wise, float columns and the numbers inside a JSON strategy reference
    within the tolerance. The artifacts are compared in both.
    """
    manifests = read_json(reference / "manifest.json"), read_json(actual / "manifest.json")
    result = Differences()
    if mode is ComparisonMode.BIT_EXACT:
        _compare_digests(*manifests, result)
    versions = [m["result_schema_version"] for m in manifests]
    if versions[0] != versions[1]:
        result.add_structure(
            "result_schema_version", f"reference {versions[0]}, actual {versions[1]}"
        )
    if mode is ComparisonMode.TOLERANCE or result.found:
        compare_result_tables(reference, actual, mode, result)
    compare_artifacts(reference, actual, mode, result)
    provenance = _provenance_lines(
        read_json(reference / "provenance.json"), read_json(actual / "provenance.json")
    )
    return Comparison(name, mode, provenance, result)
