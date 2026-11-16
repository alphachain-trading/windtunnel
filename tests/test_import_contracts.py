"""The import-linter contract on the test components fails on a forbidden import.

The contract is read from the real `pyproject.toml` and run by import-linter against a
throwaway `tests` package tree, so it cannot silently check nothing (#53, ADR 0007).
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_NAME = "test components import neither pytest nor the rest of tests"
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"


def _contract() -> dict[str, Any]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        config = tomllib.load(fh)["tool"]["importlinter"]
    assert "tests" in config["root_packages"]
    assert config["include_external_packages"] is True
    (contract,) = [c for c in config["contracts"] if c["name"] == CONTRACT_NAME]
    return dict(contract)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"unsupported contract value {value!r}")


def _lint(root: Path, modules: dict[str, str]) -> subprocess.CompletedProcess[str]:
    for name, source in {
        "tests/__init__.py": "",
        "tests/helper.py": "",
        "tests/components/__init__.py": "",
        "tests/components/ok.py": "from tests.components import other\n",
        "tests/components/other.py": "",
        **modules,
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, "utf-8")
    lines = [
        "[tool.importlinter]",
        'root_packages = ["tests"]',
        "include_external_packages = true",
        "",
        "[[tool.importlinter.contracts]]",
        *(f"{key} = {_toml_value(value)}" for key, value in _contract().items()),
    ]
    (root / "pyproject.toml").write_text("\n".join(lines) + "\n", "utf-8")
    return subprocess.run(
        [str(LINT_IMPORTS), "--config", "pyproject.toml", "--no-cache"],
        cwd=root,
        env={"PYTHONPATH": str(root), "PATH": str(LINT_IMPORTS.parent)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_contract_keeps_a_clean_tree(tmp_path: Path) -> None:
    result = _lint(tmp_path, {})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("source", "forbidden"),
    [("import pytest\n", "pytest"), ("from tests import helper\n", "tests.helper")],
)
def test_the_contract_fails_on_a_forbidden_import(
    tmp_path: Path, source: str, forbidden: str
) -> None:
    result = _lint(tmp_path, {"tests/components/leak.py": source})
    assert result.returncode != 0
    assert f"tests.components.leak -> {forbidden}" in result.stdout
