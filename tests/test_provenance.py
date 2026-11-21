"""Provenance, run ID and the reproducibility flag through Run (#63; ADR 0004).

Decision to make on #63, how tests create the states without touching the developer's
checkout: each test writes a throwaway local package under `tmp_path`, puts it on
`sys.path` and, where needed, makes it a temporary git repository; distributions are
`.dist-info` directories with a `direct_url.json` in a site directory under `tmp_path`,
seen by a Run in a subprocess because distributions are read once per process.

No test asserts that a whole run is reproducible: the developer's checkout (windtunnel
itself, `tests/`) is local code of every run here, so the overall flag depends on its
state. Tests assert the reasons that concern the throwaway package, and the flag where
it must be false whatever the checkout's state.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import types
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import LONG_AND_SHORT, SESSIONS, make_config
from windtunnel.kernel import JsonValue, RunConfig
from windtunnel.persistence import read_run_result
from windtunnel.run import CompletedRun, RunError, run, run_config_id

REPO_ROOT = Path(__file__).resolve().parents[1]

STRATEGY = """\
from tests.components.scripted_strategy import ScriptedStrategy


class Strategy(ScriptedStrategy):
    '''A local copy of the Scripted strategy; version {version}.'''
"""

LAZY_STRATEGY = """\
import importlib

from tests.components.scripted_strategy import ScriptedStrategy


class Strategy(ScriptedStrategy):
    '''Imports a local module on its first decision, after the run started.'''

    def decide(self, ctx):
        importlib.import_module(__package__ + ".lazy_helper")
        return super().decide(ctx)
