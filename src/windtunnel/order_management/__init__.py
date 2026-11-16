"""`windtunnel.order_management`, ADR 0008 row "Order management".

See docs/adr/0008-architecture.md
"""

from windtunnel.order_management.allocations import Allocation, AllocationKind
from windtunnel.order_management.blotter import OrderManagement

__all__ = ["Allocation", "AllocationKind", "OrderManagement"]
