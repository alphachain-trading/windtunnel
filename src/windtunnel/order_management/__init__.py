"""`windtunnel.order_management`, ADR 0008 row "Order management".

See docs/adr/0008-architecture.md
"""

from windtunnel.order_management.allocation import Allocation
from windtunnel.order_management.apportionment import apportion
from windtunnel.order_management.in_memory import InMemoryOrderManagement, OrderManagementError
from windtunnel.order_management.order_management import OrderManagement

__all__ = [
    "Allocation",
    "InMemoryOrderManagement",
    "OrderManagement",
    "OrderManagementError",
    "apportion",
]