"""


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    completed = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


@dataclasses.dataclass
class LocalPackage:
    """A throwaway package `<name>` in `root`, importable through `sys.path`."""

    root: Path
    name: str

    @property
    def directory(self) -> Path:
        return self.root / self.name

    def write(self, module: str, source: str) -> Path:
        path = self.directory / f"{module}.py"
        path.write_text(source, encoding="utf-8")
        return path

    @property
    def component(self) -> str:
        return f"{self.name}.strategy:Strategy"

    def reload_strategy(self) -> None:
        importlib.reload(sys.modules[f"{self.name}.strategy"])


@pytest.fixture
def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalPackage]:
    root = tmp_path / "code"
    pkg = LocalPackage(root, f"localpkg_{secrets.token_hex(4)}")
    pkg.directory.mkdir(parents=True)
    (pkg.directory / "__init__.py").write_text("", encoding="utf-8")
    pkg.write("strategy", STRATEGY.format(version=1))
    monkeypatch.syspath_prepend(str(root))
    importlib.invalidate_caches()
    yield pkg
    for name in [n for n in sys.modules if n == pkg.name or n.startswith(f"{pkg.name}.")]:
        del sys.modules[name]


def _config(snapshot_id: str, component: str) -> RunConfig:
    config = make_config(snapshot_id, LONG_AND_SHORT)
    entry = dataclasses.replace(config.strategies[0], component=component)
    return dataclasses.replace(config, strategies=(entry,))


def _data_root(tmp_path: Path, name: str) -> tuple[Path, str]:
    """A data root `tmp_path/name` holding the test's one snapshot.

    A snapshot build gets a creation nonce, so the snapshot is built once per test and
    copied into each data root: equal run configs need equal snapshot IDs.
    """
    store = tmp_path / "snapshot-source"
    if not store.exists():
        bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
        build_snapshot(store, SESSIONS, bars)
    (snapshot_dir,) = store.iterdir()
    data_root = tmp_path / name
    shutil.copytree(snapshot_dir, data_root / "snapshots" / snapshot_dir.name)
    return data_root, snapshot_dir.name


def _run(tmp_path: Path, name: str, component: str) -> tuple[CompletedRun, RunConfig]:
    data_root, snapshot_id = _data_root(tmp_path, name)
    config = _config(snapshot_id, component)
    return run(config, data_root=data_root, log_file=False), config


def _provenance(completed: CompletedRun) -> Any:
    # Stored JSON, read as untyped.
    return read_run_result(completed.run_dir).provenance


def _module(provenance: Any, name: str) -> Any:
    (found,) = [m for m in provenance["local_modules"] if m["module"] == name]
    return found


def _reasons(provenance: Any, pkg: LocalPackage) -> set[tuple[str, str]]:
    return {
        (r["kind"], r["subject"])
        for r in provenance["not_reproducible"]
        if r["subject"] == pkg.name or r["subject"].startswith(f"{pkg.name}.")
    }


def _sha256_json(value: JsonValue) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def test_equal_inputs_give_equal_run_ids(tmp_path: Path, package: LocalPackage) -> None:
    first, _ = _run(tmp_path, "first", package.component)
    second, _ = _run(tmp_path, "second", package.component)

    assert first.run_id == second.run_id
    stored = read_run_result(first.run_dir)
    provenance: Any = stored.provenance
    assert provenance == _provenance(second)
    # The run ID is recomputable from the stored run config ID and provenance.
    assert stored.run_id == _sha256_json(
        {
            "run_config_id": stored.run_config_id,
            "code_identity": provenance["code_identity"],
            "environment": provenance["environment"],
        }
    )
    pairs = [[m["module"], m["sha256"]] for m in provenance["local_modules"]]
    assert (
        provenance["code_identity"]
        == hashlib.sha256(json.dumps(pairs, separators=(",", ":")).encode()).hexdigest()
    )
    assert stored.reproducible == provenance["reproducible"]
    assert stored.reproducible == (provenance["not_reproducible"] == [])


def test_a_changed_local_file_gives_a_new_run_id_and_keeps_the_run_config_id(
    tmp_path: Path, package: LocalPackage
) -> None:
    before, config_before = _run(tmp_path, "before", package.component)
    path = package.write("strategy", STRATEGY.format(version=2))
    package.reload_strategy()
    after, config_after = _run(tmp_path, "after", package.component)

    assert after.run_id != before.run_id
    assert run_config_id(config_after) == run_config_id(config_before)
    module = f"{package.name}.strategy"
    assert _module(_provenance(after), module)["sha256"] == (
        hashlib.sha256(path.read_bytes()).hexdigest()
    )
    assert (
        _module(_provenance(before), module)["sha256"]
        != (_module(_provenance(after), module)["sha256"])
    )


def test_a_git_change_alone_keeps_the_run_id(tmp_path: Path, package: LocalPackage) -> None:
    _git(package.root, "init", "-q")
    (package.root / "README").write_text("unrelated\n", encoding="utf-8")
    _git(package.root, "add", "README")
    _git(package.root, "commit", "-q", "-m", "unrelated")

    untracked, _ = _run(tmp_path, "untracked", package.component)
    _git(package.root, "add", package.name)
    _git(package.root, "commit", "-q", "-m", "package")
    committed, _ = _run(tmp_path, "committed", package.component)

    assert committed.run_id == untracked.run_id
    assert _reasons(_provenance(untracked), package) == {
        ("untracked", package.name),
        ("untracked", f"{package.name}.strategy"),
    }
    assert read_run_result(untracked.run_dir).reproducible is False
    assert _reasons(_provenance(committed), package) == set()
    head = _git(package.root, "rev-parse", "HEAD")
    assert _module(_provenance(committed), f"{package.name}.strategy") == {
        "module": f"{package.name}.strategy",
        "sha256": hashlib.sha256((package.directory / "strategy.py").read_bytes()).hexdigest(),
        "commit": head,
        "path": f"{package.name}/strategy.py",
    }


def test_a_modified_file_is_changed(tmp_path: Path, package: LocalPackage) -> None:
    _git(package.root, "init", "-q")
    _git(package.root, "add", package.name)
    _git(package.root, "commit", "-q", "-m", "package")
    package.write("strategy", STRATEGY.format(version=2))

    completed, _ = _run(tmp_path, "data", package.component)

    assert _reasons(_provenance(completed), package) == {("changed", f"{package.name}.strategy")}
    assert read_run_result(completed.run_dir).reproducible is False


def test_a_file_committed_after_its_import_without_reload_is_changed(
    tmp_path: Path, package: LocalPackage
) -> None:
    """The commit must hold the loaded bytes, not the file on disk (decision A on #63)."""
    _git(package.root, "init", "-q")
    _git(package.root, "add", package.name)
    _git(package.root, "commit", "-q", "-m", "package")
    loaded, _ = _run(tmp_path, "loaded", package.component)
    package.write("strategy", STRATEGY.format(version=2))
    _git(package.root, "commit", "-q", "-am", "edited, not reloaded")

    completed, _ = _run(tmp_path, "data", package.component)

    assert completed.run_id == loaded.run_id
    assert _reasons(_provenance(loaded), package) == set()
    assert _reasons(_provenance(completed), package) == {("changed", f"{package.name}.strategy")}
    assert read_run_result(completed.run_dir).reproducible is False


def test_a_local_module_outside_a_repository_is_not_reproducible(
    tmp_path: Path, package: LocalPackage
) -> None:
    completed, _ = _run(tmp_path, "data", package.component)

    provenance = _provenance(completed)
    assert _reasons(provenance, package) == {
        ("not_in_repository", package.name),
        ("not_in_repository", f"{package.name}.strategy"),
    }
    assert _module(provenance, f"{package.name}.strategy")["commit"] is None
    assert _module(provenance, f"{package.name}.strategy")["path"] is None
    assert read_run_result(completed.run_dir).reproducible is False


def test_without_git_the_run_completes_and_is_not_reproducible(
    tmp_path: Path, package: LocalPackage, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(package.root, "init", "-q")
    _git(package.root, "add", package.name)
    _git(package.root, "commit", "-q", "-m", "package")
    no_tools = tmp_path / "no-tools"
    no_tools.mkdir()
    monkeypatch.setenv("PATH", str(no_tools))

    completed, _ = _run(tmp_path, "data", package.component)

    assert _reasons(_provenance(completed), package) == {
        ("git_unavailable", package.name),
        ("git_unavailable", f"{package.name}.strategy"),
    }
    assert read_run_result(completed.run_dir).reproducible is False


def test_a_local_module_loaded_during_the_run_fails_it_without_run_result(
    tmp_path: Path, package: LocalPackage
) -> None:
    package.write("strategy", LAZY_STRATEGY)
    package.write("lazy_helper", "")
    data_root, snapshot_id = _data_root(tmp_path, "data")

    with pytest.raises(RunError, match=rf"loaded during the run.*{package.name}\.lazy_helper"):
        run(_config(snapshot_id, package.component), data_root=data_root)

    assert not (data_root / "runs").exists() or list((data_root / "runs").iterdir()) == []
    (log,) = (data_root / "logs").iterdir()
    assert "loaded during the run" in log.read_text(encoding="utf-8")


def test_a_component_module_without_a_file_fails_before_the_run_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.components.scripted_strategy import ScriptedStrategy

    name = f"dynamic_{secrets.token_hex(4)}"
    module = types.ModuleType(name)
    module.Strategy = type("Strategy", (ScriptedStrategy,), {})  # type: ignore[attr-defined]  # a dynamic module
    monkeypatch.setitem(sys.modules, name, module)
    data_root, snapshot_id = _data_root(tmp_path, "data")

    with pytest.raises(RunError, match=rf"component module '{name}' has no file"):
        run(_config(snapshot_id, f"{name}:Strategy"), data_root=data_root)

    assert not (data_root / "logs").exists()
    assert not (data_root / "runs").exists()


def _dist_info(
    site_dir: Path, name: str, direct_url: Mapping[str, JsonValue], files: list[str]
) -> None:
    info = site_dir / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n", encoding="utf-8"
    )
    (info / "direct_url.json").write_text(json.dumps(direct_url), encoding="utf-8")
    record = [
        *files,
        f"{info.name}/METADATA",
        f"{info.name}/direct_url.json",
        f"{info.name}/RECORD",
    ]
    (info / "RECORD").write_text("".join(f"{f},,\n" for f in record), encoding="utf-8")


RUN_IN_SUBPROCESS = """\
import dataclasses
import sys
from pathlib import Path

import {rejected}
import {editable}

from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import LONG_AND_SHORT, SESSIONS, make_config
from windtunnel.run import run

data_root = Path(sys.argv[1])
bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars)
config = make_config(snapshot_id, LONG_AND_SHORT)
entry = dataclasses.replace(config.strategies[0], component="{accepted}.strategy:Strategy")
config = dataclasses.replace(config, strategies=(entry,))
print(run(config, data_root=data_root, log_file=False).run_dir)
"""


def test_install_sources_decide_local_code_environment_and_reproducibility(
    tmp_path: Path,
) -> None:
    suffix = secrets.token_hex(4)
    accepted, rejected, editable = (f"{kind}_{suffix}" for kind in ("acc", "rej", "edit"))
    site_dir = tmp_path / "site"
    editable_src = tmp_path / "editable-src"
    for directory, name, source in (
        (site_dir, accepted, STRATEGY.format(version=1)),
        (site_dir, rejected, ""),
        (editable_src, editable, ""),
    ):
        (directory / name).mkdir(parents=True)
        (directory / name / "__init__.py").write_text("", encoding="utf-8")
        if source:
            (directory / name / "strategy.py").write_text(source, encoding="utf-8")
    wheel = f"/somewhere/{accepted}-1.0-py3-none-any.whl"
    _dist_info(
        site_dir,
        accepted,
        {"url": f"file://{wheel}", "archive_info": {"hashes": {"sha256": "ab" * 32}}},
        [f"{accepted}/__init__.py", f"{accepted}/strategy.py"],
    )
    _dist_info(
        site_dir,
        rejected,
        {"url": f"file://{tmp_path}/{rejected}", "dir_info": {}},
        [f"{rejected}/__init__.py"],
    )
    _dist_info(
        site_dir,
        editable,
        {"url": f"file://{editable_src}", "dir_info": {"editable": True}},
        [],
    )
    script = tmp_path / "run_it.py"
    script.write_text(
        RUN_IN_SUBPROCESS.format(accepted=accepted, rejected=rejected, editable=editable),
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(site_dir), str(editable_src), str(REPO_ROOT)]),
    }

    completed = subprocess.run(
        [sys.executable, str(script), str(tmp_path / "data")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    stored = read_run_result(Path(completed.stdout.strip().splitlines()[-1]))
    provenance: Any = stored.provenance
    local = {m["module"] for m in provenance["local_modules"]}
    distributions = {d["name"]: d for d in provenance["environment"]["distributions"]}
    reasons = {(r["kind"], r["subject"]) for r in provenance["not_reproducible"]}
    # Accepted: in the environment, by file name only; its code is not local code.
    assert distributions[accepted.replace("_", "-")]["source"] == {
        "kind": "archive",
        "url": f"{accepted}-1.0-py3-none-any.whl",
        "vcs": None,
        "commit": None,
        "hash": "sha256=" + "ab" * 32,
    }
    assert {accepted, f"{accepted}.strategy"}.isdisjoint(local)
    # Rejected: its loaded code is local code and the run is not reproducible.
    assert rejected in local
    assert ("rejected_distribution", rejected.replace("_", "-")) in reasons
    assert rejected.replace("_", "-") not in distributions
    assert stored.reproducible is False
    # Editable: local code, neither an environment entry nor rejected.
    assert editable in local
    assert editable.replace("_", "-") not in distributions
    assert not any(subject == editable.replace("_", "-") for _, subject in reasons)
