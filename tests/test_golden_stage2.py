"""The scenario of the golden run `stage2` (ADR 0007, Golden run; #166).

PairsTrading on (XXA, XXB); the schedule is in the docstring of
`scripts/golden_snapshot.py`. The tests assert the decision sessions, the fitted state each
open was decided on, the orders and the dividend on the reference, so a behaviour the golden
run guards that moves a session fails here by name, and not only as a differing digest.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import golden_run as gr
import pytest

from windtunnel.kernel import (
    DividendLineRow,
    ExpiryReason,
    FateKind,
    Instrument,
    Lifecycle,
    OrderRow,
    OrderStatus,
    PriceField,
    Session,
)
from windtunnel.persistence import StoredRunResult, read_run_result
from windtunnel.snapshot import read_snapshot

FILES = gr.GoldenFiles(Path(__file__).resolve().parents[1], "stage2")
XXA, XXB = Instrument("XXA"), Instrument("XXB")
OPEN, CLOSE = Lifecycle.OPEN, Lifecycle.CLOSE


def day(month: int, number: int) -> Session:
    return Session(date(2026, month, number))


@pytest.fixture(scope="module")
def reference() -> StoredRunResult:
    return read_run_result(FILES.reference)


def test_the_opens_closes_and_the_refits_they_were_decided_on(
    reference: StoredRunResult,
) -> None:
    records = reference.tables.audit_records
    assert all(r.strategy_id == "pairs" and r.fate is FateKind.PASSED for r in records)
    # The refit session of each open's fitted state; None for a close.
    assert [
        (
            r.session,
            r.intent_id,
            r.lifecycle,
            json.loads(r.strategy_reference)["refit_session"] if r.strategy_reference else None,
        )
        for r in records
    ] == [
        # The refit at the first session of the period (#96): z -1.98 on 02-04 opens no
        # intent with the sample standard deviation, z -3.17 on 02-05 does.
        (day(2, 5), "pair-1", OPEN, "2026-02-04"),
        # The z-score exit.
        (day(2, 11), "pair-1", CLOSE, None),
        (day(2, 17), "pair-2", OPEN, "2026-02-13"),
        # The time stop after 5 sessions (held >= sessions); the cooldown blocks an open on
        # 02-25 and 02-26, while z on the refit of 02-20 lies beyond the entry threshold.
        (day(2, 24), "pair-2", CLOSE, None),
        # The first open after the next valid refit.
        (day(3, 2), "pair-3", OPEN, "2026-02-27"),
        # The unwind after the expired leg (#162).
        (day(3, 3), "pair-3", CLOSE, None),
        # The refit of 03-06 is valid with 19 of 20 sessions, the window holding XXB's
        # missing bar; with the refit of 02-27, z on 03-10 would stay below 2.0.
        (day(3, 10), "pair-4", OPEN, "2026-03-06"),
        (day(3, 12), "pair-4", CLOSE, None),
    ]


def test_the_exit_reason_of_each_close(reference: StoredRunResult) -> None:
    # The z-score exit, the time stop, the unwind after the expired leg and the z-score
    # exit, as in the test above (#224).
    assert [
        (r.session, r.intent_id, r.exit_reason)
        for r in reference.tables.audit_records
        if r.lifecycle is CLOSE
    ] == [
        (day(2, 11), "pair-1", "z_score_exit"),
        (day(2, 24), "pair-2", "time_stop"),
        (day(3, 3), "pair-3", "unwind"),
        (day(3, 12), "pair-4", "z_score_exit"),
    ]


def order(
    order_id: int, decided: Session, instrument: Instrument, quantity: int, filled: Session
) -> OrderRow:
    return OrderRow(
        order_id, decided, instrument, quantity, filled, PriceField.OPEN, OrderStatus.FILLED, None
    )


def test_the_orders_of_both_legs_and_the_expired_leg(reference: StoredRunResult) -> None:
    expired = OrderRow(
        10,
        day(3, 2),
        XXB,
        -152,
        day(3, 3),
        PriceField.OPEN,
        OrderStatus.EXPIRED,
        ExpiryReason.MISSING_PRICE,
    )
    assert reference.tables.orders == (
        order(1, day(2, 5), XXA, 106, day(2, 6)),
        order(2, day(2, 5), XXB, -123, day(2, 6)),
        order(3, day(2, 11), XXA, -106, day(2, 12)),
        order(4, day(2, 11), XXB, 123, day(2, 12)),
        order(5, day(2, 17), XXA, -101, day(2, 18)),
        order(6, day(2, 17), XXB, 110, day(2, 18)),
        order(7, day(2, 24), XXA, 101, day(2, 25)),
        order(8, day(2, 24), XXB, -110, day(2, 25)),
        order(9, day(3, 2), XXA, 78, day(3, 3)),
        expired,
        # The unwind closes only the filled leg.
        order(11, day(3, 3), XXA, -78, day(3, 4)),
        order(12, day(3, 10), XXA, -66, day(3, 11)),
        order(13, day(3, 10), XXB, 146, day(3, 11)),
        order(14, day(3, 12), XXA, 66, day(3, 13)),
        order(15, day(3, 12), XXB, -146, day(3, 13)),
    )


def test_a_dividend_on_the_short_leg(reference: StoredRunResult) -> None:
    # -101 * 0.40 = -40.40, booked while pair-2 is short XXA.
    assert reference.tables.dividend_lines == (
        DividendLineRow(day(2, 19), XXA, -101, Decimal("0.400000"), Decimal("-40.40")),
    )


def test_the_data_quality_report_has_one_gap_and_nothing_fatal(
    reference: StoredRunResult,
) -> None:
    report = read_snapshot(FILES.snapshots, reference.snapshot_id).data_quality
    gaps = {instrument: (q.bars, q.gaps.count) for instrument, q in report.instruments.items()}
    assert gaps == {XXA: (50, 0), XXB: (49, 1)}
    assert report.instruments[XXB].gaps.example_sessions == (day(3, 3),)
    for quality in report.instruments.values():
        categories = [
            quality.non_positive_price,
            quality.negative_volume,
            quality.zero_volume,
            quality.inconsistent_ohlc,
            quality.outliers,
            *quality.nulls.values(),
        ]
        assert [c.count for c in categories] == [0] * len(categories)
