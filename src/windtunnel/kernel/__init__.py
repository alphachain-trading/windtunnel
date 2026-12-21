"""`windtunnel.kernel`, ADR 0008 row "Kernel".

See docs/adr/0008-architecture.md
"""

from windtunnel.kernel.canonical_json import JsonValue, canonical_json
from windtunnel.kernel.fill import Fill
from windtunnel.kernel.fill_convention import FillConvention, FillSlot, PriceField
from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.mark_price import MarkPrice
from windtunnel.kernel.order import Order
from windtunnel.kernel.params import check_param_keys, decimal_param, int_param
from windtunnel.kernel.portfolio_view import PortfolioView
from windtunnel.kernel.price import CASH_QUANTUM, PRICE_QUANTUM, price_from_float
from windtunnel.kernel.provenance import (
    Distribution,
    Environment,
    InstallSource,
    LocalModule,
    NotReproducibleReason,
    Platform,
    Provenance,
    PythonBuild,
    ReasonKind,
    SourceKind,
)
from windtunnel.kernel.run_config import (
    CONFIG_SCHEMA_VERSION,
    ComponentConfig,
    InitialCapital,
    ParamValue,
    RefitSchedule,
    RunConfig,
    RunConfigError,
    StrategyEntry,
    canonical_run_config,
)
from windtunnel.kernel.run_result import (
    AllocationKind,
    AllocationOutcome,
    AllocationRow,
    AuditLegRow,
    AuditRecordRow,
    CostKind,
    CostLineRow,
    DividendLineRow,
    ExpiryReason,
    FateKind,
    FillRow,
    LedgerCashRow,
    LedgerPositionRow,
    Lifecycle,
    OrderRow,
    OrderStatus,
    ResultTables,
    RunMetadata,
    RunOutcome,
    RunResult,
)
from windtunnel.kernel.session import Session
from windtunnel.kernel.split_factors import SplitFactors
from windtunnel.kernel.trace import (
    TraceFieldType,
    TraceSchema,
    check_trace_kinds,
)

__all__ = [
    "CASH_QUANTUM",
    "CONFIG_SCHEMA_VERSION",
    "PRICE_QUANTUM",
    "AllocationKind",
    "AllocationOutcome",
    "AllocationRow",
    "AuditLegRow",
    "AuditRecordRow",
    "ComponentConfig",
    "CostKind",
    "CostLineRow",
    "Distribution",
    "DividendLineRow",
    "Environment",
    "ExpiryReason",
    "FateKind",
    "Fill",
    "FillConvention",
    "FillRow",
    "FillSlot",
    "InitialCapital",
    "InstallSource",
    "Instrument",
    "JsonValue",
    "LedgerCashRow",
    "LedgerPositionRow",
    "Lifecycle",
    "LocalModule",
    "MarkPrice",
    "NotReproducibleReason",
    "Order",
    "OrderRow",
    "OrderStatus",
    "ParamValue",
    "Platform",
    "PortfolioView",
    "PriceField",
    "Provenance",
    "PythonBuild",
    "ReasonKind",
    "RefitSchedule",
    "ResultTables",
    "RunConfig",
    "RunConfigError",
    "RunMetadata",
    "RunOutcome",
    "RunResult",
    "Session",
    "SourceKind",
    "SplitFactors",
    "StrategyEntry",
    "TraceFieldType",
    "TraceSchema",
    "canonical_json",
    "canonical_run_config",
    "check_param_keys",
    "check_trace_kinds",
    "decimal_param",
    "int_param",
    "price_from_float",
]
