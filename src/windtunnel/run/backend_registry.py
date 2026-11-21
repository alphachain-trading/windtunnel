"""The backends Run knows by name, and the run config's checks against them (#100).

A backend is checked on its class, before the run ID: the run config's `backend` must
name a registered backend, and that backend must declare the run config's fill
convention (ADR 0004, Checks before and after the run ID; ADR 0008, Engine and backend
obligations).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Protocol

from windtunnel.backends.native import NAME as NATIVE
from windtunnel.backends.native import NativeBackend
from windtunnel.cost_model import Slippage
from windtunnel.engine import Engine
from windtunnel.kernel import FillConvention, RunConfig, RunConfigError


class BackendClass(Protocol):
    """A backend class: declares its fill conventions and is constructed with the run's
    slippage component (ADR 0008)."""

    @property
    def fill_conventions(self) -> frozenset[FillConvention]: ...

    def __call__(self, slippage: Slippage, /) -> Engine: ...


BACKENDS: Final[Mapping[str, BackendClass]] = {NATIVE: NativeBackend}


def backend_class(config: RunConfig) -> BackendClass:
    """The class of the backend `config` names, which supports its fill convention.

    Raises `RunConfigError` for an unknown backend or an unsupported fill convention.
    """
    backend = BACKENDS.get(config.backend)
    if backend is None:
        raise RunConfigError(f"unknown backend {config.backend!r}; Stage 1 has {sorted(BACKENDS)}")
    if config.fill_convention not in backend.fill_conventions:
        raise RunConfigError(
            f"backend {config.backend!r} does not support fill convention "
            f"({config.fill_convention.bar_offset}, {config.fill_convention.price_field})"
        )
    return backend
