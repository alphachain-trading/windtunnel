"""`windtunnel.components`, ADR 0008 row "Components".

The factor model and what prepares its input are public from here until the factor model is
its own layer (#279; D1, D15 on #278): demos may not import below a top-level package.

See docs/adr/0008-architecture.md
"""

from windtunnel.components.strategy.factor_model import (
    FactorModelFit,
    fit_factor_model,
    residual_returns,
)
from windtunnel.components.strategy.features import (
    decay_weights,
    equal_weights,
    log_returns,
    total_return_index,
)

__all__ = [
    "FactorModelFit",
    "decay_weights",
    "equal_weights",
    "fit_factor_model",
    "log_returns",
    "residual_returns",
    "total_return_index",
]
