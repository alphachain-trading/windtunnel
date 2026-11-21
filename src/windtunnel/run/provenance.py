"""Recording provenance: code identity, environment and retrieval metadata (ADR 0004).

Decisions on #63:

- A module in `sys.modules` is classified by the path of its file, in this order: a file
  of a distribution with a rejected install source is local (its `RECORD` is the only
  one read); a file under the directory of a distribution from an accepted source is
  that distribution's; a file under the standard library (and not under a site
  directory) is standard library; everything else is local. Modules without a file
  (built-in, frozen without a file, namespace packages) are skipped.
- An editable install is local code, not a distribution (Q2).
- Distributions, the Python build and the platform are read once per process (C); the
  classification and file hash of a module are cached per module and recomputed when
  the module is replaced or reloaded (its `__spec__` changes).
- Git is retrieval metadata only: per repository holding local code, its commit and, per
  loaded file, whether the loaded bytes are byte-identical to the committed blob,
  compared by git blob ID (A). Git state is never cached. Run works without git.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import site
import subprocess
import sys
import sysconfig
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib import metadata
from pathlib import Path
from types import ModuleType
from typing import Final
from urllib.parse import unquote, urlsplit, urlunsplit

from windtunnel.kernel import (
    Distribution,
    Environment,
    InstallSource,
    JsonValue,
    LocalModule,
    NotReproducibleReason,
    Platform,
    Provenance,
    PythonBuild,
    ReasonKind,
    SourceKind,
)
from windtunnel.run.errors import RunError

_CPUINFO: Final = Path("/proc/cpuinfo")


@dataclass(frozen=True, slots=True)
class _LocalFile:
    """A local module's file: its resolved path and the hashes of its loaded bytes."""

    path: Path
    sha256: str
    blob_sha1: str
    blob_sha256: str


@dataclass(frozen=True, slots=True)
class _Distributions:
    accepted: tuple[Distribution, ...]
    accepted_roots: tuple[Path, ...]
    rejected: tuple[Distribution, ...]
    rejected_files: frozenset[Path]


# Per module name: the object the entry was computed for (its `__spec__`, or the module
# itself without one) and the local file, or None if the module is not local code. The
# key object is held, so its identity cannot be reused while the entry exists.
_module_cache: dict[str, tuple[object, _LocalFile | None]] = {}


def _normalized_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _resolved(path: str | Path) -> Path:
    return Path(path).resolve()


@cache
def _site_dirs() -> tuple[Path, ...]:
    dirs = [*site.getsitepackages(), site.getusersitepackages()]
    paths = sysconfig.get_paths()
    dirs += [paths["purelib"], paths["platlib"]]
    return tuple(sorted({_resolved(d) for d in dirs}))


@cache
def _stdlib_dirs() -> tuple[Path, ...]:
    paths = sysconfig.get_paths()
    return tuple(sorted({_resolved(paths["stdlib"]), _resolved(paths["platstdlib"])}))


def _under(path: Path, roots: Iterable[Path]) -> bool:
    return any(path.is_relative_to(root) for root in roots)


def _public_url(url: str | None) -> str | None:
    """A `file://` URL by its file name only (Q4); other URLs without user info."""
    if url is None:
        return None
    parts = urlsplit(url)
    if parts.scheme == "file":
        return unquote(parts.path.rstrip("/").rsplit("/", 1)[-1])
    netloc = parts.netloc.rpartition("@")[2]
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _archive_hash(info: Mapping[str, JsonValue]) -> str | None:
    hashes = info.get("hashes")
    if isinstance(hashes, dict) and hashes:
        algorithm = "sha256" if "sha256" in hashes else sorted(hashes)[0]
        return f"{algorithm}={hashes[algorithm]}"
    legacy = info.get("hash")
    return legacy if isinstance(legacy, str) and legacy else None


