"""Fill conventions, expiry and the session step order through Run (#55; ADR 0007).

Known-answer runs on synthetic paths under all three fill conventions, the hand cases
of a stale mark and of a (0, close) fill booked in the next step, and expiries at the
blotter level. Zero costs, EqualSize (N = 1000), PassThrough, the Scripted strategy. All
values are invented.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import (
    AAA,
    BBB,
    LONG_AND_SHORT,
    MOVING,
    S1,
    S2,
    S3,
    S4,
    SESSIONS,
    make_config,
    open_intent,
    visible_entries,
)
from windtunnel.backends.native import NativeBackend
from windtunnel.kernel import (
    ComponentConfig,
    ExpiryReason,
    FateKind,
    FillConvention,
    FillRow,
    Instrument,
    LedgerCashRow,
    LedgerPositionRow,
    OrderRow,
    OrderStatus,
    PriceField,
    ResultTables,
    Session,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import CompletedRun, run
from windtunnel.snapshot import Bar, Dividend, Split

ZERO_CLOSE = FillConvention(0, PriceField.CLOSE)
ONE_OPEN = FillConvention(1, PriceField.OPEN)
ONE_CLOSE = FillConvention(1, PriceField.CLOSE)
CONVENTIONS = (ZERO_CLOSE, ONE_OPEN, ONE_CLOSE)
CONVENTION_IDS = ["0-close", "1-open", "1-close"]


def test_the_conventions_are_those_the_native_backend_declares() -> None:
    # Keeps the parametrization below from drifting from the backend's declaration (#100).
    assert set(CONVENTIONS) == NativeBackend.fill_conventions


# (open, close) per session S0..S4 as strings; None is a null field, a missing key a gap.
type Paths = dict[str, Sequence[tuple[str | None, str | None] | None]]


def bars(paths: Paths, sessions: Sequence[Session] = SESSIONS) -> tuple[Bar, ...]:
    """Bars from (open, close) per session; None for a whole entry is a gap (no row)."""
    result = []
    for instrument, path in paths.items():
        for session, entry in zip(sessions, path, strict=True):
            if entry is None:
                continue
            o, c = (None if x is None else float(x) for x in entry)
            known = [x for x in (o, c) if x is not None]
            result.append(
                Bar(
                    instrument=Instrument(instrument),
                    session=session,
                    open=o,
                    high=max(known, default=None),
                    low=min(known, default=None),
                    close=c,
                    volume=1000.0,
                )
            )
    return tuple(result)


def run_paths(
    data_root: Path,
    paths: Paths,
    schedule: tuple[Any, ...],
    dividends: tuple[Dividend, ...] = (),
    splits: tuple[Split, ...] = (),
    /,
    **changes: Any,
) -> tuple[CompletedRun, ResultTables]:
    """Run `schedule` on a snapshot of `paths` with the corporate-action events
    `dividends` and `splits`; `changes` go to the run config."""
    snapshot_id = build_snapshot(data_root / "snapshots", SESSIONS, bars(paths), dividends, splits)
    completed = run(make_config(snapshot_id, schedule, **changes), data_root=data_root)
    return completed, read_run_result(completed.run_dir).tables


def assert_fills_add_up_to_the_last_positions(tables: ResultTables) -> None:
    # Decision 4 on #55: per instrument, the fills add up to the last session's position.
    filled: Counter[Instrument] = Counter()
    for fill in tables.fills:
        filled[fill.instrument] += fill.quantity
    last = max(row.session for row in tables.ledger_cash)
    held = {r.instrument: r.quantity for r in tables.ledger_positions if r.session == last}
    assert {i: q for i, q in filled.items() if q != 0} == held


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


# Known-answer runs (ADR 0007): decision at close S1 (index 1), held to the final mark at
# close S4 (index 4). EqualSize at close S1 = 10 and 20: AAA 100 long, BBB 50 short.
DECISION, END = 1, 4
QUANTITY = {"AAA": 100, "BBB": -50}


def fill_index(convention: FillConvention) -> int:
    return DECISION + convention.bar_offset


# Constant: every price field equal in every session, so total net PnL 0.
CONSTANT: Paths = {"AAA": [("10", "10")] * 5, "BBB": [("20", "20")] * 5}

# Linear trend with a fixed overnight gap g and intraday drift d per instrument:
# open_t = close_{t-1} + g, close_t = open_t + d, close at S1 = 10 and 20.
LINEAR = {"AAA": (Decimal("0.2"), Decimal("0.3")), "BBB": (Decimal("-0.1"), Decimal("-0.3"))}
LINEAR_CLOSE_S1 = {"AAA": Decimal(10), "BBB": Decimal(20)}


def linear_paths() -> Paths:
    paths: Paths = {}
    for instrument, (g, d) in LINEAR.items():
        closes = [LINEAR_CLOSE_S1[instrument] + (i - DECISION) * (g + d) for i in range(5)]
        paths[instrument] = [(str(c - d), str(c)) for c in closes]
    return paths


def linear_pnl(convention: FillConvention) -> Decimal:
    # Per share: close_END - fill price. From a close fill at index k: (END - k)(g + d);
    # from the open at index k additionally the intraday drift d of session k.
    total = Decimal(0)
    for instrument, (g, d) in LINEAR.items():
        per_share = (END - fill_index(convention)) * (g + d)
        if convention.price_field is PriceField.OPEN:
            per_share += d
        total += QUANTITY[instrument] * per_share
    return total


# Step: a jump J between close S1 and open S2, exactly at the decision session, then an
# intraday move m in S2 and constant prices after it.
STEP_PATHS: Paths = {
    "AAA": [("10", "10"), ("10", "10"), ("12", "12.5"), ("12.5", "12.5"), ("12.5", "12.5")],
    "BBB": [("20", "20"), ("20", "20"), ("19", "18.5"), ("18.5", "18.5"), ("18.5", "18.5")],
}


def step_pnl(convention: FillConvention) -> Decimal:
    # Per share: (0, close) gains J + m, (1, open) gains m, (1, close) nothing.
    jump_and_move = {"AAA": (Decimal(2), Decimal("0.5")), "BBB": (Decimal(-1), Decimal("-0.5"))}
    total = Decimal(0)
    for instrument, (jump, move) in jump_and_move.items():
        per_share = {ZERO_CLOSE: jump + move, ONE_OPEN: move, ONE_CLOSE: Decimal(0)}[convention]
        total += QUANTITY[instrument] * per_share
    return total


@pytest.mark.parametrize("convention", CONVENTIONS, ids=CONVENTION_IDS)
@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (CONSTANT, lambda c: Decimal(0)),
        (linear_paths(), linear_pnl),
        (STEP_PATHS, step_pnl),
    ],
    ids=["constant", "linear-with-gap", "step"],
)
def test_known_answer_runs_match_the_closed_form_total_net_pnl(
    data_root: Path, convention: FillConvention, paths: Paths, expected: Any
) -> None:
    completed, tables = run_paths(data_root, paths, LONG_AND_SHORT, fill_convention=convention)

    slot = SESSIONS[fill_index(convention)]
    assert [(o.quantity, o.fill_session, o.price_field, o.status) for o in tables.orders] == [
        (100, slot, convention.price_field, OrderStatus.FILLED),
        (-50, slot, convention.price_field, OrderStatus.FILLED),
    ]
    assert completed.performance_metrics.total_net_pnl == expected(convention)
    assert_fills_add_up_to_the_last_positions(tables)


def test_the_closed_forms_separate_the_conventions() -> None:
    # Guards the paths themselves: open_t != close_{t-1} makes every answer distinct.
    assert [linear_pnl(c) for c in CONVENTIONS] == [Decimal(210), Decimal(185), Decimal(140)]
    assert [step_pnl(c) for c in CONVENTIONS] == [Decimal(325), Decimal(75), Decimal(0)]


def test_a_zero_close_fill_is_booked_in_the_next_step_as_if_booked_immediately(
    data_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    moving: Paths = {i: [(o, c) for o, c in path] for i, path in MOVING.items()}
    schedule = (
        {"session": S1, "intents": (open_intent("long", "AAA", 1.0),)},
        {"session": S4, "intents": (open_intent("short", "BBB", -1.0),)},
    )
    with caplog.at_level(logging.INFO, logger="windtunnel.engine"):
        completed, tables = run_paths(data_root, moving, schedule, fill_convention=ZERO_CLOSE)

    # EqualSize at close S1: AAA 1000 / 10.00 = 100; at close S4: BBB 1000 / 19.20 = 52.08
    # -> -52. Both fill at the close of their decision session.
    assert tables.orders == (
        OrderRow(1, S1, AAA, 100, S1, PriceField.CLOSE, OrderStatus.FILLED, None),
        OrderRow(2, S4, BBB, -52, S4, PriceField.CLOSE, OrderStatus.FILLED, None),
    )
    assert tables.fills == (
        FillRow(1, 1, S1, AAA, 100, Decimal("10.000000"), Decimal("10.000000")),
        FillRow(2, 2, S4, BBB, -52, Decimal("19.200000"), Decimal("19.200000")),
    )
    # Booked in step 1 of S2 and in the final step, ...
    summaries = [r.getMessage() for r in caplog.records if r.name.endswith("session_loop")]
    assert summaries[0].startswith(f"session {S1}: 1 orders placed, 0 fills")
    assert summaries[1].startswith(f"session {S2}: 0 orders placed, 1 fills")
    assert summaries[-1].startswith("final step: 0 orders placed, 1 fills, 0 expiries")
    # ... the ledger rows are those of immediate booking at close S1 and close S4:
    # S1: 100000.00 - 100 * 10.00 = 99000.00; S4: 99000.00 + 52 * 19.20 = 99998.40.
    assert tables.ledger_cash == (
        LedgerCashRow(S1, Decimal("99000.00")),
        LedgerCashRow(S2, Decimal("99000.00")),
        LedgerCashRow(S3, Decimal("99000.00")),
        LedgerCashRow(S4, Decimal("99998.40")),
    )
    assert tables.ledger_positions == (
        LedgerPositionRow(S1, AAA, 100, Decimal("10.000000"), False),
        LedgerPositionRow(S2, AAA, 100, Decimal("10.500000"), False),
        LedgerPositionRow(S3, AAA, 100, Decimal("11.000000"), False),
        LedgerPositionRow(S4, AAA, 100, Decimal("10.800000"), False),
        LedgerPositionRow(S4, BBB, -52, Decimal("19.200000"), False),
    )
    # 99998.40 + 100 * 10.80 - 52 * 19.20 - 100000.00 = 80.00 = 100 * (10.80 - 10.00).
    assert completed.performance_metrics.total_net_pnl == Decimal("80.00")
    assert_fills_add_up_to_the_last_positions(tables)


def test_a_missing_close_is_marked_with_the_last_available_close_and_flagged_stale(
    data_root: Path,
) -> None:
    # S3: AAA's close is a null field, BBB has no bar at all (a gap).
    paths: Paths = {i: [(o, c) for o, c in path] for i, path in MOVING.items()}
    paths["AAA"] = [*paths["AAA"][:3], ("10.40", None), paths["AAA"][4]]
    paths["BBB"] = [*paths["BBB"][:3], None, paths["BBB"][4]]
    completed, tables = run_paths(data_root, paths, LONG_AND_SHORT, fill_convention=ONE_OPEN)

    # As the walking skeleton's moving-price run, except S3: both legs are marked at the
    # close of S2 (AAA 10.50, BBB 19.50) and flagged stale; S4 has fresh closes again.
    assert tables.ledger_positions == (
        LedgerPositionRow(S2, AAA, 100, Decimal("10.500000"), False),
        LedgerPositionRow(S2, BBB, -50, Decimal("19.500000"), False),
        LedgerPositionRow(S3, AAA, 100, Decimal("10.500000"), True),
        LedgerPositionRow(S3, BBB, -50, Decimal("19.500000"), True),
        LedgerPositionRow(S4, AAA, 100, Decimal("10.800000"), False),
        LedgerPositionRow(S4, BBB, -50, Decimal("19.200000"), False),
    )
    assert [r.cash for r in tables.ledger_cash] == [Decimal("100000.00")] + [
        Decimal("99970.00")
    ] * 3
    assert completed.performance_metrics.total_net_pnl == Decimal("90.00")


@pytest.mark.parametrize("missing", ["null-field", "gap"])
def test_the_data_view_shows_a_missing_close_as_nan(data_root: Path, missing: str) -> None:
    # EqualSize reads the close at decision time from the data view; a NaN there makes
    # the AAA intent unsizable: rejected, so only the BBB intent trades (#59).
    paths: Paths = {i: [(o, c) for o, c in path] for i, path in MOVING.items()}
    paths["AAA"] = [
        paths["AAA"][0],
        ("9.80", None) if missing == "null-field" else None,
        *paths["AAA"][2:],
    ]
    _, tables = run_paths(data_root, paths, LONG_AND_SHORT, fill_convention=ONE_OPEN)
    assert tables.orders == (
        OrderRow(1, S1, BBB, -50, S2, PriceField.OPEN, OrderStatus.FILLED, None),
    )
    assert [(r.intent_id, r.fate, r.reason) for r in tables.audit_records] == [
        ("long", FateKind.REJECTED_UNSIZABLE, f"no close for {AAA} at decision time"),
        ("short", FateKind.PASSED, None),
    ]


def test_an_order_without_a_price_at_its_fill_slot_expires(data_root: Path) -> None:
    # AAA has no open at S2, the (1, open) fill slot of the decision at S1.
    paths: Paths = {i: [(o, c) for o, c in path] for i, path in MOVING.items()}
    paths["AAA"] = [*paths["AAA"][:2], (None, "10.50"), *paths["AAA"][3:]]
    _, tables = run_paths(data_root, paths, LONG_AND_SHORT, fill_convention=ONE_OPEN)

    assert tables.orders == (
        OrderRow(
            1, S1, AAA, 100, S2, PriceField.OPEN, OrderStatus.EXPIRED, ExpiryReason.MISSING_PRICE
        ),
        OrderRow(2, S1, BBB, -50, S2, PriceField.OPEN, OrderStatus.FILLED, None),
    )
    # The expiry is not carried forward: AAA never fills, and only BBB is held.
    assert tables.fills == (
        FillRow(1, 2, S2, BBB, -50, Decimal("19.800000"), Decimal("19.800000")),
    )
    assert {r.instrument for r in tables.ledger_positions} == {BBB}
    assert_fills_add_up_to_the_last_positions(tables)


@pytest.mark.parametrize("convention", [ONE_OPEN, ONE_CLOSE], ids=["1-open", "1-close"])
def test_an_order_whose_fill_slot_lies_after_the_period_end_expires(
    data_root: Path, convention: FillConvention
) -> None:
    # The snapshot has a later session S5; the run's period still ends at S4.
    s5 = Session(date(2026, 3, 9))
    sessions = (*SESSIONS, s5)
    paths: Paths = {
        i: [*((o, c) for o, c in path), ("12.00", "12.00")] for i, path in MOVING.items()
    }
    snapshot_id = build_snapshot(data_root / "snapshots", sessions, bars(paths, sessions))
    schedule = ({"session": S4, "intents": (open_intent("late", "AAA", 1.0),)},)
    completed = run(
        make_config(snapshot_id, schedule, fill_convention=convention), data_root=data_root
    )
    tables = read_run_result(completed.run_dir).tables

    # EqualSize at close S4: 1000 / 10.80 = 92.59 -> 92.
    assert tables.orders == (
        OrderRow(
            1,
            S4,
            AAA,
            92,
            None,
            convention.price_field,
            OrderStatus.EXPIRED,
            ExpiryReason.AFTER_END_OF_PERIOD,
        ),
    )
    assert tables.fills == ()
    assert tables.ledger_positions == ()
    assert [r.session for r in tables.ledger_cash] == [S1, S2, S3, S4]


def test_a_held_position_without_any_close_fails_the_run(data_root: Path) -> None:
    # CCC has opens but never a close; OneShare sizes it without a price. The intent
    # book of the decision at S2 needs a mark for the held leg and fails first, before
    # Portfolio accounting closes the ledger rows of S2 (D13 on #60).
    paths: Paths = {"AAA": CONSTANT["AAA"], "CCC": [("5", None)] * 5}
    schedule = ({"session": S1, "intents": (open_intent("c", "CCC", 1.0),)},)
    one_share = ComponentConfig("tests.components.one_share:OneShare", {})
    with pytest.raises(
        RuntimeError, match=r"intent \('scripted', 'c'\) holds 1 CCC without a mark"
    ):
        run_paths(
            data_root,
            paths,
            schedule,
            instruments=(AAA, Instrument("CCC")),
            portfolio_construction=one_share,
        )
    assert visible_entries(data_root / "runs") == []
