#!/usr/bin/env bash
# Acceptance for #63: a copy of a demo runs outside the repo with windtunnel installed
# normally (a non-editable wheel), and its stored provenance says so.
#
# Builds the wheel from the committed tree (git archive HEAD), so the checkout gets no
# build artefacts; installs it into a fresh venv; copies demos/first_run.py, the only
# demo that executes a run, into a temporary directory and runs it there; then checks
# its provenance.json. Usage: bash scripts/copied_demo_acceptance.sh
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python="${PYTHON:-python3}"
work="$(mktemp -d)"
# Snapshots are stored read-only (ADR 0002).
trap 'chmod -R u+w "$work"; rm -rf "$work"' EXIT

mkdir "$work/source" "$work/demo" "$work/data"
git -C "$repo" archive HEAD | tar -x -C "$work/source"
# The wheel is built with the fresh venv's pip: a uv-created venv has no pip, so
# "$python" may not have one (#32).
"$python" -m venv "$work/venv"
"$work/venv/bin/python" -m pip wheel --quiet --no-deps --wheel-dir "$work/dist" "$work/source"
"$work/venv/bin/python" -m pip install --quiet "$work"/dist/windtunnel-*.whl
cp "$repo/demos/first_run.py" "$work/demo/"

cd "$work/demo"
"$work/venv/bin/python" -c '
import sys, windtunnel
location = windtunnel.__file__
assert location.startswith(sys.prefix), f"windtunnel imported from {location}, not the venv"
'
WINDTUNNEL_DATA="$work/data" "$work/venv/bin/python" first_run.py

"$work/venv/bin/python" - "$work/data" <<'EOF'
import json
import sys
from pathlib import Path

(run_dir,) = (Path(sys.argv[1]) / "runs").iterdir()
provenance = json.loads((run_dir / "provenance.json").read_bytes())
manifest = json.loads((run_dir / "manifest.json").read_bytes())

distributions = {d["name"]: d for d in provenance["environment"]["distributions"]}
assert distributions["windtunnel"]["source"]["kind"] == "archive", distributions["windtunnel"]

# The copied demo is the only local code: as the script (__main__) and as the module
# Run loads its strategy from (first_run), both the same file.
local = {m["module"]: m["sha256"] for m in provenance["local_modules"]}
assert set(local) <= {"__main__", "first_run"} and "__main__" in local, sorted(local)
assert len(set(local.values())) == 1, local

reasons = {(r["kind"], r["subject"]) for r in provenance["not_reproducible"]}
assert ("not_in_repository", "__main__") in reasons, reasons
assert manifest["reproducible"] is False
print(f"acceptance passed: {run_dir.name}, local modules {sorted(local)}")
EOF
