"""Run one mutation probe: apply a single text change, run pytest, always restore the file.

The change replaces `old` by `new` in one file, given relative to the project root; `old`
must occur exactly once. pytest runs from the project root with
`-q --tb=line --show-capture=no -rfE`; the file is written back in `finally` and then
checked byte for byte against its content before the probe, so a failed write-back (e.g.
the file was made read-only) is reported, never silent. The printed block is ready for the
PR's Evidence section (.github/pull_request_template.md).

Verdicts: pytest exit 0 "survived (all passed)"; 1 "caught"; 2 "caught (run interrupted,
e.g. a collection error)"; any other exit "inconclusive (pytest exit N)", e.g. a target
that does not exist.

Exit codes: 0 the probe ran to a verdict of caught or survived and the file is restored;
1 the file is not byte-identical after the write-back; 2 nothing to run (no such file, `old`
not exactly once, `old` equal to `new`) or an inconclusive pytest run.

Usage: python scripts/mutation_probe.py <file> <old> <new> <pytest target>...
                                         [--root <project root>]
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PYTEST_ARGS = ("-q", "--tb=line", "--show-capture=no", "-rfE")
# pytest cuts summary lines at the terminal width; a wide one keeps each first error whole.
COLUMNS = "1000"
VERDICTS = {
    0: "survived (all passed)",
    1: "caught",
    2: "caught (run interrupted, e.g. a collection error)",
}


class ProbeError(Exception):
    """The probe cannot run; the file was not changed."""


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """pytest's exit code, the report lines (each FAILED or ERROR line, then pytest's
    final count line), whether the file is byte-identical afterwards, and the error of a
    failed write-back."""

    pytest_exit: int
    report: list[str]
    restored: bool
    restore_error: OSError | None


def mutated(text: str, old: str, new: str) -> str:
    """`text` with its single occurrence of `old` replaced by `new`."""
    if old == new:
        raise ProbeError("old and new are equal; the probe would change nothing")
    count = text.count(old)
    if count != 1:
        raise ProbeError(f"old occurs {count} times, expected exactly once")
    return text.replace(old, new)


def run_probe(root: Path, file: str, old: str, new: str, targets: list[str]) -> ProbeResult:
    """Apply the change, run pytest on `targets` and write the file back."""
    path = root / file
    if not path.is_file():
        raise ProbeError(f"no such file: {file}")
    original = path.read_bytes()
    changed = mutated(original.decode(), old, new).encode()
    restore_error: OSError | None = None
    try:
        path.write_bytes(changed)
        result = subprocess.run(
            [sys.executable, "-m", "pytest", *PYTEST_ARGS, *targets],
            cwd=root,
            env={**os.environ, "COLUMNS": COLUMNS},
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        try:
            path.write_bytes(original)
        except OSError as exc:
            restore_error = exc
    lines = result.stdout.splitlines()
    report = [line for line in lines if line.startswith(("FAILED ", "ERROR "))]
    report += [line for line in lines if line.strip()][-1:]
    return ProbeResult(result.returncode, report, path.read_bytes() == original, restore_error)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("file", help="the file to change, relative to the project root")
    parser.add_argument("old", help="the exact text to replace; must occur exactly once")
    parser.add_argument("new", help="the replacement text")
    parser.add_argument("targets", nargs="+", help="pytest targets, e.g. tests/test_x.py")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="project root (default: the repository containing this script)",
    )
    args = parser.parse_args(argv)
    try:
        probe = run_probe(args.root, args.file, args.old, args.new, args.targets)
    except ProbeError as exc:
        print(f"mutation probe not run: {exc}", file=sys.stderr)
        return 2
    verdict = VERDICTS.get(probe.pytest_exit, f"inconclusive (pytest exit {probe.pytest_exit})")
    print(f"mutation probe: {args.file}: {args.old!r} -> {args.new!r}")
    print(f"pytest {' '.join(args.targets)}: {verdict}")
    print(*probe.report, sep="\n")
    if not probe.restored:
        print(
            f"NOT RESTORED: {args.file} differs from its content before the probe"
            f" (write-back error: {probe.restore_error})",
            file=sys.stderr,
        )
        return 1
    print(f"restored: {args.file} (byte-identical)")
    return 0 if probe.pytest_exit in VERDICTS else 2


if __name__ == "__main__":
    sys.exit(main())
