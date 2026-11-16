"""`windtunnel.kernel`, ADR 0008 row "Kernel".

Plain value types shared by several layers, plus the two pure functions ADR 0008 allows:
the run config's canonical form and float → price.

See docs/adr/0008-architecture.md
"""

from windtunnel.kernel.errors import RunError
from windtunnel.kernel.market import (
    BarField,
    FillConvention,
    FillSlot,
    Instrument,
    PriceBasis,
    PriceField,
    Session,
)
from windtunnel.kernel.orders import Fill, Order
from windtunnel.kernel.portfolio import PortfolioView, Position
from windtunnel.kernel.price import CASH_SCALE, PRICE_SCALE, float_to_price
from windtunnel.kernel.run_config import (
    CONFIG_SCHEMA_VERSION,
    Component,
    InitialCapital,
    Params,
    ParamValue,
    RefitSchedule,
    RunConfig,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.kernel.run_result import (
    LedgerCashRow,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    Provenance,
    RunResult,
)

__all__ = [
    "CASH_SCALE",
    "CONFIG_SCHEMA_VERSION",
    "PRICE_SCALE",
    "BarField",
    "Component",
    "Fill",
    "FillConvention",
    "FillSlot",
    "InitialCapital",
    "Instrument",
    "LedgerCashRow",
    "LedgerPositionRow",
    "Order",
    "OrderRow",
    "OrderStatus",
    "ParamValue",
    "Params",
    "PortfolioView",
    "Position",
    "PriceBasis",
    "PriceField",
    "Provenance",
    "RefitSchedule",
    "RunConfig",
    "RunError",
    "RunResult",
    "Session",
    "StrategyEntry",
    "canonical_run_config",
    "float_to_price",
]
