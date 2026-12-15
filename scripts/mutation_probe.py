"""Run one mutation probe: apply a single text change to a copy of the tree, run pytest there.

The change replaces `old` by `new` in one file inside the project root (an absolute path is
accepted, one outside the root is refused); `old` must occur exactly once. The project root
must be a git repository. The probe never writes to it: it copies the working tree to a
temporary directory, changes the file there and runs pytest from that copy with
`-q --tb=line --show-capture=no -rfE --color=no`. So the change is seen by nothing else
running in the checkout, and no bytecode compiled from it is left behind.

pytest runs in the caller's environment without the caller's pytest settings, following
pytest's own `Pytester`, which discards `PYTEST_ADDOPTS` and `TOX_ENV_DIR`: every `PYTEST_*`
variable (`PYTEST_ADDOPTS`, `PYTEST_PLUGINS`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD`,
`PYTEST_DEBUG_TEMPROOT`, a plugin's own), `PY_COLORS`, `FORCE_COLOR`, `NO_COLOR`,
`PY_IGNORE_IMPORTMISMATCH` and `TOX_ENV_DIR` are left out, so they can neither change the
printed report nor make pytest write into a directory the caller names, such as the checkout.
`CI` and `BUILD_NUMBER` stay; under them pytest does not cut a first error line longer than
`COLUMNS`. Of the interpreter's variables, those that set the probed suite's warning and assert
behaviour, `PYTHONWARNINGS`, `PYTHONDEVMODE`, `PYTHONWARNDEFAULTENCODING` and `PYTHONOPTIMIZE`,
are left out too, so the probed project's own pytest configuration is their only source;
`PYTHONPYCACHEPREFIX` is left out so that no bytecode of the changed file is written into a
directory the caller names. `PYTHONIOENCODING` is pinned to UTF-8 and pytest's output is read as
UTF-8, so pytest's report reaches the probe unchanged whatever output encoding the caller sets;
the probe prints it in the caller's encoding and escapes (`\\u20ac`) what that encoding cannot
hold.

The copy holds the files `git ls-files --cached --others --exclude-standard` lists
(tracked and untracked, not ignored) that exist in the working tree, so `.gitignore` and the
root's `.git/info/exclude` are the only lists of exclusions. It is a git repository of its
own with one commit, made before the change, with the system and the user's git
configuration and ignore file out; windtunnel's provenance needs a repository.
`<copy>/src` is put first on `PYTHONPATH`, ahead of an inherited value; otherwise the
editable install would load the checkout's `src` and every probe of it would survive.

Known gap: the subprocess test
`test_install_sources_decide_local_code_environment_and_reproducibility` in
tests/test_provenance.py sets its own `PYTHONPATH` and so loads the checkout's `src`, not the
copy's: a change that only that test can catch survives
(https://github.com/alphachain-trading/windtunnel/issues/258).

The printed block is ready for the PR's Evidence section (.github/pull_request_template.md).

Verdicts: pytest exit 0 "survived (all passed)"; 1 "caught"; 2 "caught (run interrupted,
e.g. a collection error)"; any other exit "inconclusive (pytest exit N)", e.g. a target
that does not exist.

Exit codes: 0 the probe ran to a verdict of caught or survived; 2 nothing to run (no such
file, outside the root or ignored by git; a git command failed, e.g. the root is not a git
repository; `old` not exactly once; `old` equal to `new`) or an inconclusive pytest run.

Usage: python scripts/mutation_probe.py <file> <old> <new> <pytest target>...
                                         [--root <project root>]
"""

from __future__ import annotations

import argparse
import io
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

# --color=no: a colour asked for by the probed project (an ini `addopts = --color=yes`) would put
# an escape sequence before each FAILED or ERROR line, and the filter would drop it.
PYTEST_ARGS = ("-q", "--tb=line", "--show-capture=no", "-rfE", "--color=no")
# pytest cuts summary lines at the terminal width; a wide one keeps each first error whole.
COLUMNS = "1000"
# The caller's pytest settings that do not start with PYTEST_, left out of pytest's environment.
# The colour variables are dropped although --color=no decides the colour: the probed tests then
# do not see them either (pytest's Pytester pins PY_COLORS=0 for its inner runs).
EXTRA_PYTEST_SETTINGS = frozenset(
    {"PY_COLORS", "FORCE_COLOR", "NO_COLOR", "PY_IGNORE_IMPORTMISMATCH", "TOX_ENV_DIR"}
)
# The encoding of pytest's output: pinned as PYTHONIOENCODING for the child, used to decode it.
ENCODING = "utf-8"
# The caller's interpreter variables that set the probed suite's warning and assert behaviour,
# and PYTHONPYCACHEPREFIX, which would make the run write bytecode into a directory the caller
# names.
INTERPRETER_SETTINGS = frozenset(
    {
        "PYTHONWARNINGS",
        "PYTHONOPTIMIZE",
        "PYTHONDEVMODE",
        "PYTHONWARNDEFAULTENCODING",
        "PYTHONPYCACHEPREFIX",
    }
)
VERDICTS = {
    0: "survived (all passed)",
    1: "caught",
    2: "caught (run interrupted, e.g. a collection error)",
}


