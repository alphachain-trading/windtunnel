"""Corporate actions through Run (#58; ADR 0001, Dividends; ADR 0007).

Known-answer runs per fill convention on the long and the short leg (D7 on #58): a cash
dividend is ±q·d at its ex-session, booked on the positions of the closed ledger rows of
the previous session (D1); a split changes nothing under `split_adjusted` (D5). Zero
costs, EqualSize (N = 1000), PassThrough, the Scripted strategy; the decision at S1 opens
AAA +100 and BBB -50 (1,000 / close S1 10 and 20). All values are invented.

Cash per share is chosen so that q·d is an exact half-cent at scale 2, and each
plausible wrong implementation changes at least one line:

- AAA d = 0.11125 -> 0.111250; 100 * 0.111250 = 11.125 -> half-even 11.12
  (half-up or the binary value of the float: 11.13; d rounded to cents first: 11.00).
- BBB d = 0.0729 -> 0.072900; -50 * 0.072900 = -3.645 -> half-even -3.64
  (half-up, the binary value or the float product: -3.65; d rounded to cents first:
  -3.50; credited to the short: +3.64).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.synthetic_snapshots import build_snapshot
from tests.test_costs import short_bbb
from tests.test_fill_conventions import (
    CONSTANT,
    CONVENTION_IDS,
    CONVENTIONS,
    ONE_CLOSE,
    ONE_OPEN,
    ZERO_CLOSE,
    Paths,
    bars,
    linear_paths,
    linear_pnl,
)
from tests.test_walking_skeleton import (
    AAA,
    BBB,
    LONG_AND_SHORT,
    S1,
    S2,
    S3,
    S4,
    SESSIONS,
    make_config,
)
from windtunnel.kernel import (
    DividendLineRow,
    FillConvention,
    LedgerPositionRow,
    Session,
)
from windtunnel.persistence import StoredRunResult, read_run_result
from windtunnel.run import CompletedRun, run
from windtunnel.snapshot import Dividend, Split

AAA_CASH_PER_SHARE, BBB_CASH_PER_SHARE = 0.11125, 0.0729


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


def run_paths(
    data_root: Path,
    paths: Paths,
    schedule: tuple[Any, ...],
    dividends: tuple[Dividend, ...] = (),
    splits: tuple[Split, ...] = (),
    **changes: Any,
) -> tuple[CompletedRun, StoredRunResult]:
    """`tests.test_fill_conventions.run_paths` with corporate-action events."""
    snapshot_id = build_snapshot(
        data_root / "snapshots", SESSIONS, bars(paths), dividends=dividends, splits=splits
    )
    completed = run(make_config(snapshot_id, schedule, **changes), data_root=data_root)
    return completed, read_run_result(completed.run_dir)


def dividends(ex_session: Session) -> tuple[Dividend, ...]:
    return (
        Dividend(AAA, ex_session, AAA_CASH_PER_SHARE),
        Dividend(BBB, ex_session, BBB_CASH_PER_SHARE),
    )


def aaa_line(ex_session: Session) -> DividendLineRow:
    return DividendLineRow(ex_session, AAA, 100, Decimal("0.111250"), Decimal("11.12"))


def bbb_line(ex_session: Session) -> DividendLineRow:
    return DividendLineRow(ex_session, BBB, -50, Decimal("0.072900"), Decimal("-3.64"))


@pytest.mark.parametrize("convention", CONVENTIONS, ids=CONVENTION_IDS)
def test_a_dividend_is_booked_on_the_long_and_the_short_leg_at_its_ex_session(
    data_root: Path, convention: FillConvention
) -> None:
    # Hand-verifiable dividend case (ADR 0007). Under every convention the fills lie in
    # S1 or S2, so the closed ledger rows of S2 hold AAA +100 and BBB -50 at ex-session
    # S3: 11.12 - 3.64 = 7.48 enters the cash of S3, on top of the price PnL.
    completed, stored = run_paths(
        data_root,
        linear_paths(),
        LONG_AND_SHORT,
        dividends=dividends(S3),
        fill_convention=convention,
    )
    tables = stored.tables

    assert tables.dividend_lines == (aaa_line(S3), bbb_line(S3))
    cash = {row.session: row.cash for row in tables.ledger_cash}
    assert cash[S3] - cash[S2] == Decimal("7.48")
    assert completed.performance_metrics.total_net_pnl == linear_pnl(convention) + Decimal("7.48")


@pytest.mark.parametrize(
    ("convention", "expected"),
    [
        (ZERO_CLOSE, (aaa_line(S2), bbb_line(S2))),
        (ONE_OPEN, ()),
        (ONE_CLOSE, ()),
    ],
    ids=CONVENTION_IDS,
)
def test_a_fill_in_the_ex_session_gets_no_dividend(
    data_root: Path, convention: FillConvention, expected: tuple[DividendLineRow, ...]
) -> None:
    # D1 on #58, ex-session S2. Under (1, open) and (1, close) the fills of S2 are booked
    # before the mark of S2 but the ledger rows of S1 are flat: no dividend. Under
    # (0, close) the fills at close S1 are in the rows of S1, so the decision of S1 gets
    # it; this is also the positive control of the empty cases.
    _, stored = run_paths(
        data_root, CONSTANT, LONG_AND_SHORT, dividends=dividends(S2), fill_convention=convention
    )

    assert stored.tables.dividend_lines == expected


def test_a_held_position_without_a_bar_in_the_ex_session_gets_its_dividend_line(
    data_root: Path,
) -> None:
    # D1 on #58: the cash flow does not depend on the mark. AAA has no bar at S3; its
    # position is marked stale at close S2 and still gets the dividend of S3.
    paths: Paths = {
        "AAA": [("10", "10"), ("10", "10"), ("10", "10"), None, ("10", "10")],
        "BBB": CONSTANT["BBB"],
    }
    _, stored = run_paths(
        data_root,
        paths,
        LONG_AND_SHORT,
        dividends=(Dividend(AAA, S3, AAA_CASH_PER_SHARE),),
        fill_convention=ONE_OPEN,
    )

    assert stored.tables.dividend_lines == (aaa_line(S3),)
    assert LedgerPositionRow(S3, AAA, 100, Decimal("10.000000"), True) in (
        stored.tables.ledger_positions
    )


def test_zero_dividend_lines_and_unheld_instruments_are_not_booked(data_root: Path) -> None:
    # D1 on #58; only BBB -50 is held. AAA at S3 is not held: no line. BBB 0.00009 at S3:
    # -50 * 0.000090 = -0.0045 -> -0.00, not booked. BBB 0.0729 at S4 is booked: the
    # positive control.
    _, stored = run_paths(
        data_root,
        CONSTANT,
        (short_bbb(S1),),
        dividends=(
            Dividend(AAA, S3, 0.5),
            Dividend(BBB, S3, 0.00009),
            Dividend(BBB, S4, BBB_CASH_PER_SHARE),
        ),
    )

    assert stored.tables.dividend_lines == (bbb_line(S4),)


@pytest.mark.parametrize("convention", CONVENTIONS, ids=CONVENTION_IDS)
def test_a_split_changes_nothing(tmp_path: Path, convention: FillConvention) -> None:
    # Hand-verifiable split case (ADR 0007; D5 on #58): splits on the long and the short
    # leg give the fingerprint of the split-free twin path. The same path with a dividend
    # instead is the positive control: its fingerprint differs.
    def fingerprint(
        name: str, dividend_events: tuple[Dividend, ...] = (), split_events: tuple[Split, ...] = ()
    ) -> str:
        _, stored = run_paths(
            tmp_path / name,
            linear_paths(),
            LONG_AND_SHORT,
            dividend_events,
            split_events,
            fill_convention=convention,
        )
        return stored.fingerprint

    split_free = fingerprint("split-free")

    assert fingerprint("split", split_events=(Split(AAA, S3, 2.0), Split(BBB, S3, 0.1))) == (
        split_free
    )
    assert fingerprint("dividend", dividend_events=dividends(S3)) != split_free
