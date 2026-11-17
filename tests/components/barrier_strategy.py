"""A Scripted strategy that waits on a shared barrier at every decision (#83).

Two runs in two threads with this strategy advance in lockstep, so their log records
interleave in time. The test sets `BARRIER` (with a timeout) before starting the runs.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence

from tests.components.scripted_strategy import ScriptedStrategy
from windtunnel.strategy_interface import DecisionContext, Intent

BARRIER: threading.Barrier | None = None


class BarrierStrategy(ScriptedStrategy):
    """`ScriptedStrategy` with the same parameters; waits on `BARRIER` if it is set."""

    def decide(self, ctx: DecisionContext) -> Sequence[Intent]:
        if BARRIER is not None:
            BARRIER.wait()
        return super().decide(ctx)
