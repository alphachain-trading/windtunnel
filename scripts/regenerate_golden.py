"""Create or regenerate the reference of a golden run (ADR 0007, Update policy).

Started by a human, from a clean tree, for one golden run named by its directory below
`tests/fixtures/golden/`; the other golden runs are not touched. `--initial` creates the
first reference and is allowed only when there is none; `--reason <n>` regenerates it for
one of the five reasons of ADR 0007:

1  a bump of the result, config or snapshot schema version
2  an intended behaviour change in a result-affecting component or step
3  a new artifact kind or an artifact kind's version bump
4  a change of the reference platform's environment
5  a referenced component is moved or renamed, or its parameters restated with the same behaviour

The script runs the golden run in a temporary data root, prints the comparison report
against the old reference and enforces the reason's expectation. Every check precedes the
first write, so a refusal changes nothing. The PR states the reason and contains the
report.

Exit codes: 0 the reference is written; 1 refused, or the run failed (traceback), nothing
is changed; 2 wrong usage.

Usage: python scripts/regenerate_golden.py <name> (--initial | --reason {1,2,3,4,5})
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import golden_run as gr
from golden_snapshot import SNAPSHOT_REQUESTS

from windtunnel.snapshot import build_snapshot
from windtunnel.snapshot.schema import SNAPSHOT_SCHEMA_VERSION

ROOT = Path(__file__).resolve().parent.parent
_SNAPSHOT_ID_LINE = re.compile(r'^snapshot_id = "[0-9a-f]{64}"$', re.MULTILINE)


class RefusedError(Exception):
    """The reference is not written."""


def check_clean(root: Path) -> None:
    """Refuse a dirty tree: changed or untracked files."""
    # A GIT_DIR of the caller (e.g. a git hook) must not redirect the call.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    status = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    if status:
        raise RefusedError(f"the tree is dirty:\n{status.rstrip()}")


def schema_versions(run_dir: Path, snapshots: Path) -> dict[str, int]:
    """The three schema versions behind a run result, read without the version checks of
    the readers."""
    manifest = gr.read_json(run_dir / "manifest.json")
    snapshot = gr.read_json(snapshots / manifest["snapshot_id"] / "manifest.json")
    return {
        "result_schema_version": manifest["result_schema_version"],
        "config_schema_version": gr.read_json(run_dir / "run_config.json")["config_schema_version"],
        "snapshot_schema_version": snapshot["snapshot_schema_version"],
    }


def check_expectation(
    reason: int,
    old: Path,
    new: Path,
    old_versions: dict[str, int],
    new_versions: dict[str, int],
    comparison: gr.Comparison,
) -> None:
    """Enforce the reason's expectation (ADR 0007, Update policy)."""
    if reason == 1 and old_versions == new_versions:
        raise RefusedError(f"reason 1 needs a schema version bump, all equal: {new_versions}")
    # Reasons 3 and 5 change only the artifacts, or the stored config and identity; a
    # silently moved reference platform would move the bit-exact mode with it (refs #305).
    if reason in (3, 5) and comparison.provenance:
        raise RefusedError(
            f"reason {reason} needs an unchanged environment; an environment change is "
            "reason 4, regenerated on its own:\n" + "\n".join(comparison.provenance)
        )
    if reason in (3, 5):
        fingerprints = [gr.read_json(d / "manifest.json")["fingerprint"] for d in (old, new)]
        if fingerprints[0] != fingerprints[1]:
            raise RefusedError(
                f"reason {reason} needs an unchanged fingerprint: {fingerprints[1]}, "
                f"reference {fingerprints[0]}"
            )
        found = gr.Differences()
        if reason == 5:
            kinds = list(gr.ARTIFACT_KEYS)
            gr.compare_artifacts(old, new, gr.ComparisonMode.BIT_EXACT, found)
        else:
            old_kinds, new_kinds = gr.artifact_versions(old), gr.artifact_versions(new)
            removed = sorted(set(old_kinds) - set(new_kinds))
            if removed:
                raise RefusedError(f"reason 3 refuses a removed artifact kind: {removed}")
            if old_kinds == new_kinds:
                raise RefusedError(
                    f"reason 3 needs a new artifact kind or a version bump, all equal: {new_kinds}"
                )
            # Reason 3 allows changed rows only in the kinds that are new or bumped.
            kinds = [k for k in gr.ARTIFACT_KEYS if old_kinds.get(k) == new_kinds[k]]
            gr.compare_artifact_rows(old, new, gr.ComparisonMode.BIT_EXACT, found, kinds)
        if found.found:
            raise RefusedError(
                f"reason {reason} needs unchanged artifacts {kinds}:\n"
                + "\n".join([*found.structure, *found.cells[: gr.MAX_CELLS]])
            )
    # Without a differing matched provenance field, a refactor that shifts a float within
    # the tolerance could pass as an environment change (refs #67).
    if reason == 4 and not comparison.provenance:
        raise RefusedError("reason 4 needs at least one differing matched provenance field")
    if reason == 4 and not comparison.passed:
        raise RefusedError("reason 4 needs a passing tolerance comparison")


