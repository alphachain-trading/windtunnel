"""The causality contract test through Run (#66; ADR 0001, Enforcement; ADR 0007,
Causality contract test).

A baseline run of the Probe strategy; then for every cut point t of the period the
snapshot's data after t is perturbed and written through the snapshot writer, the same
run config reruns on the copy, and every result row up to t must be unchanged (ADR 0001).
Parametrized over the native backend's fill conventions. All values are invented.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, fields, replace
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import pytest

from tests.components.probe_strategy import ProbeViolationError
from tests.cost_configs import borrow, commission, slippage
from tests.synthetic_snapshots import CLOSE_TIME, TIMEZONE, build_snapshot
from tests.test_fill_conventions import CONVENTION_IDS, CONVENTIONS
from windtunnel.kernel import (
    AuditRecordRow,
    ComponentConfig,
    FateKind,
    FillConvention,
    InitialCapital,
    Instrument,
    RefitSchedule,
    ResultTables,
    RunConfig,
    Session,
    StrategyEntry,
)
from windtunnel.persistence import read_run_result
from windtunnel.persistence.run_result_store import SCHEMAS
from windtunnel.run import run
from windtunnel.snapshot import Bar, Dividend, Split

INSTRUMENTS: Final = (Instrument("AAA"), Instrument("BBB"), Instrument("CCC"))
AAA, BBB, CCC = INSTRUMENTS


def _weekdays(start: date, n: int) -> tuple[Session, ...]:
    days = (start + timedelta(days=k) for k in range(3 * n))
    return tuple(Session(d) for d in days if d.weekday() < 5)[:n]


# 15 weekdays: 3 sessions of history, the 10-session period P0..P9, and 2 trailing
# sessions after the period end, so the last cut point has data after it too (D9 on #66).
CALENDAR: Final = _weekdays(date(2026, 3, 2), 15)
HISTORY, P = CALENDAR[:3], CALENDAR[3:13]


def baseline_bars() -> list[Bar]:
    """Prices in 10-100 with open != close and every close different from the previous."""
    bars = []
    for j, instrument in enumerate(INSTRUMENTS):
        for k, session in enumerate(CALENDAR):
            close = round(20 + 25 * j + 0.4 * k + 0.1 * (k % 3), 2)
            open_ = round(close - 0.25, 2)
            bars.append(
                Bar(
                    instrument=instrument,
                    session=session,
                    open=open_,
                    high=round(max(open_, close) + 0.3, 2),
                    low=round(min(open_, close) - 0.3, 2),
                    close=close,
                    volume=float(10_000 + 250 * k + 1_000 * j),
                )
            )
    return bars


# One dividend and one split before the middle of the period (between P4 and P5) and one
# of each after it (D5 on #66); the CCC dividend falls on the short leg.
BASELINE_DIVIDENDS: Final = (Dividend(BBB, P[2], 0.5), Dividend(CCC, P[7], 0.8))
BASELINE_SPLITS: Final = (Split(CCC, P[3], 2.0), Split(AAA, P[8], 3.0))


class Perturbation(StrEnum):
    """The leak classes of ADR 0007, Causality contract test, Perturbations."""

    BARS = "bars"
    EVENTS = "events"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class SnapshotData:
    bars: tuple[Bar, ...]
    dividends: tuple[Dividend, ...]
    splits: tuple[Split, ...]


BASELINE: Final = SnapshotData(tuple(baseline_bars()), BASELINE_DIVIDENDS, BASELINE_SPLITS)


def factor(session: Session, instrument: Instrument) -> float:
    """1 + k/100 with k in 1..13, varying per (instrument, session); never 1 (D5 on #66)."""
    k = 1 + (5 * CALENDAR.index(session) + 3 * INSTRUMENTS.index(instrument)) % 13
    return 1 + k / 100


def perturbed(t: Session, perturbations: Sequence[Perturbation]) -> SnapshotData:
    """`BASELINE` with every value after t perturbed by `perturbations` (D5 on #66)."""
    bars, dividends, splits = BASELINE.bars, BASELINE.dividends, BASELINE.splits
    after = CALENDAR[CALENDAR.index(t) + 1 :]
    if Perturbation.BARS in perturbations:
        bars = tuple(_scaled(b) if b.session > t else b for b in bars)
    if Perturbation.EVENTS in perturbations:
        # An event's available_at is the open of its ex-session, so "after close t" is
        # "ex-session after t".
        dividends = (
            *(
                replace(d, cash_per_share=d.cash_per_share * 1.5) if d.ex_session > t else d
                for d in dividends
            ),
            Dividend(AAA, after[0], 0.25),
        )
        splits = compensated(t, splits)
    if Perturbation.MISSING in perturbations:
        # One instrument per affected session, so an open at t still fills a leg at t+1.
        dropped = {(s, INSTRUMENTS[CALENDAR.index(s) % len(INSTRUMENTS)]) for s in after[::2]}
        bars = tuple(b for b in bars if (b.session, b.instrument) not in dropped)
    return SnapshotData(bars, dividends, splits)


# k of the compensating pair (ADR 0007, Perturbations): a power of 2, so k * ratio and
# 1/k are exact floats.
SPLIT_K: Final = 2.0


def compensated(t: Session, splits: tuple[Split, ...]) -> tuple[Split, ...]:
    """`splits` with the first split whose ex-session is after t (so its `available_at`,
    the open of its ex-session, is after t) multiplied by k and a split with ratio 1/k
    added on the calendar's last session (ADR 0007, Perturbations; D4 on #408).

    The pair leaves the cumulative split factor unchanged at every session up to t, so
    the commission charged up to t (ADR 0001, Point-in-time units) is unchanged, while the
    split events after t differ.
    """
    later = sorted((s for s in splits if s.ex_session > t), key=lambda s: s.ex_session)
    if not later:
        return splits
    first = later[0]
    return (
        *(replace(s, ratio=s.ratio * SPLIT_K) if s == first else s for s in splits),
        Split(first.instrument, CALENDAR[-1], 1 / SPLIT_K),
    )


def _scaled(bar: Bar) -> Bar:
    f = factor(bar.session, bar.instrument)
    values = {name: getattr(bar, name) * f for name in ("open", "high", "low", "close", "volume")}
    return replace(bar, **values)


PASS_THROUGH: Final = ComponentConfig("windtunnel.components.risk_manager:PassThrough", {})


def run_config(
    snapshot_id: str, convention: FillConvention, risk_manager: ComponentConfig = PASS_THROUGH
) -> RunConfig:
    return RunConfig(
        config_schema_version=1,
        snapshot_id=snapshot_id,
        instruments=INSTRUMENTS,
        history_start=HISTORY[0],
        period_start=P[0],
        period_end=P[-1],
        fill_convention=convention,
        backend="native",
        initial_capital=InitialCapital(Decimal("1000000.00"), "USD"),
        strategies=(
            StrategyEntry(
                id="probe",
                component="tests.components.probe_strategy:ProbeStrategy",
                refit_schedule=RefitSchedule.NEVER,
                params={
                    "instruments": tuple(str(i) for i in INSTRUMENTS),
                    "close_time": CLOSE_TIME.isoformat(),
                    "timezone": TIMEZONE,
                },
            ),
        ),
        portfolio_construction=ComponentConfig(
            "windtunnel.components.portfolio_construction:EqualSize",
            {"gross_notional": "1000000"},
        ),
        risk_manager=risk_manager,
        # Non-zero costs, so cost lines (borrow included) are guarded too (D9 on #66).
        commission=commission(
            per_share="0.005",
            min_per_order="1.00",
            max_pct_of_trade_value="0.01",
            sec_fee_rate_on_sale_value="0.0000278",
            taf_rate_per_share_sold="0.000166",
            taf_max_per_trade="8.30",
            cat_rate_per_share="0.000035",
        ),
        borrow=borrow("0.05", "ACT/360"),
        slippage=slippage("5"),
    )


def run_on(
    data_root: Path,
    data: SnapshotData,
    convention: FillConvention,
    risk_manager: ComponentConfig = PASS_THROUGH,
) -> ResultTables:
    snapshot_id = build_snapshot(
        data_root / "snapshots", CALENDAR, data.bars, data.dividends, data.splits
    )
    completed = run(run_config(snapshot_id, convention, risk_manager), data_root=data_root)
    return read_run_result(completed.run_dir).tables


# --- The assertion of ADR 0001 ----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rule:
    """How one result table is compared up to cut point t.

    Rows whose `session` column is at or before t are compared. The `fill_side` columns
    describe what happened at the row's fill slot; they are compared only when that slot
    (`fill_session`) is at or before t, i.e. at or before close t (ADR 0001).
    """

    session: str
    fill_side: tuple[str, ...]


RULES: Final[dict[str, Rule]] = {
    "ledger_cash": Rule("session", ()),
    "ledger_positions": Rule("session", ()),
    "cost_lines": Rule("session", ()),
    "dividend_lines": Rule("session", ()),
    "orders": Rule("decision_session", ("status", "expiry_reason")),
    "fills": Rule("session", ()),
    "audit_records": Rule("session", ()),
    "audit_legs": Rule("session", ()),
    "allocations": Rule("session", ("outcome", "expiry_reason", "price", "commission_share")),
}


def up_to(tables: ResultTables, name: str, t: Session) -> list[dict[str, Any]]:
    """The rows of table `name` keyed by a session at or before t, each as the columns
    that must not depend on data after t."""
    rule = RULES.get(name)
    if rule is None:
        pytest.fail(f"result table {name!r} has no comparison rule (D11 on #66)")
    rows = []
    for row in getattr(tables, name):
        if getattr(row, rule.session) > t:
            continue
        fill_session = getattr(row, "fill_session", None) if rule.fill_side else None
        settled = fill_session is not None and fill_session <= t
        rows.append(
            {
                f.name: getattr(row, f.name)
                for f in fields(row)
                if settled or f.name not in rule.fill_side
            }
        )
    return rows


def assert_unchanged_up_to(t: Session, baseline: ResultTables, other: ResultTables) -> None:
    # Driven by the store's schemas, so a new result table cannot go unchecked (D11 on #66).
    for name in SCHEMAS:
        assert up_to(other, name, t) == up_to(baseline, name, t), f"{name} up to {t}"


def probe_record(tables: ResultTables, session: Session) -> AuditRecordRow:
    (record,) = (r for r in tables.audit_records if r.session == session)
    return record


def assert_reaches_the_probe(t: Session, baseline: ResultTables, other: ResultTables) -> None:
    """The positive control (D6 on #66): the decision at t+1 differs in its stored
    strength and in its leg targets, so a leak would reach quantities, not only strength."""
    following = P[P.index(t) + 1]
    assert probe_record(other, following).strength != probe_record(baseline, following).strength
    assert targets(other, following) != targets(baseline, following)


def targets(tables: ResultTables, session: Session) -> dict[Instrument, int | None]:
    return {leg.instrument: leg.target for leg in tables.audit_legs if leg.session == session}


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.mark.parametrize("convention", CONVENTIONS, ids=CONVENTION_IDS)
def test_data_after_t_changes_no_result_up_to_t(
    data_root: Path, convention: FillConvention
) -> None:
    baseline = run_on(data_root, BASELINE, convention)
    assert [r.session for r in baseline.audit_records] == list(P)
    for t in P:
        other = run_on(data_root, perturbed(t, tuple(Perturbation)), convention)
        assert_unchanged_up_to(t, baseline, other)
        if t != P[-1]:
            assert_reaches_the_probe(t, baseline, other)


# The gross exposure cap binds on the baseline's targets (gross notional 999879.3 to
# 999975.4 at the decision close), so the Risk manager's reads of the data view decide
# compared rows (ADR 0007, Obligation). P0 must pass: a vetoed `open` of the Probe
# strategy would fail its next `update`. The intent cap never binds (EqualSize N = 1000000).
EXPOSURE_LIMITS: Final = ComponentConfig(
    "windtunnel.components.risk_manager:ExposureLimits",
    {"max_intent_gross_notional": "1000000", "max_gross_exposure": "999920"},
)
EXPECTED_FATES: Final = (
    FateKind.PASSED,
    FateKind.PASSED,
    FateKind.VETOED,
    FateKind.VETOED,
    FateKind.PASSED,
    FateKind.VETOED,
    FateKind.PASSED,
    FateKind.PASSED,
    FateKind.PASSED,
    FateKind.VETOED,
)


@pytest.mark.parametrize("convention", CONVENTIONS, ids=CONVENTION_IDS)
def test_exposure_limits_pass_the_causality_contract_with_a_binding_cap(
    data_root: Path, convention: FillConvention
) -> None:
    baseline = run_on(data_root, BASELINE, convention, EXPOSURE_LIMITS)
    assert [r.session for r in baseline.audit_records] == list(P)
    assert tuple(r.fate for r in baseline.audit_records) == EXPECTED_FATES
    assert all(
        r.reason is not None and r.reason.startswith("gross exposure ")
        for r in baseline.audit_records
        if r.fate is FateKind.VETOED
    )
    for t in P:
        other = run_on(data_root, perturbed(t, tuple(Perturbation)), convention, EXPOSURE_LIMITS)
        assert_unchanged_up_to(t, baseline, other)
        if t != P[-1]:
            assert_reaches_the_probe(t, baseline, other)


@pytest.mark.parametrize("perturbation", tuple(Perturbation), ids=str)
@pytest.mark.parametrize("convention", CONVENTIONS, ids=CONVENTION_IDS)
def test_each_perturbation_reaches_the_probe(
    data_root: Path, convention: FillConvention, perturbation: Perturbation
) -> None:
    # D9 on #66 (Q1): each leak class alone changes the next decision, at t = P4.
    t = P[4]
    baseline = run_on(data_root, BASELINE, convention)
    other = run_on(data_root, perturbed(t, (perturbation,)), convention)
    assert_unchanged_up_to(t, baseline, other)
    assert_reaches_the_probe(t, baseline, other)


def test_a_later_split_alone_changes_the_commission_up_to_t(data_root: Path) -> None:
    # Positive control of the compensating pair (D4 on #408): changing the ratio of the
    # AAA split at P8 alone changes the cumulative split factor of AAA up to t = P4, so
    # the commission charged on its fills up to t differs.
    t = P[4]
    single_change = tuple(
        replace(s, ratio=s.ratio * SPLIT_K) if s.ex_session > t else s for s in BASELINE.splits
    )
    baseline = run_on(data_root, BASELINE, CONVENTIONS[0])
    other = run_on(data_root, replace(BASELINE, splits=single_change), CONVENTIONS[0])
    assert up_to(other, "cost_lines", t) != up_to(baseline, "cost_lines", t)


def test_the_probe_fails_the_run_on_an_event_available_after_its_close(
    data_root: Path,
) -> None:
    # Positive control of the probe's in-run event check (D3 on #66): a close time
    # before the calendar's open makes the BBB dividend, available at the open of its
    # ex-session P2, visible after the probe's close of P2.
    snapshot_id = build_snapshot(
        data_root / "snapshots", CALENDAR, BASELINE.bars, BASELINE.dividends, BASELINE.splits
    )
    config = run_config(snapshot_id, CONVENTIONS[0])
    (entry,) = config.strategies
    early = replace(entry, params={**entry.params, "close_time": "09:00:00"})
    with pytest.raises(ProbeViolationError, match=f"decide on {P[2]}: events available after"):
        run(replace(config, strategies=(early,)), data_root=data_root)
