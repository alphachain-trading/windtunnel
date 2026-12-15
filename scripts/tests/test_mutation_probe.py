"""Tests for scripts/mutation_probe.py, driven through its entry point `main`.

Each test probes a tiny project in a temporary root: `calc.py` and its test file, in a git
repository with both files added.
"""

from __future__ import annotations

import locale
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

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
WIDE_MESSAGE = "m" * 300
TEST_WIDE = f"""\
from calc import add


def test_wide():
    assert add(2, 3) == 5, {WIDE_MESSAGE!r}
"""


def git(repo: Path, *args: str) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull}
    subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, check=True)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The probes must not depend on the environment the suite runs in."""
    # COLUMNS would mask a lost width pin; pytest's running_on_ci() (CI or BUILD_NUMBER non-empty)
    # disables trimming of the short summary, so on CI every probe line is whole whatever the width.
    # The caller's colour settings are dropped by the probe, so they cannot mask anything here;
    # `test_the_probed_tests_see_no_colour_or_plugin_variable_of_the_caller` pins the drop and the
    # ini test (`..._when_the_probed_project_asks_for_colour`) pins `--color=no`.
    for name in (
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "PYTHONPYCACHEPREFIX",
        "COLUMNS",
        "CI",
        "BUILD_NUMBER",
        "PY_COLORS",
        "NO_COLOR",
        "FORCE_COLOR",
        "PYTEST_ADDOPTS",
    ):
        monkeypatch.delenv(name, raising=False)
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "calc.py").write_text(CALC)
    (tmp_path / "test_calc.py").write_text(TEST_CALC)
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "calc.py", "test_calc.py")
    return tmp_path


def probe(root: Path, old: str, new: str, *targets: str, file: str = "calc.py") -> int:
    return mp.main([file, old, new, *(targets or ("test_calc.py",)), "--root", str(root)])


def checkout_state(root: Path) -> dict[str, tuple[bytes, int]]:
    """Every file of the checkout outside .git: content and modification time."""
    return {
        str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def test_a_caught_mutation_lists_each_failing_test(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert probe(root, "a + b", "a - b") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "mutation probe: calc.py: 'a + b' -> 'a - b'"
    assert out[1] == "pytest test_calc.py: caught"
    assert out[2].startswith("FAILED test_calc.py::test_add - assert ")
    assert out[3].startswith("1 failed, 1 passed in ")
    assert len(out) == 4


@pytest.mark.parametrize("callers_columns", [None, "40"])
def test_a_failing_tests_first_error_is_listed_whole_whatever_the_callers_width_is(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    callers_columns: str | None,
) -> None:
    if callers_columns is not None:
        monkeypatch.setenv("COLUMNS", callers_columns)
    (root / "test_wide.py").write_text(TEST_WIDE)
    git(root, "add", "test_wide.py")
    assert probe(root, "a + b", "a - b", "test_wide.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_wide.py: caught"
    assert out[2] == "FAILED test_wide.py::test_wide - AssertionError: " + WIDE_MESSAGE
    assert out[3].startswith("1 failed in ")
    assert len(out) == 4


def assert_calc_caught_without_colour(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Probe `a + b -> a - b`; the report is the plain one, without an escape sequence."""
    assert probe(root, "a + b", "a - b") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_calc.py: caught"
    assert out[2] == "FAILED test_calc.py::test_add - assert -1 == 5"
    assert out[3].startswith("1 failed, 1 passed in ")
    assert len(out) == 4


