"""Print the phase-duration table of an autopilot run from its ledger (docs/agents/autopilot.md).

A ledger line reads `<ISO 8601 time with offset> <phase> <text>`; lines starting with `#` and
blank lines are skipped. The time from one line to the next belongs to the earlier line's
phase. The first `end` line closes the table; what follows it is not read.

A share is a phase's part of the agent time, which is the total without the waiting for the
owner, rounded to the nearest percent, a tie to the even one; without agent time it is `-`.

Exit codes: 0 the table is printed; 2 wrong usage, a ledger that cannot be read, a line
without a time with offset, an unknown phase, a time earlier than the one before, or no `end`
line.

Usage: python scripts/phase_durations.py <ledger, relative to the project root or absolute>
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
END = "end"
OWNER = "owner"
REST = "rest"
# The phases a ledger line may name besides `end`, with their rows, in table order.
ROWS = {
    "plan": "Planning (step 2)",
    "review-plan": "Plan review (step 3)",
    "fix-plan": "Fix rounds, plan (step 4)",
    "re-review-plan": "Re-reviews, plan (step 4)",
    "implement": "Implementation incl. tests and gate (step 6)",
    "review-code": "Code review (step 7)",
    "fix-code": "Fix rounds, code review (step 7)",
    "re-review-code": "Re-reviews, code review (step 7)",
    "review-b": "Pass B (step 8)",
    "fix-b": "Fix rounds, pass B (steps 9, 10)",
    "re-review-b": "Re-reviews, pass B (steps 9, 10)",
    OWNER: "Waiting for the owner",
    REST: "Rest (controller, question checks, CI wait)",
}


class LedgerError(Exception):
    """The ledger gives no table."""


def durations(ledger: str) -> dict[str, timedelta]:
    """The time booked to each phase of `ROWS` up to the first `end` line."""
    booked = dict.fromkeys(ROWS, timedelta())
    previous: tuple[datetime, str] | None = None
    for number, line in enumerate(ledger.splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split(maxsplit=2)
        try:
            time = datetime.fromisoformat(fields[0])
        except ValueError:
            time = None
        if time is None or time.utcoffset() is None:
            raise LedgerError(f"line {number}: no time with offset")
        phase = fields[1] if len(fields) > 1 else ""
        if phase != END and phase not in ROWS:
            raise LedgerError(f"line {number}: unknown phase {phase!r}")
        if previous is not None:
            since, running = previous
            if time < since:
                raise LedgerError(f"line {number}: time earlier than the one before")
            booked[running] += time - since
        if phase == END:
            return booked
        previous = (time, phase)
    raise LedgerError("no `end` line")


def clock(duration: timedelta) -> str:
    """`m:ss`, with unbounded minutes."""
    minutes, seconds = divmod(int(duration.total_seconds()), 60)
    return f"{minutes}:{seconds:02d}"


def table(booked: dict[str, timedelta]) -> str:
    """The Markdown table: every row of `ROWS`, then the agent time and the total."""
    total = sum(booked.values(), timedelta())
    agent = total - booked[OWNER]
    lines = ["| Phase | Time | Share |", "|---|---|---|"]
    for phase, row in ROWS.items():
        no_share = phase == OWNER or not agent
        share = "-" if no_share else f"{round(100 * booked[phase] / agent)} %"
        lines.append(f"| {row} | {clock(booked[phase])} | {share} |")
    lines.append(f"| Agent time | {clock(agent)} | - |")
    lines.append(f"| Total | {clock(total)} | - |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("ledger", help="the run's ledger, relative to the project root or absolute")
    args = parser.parse_args(argv)
    try:
        booked = durations((ROOT / args.ledger).read_text(encoding="utf-8"))
    except (OSError, LedgerError) as exc:
        print(f"no phase table: {exc}", file=sys.stderr)
        return 2
    print(table(booked))
    return 0


if __name__ == "__main__":
    sys.exit(main())