class ProbeError(Exception):
    """The probe cannot run; nothing was run."""


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """pytest's exit code and the report lines (each FAILED or ERROR line, then pytest's
    final count line)."""

    pytest_exit: int
    report: list[str]


def mutated(text: str, old: str, new: str) -> str:
    """`text` with its single occurrence of `old` replaced by `new`."""
    if old == new:
        raise ProbeError("old and new are equal; the probe would change nothing")
    count = text.count(old)
    if count != 1:
        raise ProbeError(f"old occurs {count} times, expected exactly once")
    return text.replace(old, new)


def git(repo: Path, *args: str) -> str:
    """Run git in `repo` without the caller's GIT_* variables or any user or system config."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    # The default ignore file ($XDG_CONFIG_HOME/git/ignore) is not config; pointing
    # core.excludesFile at an empty file (os.devnull) keeps it out of the listing.
    config = [
        "-c", "core.excludesFile=" + os.devnull,
        "-c", "user.name=probe",
        "-c", "user.email=probe@example.invalid",
    ]  # fmt: skip
    done = subprocess.run(
        ["git", *config, *args], cwd=repo, env=env, capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise ProbeError(f"git {args[0]} failed in {repo}: {done.stderr.strip()}")
    return done.stdout


def copy_tree(root: Path, copy: Path) -> None:
    """Copy the files git lists for the working tree of `root` to `copy`, and commit them."""
    listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for name in sorted(set(listed.split("\0")) - {""}):
        source = root / name
        if source.is_file():  # a tracked file deleted in the working tree is still listed
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy / name)
    git(copy, "init", "-q")
    git(copy, "add", "-A")
    git(copy, "commit", "-q", "--allow-empty", "-m", "probe")


def pytest_environment(python_path: str) -> dict[str, str]:
    """The caller's environment without its pytest settings and the interpreter's warning, assert
    and bytecode-prefix settings; width, import path and output encoding pinned."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("PYTEST_")
        and k not in EXTRA_PYTEST_SETTINGS
        and k not in INTERPRETER_SETTINGS
    }
    return env | {"COLUMNS": COLUMNS, "PYTHONPATH": python_path, "PYTHONIOENCODING": ENCODING}


def run_probe(root: Path, file: str, old: str, new: str, targets: list[str]) -> ProbeResult:
    """Change `file` in a copy of `root` and run pytest on `targets` there."""
    path = root / file
    if not path.is_file():
        raise ProbeError(f"no such file: {file}")
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        raise ProbeError(f"{file} is outside the project root") from None
    changed = mutated(path.read_bytes().decode(), old, new)
    with tempfile.TemporaryDirectory(prefix="mutation-probe-") as tmp:
        copy = Path(tmp)
        copy_tree(root, copy)
        if not (copy / relative).is_file():
            raise ProbeError(f"{file} is not in the git file list (ignored by git?)")
        (copy / relative).write_bytes(changed.encode())
        inherited = os.environ.get("PYTHONPATH")
        python_path = os.pathsep.join([str(copy / "src"), *([inherited] if inherited else [])])
        result = subprocess.run(
            [sys.executable, "-m", "pytest", *PYTEST_ARGS, *targets],
            cwd=copy,
            env=pytest_environment(python_path),
            capture_output=True,
            encoding=ENCODING,
            check=False,
        )
    lines = result.stdout.splitlines()
    report = [line for line in lines if line.startswith(("FAILED ", "ERROR "))]
    report += [line for line in lines if line.strip()][-1:]
    return ProbeResult(result.returncode, report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "file", help="the file to change, inside the project root (relative to it, or absolute)"
    )
    parser.add_argument("old", help="the exact text to replace; must occur exactly once")
    parser.add_argument("new", help="the replacement text")
    parser.add_argument("targets", nargs="+", help="pytest targets, e.g. tests/test_x.py")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="project root, a git repository (default: the repository containing this script)",
    )
    args = parser.parse_args(argv)
    cast(io.TextIOWrapper, sys.stdout).reconfigure(errors="backslashreplace")
    try:
        probe = run_probe(args.root, args.file, args.old, args.new, args.targets)
    except ProbeError as exc:
        print(f"mutation probe not run: {exc}", file=sys.stderr)
        return 2
    verdict = VERDICTS.get(probe.pytest_exit, f"inconclusive (pytest exit {probe.pytest_exit})")
    print(f"mutation probe: {args.file}: {args.old!r} -> {args.new!r}")
    print(f"pytest {' '.join(args.targets)}: {verdict}")
    print(*probe.report, sep="\n")
    return 0 if probe.pytest_exit in VERDICTS else 2


if __name__ == "__main__":
    sys.exit(main())
