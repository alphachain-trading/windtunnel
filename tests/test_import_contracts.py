"""The import-linter contracts on the test components and the demos fail on a forbidden
import.

Each contract is read from the real `pyproject.toml` and run by import-linter against a
throwaway package tree, so it cannot silently check nothing (#53, ADR 0007; #84).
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
DEMOS_PUBLIC_API = "demos import only the public windtunnel API"
NEVER_DEMOS = "windtunnel never imports demos"
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"


def _contract(name: str = CONTRACT_NAME) -> dict[str, Any]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        config = tomllib.load(fh)["tool"]["importlinter"]
    assert {"tests", "windtunnel", "demos"} <= set(config["root_packages"])
    assert config["include_external_packages"] is True
    (contract,) = [c for c in config["contracts"] if c["name"] == name]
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
    return _lint_tree(
        root,
        ["tests"],
        [CONTRACT_NAME],
        {
            "tests/__init__.py": "",
            "tests/helper.py": "",
            "tests/components/__init__.py": "",
            "tests/components/ok.py": "from tests.components import other\n",
            "tests/components/other.py": "",
            **modules,
        },
    )


def _lint_tree(
    root: Path, root_packages: list[str], contracts: list[str], modules: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    for name, source in modules.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, "utf-8")
    lines = [
        "[tool.importlinter]",
        f"root_packages = {_toml_value(root_packages)}",
        "include_external_packages = true",
    ]
    for name in contracts:
        lines += [
            "",
            "[[tool.importlinter.contracts]]",
            *(f"{key} = {_toml_value(value)}" for key, value in _contract(name).items()),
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


# A windtunnel tree whose public API `windtunnel.run.run` is exported from an internal
# module named differently (#84, decision 8), and a demo using only the public API.
DEMO_TREE = {
    "windtunnel/__init__.py": "",
    "windtunnel/run/__init__.py": "from windtunnel.run.runner import run\n",
    "windtunnel/run/runner.py": "def run() -> None: ...\n",
    "demos/__init__.py": "",
    "demos/ok.py": "import windtunnel.run\nfrom windtunnel.run import run\n",
}


def _lint_demos(root: Path, modules: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _lint_tree(
        root,
        ["windtunnel", "demos"],
        [DEMOS_PUBLIC_API, NEVER_DEMOS],
        {**DEMO_TREE, **modules},
    )


def test_the_demo_contracts_keep_a_clean_tree(tmp_path: Path) -> None:
    result = _lint_demos(tmp_path, {})
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_demo_importing_an_internal_module_breaks_its_contract(tmp_path: Path) -> None:
    result = _lint_demos(tmp_path, {"demos/leak.py": "from windtunnel.run.runner import run\n"})
    assert result.returncode != 0
    assert "demos.leak -> windtunnel.run.runner" in result.stdout


def test_windtunnel_importing_a_demo_breaks_its_contract(tmp_path: Path) -> None:
    result = _lint_demos(tmp_path, {"windtunnel/leak.py": "from demos import ok\n"})
    assert result.returncode != 0
    assert "windtunnel.leak -> demos.ok" in result.stdout


# #68, decision 3: only windtunnel.importers imports the libraries of the yfinance extra.
ONLY_IMPORTERS = "only importers imports yfinance and exchange_calendars"
NO_IMPORTERS = "no windtunnel package imports importers"


def _framework_tree(contracts: tuple[str, ...] = (ONLY_IMPORTERS, NO_IMPORTERS)) -> dict[str, str]:
    """An empty package for every source module of `contracts`, plus the importers and
    the report package, each importing the libraries only it may import."""
    packages = {module for name in contracts for module in _contract(name)["source_modules"]}
    tree = {"windtunnel/__init__.py": ""}
    for module in sorted(packages | {"windtunnel.importers", "windtunnel.report"}):
        tree[module.replace(".", "/") + "/__init__.py"] = ""
    tree["windtunnel/importers/ok.py"] = "import exchange_calendars\nimport yfinance\n"
    tree["windtunnel/report/ok.py"] = "import quantstats\n"
    return tree


def _lint_importers(root: Path, modules: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _lint_tree(
        root, ["windtunnel"], [ONLY_IMPORTERS, NO_IMPORTERS], {**_framework_tree(), **modules}
    )


def test_the_importer_contracts_keep_a_clean_tree(tmp_path: Path) -> None:
    result = _lint_importers(tmp_path, {})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("library", ["yfinance", "exchange_calendars"])
def test_a_framework_package_importing_an_importer_library_breaks_its_contract(
    tmp_path: Path, library: str
) -> None:
    result = _lint_importers(tmp_path, {"windtunnel/engine/leak.py": f"import {library}\n"})
    assert result.returncode != 0
    assert f"windtunnel.engine.leak -> {library}" in result.stdout


def test_a_framework_package_importing_importers_breaks_its_contract(tmp_path: Path) -> None:
    result = _lint_importers(
        tmp_path, {"windtunnel/run/leak.py": "from windtunnel.importers import ok\n"}
    )
    assert result.returncode != 0
    assert "windtunnel.run.leak -> windtunnel.importers.ok" in result.stdout


# #177, D1: only windtunnel.report imports quantstats, no windtunnel package imports the
# report, and the report never imports yfinance directly.
ONLY_REPORT = "only report imports quantstats"
NO_REPORT = "no windtunnel package imports report"
REPORT_CONTRACTS = (ONLY_IMPORTERS, ONLY_REPORT, NO_REPORT)


def _lint_report(root: Path, modules: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _lint_tree(
        root,
        ["windtunnel"],
        list(REPORT_CONTRACTS),
        {**_framework_tree(REPORT_CONTRACTS), **modules},
    )


def test_the_report_contracts_keep_a_clean_tree(tmp_path: Path) -> None:
    result = _lint_report(tmp_path, {})
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("module", "source", "edge"),
    [
        (
            "windtunnel/engine/leak.py",
            "import quantstats\n",
            "windtunnel.engine.leak -> quantstats",
        ),
        (
            "windtunnel/importers/leak.py",
            "import quantstats\n",
            "windtunnel.importers.leak -> quantstats",
        ),
        (
            "windtunnel/analysis/leak.py",
            "from windtunnel.report import ok\n",
            "windtunnel.analysis.leak -> windtunnel.report.ok",
        ),
        ("windtunnel/report/leak.py", "import yfinance\n", "windtunnel.report.leak -> yfinance"),
    ],
    ids=[
        "quantstats-in-engine",
        "quantstats-in-importers",
        "report-in-analysis",
        "yfinance-in-report",
    ],
)
def test_a_forbidden_report_import_breaks_its_contract(
    tmp_path: Path, module: str, source: str, edge: str
) -> None:
    result = _lint_report(tmp_path, {module: source})
    assert result.returncode != 0
    assert edge in result.stdout
