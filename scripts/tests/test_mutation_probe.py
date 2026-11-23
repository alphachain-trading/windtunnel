"""Tests for scripts/mutation_probe.py, driven through its entry point `main`.

Each test probes a tiny project in a temporary root: `calc.py` and its test file.
"""

from __future__ import annotations

from pathlib import Path

import mutation_probe as mp
import pytest

CALC = "def add(a, b):\n    return a + b\n"
TEST_CALC = """\
from calc import add


def test_add():
    assert add(2, 3) == 5


def test_other():
    assert True
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "calc.py").write_text(CALC)
    (tmp_path / "test_calc.py").write_text(TEST_CALC)
    return tmp_path


def probe(root: Path, old: str, new: str, *targets: str) -> int:
    return mp.main(["calc.py", old, new, *(targets or ("test_calc.py",)), "--root", str(root)])


def test_a_caught_mutation_lists_each_failing_test_and_restores_the_file(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert probe(root, "a + b", "a - b") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "mutation probe: calc.py: 'a + b' -> 'a - b'"
    assert out[1] == "pytest test_calc.py: caught"
    assert out[2].startswith("FAILED test_calc.py::test_add - assert ")
    assert out[3].startswith("1 failed, 1 passed in ")
    assert out[4] == "restored: calc.py (byte-identical)"
    assert (root / "calc.py").read_text() == CALC


def test_a_surviving_mutation_is_reported(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert probe(root, "a + b", "b + a") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_calc.py: survived (all passed)"
    assert out[2].startswith("2 passed in ")
    assert (root / "calc.py").read_text() == CALC


def test_a_collection_error_is_caught_and_listed(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert probe(root, "return a + b", "return a +") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_calc.py: caught (run interrupted, e.g. a collection error)"
    assert "ERROR test_calc.py" in out
    assert (root / "calc.py").read_text() == CALC


def test_a_missing_target_is_inconclusive(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert probe(root, "a + b", "a - b", "test_missing.py") == 2
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_missing.py: inconclusive (pytest exit 4)"
    assert out[-1] == "restored: calc.py (byte-identical)"
    assert (root / "calc.py").read_text() == CALC


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("a * b", "a - b", "old occurs 0 times, expected exactly once"),
        ("b", "c", "old occurs 2 times, expected exactly once"),
        ("a + b", "a + b", "old and new are equal"),
    ],
)
def test_a_probe_that_cannot_run_changes_nothing(
    root: Path, capsys: pytest.CaptureFixture[str], old: str, new: str, reason: str
) -> None:
    assert probe(root, old, new) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"mutation probe not run: {reason}")
    assert (root / "calc.py").read_text() == CALC


def test_a_failed_write_back_is_reported_not_silent(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The run under probe makes calc.py read-only, so writing it back fails.
    (root / "test_lock.py").write_text(
        "import os\nfrom pathlib import Path\n\n\n"
        "def test_lock():\n    os.chmod(Path(__file__).parent / 'calc.py', 0o444)\n"
    )
    try:
        assert probe(root, "a + b", "a - b", "test_lock.py") == 1
    finally:
        (root / "calc.py").chmod(0o644)
    captured = capsys.readouterr()
    assert captured.err.startswith(
        "NOT RESTORED: calc.py differs from its content before the probe"
        " (write-back error: [Errno 13] Permission denied"
    )
    assert "restored:" not in captured.out
    assert (root / "calc.py").read_text() == CALC.replace("a + b", "a - b")