def _install_source(direct_url: str | None) -> tuple[InstallSource, bool] | None:
    """The install source and whether it is accepted; None for an editable install."""
    if direct_url is None:
        return InstallSource(SourceKind.INDEX, None, None, None, None), True
    try:
        data = json.loads(direct_url)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return InstallSource(SourceKind.UNKNOWN, None, None, None, None), False
    raw_url = data.get("url")
    url = _public_url(raw_url if isinstance(raw_url, str) else None)
    vcs_info, archive_info, dir_info = (
        data.get(k) for k in ("vcs_info", "archive_info", "dir_info")
    )
    if isinstance(vcs_info, dict):
        commit = vcs_info.get("commit_id")
        vcs = vcs_info.get("vcs")
        commit = commit if isinstance(commit, str) and commit else None
        source = InstallSource(
            SourceKind.VCS, url, vcs if isinstance(vcs, str) else None, commit, None
        )
        return source, commit is not None
    if isinstance(archive_info, dict):
        archive_hash = _archive_hash(archive_info)
        return InstallSource(SourceKind.ARCHIVE, url, None, None, archive_hash), (
            archive_hash is not None
        )
    if isinstance(dir_info, dict):
        if dir_info.get("editable") is True:
            return None
        return InstallSource(SourceKind.DIRECTORY, url, None, None, None), False
    return InstallSource(SourceKind.UNKNOWN, url, None, None, None), False


@cache
def _distributions() -> _Distributions:
    """Every distribution on `sys.path`, read once per process (decision C on #63).

    The first distribution of a name on `sys.path` wins, as for imports. A `.dist-info`
    counts anywhere on `sys.path`; an `.egg-info` only directly in a site directory, so
    a development `src/<name>.egg-info` does not make `src/` a distribution directory.
    """
    site_dirs = set(_site_dirs())
    seen: set[str] = set()
    accepted: list[Distribution] = []
    roots: set[Path] = set()
    rejected: list[Distribution] = []
    rejected_files: set[Path] = set()
    for dist in metadata.distributions():
        # A PathDistribution keeps its metadata directory only in `_path`.
        meta_dir = getattr(dist, "_path", None)
        if not isinstance(meta_dir, Path):
            continue
        parent = _resolved(meta_dir.parent)
        if meta_dir.suffix == ".egg-info":
            if parent not in site_dirs:
                continue
        elif meta_dir.suffix != ".dist-info":
            continue
        name = _normalized_name(dist.metadata["Name"] or meta_dir.stem.split("-")[0])
        if name in seen:
            continue
        seen.add(name)
        found = _install_source(dist.read_text("direct_url.json"))
        if found is None:
            continue
        source, is_accepted = found
        distribution = Distribution(name, dist.version, source)
        if is_accepted:
            accepted.append(distribution)
            roots.add(parent)
        else:
            rejected.append(distribution)
            rejected_files.update(_resolved(str(dist.locate_file(f))) for f in dist.files or ())
    return _Distributions(
        accepted=tuple(sorted(accepted, key=lambda d: d.name)),
        accepted_roots=tuple(sorted(roots)),
        rejected=tuple(sorted(rejected, key=lambda d: d.name)),
        rejected_files=frozenset(rejected_files),
    )


def _cpu_model() -> str:
    if sys.platform == "darwin":
        try:
            completed = subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                capture_output=True,
                text=True,
                check=True,
            )
        except (OSError, subprocess.CalledProcessError):
            return platform.processor()
        return completed.stdout.strip()
    try:
        cpuinfo = _CPUINFO.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return platform.processor()
    fields: dict[str, str] = {}
    for line in cpuinfo.splitlines():
        key, _, value = line.partition(":")
        fields.setdefault(key.strip(), value.strip())
    if fields.get("model name"):
        return fields["model name"]
    # ARM Linux has no model name; implementer and part identify the core.
    arm = [f"{k} {fields[k]}" for k in ("CPU implementer", "CPU part") if fields.get(k)]
    return ", ".join(arm) or platform.processor()


@cache
def _platform() -> Platform:
    system = platform.system()
    if system == "Darwin":
        os_release = platform.mac_ver()[0]
    elif system == "Windows":
        os_release = platform.version()
    else:
        os_release = ""
    return Platform(
        os=system,
        os_release=os_release,
        libc=" ".join(platform.libc_ver()).strip(),
        machine=platform.machine(),
        cpu_model=_cpu_model(),
    )


@cache
def _python_build() -> PythonBuild:
    return PythonBuild(
        implementation=platform.python_implementation(),
        version=platform.python_version(),
        build=platform.python_build(),
        compiler=platform.python_compiler(),
        abiflags=getattr(sys, "abiflags", ""),
    )


