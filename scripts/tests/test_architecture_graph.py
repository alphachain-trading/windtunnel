"""Tests for scripts/architecture_graph.py, driven through its entry point `main`."""

from __future__ import annotations

from pathlib import Path

import architecture_graph as ag
import pytest

PYPROJECT = """\
[tool.importlinter]
root_packages = ["windtunnel"]

[[tool.importlinter.contracts]]
name = "kernel"
type = "forbidden"
source_modules = ["windtunnel.kernel"]
forbidden_modules = ["windtunnel.engine", "windtunnel.backends", "windtunnel.components"]

[[tool.importlinter.contracts]]
name = "engine"
type = "forbidden"
source_modules = ["windtunnel.engine"]
forbidden_modules = ["windtunnel.backends", "windtunnel.components"]

[[tool.importlinter.contracts]]
name = "backends"
type = "forbidden"
source_modules = ["windtunnel.backends"]
forbidden_modules = ["windtunnel.components"]

[[tool.importlinter.contracts]]
name = "components.strategy"
type = "forbidden"
source_modules = ["windtunnel.components.strategy"]
forbidden_modules = [
    "windtunnel.backends",
    "windtunnel.components.slippage",
]

[[tool.importlinter.contracts]]
name = "components.slippage"
type = "forbidden"
source_modules = ["windtunnel.components.slippage"]
forbidden_modules = [
    "windtunnel.engine",
    "windtunnel.backends",
    "windtunnel.components.strategy",
]

[[tool.importlinter.contracts]]
name = "framework never imports components"
type = "forbidden"
source_modules = ["windtunnel.kernel", "windtunnel.engine", "windtunnel.backends"]
forbidden_modules = ["windtunnel.components"]

[[tool.importlinter.contracts]]
name = "backends are independent"
type = "independence"
modules = ["windtunnel.backends.*"]
"""

PACKAGES = ["kernel", "engine", "backends", "backends/native", "components"]
KINDS = ["components/strategy", "components/slippage"]


def make_project(root: Path, pyproject: str = PYPROJECT, packages: list[str] | None = None) -> Path:
    (root / "pyproject.toml").write_text(pyproject, "utf-8")
    for package in [*(PACKAGES if packages is None else packages), *KINDS]:
        directory = root / "src" / "windtunnel" / package
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "__init__.py").write_text('"""x."""\n', "utf-8")
    return root


def run(mode: str, root: Path) -> int:
    return ag.main([mode, "--root", str(root)])


def test_write_then_check_succeeds(tmp_path: Path) -> None:
    make_project(tmp_path)
    assert run("write", tmp_path) == 0
    assert run("check", tmp_path) == 0


