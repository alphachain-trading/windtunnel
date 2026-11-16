"""Session (glossary: Session)."""

from __future__ import annotations

from datetime import date
from typing import NewType

# One trading day, labelled by the exchange's local trading date. Validated at the entry
# points (snapshot request, run config), not by a constructor (decision 1 on #53).
Session = NewType("Session", date)