def _module_file(module: ModuleType) -> str | None:
    file = getattr(module, "__dict__", {}).get("__file__")
    if not isinstance(file, str) or not file:
        return None
    # A pseudo file name such as `<stdin>` (`python -`) names no file: like `python -c`.
    return None if file.startswith("<") and file.endswith(">") else file


def _read_bytes(module: ModuleType, file: str) -> bytes:
    loader = getattr(module, "__dict__", {}).get("__loader__")
    get_data = getattr(loader, "get_data", None)
    try:
        # zipimport and other loaders read through get_data; plain files equally.
        data = get_data(file) if callable(get_data) else Path(file).read_bytes()
    except OSError as error:
        raise RunError(
            f"cannot record provenance: cannot read {module.__name__!r} ({file}): {error}"
        ) from error
    if not isinstance(data, bytes):
        raise RunError(f"cannot record provenance: {module.__name__!r} returned no bytes")
    return data


def _git_blob(data: bytes, algorithm: str) -> str:
    return hashlib.new(algorithm, b"blob %d\0" % len(data) + data).hexdigest()


def _local_file(module: ModuleType, distributions: _Distributions) -> _LocalFile | None:
    file = _module_file(module)
    if file is None:
        return None
    path = _resolved(file)
    if path not in distributions.rejected_files:
        if _under(path, distributions.accepted_roots):
            return None
        if _under(path, _stdlib_dirs()) and not _under(path, _site_dirs()):
            return None
    data = _read_bytes(module, file)
    return _LocalFile(
        path=path,
        sha256=hashlib.sha256(data).hexdigest(),
        blob_sha1=_git_blob(data, "sha1"),
        blob_sha256=_git_blob(data, "sha256"),
    )


def _classified(name: str, module: ModuleType, distributions: _Distributions) -> _LocalFile | None:
    key = getattr(module, "__dict__", {}).get("__spec__") or module
    cached = _module_cache.get(name)
    if cached is not None and cached[0] is key:
        return cached[1]
    local = _local_file(module, distributions)
    _module_cache[name] = (key, local)
    return local


def _local_files(names: Iterable[str]) -> dict[str, _LocalFile]:
    distributions = _distributions()
    local: dict[str, _LocalFile] = {}
    for name in names:
        module = sys.modules.get(name)
        if not isinstance(module, ModuleType):
            continue
        found = _classified(name, module, distributions)
        if found is not None:
            local[name] = found
    return local


def _check_components_have_files(component_modules: Iterable[str]) -> None:
    for name in sorted(set(component_modules)):
        module = sys.modules.get(name)
        if module is None or name in sys.builtin_module_names:
            continue
        if _module_file(module) is None:
            raise RunError(
                f"cannot record provenance: component module {name!r} has no file, "
                "so its code cannot be identified"
            )


def _git_env() -> dict[str, str]:
    # A GIT_DIR or GIT_INDEX_FILE of the caller (e.g. inside a git hook) must not
    # redirect the calls to another repository.
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--no-optional-locks", "--literal-pathspecs", "-c", "core.quotepath=off", *args],
        cwd=root,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )


def _repository_candidate(directory: Path, found: dict[Path, Path | None]) -> Path | None:
    """The nearest directory at or above `directory` that holds `.git`, cached per call."""
    visited: list[Path] = []
    current: Path | None = directory
    result: Path | None = None
    while current is not None:
        if current in found:
            result = found[current]
            break
        visited.append(current)
        if (current / ".git").exists():
            result = current
            break
        current = current.parent if current.parent != current else None
    for path in visited:
        found[path] = result
    return result


@dataclass(frozen=True, slots=True)
class _Retrieval:
    commit: str | None
    path: str | None
    reason: NotReproducibleReason | None


