"""Run checks that no result-table row carries a session after `period_end` (#254; ADR 0004,
Period; ADR 0006).

An order whose fill slot lies after `period_end` expires "after end of period" with
`fill_session` None, so no table holds a later date. A backend that books or decides in a
session after `period_end` fails the run before the run result is written, so no run
directory exists. `test_a_session_after_period_end_in_the_snapshot_is_not_a_fault` is the
positive control of the "no run directory" assertions.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.components.misrouting_backend import (
    LateDecisionBackend,
    LateFillBackend,
    LateMarkBackend,
    ReversedLateFillBackend,
)
from tests.cost_configs import borrow, commission
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import (
    LONG_AND_SHORT,
    S1,
    S2,
    S3,
    S4,
    SESSIONS,
    make_config,
    open_intent,
    visible_entries,
)
from windtunnel.kernel import ExpiryReason, OrderStatus
from windtunnel.persistence import read_run_result
from windtunnel.run import RunError, run
from windtunnel.run.backend_registry import BACKENDS

PREFIX = "result tables hold sessions after period_end "


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def snapshot_id(data_root: Path) -> str:
    bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
    return build_snapshot(data_root / "snapshots", SESSIONS, bars)


def _fails_with(config: Any, data_root: Path, message: str) -> None:
    with pytest.raises(RunError, match=re.escape(message)):
        run(config, data_root=data_root)
    assert visible_entries(data_root / "runs") == []


def test_a_fill_after_period_end_fails_the_run(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "late_fill", LateFillBackend)
    schedule = ({"session": S3, "intents": (open_intent("long", "AAA", 1.0),)},)
    config = replace(make_config(snapshot_id, schedule, backend="late_fill"), period_end=S3)
    _fails_with(
        config,
        data_root,
        PREFIX + "2026-03-05: orders.fill_session ['2026-03-06'], fills.session "
        "['2026-03-06'], allocations.fill_session ['2026-03-06']",
    )


def test_a_cost_line_after_period_end_fails_the_run(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "late_fill", LateFillBackend)
    # Positions opened at S1 fill at S2 with a commission, so the cost lines hold an early
    # row before the late one (the check must read every row, not the first).
    schedule = (
        {"session": S1, "intents": (open_intent("long", "AAA", 1.0),)},
        {"session": S3, "intents": (open_intent("short", "BBB", -1.0),)},
    )
    config = replace(
        make_config(
            snapshot_id,
            schedule,
            backend="late_fill",
            commission=commission(per_share="0.01", max_pct_of_trade_value="1"),
        ),
        period_end=S3,
    )
    _fails_with(
        config,
        data_root,
        PREFIX + "2026-03-05: cost_lines.session ['2026-03-06'], "
        "orders.fill_session ['2026-03-06'], fills.session ['2026-03-06'], "
        "allocations.fill_session ['2026-03-06']",
    )


def test_a_late_mark_fails_the_run(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "late_mark", LateMarkBackend)
    config = replace(
        make_config(snapshot_id, LONG_AND_SHORT, backend="late_mark", borrow=borrow("0.36")),
        period_end=S3,
    )
    _fails_with(
        config,
        data_root,
        PREFIX + "2026-03-05: cost_lines.session ['2026-03-06'], "
        "dividend_lines.session ['2026-03-06']",
    )


def test_a_decision_after_period_end_fails_the_run(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "late_decision", LateDecisionBackend)
    schedule = ({"session": S4, "intents": (open_intent("long", "AAA", 1.0),)},)
    config = replace(make_config(snapshot_id, schedule, backend="late_decision"), period_end=S3)
    _fails_with(
        config,
        data_root,
        PREFIX + "2026-03-05: orders.decision_session ['2026-03-06'], "
        "audit_records.session ['2026-03-06'], audit_legs.session ['2026-03-06'], "
        "allocations.session ['2026-03-06']",
    )


def test_two_late_decision_sessions_are_listed_once_each(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "late_decision", LateDecisionBackend)
    schedule = (
        {
            "session": S3,
            "intents": (open_intent("a", "AAA", 1.0), open_intent("c", "BBB", -1.0)),
        },
        {"session": S4, "intents": (open_intent("d", "BBB", -1.0),)},
    )
    config = replace(make_config(snapshot_id, schedule, backend="late_decision"), period_end=S2)
    both = "['2026-03-05', '2026-03-06']"
    _fails_with(
        config,
        data_root,
        PREFIX + f"2026-03-04: orders.decision_session {both}, audit_records.session {both}, "
        f"audit_legs.session {both}, allocations.session {both}",
    )


def test_late_fills_in_reverse_session_order_are_listed_sorted(
    data_root: Path, snapshot_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(BACKENDS, "late_fill_reversed", ReversedLateFillBackend)
    schedule = (
        {
            "session": S2,
            "intents": (open_intent("a", "AAA", 1.0), open_intent("c", "BBB", -1.0)),
        },
    )
    config = replace(
        make_config(snapshot_id, schedule, backend="late_fill_reversed"), period_end=S2
    )
    both = "['2026-03-05', '2026-03-06']"
    _fails_with(
        config,
        data_root,
        PREFIX + f"2026-03-04: orders.fill_session {both}, fills.session {both}, "
        f"allocations.fill_session {both}",
    )


def test_a_session_after_period_end_in_the_snapshot_is_not_a_fault(
    data_root: Path, snapshot_id: str
) -> None:
    # S4 is a session of the snapshot after period_end: the order placed at S3 expires
    # "after end of period" with no fill session, which is no late date.
    schedule = ({"session": S3, "intents": (open_intent("long", "AAA", 1.0),)},)
    config = replace(make_config(snapshot_id, schedule), period_end=S3)
    completed = run(config, data_root=data_root)
    (order,) = read_run_result(completed.run_dir).tables.orders
    assert order.fill_session is None
    assert order.status is OrderStatus.EXPIRED
    assert order.expiry_reason is ExpiryReason.AFTER_END_OF_PERIOD
    assert len(visible_entries(data_root / "runs")) == 1


def test_a_session_on_period_end_is_allowed(data_root: Path, snapshot_id: str) -> None:
    # Rows dated exactly period_end: the decision at S2 fills at S3 with a commission, and
    # S3 has a decision of its own, so ledger_cash, audit_records, fills and cost_lines
    # all hold S3.
    schedule = (
        {"session": S2, "intents": (open_intent("long", "AAA", 1.0),)},
        {"session": S3, "intents": (open_intent("short", "BBB", -1.0),)},
    )
    config = replace(
        make_config(
            snapshot_id,
            schedule,
            commission=commission(per_share="0.01", max_pct_of_trade_value="1"),
        ),
        period_end=S3,
    )
    completed = run(config, data_root=data_root)
    tables = read_run_result(completed.run_dir).tables
    assert tables.ledger_cash[-1].session == S3
    assert [r.session for r in tables.fills] == [S3]
    assert [r.session for r in tables.cost_lines] == [S3]
    assert [r.session for r in tables.audit_records] == [S2, S3]