def regenerate(root: Path, name: str, reason: int | None) -> None:
    """Run the golden run `name`, check it and replace its reference; `reason` None is the
    first reference."""
    files = gr.GoldenFiles(root, name)
    check_clean(root)
    if name not in SNAPSHOT_REQUESTS:
        raise RefusedError(f"scripts/golden_snapshot.py has no snapshot request {name!r}")
    exists = files.reference.exists()
    if reason is None and exists:
        raise RefusedError(f"{files.reference} exists; --initial is only for the first reference")
    if reason is not None and not exists:
        raise RefusedError(f"{files.reference} does not exist; create it with --initial")
    old_versions = schema_versions(files.reference, files.snapshots) if exists else {}

    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        run_config, snapshots = files.run_config, files.snapshots
        # Only a snapshot schema bump rebuilds the snapshot (D7 on #67); it is reason 1.
        rebuilt = reason is None or (
            old_versions["snapshot_schema_version"] != SNAPSHOT_SCHEMA_VERSION
        )
        if rebuilt and reason not in (None, 1):
            raise RefusedError(
                f"the snapshot schema version is {SNAPSHOT_SCHEMA_VERSION}, the reference's "
                f"{old_versions['snapshot_schema_version']}: this is reason 1, not {reason}"
            )
        if rebuilt:
            snapshots = work / "snapshots"
            snapshots.mkdir()
            snapshot_id = build_snapshot(snapshots, SNAPSHOT_REQUESTS[name])
            text, count = _SNAPSHOT_ID_LINE.subn(
                f'snapshot_id = "{snapshot_id}"', run_config.read_text("utf-8")
            )
            if count != 1:
                raise RefusedError(f"{run_config}: {count} snapshot_id lines, expected one")
            run_config = work / "run_config.toml"
            run_config.write_text(text, "utf-8")
        data_root = work / "data"
        data_root.mkdir()
        new = gr.execute(run_config, snapshots, data_root)

        provenance = gr.read_json(new / "provenance.json")
        if not provenance["reproducible"]:
            raise RefusedError(f"the run is not reproducible: {provenance['not_reproducible']}")
        kinds = gr.artifact_versions(new)
        if set(kinds) != set(gr.ARTIFACT_KEYS):
            raise RefusedError(
                f"artifact kinds differ: declared {sorted(gr.ARTIFACT_KEYS)}, "
                f"actual {sorted(kinds)}"
            )
        if reason is not None:
            comparison = gr.compare(name, files.reference, new, gr.ComparisonMode.TOLERANCE)
            print(f"reason {reason}")
            print(comparison.report())
            new_versions = schema_versions(new, snapshots)
            check_expectation(reason, files.reference, new, old_versions, new_versions, comparison)

        if rebuilt:
            if exists:
                old_id = gr.read_json(files.reference / "manifest.json")["snapshot_id"]
                shutil.rmtree(files.snapshots / old_id)
            gr.copy_files(snapshots / snapshot_id, files.snapshots / snapshot_id)
            files.run_config.write_text(text, "utf-8")
        if exists:
            shutil.rmtree(files.reference)
        gr.copy_files(new, files.reference)
        manifest = gr.read_json(files.reference / "manifest.json")
    print(f"reference written: {files.reference.relative_to(root)}")
    print(f"fingerprint {manifest['fingerprint']}, snapshot {manifest['snapshot_id']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("name", choices=gr.golden_names(ROOT), help="the golden run")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--initial", action="store_true", help="create the first reference")
    action.add_argument("--reason", type=int, choices=range(1, 6), help="reason of ADR 0007")
    args = parser.parse_args(argv)
    # The run config names tests.components by import path.
    sys.path.insert(0, str(ROOT))
    try:
        regenerate(ROOT, args.name, args.reason)
    except RefusedError as error:
        print(f"refused, nothing is changed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