def _retrieval_in_repository(
    candidate: Path, files: Mapping[str, _LocalFile]
) -> dict[str, _Retrieval]:
    """Commit, repository path and retrievability for the local files of one repository."""

    def unavailable(detail: str) -> dict[str, _Retrieval]:
        return {
            name: _Retrieval(
                None, None, NotReproducibleReason(ReasonKind.GIT_UNAVAILABLE, name, detail)
            )
            for name in files
        }

    try:
        located = _git(candidate, "rev-parse", "--show-toplevel", "--show-object-format")
    except OSError as error:
        return unavailable(f"git cannot run: {error}")
    if located.returncode != 0:
        return unavailable(located.stderr.strip())
    toplevel_text, object_format = located.stdout.splitlines()[:2]
    toplevel = _resolved(toplevel_text)
    head = _git(toplevel, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    commit = head.stdout.strip() if head.returncode == 0 else None

    relative: dict[str, str] = {}
    result: dict[str, _Retrieval] = {}
    for name, local in files.items():
        if local.path.is_relative_to(toplevel):
            relative[name] = local.path.relative_to(toplevel).as_posix()
        else:
            outside = NotReproducibleReason(ReasonKind.NOT_IN_REPOSITORY, name, "")
            result[name] = _Retrieval(None, None, outside)

    blobs: dict[str, str] = {}
    if commit is not None and relative:
        listed = _git(
            toplevel, "ls-tree", "-r", "-z", commit, "--", *sorted(set(relative.values()))
        )
        if listed.returncode != 0:
            return unavailable(listed.stderr.strip())
        for entry in listed.stdout.split("\0"):
            if not entry:
                continue
            meta, _, path = entry.partition("\t")
            mode, kind, oid = meta.split(" ")
            if kind == "blob" and mode != "120000":
                blobs[path] = oid
    for name, path in relative.items():
        local = files[name]
        expected = local.blob_sha256 if object_format == "sha256" else local.blob_sha1
        if path not in blobs:
            reason: NotReproducibleReason | None = NotReproducibleReason(
                ReasonKind.UNTRACKED, name, path
            )
        elif blobs[path] != expected:
            reason = NotReproducibleReason(ReasonKind.CHANGED, name, path)
        else:
            reason = None
        result[name] = _Retrieval(commit, path, reason)
    return result


def _retrieval(files: Mapping[str, _LocalFile]) -> dict[str, _Retrieval]:
    found: dict[Path, Path | None] = {}
    by_repository: dict[Path, dict[str, _LocalFile]] = {}
    result: dict[str, _Retrieval] = {}
    for name, local in files.items():
        candidate = _repository_candidate(local.path.parent, found)
        if candidate is None:
            reason = NotReproducibleReason(ReasonKind.NOT_IN_REPOSITORY, name, "")
            result[name] = _Retrieval(None, None, reason)
        else:
            by_repository.setdefault(candidate, {})[name] = local
    for candidate, repository_files in sorted(by_repository.items()):
        result.update(_retrieval_in_repository(candidate, repository_files))
    return result


def _code_identity(local_modules: Iterable[LocalModule]) -> str:
    pairs = [[m.module, m.sha256] for m in local_modules]
    encoded = json.dumps(pairs, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def record_provenance(component_modules: Iterable[str]) -> tuple[Provenance, frozenset[str]]:
    """The provenance of a run starting now, and the module names loaded at this moment.

    Call it after the components are loaded. Raises `RunError` when a local module's
    file cannot be read or a component's module has no file (decision Q5 on #63).
    """
    _check_components_have_files(component_modules)
    loaded = frozenset(sys.modules)
    files = _local_files(sorted(loaded))
    retrieval = _retrieval(files)
    distributions = _distributions()
    local_modules = tuple(
        LocalModule(name, files[name].sha256, retrieval[name].commit, retrieval[name].path)
        for name in sorted(files)
    )
    reasons = [r.reason for r in retrieval.values() if r.reason is not None]
    reasons += [
        NotReproducibleReason(
            ReasonKind.REJECTED_DISTRIBUTION,
            d.name,
            f"{d.version}, {d.source.kind}" + (f" {d.source.url}" if d.source.url else ""),
        )
        for d in distributions.rejected
    ]
    not_reproducible = tuple(sorted(reasons, key=lambda r: (r.kind, r.subject)))
    provenance = Provenance(
        code_identity=_code_identity(local_modules),
        local_modules=local_modules,
        environment=Environment(
            distributions=distributions.accepted,
            python=_python_build(),
            platform=_platform(),
        ),
        reproducible=not not_reproducible,
        not_reproducible=not_reproducible,
    )
    return provenance, loaded


def local_modules_loaded_since(loaded: frozenset[str]) -> list[str]:
    """The local modules in `sys.modules` that are not in `loaded`, sorted."""
    return sorted(_local_files(sorted(set(sys.modules) - loaded)))
