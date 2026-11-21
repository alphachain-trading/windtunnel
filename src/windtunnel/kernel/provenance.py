"""Provenance value types (ADR 0004, Provenance and run ID; decision on #63).

The code identity and the environment enter the run ID; retrieval metadata (per local
module its repository commit and path, and the reasons a run is not reproducible) does
not. Run records the values; Persistence stores them as `provenance.json`.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class SourceKind(StrEnum):
    """How a distribution was installed, from its `direct_url.json` (PEP 610).

    `index`, `vcs` with a commit and `archive` with a hash are accepted sources;
    `directory` (a local directory install without `-e`), `vcs` without a commit,
    `archive` without a hash and `unknown` (an unreadable `direct_url.json`) are
    rejected.
    """

    INDEX = "index"
    VCS = "vcs"
    ARCHIVE = "archive"
    DIRECTORY = "directory"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class InstallSource:
    """A distribution's install source; a `file://` URL is stored by its file name only."""

    kind: SourceKind
    url: str | None
    vcs: str | None
    commit: str | None
    hash: str | None


@dataclass(frozen=True, slots=True)
class Distribution:
    """An installed distribution: normalized name, version and install source."""

    name: str
    version: str
    source: InstallSource


@dataclass(frozen=True, slots=True)
class PythonBuild:
    """The full Python version and build."""

    implementation: str
    version: str
    build: tuple[str, str]
    compiler: str
    abiflags: str


@dataclass(frozen=True, slots=True)
class Platform:
    """OS, libc, CPU architecture and CPU model.

    `os_release` is the OS version on macOS and Windows and empty on Linux, where the
    libc version stands for the OS; the kernel release is not recorded (decision Q3 on
    #63).
    """

    os: str
    os_release: str
    libc: str
    machine: str
    cpu_model: str


@dataclass(frozen=True, slots=True)
class Environment:
    """The environment part of the run ID: accepted distributions, Python, platform."""

    distributions: tuple[Distribution, ...]
    python: PythonBuild
    platform: Platform


@dataclass(frozen=True, slots=True)
class LocalModule:
    """One loaded local module: its name and the SHA-256 of its raw file bytes.

    `commit` and `path` are retrieval metadata: the commit of the git repository holding
    the file and its path in that repository, or None outside a repository.
    """

    module: str
    sha256: str
    commit: str | None
    path: str | None


class ReasonKind(StrEnum):
    """Why a run is not reproducible (ADR 0004, Reproducible)."""

    NOT_IN_REPOSITORY = "not_in_repository"
    UNTRACKED = "untracked"
    CHANGED = "changed"
    GIT_UNAVAILABLE = "git_unavailable"
    REJECTED_DISTRIBUTION = "rejected_distribution"


@dataclass(frozen=True, slots=True)
class NotReproducibleReason:
    """One reason: its kind, the module or distribution it concerns, and a detail."""

    kind: ReasonKind
    subject: str
    detail: str


@dataclass(frozen=True, slots=True)
class Provenance:
    """The provenance of one run.

    `code_identity` is the SHA-256 over `local_modules` (module name and file hash).
    `reproducible` is true exactly when `not_reproducible` is empty; construction
    enforces it, so the manifest flag and the recorded reasons cannot disagree
    (ADR 0006, Reproducibility flag).
    """

    code_identity: str
    local_modules: tuple[LocalModule, ...]
    environment: Environment
    reproducible: bool
    not_reproducible: tuple[NotReproducibleReason, ...]

    def __post_init__(self) -> None:
        if self.reproducible != (not self.not_reproducible):
            raise ValueError(
                f"reproducible={self.reproducible} contradicts the recorded reasons "
                f"{self.not_reproducible!r}"
            )