def test_document_opens_with_a_visible_notice(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    head = (tmp_path / "docs" / "architecture.md").read_text("utf-8").split("```mermaid")[0]
    assert "<!--" not in head
    for needed in (
        "Generated file. Do not edit by hand.",
        "scripts/architecture_graph.py",
        "pyproject.toml",
        "architecture_graph.py write",
    ):
        assert needed in head


def diagrams(root: Path) -> list[str]:
    """The Mermaid sources of docs/architecture.md, in order."""
    text = (root / "docs" / "architecture.md").read_text("utf-8")
    return [part.split("```")[0] for part in text.split("```mermaid")[1:]]


def edges_of(diagram: str) -> list[str]:
    return [line.strip() for line in diagram.splitlines() if " --> " in line]


def test_two_left_to_right_diagrams(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    framework, kinds = diagrams(tmp_path)
    assert framework.lstrip().startswith("flowchart LR")
    assert kinds.lstrip().startswith("flowchart LR")
    assert "subgraph" not in framework
    assert "subgraph components" in kinds


def test_diagrams_show_allowed_dependencies_sorted(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    framework, kinds = diagrams(tmp_path)
    assert edges_of(framework) == ["backends --> engine"]
    assert edges_of(kinds) == ["components_strategy --> engine"]
    assert 'components_slippage["slippage"]' in kinds
    assert 'engine["engine"]' in kinds


def test_universal_target_is_omitted_and_stated_once(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    text = (tmp_path / "docs" / "architecture.md").read_text("utf-8")
    assert text.count("Every package may import `kernel`") == 1
    assert text.index("Every package may import") < text.index("```mermaid")
    for diagram in diagrams(tmp_path):
        assert "kernel" not in diagram


def test_universal_targets_are_derived_from_the_contracts(tmp_path: Path) -> None:
    """kernel is drawn again once one package may not import it."""
    changed = PYPROJECT.replace(
        'forbidden_modules = ["windtunnel.backends", "windtunnel.components"]\n\n'
        '[[tool.importlinter.contracts]]\nname = "backends"',
        'forbidden_modules = ["windtunnel.backends", "windtunnel.components",'
        ' "windtunnel.kernel"]\n\n[[tool.importlinter.contracts]]\nname = "backends"',
    )
    assert changed != PYPROJECT
    make_project(tmp_path, changed)
    run("write", tmp_path)
    text = (tmp_path / "docs" / "architecture.md").read_text("utf-8")
    assert "Every package may import" not in text
    framework, _ = diagrams(tmp_path)
    assert "backends --> kernel" in edges_of(framework)


def test_output_is_deterministic(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    first = (tmp_path / "docs" / "architecture.md").read_text("utf-8")
    run("write", tmp_path)
    assert (tmp_path / "docs" / "architecture.md").read_text("utf-8") == first


def test_check_fails_without_the_file(tmp_path: Path) -> None:
    make_project(tmp_path)
    assert run("check", tmp_path) == 1


def test_check_fails_when_the_file_is_stale(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    changed = PYPROJECT.replace(
        'forbidden_modules = ["windtunnel.backends", "windtunnel.components"]\n\n'
        '[[tool.importlinter.contracts]]\nname = "backends"',
        'forbidden_modules = ["windtunnel.components"]\n\n'
        '[[tool.importlinter.contracts]]\nname = "backends"',
    )
    assert changed != PYPROJECT
    (tmp_path / "pyproject.toml").write_text(changed, "utf-8")
    assert run("check", tmp_path) == 1
    assert run("write", tmp_path) == 0
    assert run("check", tmp_path) == 0


def test_check_fails_when_the_file_was_edited_by_hand(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    doc = tmp_path / "docs" / "architecture.md"
    doc.write_text(doc.read_text("utf-8") + "\nextra\n", "utf-8")
    assert run("check", tmp_path) == 1


@pytest.mark.parametrize("mode", ["check", "write"])
def test_new_top_level_package_without_contracts_fails(
    tmp_path: Path, mode: str, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, packages=[*PACKAGES, "persistence"])
    assert run(mode, tmp_path) == 1
    assert "persistence" in capsys.readouterr().err
    assert not (tmp_path / "docs" / "architecture.md").exists()


def test_contract_naming_a_missing_package_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_project(tmp_path, packages=[p for p in PACKAGES if p != "engine"])
    assert run("check", tmp_path) == 1
    assert "engine" in capsys.readouterr().err


def test_new_component_kind_without_contract_fails(tmp_path: Path) -> None:
    make_project(tmp_path)
    kind = tmp_path / "src" / "windtunnel" / "components" / "borrow"
    kind.mkdir()
    (kind / "__init__.py").write_text('"""x."""\n', "utf-8")
    assert run("check", tmp_path) == 1


def test_package_only_in_forbidden_lists_needs_its_own_row(tmp_path: Path) -> None:
    pyproject = PYPROJECT.replace(
        'forbidden_modules = ["windtunnel.components"]\n\n[[tool.importlinter.contracts]]\n'
        'name = "components.strategy"',
        'forbidden_modules = ["windtunnel.components", "windtunnel.run"]\n\n'
        '[[tool.importlinter.contracts]]\nname = "components.strategy"',
    )
    assert pyproject != PYPROJECT
    make_project(tmp_path, pyproject, packages=[*PACKAGES, "run"])
    assert run("check", tmp_path) == 1


def test_contracts_outside_the_root_package_are_ignored(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    expected = (tmp_path / "docs" / "architecture.md").read_text("utf-8")
    make_project(
        tmp_path,
        PYPROJECT
        + '\n[[tool.importlinter.contracts]]\nname = "test components"\ntype = "forbidden"\n'
        'source_modules = ["tests.components"]\nforbidden_modules = ["pytest", "tests.*"]\n',
    )
    assert run("check", tmp_path) == 0
    assert (tmp_path / "docs" / "architecture.md").read_text("utf-8") == expected


def test_an_external_library_in_a_row_contract_is_ignored(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    expected = (tmp_path / "docs" / "architecture.md").read_text("utf-8")
    old = 'forbidden_modules = ["windtunnel.backends", "windtunnel.components"]\n'
    assert PYPROJECT.count(old) == 1
    pyproject = PYPROJECT.replace(
        old, 'forbidden_modules = ["windtunnel.backends", "windtunnel.components", "yfinance"]\n'
    )
    make_project(tmp_path, pyproject)
    assert run("check", tmp_path) == 0
    assert (tmp_path / "docs" / "architecture.md").read_text("utf-8") == expected


def test_a_contract_on_external_libraries_changes_nothing(tmp_path: Path) -> None:
    make_project(tmp_path)
    run("write", tmp_path)
    expected = (tmp_path / "docs" / "architecture.md").read_text("utf-8")
    make_project(
        tmp_path,
        PYPROJECT + '\n[[tool.importlinter.contracts]]\nname = "external"\ntype = "forbidden"\n'
        'source_modules = ["windtunnel.kernel", "windtunnel.engine"]\n'
        'forbidden_modules = ["yfinance", "exchange_calendars"]\n',
    )
    assert run("check", tmp_path) == 0
    assert (tmp_path / "docs" / "architecture.md").read_text("utf-8") == expected


def test_missing_contracts_fail(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_project(tmp_path, pyproject='[project]\nname = "x"\n')
    assert run("check", tmp_path) == 1
    assert "contracts" in capsys.readouterr().err


def test_real_repository_is_consistent() -> None:
    """The committed pyproject.toml, packages and docs/architecture.md agree."""
    assert ag.main(["check"]) == 0
