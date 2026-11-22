"""Intent status (ADR 0005, Status)."""

from __future__ import annotations

from enum import StrEnum


class IntentStatus(StrEnum):
    """The status of an intent; every status but `active` is final (ADR 0005, Status)."""

    ACTIVE = "active"
    VETOED = "vetoed"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CLOSED = "closed"
