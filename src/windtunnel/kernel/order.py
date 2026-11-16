"""Order (glossary: Order)."""

from __future__ import annotations

from dataclasses import dataclass

from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.session import Session


@dataclass(frozen=True, slots=True)
class Order:
    """A market order for one instrument from one decision, as the Engine receives it.

    `quantity` is signed (positive buys) and never zero. The fill slot is not part of
    the order: the Engine derives it from the decision session and the fill convention.
    """

    order_id: int
    decision_session: Session
    instrument: Instrument
    quantity: int