@pytest.mark.parametrize(
    ("name", "value"),
    [("PY_COLORS", "1"), ("FORCE_COLOR", "1"), ("PYTEST_ADDOPTS", "--color=yes")],
)
def test_a_caught_mutation_lists_its_failing_test_whatever_colour_the_caller_asks_for(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    monkeypatch.setenv(name, value)
    assert_calc_caught_without_colour(root, capsys)


def test_a_surviving_mutation_is_reported(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert probe(root, "a + b", "b + a") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_calc.py: survived (all passed)"
    assert out[2].startswith("2 passed in ")


def test_a_collection_error_is_caught_and_listed(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert probe(root, "return a + b", "return a +") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_calc.py: caught (run interrupted, e.g. a collection error)"
    assert "ERROR test_calc.py" in out


def test_a_missing_target_is_inconclusive(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert probe(root, "a + b", "a - b", "test_missing.py") == 2
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_missing.py: inconclusive (pytest exit 4)"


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
    before = checkout_state(root)
    assert probe(root, old, new) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(f"mutation probe not run: {reason}")
    assert checkout_state(root) == before


def test_a_file_that_does_not_exist_or_is_ignored_by_git_cannot_be_probed(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / ".gitignore").write_text("ignored.py\n")
    (root / "ignored.py").write_text("X = 1\n")
    assert probe(root, "X = 1", "X = 2", file="ignored.py") == 2
    assert capsys.readouterr().err.startswith(
        "mutation probe not run: ignored.py is not in the git file list"
    )
    assert probe(root, "a", "b", file="missing.py") == 2
    assert capsys.readouterr().err.startswith("mutation probe not run: no such file: missing.py")


def test_a_root_whose_files_are_all_ignored_is_refused_not_a_git_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / ".git" / "info" / "exclude").write_text("*\n")
    (tmp_path / "only.py").write_text("X = 1\n")
    assert probe(tmp_path, "X = 1", "X = 2", "only.py", file="only.py") == 2
    assert capsys.readouterr().err.startswith(
        "mutation probe not run: only.py is not in the git file list"
    )


def test_a_root_that_is_not_a_git_repository_cannot_be_probed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "calc.py").write_text(CALC)
    (tmp_path / "test_calc.py").write_text(TEST_CALC)
    assert probe(tmp_path, "a + b", "a - b") == 2
    assert capsys.readouterr().err.startswith("mutation probe not run: git ls-files failed in ")


def test_the_mutation_is_seen_by_the_run_and_never_by_the_checkout(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The probed test passes only if it runs the change (6, not 5) from a file other than
    # the checkout's calc.py, and the checkout's calc.py still holds the original meanwhile.
    checkout_calc = root / "calc.py"
    (root / "test_peek.py").write_text(
        f"from pathlib import Path\n\nimport calc\n\n\n"
        f"def test_peek():\n"
        f"    assert calc.add(2, 3) == 6\n"
        f"    assert Path({str(checkout_calc)!r}).read_text() == {CALC!r}\n"
        f"    assert Path(calc.__file__).resolve() != Path({str(checkout_calc)!r}).resolve()\n"
        f"    names = {{p.name for p in Path({str(root)!r}).iterdir()}}\n"
        f"    assert names == {{'.git', 'calc.py', 'test_calc.py', 'test_peek.py'}}, names\n"
    )
    assert probe(root, "a + b", "a * b", "test_peek.py") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_peek.py: survived (all passed)"


def test_a_probe_adds_nothing_to_and_changes_nothing_in_the_checkout(root: Path) -> None:
    before = checkout_state(root)
    assert probe(root, "a + b", "a * b") == 0  # test_calc imports calc: bytecode would appear
    assert checkout_state(root) == before


def test_the_checkout_state_check_sees_bytecode_and_a_changed_mtime(root: Path) -> None:
    """Positive control: the check of the "nothing changed" tests fails for an in-place run."""
    before = checkout_state(root)
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "test_calc.py"],
        cwd=root,
        check=True,
        capture_output=True,
    )
    in_place = checkout_state(root)
    assert any("__pycache__" in name for name in in_place.keys() - before.keys())
    os.utime(root / "calc.py", ns=(1, 1))
    assert checkout_state(root)["calc.py"] != before["calc.py"]


def test_a_user_git_configuration_cannot_break_the_copy(
    root: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path_factory.mktemp("home")
    (home / ".gitconfig").write_text("[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = false\n")
    monkeypatch.setenv("HOME", str(home))
    assert probe(root, "a + b", "a - b") == 0


def test_the_file_is_changed_byte_for_byte_line_endings_included(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "calc.py").write_bytes(b"def add(a, b):\r\n    return a + b\r\n")
    (root / "test_crlf.py").write_text(
        "from pathlib import Path\n\n\n"
        "def test_crlf():\n"
        "    assert Path('calc.py').read_bytes() == b'def add(a, b):\\r\\n    return a - b\\r\\n'\n"
    )
    assert probe(root, "a + b", "a - b", "test_crlf.py") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_crlf.py: survived (all passed)"


def test_the_file_is_changed_as_utf8_whatever_the_locale_encoding_is(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Text I/O without an explicit encoding is forced to Latin-1, as under a Latin-1 locale."""
    (root / "calc.py").write_bytes("def add(a, b):\n    return a + b  # \u2192 \u20ac\n".encode())
    (root / "test_utf8.py").write_bytes(
        b"from pathlib import Path\n\n\n"
        b"def test_utf8():\n"
        b"    expected = 'def add(a, b):\\n    return a - b  # \\u2192 \\u20ac\\n'.encode()\n"
        b"    assert Path('calc.py').read_bytes() == expected\n"
    )
    read_text, write_text = Path.read_text, Path.write_text

    def read_latin1(self: Path, encoding: str | None = None, *args: Any, **kwargs: Any) -> str:
        return read_text(self, encoding or "latin-1", *args, **kwargs)

    def write_latin1(
        self: Path, data: str, encoding: str | None = None, *args: Any, **kwargs: Any
    ) -> int:
        return write_text(self, data, encoding or "latin-1", *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_latin1)
    monkeypatch.setattr(Path, "write_text", write_latin1)
    assert probe(root, "a + b", "a - b", "test_utf8.py") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_utf8.py: survived (all passed)"


def probe_with_untracked_helper(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The probed test needs the untracked helper.py in the copy: a lost file gives "caught"."""
    (root / "helper.py").write_text("")
    (root / "test_helper.py").write_text(
        "from pathlib import Path\n\n\ndef test_helper():\n    assert Path('helper.py').exists()\n"
    )
    assert probe(root, "a + b", "b + a", "test_helper.py") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_helper.py: survived (all passed)"


def test_a_system_git_configuration_cannot_change_the_copy(
    root: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A git wrapper on PATH sets GIT_CONFIG_SYSTEM after the probe strips GIT_*."""
    tools = tmp_path_factory.mktemp("tools")
    (tools / "hooks").mkdir()
    hook = tools / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nrm -f helper.py\n")  # a succeeding hook that changes the copy
    hook.chmod(0o755)
    system = tools / "gitconfig"
    system.write_text(f"[core]\n\thooksPath = {tools / 'hooks'}\n")
    wrapper = tools / "git"
    real_git = shutil.which("git")
    wrapper.write_text(f'#!/bin/sh\nexport GIT_CONFIG_SYSTEM="{system}"\nexec "{real_git}" "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    probe_with_untracked_helper(root, capsys)


def test_the_default_user_ignore_file_cannot_change_the_copy(
    root: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    xdg = tmp_path_factory.mktemp("xdg")
    (xdg / "git").mkdir()
    (xdg / "git" / "ignore").write_text("helper.py\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    probe_with_untracked_helper(root, capsys)


def test_the_copy_holds_exactly_the_files_git_lists(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / ".gitignore").write_text("ignored.py\n")
    (root / "ignored.py").write_text("")
    (root / "untracked.py").write_text("")
    (root / "gone.py").write_text("")
    git(root, "add", "gone.py")
    (root / "gone.py").unlink()
    (root / "test_files.py").write_text(
        "from pathlib import Path\n\n\n"
        "def test_files():\n"
        "    found = {p.name for p in Path.cwd().iterdir() if p.is_file()}\n"
        "    assert found == {'.gitignore', 'calc.py', 'test_calc.py', 'untracked.py',"
        " 'test_files.py'}, found\n"
    )
    assert probe(root, "a + b", "b + a", "test_files.py") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_files.py: survived (all passed)"


def test_the_copys_src_comes_before_the_inherited_python_path_and_keeps_it(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The inherited path stands for the editable install: it leads to the checkout's src.
    (root / "src").mkdir()
    (root / "src" / "lib.py").write_text("VALUE = 1\n")
    git(root, "add", "src/lib.py")
    other = root.parent / f"{root.name}-other"
    other.mkdir()
    (other / "helper.py").write_text("")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(root / "src"), str(other)]))
    (root / "test_lib.py").write_text(
        "import lib\n\n\ndef test_value():\n    assert lib.VALUE == 1\n"
    )
    (root / "test_helper.py").write_text("import helper\n\n\ndef test_helper():\n    pass\n")
    assert (
        probe(root, "VALUE = 1", "VALUE = 2", "test_lib.py", "test_helper.py", file="src/lib.py")
        == 0
    )
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_lib.py test_helper.py: caught"
    assert out[2].startswith("FAILED test_lib.py::test_value - assert ")
    assert out[3].startswith("1 failed, 1 passed in ")


def test_the_probe_does_not_depend_on_git_variables_of_the_caller(
    root: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # As in a git hook: GIT_DIR and GIT_INDEX_FILE point elsewhere.
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    monkeypatch.setenv("GIT_DIR", str(elsewhere / "no-repository"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(elsewhere / "index"))
    assert probe(root, "a + b", "a - b") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_calc.py: caught"


def test_a_file_given_by_absolute_path_is_probed_in_the_copy_or_refused_outside_the_root(
    root: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    before = checkout_state(root)
    assert probe(root, "a + b", "a - b", file=str(root / "calc.py")) == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_calc.py: caught"
    assert checkout_state(root) == before
    outside = tmp_path_factory.mktemp("outside") / "other.py"
    outside.write_text("X = 1\n")
    assert probe(root, "X = 1", "X = 2", file=str(outside)) == 2
    assert capsys.readouterr().err.startswith(
        f"mutation probe not run: {outside} is outside the project root"
    )
    assert outside.read_text() == "X = 1\n"


def test_a_dot_dot_escape_is_refused_and_a_relative_root_is_resolved(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sibling = root.parent / "sibling"
    sibling.mkdir()
    (sibling / "other.py").write_text("X = 1\n")
    assert probe(root, "X = 1", "X = 2", file="../sibling/other.py") == 2
    assert capsys.readouterr().err.startswith(
        "mutation probe not run: ../sibling/other.py is outside the project root"
    )
    assert (sibling / "other.py").read_text() == "X = 1\n"
    monkeypatch.chdir(root.parent)
    before = checkout_state(root)
    argv = [str(root / "calc.py"), "a + b", "a - b", "test_calc.py", "--root", root.name]
    assert mp.main(argv) == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_calc.py: caught"
    assert checkout_state(root) == before


TEST_TWO = """\
from calc import add


def test_first():
    assert add(2, 3) == 5


def test_second():
    assert add(1, 1) == 2


def test_other():
    assert True
"""
TEST_TWO_WITH_FIXTURE = """\
from calc import add


def test_first(five):
    assert add(2, 3) == five


def test_second():
    assert add(1, 1) == 2


def test_other():
    assert True
"""
TWO_FAILURES = [
    "pytest test_two.py: caught",
    "FAILED test_two.py::test_first - assert -1 == 5",
    "FAILED test_two.py::test_second - assert 0 == 2",
]


def probe_two_failures(root: Path, capsys: pytest.CaptureFixture[str], test_file: str) -> None:
    """Probe a mutation two tests catch; the whole report lists both and the count."""
    (root / "test_two.py").write_text(test_file)
    git(root, "add", "test_two.py")
    assert probe(root, "a + b", "a - b", "test_two.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1:4] == TWO_FAILURES
    assert out[4].startswith("2 failed, 1 passed in ")
    assert len(out) == 5


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PYTEST_ADDOPTS", "--no-summary"),
        ("PYTEST_ADDOPTS", "-qq"),
        ("PYTEST_ADDOPTS", "-p no:terminal"),
        ("PYTEST_ADDOPTS", "-x"),
        ("PYTEST_ADDOPTS", "-k other"),
        ("PYTEST_PLUGINS", "keep_other"),
    ],
)
def test_a_caught_mutation_lists_every_failing_test_whatever_pytest_options_the_caller_sets(
    root: Path,
    tmp_path_factory: pytest.TempPathFactory,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    value: str,
) -> None:
    site = tmp_path_factory.mktemp("site")
    (site / "keep_other.py").write_text(
        "def pytest_collection_modifyitems(items):\n"
        "    items[:] = [item for item in items if item.name == 'test_other']\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(site))
    monkeypatch.setenv(name, value)
    probe_two_failures(root, capsys, TEST_TWO)


def test_a_plugin_installed_for_the_probed_project_is_loaded_whatever_the_caller_disables(
    root: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An installed pytest plugin (an entry point on the path) provides the fixture `five`."""
    site = tmp_path_factory.mktemp("site")
    dist = site / "probe_plugin-1.0.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: probe-plugin\nVersion: 1.0\n")
    (dist / "entry_points.txt").write_text("[pytest11]\nprobe_plugin = probe_plugin\n")
    (site / "probe_plugin.py").write_text(
        "import pytest\n\n\n@pytest.fixture\ndef five():\n    return 5\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(site))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    probe_two_failures(root, capsys, TEST_TWO_WITH_FIXTURE)


def test_a_test_module_shadowed_by_a_namesake_is_reported_whatever_the_caller_ignores(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two test files of the same name: pytest refuses the second, unless told to ignore it."""
    for name, body in (("a", "def test_a():\n    pass\n"), ("b", TEST_CALC)):
        (root / name).mkdir()
        (root / name / "test_same.py").write_text(body)
        git(root, "add", f"{name}/test_same.py")
    monkeypatch.setenv("PY_IGNORE_IMPORTMISMATCH", "1")
    assert probe(root, "a + b", "a - b", "a", "b") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest a b: caught (run interrupted, e.g. a collection error)"
    assert out[2] == "ERROR b/test_same.py"
    assert out[3].startswith("1 error in ")
    assert len(out) == 4


@pytest.mark.parametrize(
    ("name", "subdirectory"), [("TOX_ENV_DIR", ".tox/py"), ("PYTEST_DEBUG_TEMPROOT", "tmp")]
)
def test_pytest_writes_nothing_to_the_checkout_whatever_directory_the_caller_names(
    root: Path, monkeypatch: pytest.MonkeyPatch, name: str, subdirectory: str
) -> None:
    """TOX_ENV_DIR moves pytest's cache, PYTEST_DEBUG_TEMPROOT its temporary directories."""
    (root / "test_tmp.py").write_text(
        "def test_tmp(tmp_path):\n    (tmp_path / 'file').write_text('')\n"
    )
    git(root, "add", "test_tmp.py")
    (root / subdirectory).mkdir(parents=True)
    monkeypatch.setenv(name, str(root / subdirectory))
    before = checkout_state(root)
    assert probe(root, "a + b", "a - b", "test_calc.py", "test_tmp.py") == 0
    assert checkout_state(root) == before


CALLERS_VARIABLES = {
    "PY_COLORS": "1",
    "FORCE_COLOR": "1",
    "NO_COLOR": "1",
    "PYTEST_XDIST_AUTO_NUM_WORKERS": "2",  # stands for a plugin's own variable
}


# Positive control: the rest of the caller's environment is inherited, CI included.
KEPT_VARIABLES = {"PROBE_CALLERS_OWN": "kept", "CI": "true", "BUILD_NUMBER": "7"}


def test_the_probed_tests_see_no_colour_or_plugin_variable_of_the_caller(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in CALLERS_VARIABLES.items():
        monkeypatch.setenv(name, value)
    for name, value in KEPT_VARIABLES.items():
        monkeypatch.setenv(name, value)
    (root / "test_env.py").write_text(
        "import os\n\n\ndef test_env():\n"
        f"    seen = {set(CALLERS_VARIABLES)!r} & set(os.environ)\n"
        "    assert not seen, seen\n"
        f"    kept = {{n: os.environ.get(n) for n in {set(KEPT_VARIABLES)!r}}}\n"
        f"    assert kept == {KEPT_VARIABLES!r}, kept\n"
    )
    assert probe(root, "a + b", "b + a", "test_env.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_env.py: survived (all passed)"
    assert out[2].startswith("1 passed in ")
    assert len(out) == 3
    assert {n: os.environ[n] for n in CALLERS_VARIABLES} == CALLERS_VARIABLES


def test_a_caught_mutation_lists_its_failing_test_when_the_probed_project_asks_for_colour(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "pytest.ini").write_text("[pytest]\naddopts = --color=yes\n")
    git(root, "add", "pytest.ini")
    assert_calc_caught_without_colour(root, capsys)


# The ASCII source holds the escapes, so the probed test fails with a non-ASCII message.
TEST_NON_ASCII = """\
from calc import add


def test_u():
    assert add(2, 3) == 5, 'neg \\xe9\\u20ac'
"""
NON_ASCII_FAILURE = "FAILED test_u.py::test_u - AssertionError: neg \u00e9\u20ac"


@pytest.mark.parametrize("encoding", [None, "cp1252", "utf-16", "ascii", "latin-1"])
def test_a_non_ascii_failure_message_is_listed_whole_whatever_output_encoding_the_caller_sets(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    encoding: str | None,
) -> None:
    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    if encoding is not None:
        monkeypatch.setenv("PYTHONIOENCODING", encoding)
    (root / "test_u.py").write_text(TEST_NON_ASCII)
    git(root, "add", "test_u.py")
    assert probe(root, "a + b", "a - b", "test_u.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1:3] == ["pytest test_u.py: caught", NON_ASCII_FAILURE]
    assert out[3].startswith("1 failed in ")
    assert len(out) == 4


def test_a_non_ascii_failure_message_is_listed_whole_whatever_the_locale_encoding_is(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """subprocess decodes `text=True` output with the locale encoding (outside UTF-8 mode).

    In UTF-8 mode (the default from Python 3.15, PEP 686) a lost explicit decode is harmless.
    """
    monkeypatch.setattr(locale, "getencoding", lambda: "latin-1")
    (root / "test_u.py").write_text(TEST_NON_ASCII)
    git(root, "add", "test_u.py")
    assert probe(root, "a + b", "a - b", "test_u.py") == 0
    assert capsys.readouterr().out.splitlines()[2] == NON_ASCII_FAILURE


@pytest.mark.parametrize(
    ("encoding", "escaped"), [("ascii", "\\xe9\\u20ac"), ("latin-1", "\u00e9\\u20ac")]
)
def test_the_printed_report_escapes_what_the_callers_output_encoding_cannot_hold(
    root: Path, monkeypatch: pytest.MonkeyPatch, encoding: str, escaped: str
) -> None:
    """The script runs as a process: its own stdout encoding is the scenario."""
    (root / "calc.py").write_text("def add(a, b):\n    return a + b  # \u00e9\u20ac\n", "utf-8")
    (root / "test_u.py").write_text(TEST_NON_ASCII)
    git(root, "add", "calc.py", "test_u.py")
    monkeypatch.setenv("PYTHONIOENCODING", encoding)
    done = subprocess.run(
        [
            sys.executable,
            mp.__file__,
            "calc.py",
            "a + b  # \u00e9\u20ac",
            "a - b  # \u00e9\u20ac",
            "test_u.py",
            "--root",
            str(root),
        ],
        capture_output=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.decode(encoding).splitlines()
    assert lines[0] == f"mutation probe: calc.py: 'a + b  # {escaped}' -> 'a - b  # {escaped}'"
    assert lines[2] == f"FAILED test_u.py::test_u - AssertionError: neg {escaped}"


def test_a_warning_in_a_probed_test_does_not_decide_the_verdict_whatever_filters_the_caller_sets(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONWARNINGS", "error")
    (root / "test_w.py").write_text(
        "import warnings\n\n\ndef test_w():\n    warnings.warn('w', UserWarning)\n"
    )
    git(root, "add", "test_w.py")
    assert probe(root, "a + b", "b + a", "test_w.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_w.py: survived (all passed)"
    assert out[2].startswith("1 passed, 1 warning in ")
    assert len(out) == 3


@pytest.mark.parametrize("level", ["1", "2"])
def test_a_fault_only_a_bare_assert_catches_is_caught_whatever_optimisation_the_caller_sets(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    level: str,
) -> None:
    """`python -O` strips the bare assert of `calc.py`, which no test asserts on."""
    monkeypatch.setenv("PYTHONOPTIMIZE", level)
    (root / "calc.py").write_text(
        "def add(a, b):\n    total = a + b\n    assert total - b == a, 'inconsistent'\n"
        "    return total\n"
    )
    (root / "test_a.py").write_text("from calc import add\n\n\ndef test_a():\n    add(2, 3)\n")
    git(root, "add", "test_a.py")
    assert probe(root, "total = a + b", "total = a * b", "test_a.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1:3] == [
        "pytest test_a.py: caught",
        "FAILED test_a.py::test_a - AssertionError: inconsistent",
    ]
    assert out[3].startswith("1 failed in ")
    assert len(out) == 4


@pytest.mark.parametrize(
    ("name", "test_source"),
    [
        (
            "PYTHONDEVMODE",  # shows the ResourceWarning of the leaked file
            "import gc\n\n\ndef test_x(tmp_path):\n    path = tmp_path / 'f'\n"
            "    path.write_text('x', encoding='utf-8')\n    open(path, encoding='utf-8')\n"
            "    gc.collect()\n",
        ),
        (
            "PYTHONWARNDEFAULTENCODING",  # shows an EncodingWarning for each open without encoding
            "def test_x(tmp_path):\n    (tmp_path / 'f').write_text('x')\n"
            "    open(tmp_path / 'f').close()\n",
        ),
    ],
)
def test_the_count_line_holds_no_warning_the_caller_enables(
    root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    test_source: str,
) -> None:
    monkeypatch.setenv(name, "1")
    (root / "test_x.py").write_text(test_source)
    git(root, "add", "test_x.py")
    assert probe(root, "a + b", "b + a", "test_x.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_x.py: survived (all passed)"
    assert out[2].startswith("1 passed in ")
    assert len(out) == 3


INTERPRETER_VARIABLES = {
    "PYTHONWARNINGS": "error",
    "PYTHONOPTIMIZE": "2",
    "PYTHONDEVMODE": "1",
    "PYTHONWARNDEFAULTENCODING": "1",
}


def test_the_probed_tests_see_none_of_the_callers_warning_or_assert_variables(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in INTERPRETER_VARIABLES.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    (root / "test_env.py").write_text(
        "import os\nimport sys\n\n\ndef test_env():\n"
        f"    seen = {set(INTERPRETER_VARIABLES)!r} & set(os.environ)\n"
        "    assert not seen, seen\n"
        "    assert os.environ['PYTHONIOENCODING'] == 'utf-8'\n"
        "    flags = (sys.flags.optimize, sys.flags.dev_mode, sys.flags.warn_default_encoding,\n"
        "             sys.warnoptions)\n"
        "    assert flags == (0, False, 0, []), flags\n"
    )
    git(root, "add", "test_env.py")
    assert probe(root, "a + b", "b + a", "test_env.py") == 0
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "pytest test_env.py: survived (all passed)"
    assert out[2].startswith("1 passed in ")
    assert len(out) == 3
    assert {n: os.environ[n] for n in INTERPRETER_VARIABLES} == INTERPRETER_VARIABLES


def test_no_bytecode_is_written_into_a_cache_prefix_the_caller_names(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With PYTHONPYCACHEPREFIX the child would write the copy's bytecode under the prefix."""
    (root / "pycache").mkdir()
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(root / "pycache"))
    before = checkout_state(root)
    assert probe(root, "a + b", "a - b") == 0
    assert capsys.readouterr().out.splitlines()[1] == "pytest test_calc.py: caught"
    assert checkout_state(root) == before
