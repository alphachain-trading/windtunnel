"""Tests for scripts/regenerate_golden.py, run as the script in a subprocess.

Each test works on a copy of the working tree's code, committed to a temporary git
repository with its `src` first on `PYTHONPATH`, so the runs are reproducible whatever the
state of the developer's tree.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from windtunnel.persistence import RESULT_SCHEMA_VERSION
from windtunnel.snapshot.schema import SNAPSHOT_SCHEMA_VERSION

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_RUNS = Path("tests/fixtures/golden")
STAGE1 = "stage1"
GOLDEN = GOLDEN_RUNS / STAGE1
REFERENCE = GOLDEN / "reference"
SNAPSHOTS = Path("tests/fixtures/snapshots")

BORROW = "src/windtunnel/components/borrow/flat_borrow.py"
METRICS = "src/windtunnel/analysis/performance_metrics.py"
AVERAGE_COST = "src/windtunnel/intent_pnl/average_cost.py"

PIPELINE = "src/windtunnel/decision_pipeline/pipeline.py"

type Edit = tuple[str, str, str]

# A changed booking that keeps the books consistent: borrow accrues one calendar day more
# per booking (#188: an inconsistent booking now fails the run's reconciliation).
BOOKING: Edit = (
    BORROW,
    "* calendar_days / self._denominator",
    "* (calendar_days + 1) / self._denominator",
)
# A changed artifact value of per_intent_pnl; no result table changes.
AVERAGE_PRICE: Edit = (
    AVERAGE_COST,
    "(Fraction(average) * held + Fraction(price) * quantity) / after",
    "(Fraction(average) + Fraction(price)) / 2",
)
METRICS_BUMP: Edit = (
    METRICS,
    "PERFORMANCE_METRICS_VERSION: Final = 1",
    "PERFORMANCE_METRICS_VERSION: Final = 2",
)
RESULT_BUMP: Edit = (
    "src/windtunnel/persistence/run_result_store.py",
    f"RESULT_SCHEMA_VERSION: Final = {RESULT_SCHEMA_VERSION}",
    f"RESULT_SCHEMA_VERSION: Final = {RESULT_SCHEMA_VERSION + 1}",
)
SNAPSHOT_BUMP: Edit = (
    "src/windtunnel/snapshot/schema.py",
    f"SNAPSHOT_SCHEMA_VERSION: Final = {SNAPSHOT_SCHEMA_VERSION}",
    f"SNAPSHOT_SCHEMA_VERSION: Final = {SNAPSHOT_SCHEMA_VERSION + 1}",
)


RUN_CONFIG = str(GOLDEN / "run_config.toml")
CONFIG_BUMP: tuple[Edit, ...] = (
    (
        "src/windtunnel/kernel/run_config.py",
        "CONFIG_SCHEMA_VERSION: Final = 1",
        "CONFIG_SCHEMA_VERSION: Final = 2",
    ),
    (RUN_CONFIG, "config_schema_version = 1", "config_schema_version = 2"),
)
# A float deviation within the tolerance; the fingerprint changes.
WITHIN_TOLERANCE: Edit = (PIPELINE, "else record.strength,", "else record.strength + 1e-13,")

# The reference as if created with another libc: one matched provenance field differs.
OTHER_LIBC: Edit = (str(REFERENCE / "provenance.json"), '"libc":"', '"libc":"other ')
# The reference as if created on another Python version.
OTHER_PYTHON: Edit = (
    str(REFERENCE / "provenance.json"),
    '"implementation":"CPython","version":"',
    '"implementation":"CPython","version":"other ',
)


def git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
    return subprocess.run(
        ["git", *identity, *args], cwd=repo, env=env, capture_output=True, text=True, check=True
    ).stdout


def commit(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "change")


def regenerate(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repo / "scripts/regenerate_golden.py"), *args],
        cwd=repo.parent,
        env={**os.environ, "PYTHONPATH": str(repo / "src"), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
    )


def edit(repo: Path, *edits: Edit) -> None:
    for file, old, new in edits:
        text = (repo / file).read_text("utf-8")
        assert text.count(old) == 1, (file, old)
        (repo / file).write_text(text.replace(old, new), "utf-8")


def files_of(repo: Path) -> dict[str, str]:
    return {
        str(p.relative_to(repo)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(repo.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(repo).parts
    }


def manifest(repo: Path) -> dict[str, Any]:
    value: dict[str, Any] = json.loads((repo / REFERENCE / "manifest.json").read_bytes())
    return value


def artifact_kinds(repo: Path) -> list[str]:
    return sorted(p.name for p in (repo / REFERENCE / "artifacts").iterdir())


def snapshot_ids(repo: Path) -> list[str]:
    return sorted(p.name for p in (repo / SNAPSHOTS).iterdir())


def assert_refused(repo: Path, args: tuple[str, ...], *messages: str) -> None:
    before = files_of(repo)
    result = regenerate(repo, *args)
    assert result.returncode == 1, result.stdout + result.stderr
    for message in ("refused, nothing is changed", *messages):
        assert message in result.stderr
    assert files_of(repo) == before


@pytest.fixture(scope="module")
def bare(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The committed copy with every golden run config and without a reference."""
    repo = tmp_path_factory.mktemp("bare") / "repo"
    no_cache = shutil.ignore_patterns("__pycache__", "*.egg-info")
    shutil.copytree(REPO_ROOT / "src", repo / "src", ignore=no_cache)
    shutil.copytree(REPO_ROOT / "tests/components", repo / "tests/components", ignore=no_cache)
    shutil.copy(REPO_ROOT / "tests/__init__.py", repo / "tests/__init__.py")
    shutil.copy(REPO_ROOT / ".gitignore", repo / ".gitignore")
    for pattern in ("scripts/*golden*.py", f"{GOLDEN_RUNS}/*/run_config.toml"):
        for path in REPO_ROOT.glob(pattern):
            (repo / path.relative_to(REPO_ROOT)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(path, repo / path.relative_to(REPO_ROOT))
    git(repo.parent, "init", "-q", str(repo))
    commit(repo)
    return repo


@pytest.fixture(scope="module")
def initial(
    bare: Path, tmp_path_factory: pytest.TempPathFactory
) -> tuple[Path, subprocess.CompletedProcess[str]]:
    """The copy with a first reference, not committed, and the script's result."""
    repo = tmp_path_factory.mktemp("initial") / "repo"
    shutil.copytree(bare, repo)
    return repo, regenerate(repo, STAGE1, "--initial")


@pytest.fixture
def repo(initial: tuple[Path, subprocess.CompletedProcess[str]], tmp_path: Path) -> Path:
    """The copy with a committed first reference."""
    path = tmp_path / "repo"
    shutil.copytree(initial[0], path)
    commit(path)
    return path


@pytest.fixture
def repo_without_reference(bare: Path, tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    shutil.copytree(bare, path)
    return path


# --- --initial ------------------------------------------------------------------------


def test_initial_writes_reference_snapshot_and_snapshot_id(
    initial: tuple[Path, subprocess.CompletedProcess[str]],
) -> None:
    repo, result = initial
    assert result.returncode == 0, result.stderr
    written = manifest(repo)
    assert written["reproducible"] is True
    assert written["fingerprint"] in result.stdout
    (snapshot_id,) = snapshot_ids(repo)
    assert written["snapshot_id"] == snapshot_id
    assert f'\nsnapshot_id = "{snapshot_id}"\n' in (repo / GOLDEN / "run_config.toml").read_text()
    status = git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
    changed = {line[3:] for line in status}
    assert f"{GOLDEN}/run_config.toml" in changed
    assert {
        p
        for p in changed
        if not p.startswith((f"{REFERENCE}/", f"{SNAPSHOTS}/{snapshot_id}/", f"{GOLDEN}/run_c"))
    } == set()
    # git must be able to replace the files.
    for path in [*(repo / SNAPSHOTS).rglob("*"), *(repo / REFERENCE).rglob("*")]:
        assert os.access(path, os.W_OK), path


def test_initial_of_another_golden_run_leaves_the_first_unchanged(repo: Path) -> None:
    # stage1's reference is committed; stage2 has its run config only.
    before = files_of(repo)
    result = regenerate(repo, "stage2", "--initial")
    assert result.returncode == 0, result.stderr
    after = files_of(repo)
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    stage2 = GOLDEN_RUNS / "stage2"
    snapshot_id = json.loads((repo / stage2 / "reference/manifest.json").read_bytes())[
        "snapshot_id"
    ]
    assert snapshot_id != manifest(repo)["snapshot_id"]
    assert f"{stage2}/run_config.toml" in changed
    assert {
        p for p in changed if not p.startswith((f"{stage2}/", f"{SNAPSHOTS}/{snapshot_id}/"))
    } == set()


def test_initial_is_refused_with_a_reference(repo: Path) -> None:
    assert_refused(repo, (STAGE1, "--initial"), "--initial is only for the first reference")


def test_a_reason_is_refused_without_a_reference(repo_without_reference: Path) -> None:
    assert_refused(repo_without_reference, (STAGE1, "--reason", "2"), "create it with --initial")


def test_a_run_config_without_a_replaceable_snapshot_id_is_refused(
    repo_without_reference: Path,
) -> None:
    edit(repo_without_reference, (RUN_CONFIG, 'snapshot_id = "', 'snapshot_id  = "'))
    commit(repo_without_reference)
    assert_refused(
        repo_without_reference, (STAGE1, "--initial"), "0 snapshot_id lines, expected one"
    )


# --- the tree and the run -------------------------------------------------------------


@pytest.mark.parametrize("args", [(STAGE1, "--initial"), (STAGE1, "--reason", "2")])
def test_an_untracked_file_is_refused(repo: Path, args: tuple[str, ...]) -> None:
    (repo / "note.txt").write_text("x")
    assert_refused(repo, args, "the tree is dirty", "?? note.txt")


def test_a_changed_file_is_refused(repo: Path) -> None:
    edit(repo, BOOKING)
    assert_refused(repo, (STAGE1, "--reason", "2"), "the tree is dirty", f" M {BORROW}")


def test_a_run_that_is_not_reproducible_is_refused(repo: Path) -> None:
    # A git-ignored component: the tree is clean, but the component is not retrievable.
    with (repo / ".gitignore").open("a") as ignore:
        ignore.write("local_strategy.py\n")
    (repo / "tests/components/local_strategy.py").write_text(
        "from tests.components.scripted_strategy import ScriptedStrategy\n\n"
        "__all__ = ['ScriptedStrategy']\n"
    )
    edit(
        repo,
        (
            RUN_CONFIG,
            "tests.components.scripted_strategy:",
            "tests.components.local_strategy:",
        ),
    )
    commit(repo)
    assert_refused(
        repo,
        (STAGE1, "--reason", "2"),
        "not reproducible",
        "tests.components.local_strategy",
        "untracked",
    )


def test_an_undeclared_artifact_kind_is_refused(repo: Path) -> None:
    edit(repo, ("scripts/golden_run.py", '    "performance_metrics": (),\n', ""))
    commit(repo)
    assert_refused(
        repo,
        (STAGE1, "--reason", "2"),
        "artifact kinds differ: declared ['equity_curve', 'per_intent_pnl', 'trades']",
    )


@pytest.mark.parametrize(
    "args",
    [
        (STAGE1,),
        (STAGE1, "--initial", "--reason", "2"),
        (STAGE1, "--reason", "6"),
        ("--initial",),
        ("stage9", "--initial"),
    ],
    ids=["no action", "two actions", "unknown reason", "no name", "unknown name"],
)
def test_a_known_name_exactly_one_action_and_a_known_reason(
    repo: Path, args: tuple[str, ...]
) -> None:
    before = files_of(repo)
    assert regenerate(repo, *args).returncode == 2
    assert files_of(repo) == before


# --- the reasons' expectations --------------------------------------------------------


@pytest.mark.parametrize(
    ("reason", "edits", "message"),
    [
        ("1", (BOOKING,), "reason 1 needs a schema version bump"),
        ("3", (), "reason 3 needs a new artifact kind or a version bump"),
        ("3", (METRICS_BUMP, BOOKING), "reason 3 needs an unchanged fingerprint"),
        (
            "3",
            (METRICS_BUMP, AVERAGE_PRICE),
            "needs unchanged artifacts ['equity_curve', 'per_intent_pnl', 'trades']",
        ),
        ("4", (), "reason 4 needs at least one differing matched provenance field"),
        (
            "4",
            (WITHIN_TOLERANCE,),
            "reason 4 needs at least one differing matched provenance field",
        ),
        ("4", (OTHER_LIBC, BOOKING), "reason 4 needs a passing tolerance comparison"),
        ("2", (SNAPSHOT_BUMP,), "this is reason 1, not 2"),
        ("5", (BOOKING,), "reason 5 needs an unchanged fingerprint"),
        ("5", (AVERAGE_PRICE,), "reason 5 needs unchanged artifacts"),
        ("5", (METRICS_BUMP,), "reason 5 needs unchanged artifacts"),
    ],
)
def test_a_broken_expectation_is_refused(
    repo: Path, reason: str, edits: tuple[Edit, ...], message: str
) -> None:
    edit(repo, *edits)
    commit(repo)
    assert_refused(repo, (STAGE1, "--reason", reason), message)


@pytest.mark.parametrize(
    ("reason", "edits", "field"),
    [
        ("5", (OTHER_PYTHON,), "environment.python.version"),
        ("3", (OTHER_LIBC, METRICS_BUMP), "environment.platform.libc"),
        ("5", (OTHER_PYTHON, BOOKING), "environment.python.version"),
    ],
)
def test_reasons_3_and_5_refuse_an_environment_change(
    repo: Path, reason: str, edits: tuple[Edit, ...], field: str
) -> None:
    edit(repo, *edits)
    commit(repo)
    assert_refused(
        repo,
        (STAGE1, "--reason", reason),
        f"reason {reason} needs an unchanged environment",
        "an environment change is reason 4, regenerated on its own",
        f"{field}: actual ",
        ", reference other ",
    )


def test_reason_3_refuses_a_removed_artifact_kind(repo: Path) -> None:
    # A kind the reference has and the run no longer writes; the bump alone would pass.
    shutil.copytree(
        repo / REFERENCE / "artifacts/per_intent_pnl", repo / REFERENCE / "artifacts/retired_kind"
    )
    edit(repo, METRICS_BUMP)
    commit(repo)
    assert_refused(
        repo,
        (STAGE1, "--reason", "3"),
        "reason 3 refuses a removed artifact kind: ['retired_kind']",
    )


def test_reason_3_accepts_a_new_artifact_kind(repo: Path) -> None:
    # The reference as if created before `performance_metrics` existed.
    old, kinds = manifest(repo), artifact_kinds(repo)
    shutil.rmtree(repo / REFERENCE / "artifacts/performance_metrics")
    commit(repo)
    assert "performance_metrics" not in artifact_kinds(repo)
    result = regenerate(repo, STAGE1, "--reason", "3")
    assert result.returncode == 0, result.stderr
    assert artifact_kinds(repo) == kinds
    assert manifest(repo)["fingerprint"] == old["fingerprint"]


def moved_strategy(repo: Path) -> None:
    shutil.copy(
        repo / "tests/components/scripted_strategy.py", repo / "tests/components/moved_strategy.py"
    )
    edit(
        repo,
        (
            RUN_CONFIG,
            "tests.components.scripted_strategy:",
            "tests.components.moved_strategy:",
        ),
    )


@pytest.mark.parametrize(
    ("reason", "change", "fingerprint_changes"),
    [
        ("1", lambda repo: edit(repo, RESULT_BUMP), True),
        ("1", lambda repo: edit(repo, *CONFIG_BUMP), False),
        ("2", lambda repo: edit(repo, BOOKING), True),
        pytest.param(
            "1", lambda repo: edit(repo, OTHER_LIBC, RESULT_BUMP), True, id="1-other-environment"
        ),
        pytest.param(
            "2", lambda repo: edit(repo, OTHER_LIBC, BOOKING), True, id="2-other-environment"
        ),
        ("3", lambda repo: edit(repo, METRICS_BUMP), False),
        ("4", lambda repo: edit(repo, OTHER_LIBC, WITHIN_TOLERANCE), True),
        ("5", moved_strategy, False),
    ],
)
def test_a_met_expectation_replaces_the_reference_and_keeps_the_snapshot(
    repo: Path, reason: str, change: Callable[[Path], None], fingerprint_changes: bool
) -> None:
    old, snapshots = manifest(repo), snapshot_ids(repo)
    change(repo)
    commit(repo)
    config = (repo / GOLDEN / "run_config.toml").read_bytes()
    result = regenerate(repo, STAGE1, "--reason", reason)
    assert result.returncode == 0, result.stderr
    assert f"reason {reason}\ngolden run stage1, tolerance comparison: " in result.stdout
    new = manifest(repo)
    assert new["run_id"] != old["run_id"]
    assert (new["fingerprint"] != old["fingerprint"]) is fingerprint_changes
    assert snapshot_ids(repo) == snapshots
    assert (repo / GOLDEN / "run_config.toml").read_bytes() == config


def test_the_report_names_what_a_behaviour_change_changes(repo: Path) -> None:
    edit(repo, BOOKING)
    commit(repo)
    out = regenerate(repo, STAGE1, "--reason", "2").stdout
    assert "tolerance comparison: FAILED" in out
    # One more day per borrow booking costs 4.81 over the run (recomputed from the
    # reference's borrow lines and ledger positions, 5 % ACT/360); cash falls by it
    # cumulatively, so its largest deviation is the last session's.
    assert "  ledger_cash.cash: 4.81" in out
    assert "  performance_metrics.total_net_pnl: 4.81" in out


def test_a_snapshot_schema_bump_rebuilds_the_snapshot(repo: Path) -> None:
    (old_id,) = snapshot_ids(repo)
    old = manifest(repo)
    edit(repo, SNAPSHOT_BUMP)
    commit(repo)
    result = regenerate(repo, STAGE1, "--reason", "1")
    assert result.returncode == 0, result.stderr
    (new_id,) = snapshot_ids(repo)
    assert new_id != old_id
    assert manifest(repo)["snapshot_id"] == new_id
    assert manifest(repo)["fingerprint"] == old["fingerprint"]
    config = (repo / GOLDEN / "run_config.toml").read_text()
    assert f'snapshot_id = "{new_id}"' in config
    assert old_id not in config
