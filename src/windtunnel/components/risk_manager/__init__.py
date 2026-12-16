"""`windtunnel.components.risk_manager`, ADR 0008 row "Components".

See docs/adr/0008-architecture.md
"""

from windtunnel.components.risk_manager.exposure_limits import ExposureLimits
from windtunnel.components.risk_manager.pass_through import PassThrough

__all__ = ["ExposureLimits", "PassThrough"]
