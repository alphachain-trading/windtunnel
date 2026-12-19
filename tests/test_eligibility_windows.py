"""Eligibility windows of ResidualPairsTrading through Run (#395; D1.2, D3.1, D3.2 on #390).

The design of `tests.pair_selection_support` (three eligible instruments ZZ, AA, MM, one
factor MKT, 200 sessions, `"engle_granger"`) with a first or last session per instrument. The
expected values come from the windowed variant of its independent numpy model (no windtunnel
code, no statsmodels): an instrument takes part in a refit iff its window covers the factor
window and the refit session is at or before its last session; a session is valid if every
factor and every instrument inside its window has a close; a pair is tested iff both legs take
part. Each design below names the wrong implementations the model separates (checked with the
model's variants and the mutation probes of the PR).

The first-bar design (J1) lists MM late, the first-session design (J2) lists ZZ at a first
session after a gap, the last-session design (E1) ends AA at a refit session.

A RuntimeWarning is an error in this module.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import date
from itertools import combinations
from pathlib import Path
from typing import Any, Final

import numpy as np
import pytest
from numpy.typing import NDArray

from tests.pair_selection_support import (
    ModelParams,
    WindowedRefit,
    WindowSpec,
    design_bars,
    selected_pairs,
    windowed_levels_at,
    windowed_logs,
    windowed_model_refit,
)
from tests.test_pair_selection import (
    CLOSES,
    ELIGIBLE,
    FACTOR,
    MODEL,
    SESSIONS,
    Traced,
    approx,
    params,
    refit_rows,
    selection,
    signals,
    traced_run,
)
from tests.test_pairs_trading import closes as close_rows
from windtunnel.kernel import Instrument, RunConfigError, Session
from windtunnel.run import load_run_config, run_config_id
from windtunnel.snapshot import Dividend

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")


def session_windows(spec: WindowSpec) -> dict[str, Any]:
    """The parameter `eligibility_windows` of a spec in rows."""
    return {
        "first_sessions": {k: SESSIONS[v] for k, v in spec.first.items()},
        "last_sessions": {k: SESSIONS[v] for k, v in spec.last.items()},
    }


def closes_copy() -> dict[str, NDArray[np.float64]]:
    return {k: v.copy() for k, v in CLOSES.items()}


def assert_run_follows_the_windowed_model(
    traced: Traced,
    closes: Mapping[str, NDArray[np.float64]],
    spec: WindowSpec,
    max_p_value: float = 0.05,
    max_pairs: int = 1,
    eligible: tuple[str, ...] = ELIGIBLE,
    model_params: ModelParams = MODEL,
) -> dict[str, int]:
    """Every refit call's `cointegration`, `fit` and `factor_fit` records and every decision's
    `signal` and `levels` records equal the windowed model's, as in
    `assert_run_follows_the_model` of `test_pair_selection`, with the participants of each
    refit and the windows: None values for an instrument that is not a participant and for a
    pair with a leg that is not, and for a level outside its window. Returns the counts of
    what the run held."""
    pairs = list(combinations(eligible, 2))
    by_session = refit_rows(traced)
    fits: dict[Session, list[dict[str, Any]]] = {}
    for fit_row in traced.trace["fit"]:
        fits.setdefault(fit_row["session"], []).append(fit_row)
    factor_fits: dict[Any, list[dict[str, Any]]] = {}
    for row in traced.trace["factor_fit"]:
        factor_fits.setdefault(row["session"], []).append(row)
    counts = {"adopted": 0, "not_adopted": 0, "z_scores": 0, "partial": 0}
    states: list[tuple[Session, WindowedRefit, tuple[int, ...]]] = []
    for session, rows in by_session.items():
        model = windowed_model_refit(closes, SESSIONS.index(session), model_params, spec)
        assert [(r["first_leg"], r["second_leg"]) for r in rows] == [tuple(p) for p in pairs]
        fit_rows, records = fits[session], factor_fits[session]
        assert [(r["first_leg"], r["second_leg"]) for r in fit_rows] == [tuple(p) for p in pairs]
        assert [(r["instrument"], r["factor"]) for r in records] == [(e, FACTOR) for e in eligible]
        if model is None:
            counts["not_adopted"] += 1
            assert all(r["fit_id"] is None and r["selected"] is False for r in rows)
            for r in rows:
                assert all(r[k] is None for k in ("hedge_ratio", "observations", "p_value"))
            assert all(fit["valid"] is False for fit in fit_rows)
            assert all(r["constant"] is None and r["loading"] is None for r in records)
            continue
        selected = selected_pairs(model.tests, max_p_value, max_pairs)
        states.append((session, model, selected))
        counts["adopted"] += 1
        counts["partial"] += len(model.participants) < len(eligible)
        assert {r["fit_id"] for r in rows} == {f"pair_selection-{session.isoformat()}"}
        assert [r["selected"] for r in rows] == [k in selected for k in range(len(pairs))]
        for row, test in zip(rows, model.tests, strict=True):
            if test is None:
                assert all(
                    row[k] is None for k in ("hedge_ratio", "observations", "statistic", "p_value")
                )
                continue
            assert row["observations"] == test.observations
            assert row["hedge_ratio"] == approx(test.hedge_ratio)
            assert row["statistic"] == approx(test.statistic)
            assert row["p_value"] == approx(test.p_value)
        assert all(fit["valid"] is True for fit in fit_rows)
        for k, fit in enumerate(fit_rows):
            if k not in selected:
                assert all(fit[x] is None for x in ("hedge_ratio", "mean", "standard_deviation"))
                continue
            test, moments = model.tests[k], model.moments[k]
            assert test is not None and moments is not None
            assert fit["hedge_ratio"] == approx(test.hedge_ratio)
            assert fit["mean"] == approx(moments[0])
            assert fit["standard_deviation"] == approx(moments[1])
        for k, record in enumerate(records):
            if k in model.participants:
                p = model.participants.index(k)
                assert record["constant"] == approx(model.constants[p])
                assert record["loading"] == approx(model.loadings[p][0])
            else:
                assert record["constant"] is None and record["loading"] is None
    levels: dict[Any, list[dict[str, Any]]] = {}
    for row in traced.trace["levels"]:
        levels.setdefault(row["session"], []).append(row)
    signal_rows = signals(traced)
    decisions = sorted({session for session, _ in signal_rows})
    assert len(signal_rows) == len(decisions) * len(pairs)
    logs, inside, valid = windowed_logs(closes, model_params, spec)
    for session in decisions:
        current = [state for state in states if state[0] <= session]
        pair_state = current[-1] if current else None
        d = SESSIONS.index(session)
        decision_levels = levels[session]
        assert [r["instrument"] for r in decision_levels] == list(eligible)
        expected_levels: list[float | None] = [None] * len(eligible)
        if pair_state is not None and valid[d]:
            values = windowed_levels_at(closes, pair_state[1], model_params, spec, d)
            for p, k in enumerate(pair_state[1].participants):
                expected_levels[k] = float(values[p]) if np.isfinite(values[p]) else None
        for k, record in enumerate(decision_levels):
            # No dividends: the log total-return index is the log close.
            expected_log = float(logs[d, k]) if valid[d] and inside[d, k] else None
            if expected_log is None:
                assert record["log_total_return_index"] is None
            else:
                assert record["log_total_return_index"] == approx(expected_log)
            level = expected_levels[k]
            if level is None:
                assert record["cumulative_residual_return"] is None
            else:
                assert record["cumulative_residual_return"] == approx(level)
        for k, pair in enumerate(pairs):
            row = signal_rows[(session, pair)]
            is_selected = pair_state is not None and k in pair_state[2]
            assert row["fit_session"] == (pair_state[0] if is_selected and pair_state else None)
            if not is_selected or not valid[d]:
                assert row["z_score"] is None
                continue
            assert pair_state is not None
            values = windowed_levels_at(closes, pair_state[1], model_params, spec, d)
            if not np.isfinite(values).all():
                # A leg of the pair outside its window has no level; the other levels may.
                i, j = (eligible.index(x) for x in pair)
                legs = [pair_state[1].participants.index(i), pair_state[1].participants.index(j)]
                if not np.isfinite(values[legs]).all():
                    assert row["z_score"] is None
                    continue
            counts["z_scores"] += 1
            z = windowed_z_score(closes, pair_state[1], spec, k, d, eligible, model_params)
            assert row["z_score"] == approx(z)
    return counts


def windowed_z_score(
    closes: Mapping[str, NDArray[np.float64]],
    refit: WindowedRefit,
    spec: WindowSpec,
    pair: int,
    row: int,
    eligible: tuple[str, ...],
    model_params: ModelParams,
) -> float:
    """The z-score of candidate pair `pair` at `row` under the refit's frozen mean and
    standard deviation, from the windowed levels of its two legs."""
    i, j = (refit.participants.index(x) for x in _legs_of(pair, eligible))
    test, moments = refit.tests[pair], refit.moments[pair]
    assert test is not None and moments is not None
    levels = windowed_levels_at(closes, refit, model_params, spec, row)
    return float((levels[i] - test.hedge_ratio * levels[j] - moments[0]) / moments[1])


def _legs_of(pair: int, eligible: tuple[str, ...]) -> tuple[int, int]:
    return list(combinations(range(len(eligible)), 2))[pair]


def open_references(traced: Traced) -> list[dict[str, Any]]:
    """The strategy references of the run's `open` records, parsed."""
    references = []
    for r in traced.tables.audit_records:
        if r.lifecycle.value == "open":
            assert r.strategy_reference is not None
            references.append(json.loads(r.strategy_reference))
    return references


def assert_references_follow_the_model(
    traced: Traced,
    closes: Mapping[str, NDArray[np.float64]],
    spec: WindowSpec,
    eligible: tuple[str, ...] = ELIGIBLE,
    model_params: ModelParams = MODEL,
) -> int:
    """Each `open`'s strategy reference holds the constants and loadings of its legs under the
    model of its refit session, at the participant position of each leg."""
    references = open_references(traced)
    for reference in references:
        refit_session = date.fromisoformat(reference["refit_session"])
        model = windowed_model_refit(
            closes, SESSIONS.index(Session(refit_session)), model_params, spec
        )
        assert model is not None
        assert set(reference["legs"]) <= set(eligible)
        for leg, values in reference["legs"].items():
            p = model.participants.index(eligible.index(leg))
            assert values["constant"] == approx(model.constants[p])
            assert values["loadings"] == {FACTOR: approx(model.loadings[p][0])}
    return len(references)


# --- The run config file reads the windows as dates -------------------------------------

HEAD: Final = """\
config_schema_version = 1
snapshot_id = "{snapshot_id}"
instruments = ["AAA", "BBB", "MKT", "SEC"]
history_start = 2026-03-05
period_start = 2026-03-13
period_end = 2026-03-19
fill_convention = {{ bar_offset = 1, price_field = "open" }}
backend = "native"
initial_capital = {{ amount = "100000.00", currency = "USD" }}

[[strategies]]
id = "residual_pairs"
component = "windtunnel.components.strategy:ResidualPairsTrading"
refit_schedule = "last_session_of_iso_week"

[strategies.params]
pair_selection = {{ kind = "fixed", pair = ["BBB", "AAA"] }}
factor_model = {{ kind = "wls", factors = ["MKT"], return_type = "log", lookback = 6, \
min_observations = 4, half_life = 1 }}
hedge = {{ kind = "ols", lookback = 7, min_observations = 5 }}
z_score = {{ kind = "frozen" }}
entry_conditions = [{{ kind = "z_threshold", entry_z = "2" }}]
exit_z = "0.5"
exits = []
"""

TAIL: Final = """
[portfolio_construction]
component = "windtunnel.components.portfolio_construction:EqualSize"
params = { gross_notional = "10000" }

[risk_manager]
component = "windtunnel.components.risk_manager:PassThrough"
params = {}

[commission]
component = "windtunnel.components.commission:IbkrFixed"
params = { per_share = "0", min_per_order = "0", max_pct_of_trade_value = "0", \
sec_fee_rate_on_sale_value = "0", taf_rate_per_share_sold = "0", taf_max_per_trade = "0", \
cat_rate_per_share = "0" }

[borrow]
component = "windtunnel.components.borrow:FlatBorrow"
params = { borrow_rate_annual = "0", day_count = "ACT/360" }

[slippage]
component = "windtunnel.components.slippage:FixedBpsSlippage"
params = { bps = "0" }
"""


def write_toml(tmp_path: Path, windows_toml: str) -> Path:
    path = tmp_path / "run_config.toml"
    text = HEAD.format(snapshot_id="ab" * 32) + windows_toml + TAIL
    path.write_text(text, encoding="utf-8")
    return path


def test_the_run_config_file_reads_the_windows_as_dates(tmp_path: Path) -> None:
    from tests.test_residual_pairs_trading import config, day, windows
    from tests.test_residual_pairs_trading import params as residual_params

    path = write_toml(
        tmp_path,
        "eligibility_windows = { first_sessions = { AAA = 2026-03-06 }, last_sessions = {} }\n",
    )
    expected = config(
        "ab" * 32,
        day(19),
        residual_params(eligibility_windows=windows(first={"AAA": day(6)})),
    )
    assert run_config_id(load_run_config(path)) == run_config_id(expected)


def test_a_run_config_file_without_the_windows_fails_before_the_run_id(tmp_path: Path) -> None:
    path = write_toml(tmp_path, "")
    with pytest.raises(RunConfigError, match="parameters must be exactly \\['eligibility_windows'"):
        run_config_id(load_run_config(path))


# --- T6: a late listing (J1) -------------------------------------------------------------
#
# MM has no bar before row 100; no windows set, so MM's window starts at its first bar. MM is
# in its window from row 100 on, so the sessions from there need MM's close, and before it
# the sessions are valid without it. The refits R = 80..159 (factor window of 61 sessions)
# start before row 100 + 1 (MM's first bar), so MM takes no part: only (ZZ, AA) is tested,
# on 61 observations (R = 129: p 0.0138779, hedge ratio 1.20498); at R = 164 the window
# starts at row 104, MM joins and all three pairs are tested (p 0.0596796 / 0.0141679 /
# 0.00393591). The old rule (one mask over every eligible instrument) adopts no refit before
# row 144 and then fits 45 observations (p 0.157281 at R = 144).
# Each wrong implementation changes values the model pins: a mask over every eligible
# instrument (the old rule, M7) leaves refits R <= 139 not adopted; joining at the first bar
# (M1) or after min_observations sessions fits non-finite returns or other observations;
# ignoring the first bar (M6) makes the sessions before row 100 invalid.


@pytest.fixture(scope="module")
def j1_closes() -> dict[str, NDArray[np.float64]]:
    closes = closes_copy()
    closes["MM"][:100] = np.nan
    return closes


@pytest.fixture(scope="module")
def j1(
    tmp_path_factory: pytest.TempPathFactory, j1_closes: dict[str, NDArray[np.float64]]
) -> Traced:
    return traced_run(tmp_path_factory.mktemp("j1") / "data", j1_closes, params())


def test_a_late_listing_joins_at_the_first_refit_whose_window_starts_after_it(
    j1: Traced, j1_closes: dict[str, NDArray[np.float64]]
) -> None:
    counts = assert_run_follows_the_windowed_model(j1, j1_closes, WindowSpec({}, {}))
    assert counts["partial"] > 0 and counts["adopted"] > 0
    assert counts["not_adopted"] == 0
    by_session = refit_rows(j1)
    # R = 129: (ZZ, AA) on 61 observations, the pairs with MM untested.
    zz_aa, zz_mm, aa_mm = by_session[SESSIONS[129]]
    assert zz_aa["observations"] == 61
    assert zz_aa["p_value"] == pytest.approx(0.0138779, rel=1e-5)
    assert zz_aa["hedge_ratio"] == pytest.approx(1.20498, rel=1e-5)
    assert zz_mm["p_value"] is None and aa_mm["p_value"] is None
    # R = 164, the first refit with MM in the factor window: all three tested.
    p_values = [r["p_value"] for r in by_session[SESSIONS[164]]]
    assert p_values == pytest.approx([0.0596796, 0.0141679, 0.00393591], rel=1e-5)
    # MM has no factor fit before it joins.
    for session, rows in (
        (s, [r for r in j1.trace["factor_fit"] if r["session"] == s]) for s in by_session
    ):
        mm = next(r for r in rows if r["instrument"] == "MM")
        assert (mm["constant"] is None) == (SESSIONS.index(session) < 164)
    assert assert_references_follow_the_model(j1, j1_closes, WindowSpec({}, {})) > 0


# --- T7: a first session after a gap (J2) ------------------------------------------------
#
# ZZ's first session is row 90 and its closes in rows 50..55 are missing. Before row 90 ZZ is
# outside its window, so the gap does not void rows 50..55; a refit joins ZZ only when its
# factor window starts at row 90 or later, so R = 80..149 fit (AA, MM) on 61 observations (R =
# 80: p 0.000674981; R = 149: p 0.0125406) and ZZ joins at R = 154 (p 0.351396 / 0.205982 /
# 0.0117336). Wrong implementations: the first session ignored fits ZZ from R = 80 on 55
# observations (p 0.296783 / 0.163477 / 0.00367743); the first session used for participation
# only (the mask over every instrument with a bar) fits (AA, MM) on 55 observations at R = 80
# (p 0.00367743).

J2: Final = WindowSpec({"ZZ": 90}, {})


@pytest.fixture(scope="module")
def j2_closes() -> dict[str, NDArray[np.float64]]:
    closes = closes_copy()
    closes["ZZ"][50:56] = np.nan
    return closes


@pytest.fixture(scope="module")
def j2(
    tmp_path_factory: pytest.TempPathFactory, j2_closes: dict[str, NDArray[np.float64]]
) -> Traced:
    strategy_params = params(eligibility_windows=session_windows(J2))
    return traced_run(tmp_path_factory.mktemp("j2") / "data", j2_closes, strategy_params)


def test_a_first_session_keeps_the_data_before_it_out_of_every_fit(
    j2: Traced, j2_closes: dict[str, NDArray[np.float64]]
) -> None:
    counts = assert_run_follows_the_windowed_model(j2, j2_closes, J2)
    assert counts["partial"] > 0 and counts["not_adopted"] == 0
    by_session = refit_rows(j2)
    first = by_session[SESSIONS[80]]
    assert first[0]["p_value"] is None and first[1]["p_value"] is None
    assert first[2]["observations"] == 61
    assert first[2]["p_value"] == pytest.approx(0.000674981, rel=1e-5)
    assert by_session[SESSIONS[149]][2]["p_value"] == pytest.approx(0.0125406, rel=1e-5)
    assert [r["p_value"] for r in by_session[SESSIONS[154]]] == pytest.approx(
        [0.351396, 0.205982, 0.0117336], rel=1e-5
    )
    assert assert_references_follow_the_model(j2, j2_closes, J2) > 0


# --- T8: a first session equals missing data before it -------------------------------------
#
# Under a rolling z-score (lookback 100, min_observations 60) with up to 3 pairs, pairs with ZZ
# are selected from R = 154 and their z-score windows reach before row 90. Run A sets ZZ's
# first session to row 90; run B has no ZZ closes before row 90 and no windows. The two runs
# have the same stored trace kinds and records: the bars before an explicit first session
# never enter a fit or a z-score window (the case of MDLZ).


def rolling_params(**changes: Any) -> dict[str, Any]:
    selection = params()["pair_selection"] | {"max_pairs": 3}
    z_score = {"kind": "rolling", "lookback": 100, "min_observations": 60}
    return params(pair_selection=selection, z_score=z_score, **changes)


def audit(traced: Traced) -> list[tuple[Any, ...]]:
    return [
        (r.intent_id, r.session, r.lifecycle, r.fate, r.exit_reason, r.strategy_reference)
        for r in traced.tables.audit_records
    ]


def test_a_first_session_is_the_same_as_no_data_before_it(tmp_path: Path) -> None:
    spec = WindowSpec({"ZZ": 90}, {})
    a = traced_run(
        tmp_path / "a" / "data", CLOSES, rolling_params(eligibility_windows=session_windows(spec))
    )
    missing = closes_copy()
    missing["ZZ"][:90] = np.nan
    b = traced_run(tmp_path / "b" / "data", missing, rolling_params())
    assert a.trace == b.trace
    assert audit(a) == audit(b)
    # The run exercises what it claims: pairs with ZZ open from its join on.
    opened = [
        (r.session, sorted(json.loads(r.strategy_reference or "{}")["legs"]))
        for r in a.tables.audit_records
        if r.lifecycle.value == "open"
    ]
    assert any("ZZ" in legs and session >= SESSIONS[154] for session, legs in opened)
    assert not any("ZZ" in legs and session < SESSIONS[154] for session, legs in opened)


def assert_nearly_equal(a: Any, b: Any) -> None:
    """Parsed JSON values equal, numbers to a relative 1e-9."""
    if isinstance(a, dict):
        assert isinstance(b, dict) and a.keys() == b.keys()
        for key in a:
            assert_nearly_equal(a[key], b[key])
    elif isinstance(a, float):
        assert a == pytest.approx(b, rel=1e-9, abs=1e-12)
    else:
        assert a == b


def test_a_dividend_at_the_first_session_leaves_only_the_index_base_apart(
    tmp_path: Path,
) -> None:
    # The mask is applied after the total-return index: with a dividend whose ex-session is the
    # first session, run A credits it (it follows a valid session), run B does not (it is at its
    # first valid session): the log total-return index of ZZ differs by a constant, and every
    # other value is the same.
    spec = WindowSpec({"ZZ": 90}, {})
    dividends = (Dividend(Instrument("ZZ"), SESSIONS[90], 1.0),)
    a = traced_run(
        tmp_path / "a" / "data",
        CLOSES,
        rolling_params(eligibility_windows=session_windows(spec)),
        dividends=dividends,
    )
    missing = closes_copy()
    missing["ZZ"][:90] = np.nan
    b = traced_run(tmp_path / "b" / "data", missing, rolling_params(), dividends=dividends)
    offset = math.log((CLOSES["ZZ"][90] + 1.0) / CLOSES["ZZ"][90])
    assert offset == pytest.approx(0.0159226411131, rel=1e-6)
    # The indices differ by a constant factor, so the floats differ in the last digits: the
    # strategy references are compared by value.
    assert [r[:5] for r in audit(a)] == [r[:5] for r in audit(b)]
    for audit_a, audit_b in zip(audit(a), audit(b), strict=True):
        if audit_a[5] is not None:
            assert_nearly_equal(json.loads(audit_a[5]), json.loads(audit_b[5]))
    assert a.trace.keys() == b.trace.keys()
    shifted = 0
    for kind in a.trace:
        assert len(a.trace[kind]) == len(b.trace[kind])
        for row_a, row_b in zip(a.trace[kind], b.trace[kind], strict=True):
            assert row_a.keys() == row_b.keys()
            for key, value_a in row_a.items():
                value_b = row_b[key]
                if (
                    kind == "levels"
                    and key == "log_total_return_index"
                    and row_a["instrument"] == "ZZ"
                    and value_a is not None
                ):
                    assert value_b is not None
                    assert value_a == pytest.approx(value_b + offset, abs=1e-12)
                    shifted += 1
                elif isinstance(value_a, float):
                    assert value_a == pytest.approx(value_b, rel=1e-9, abs=1e-12)
                else:
                    assert value_a == value_b
    assert shifted > 0


# --- T9: a last session at a refit (E1) ----------------------------------------------------
#
# AA's last session is row 139 (a Friday, a refit session) and its closes in rows 150..152 are
# missing, after its window. The decisions before row 139 are those of the run without
# windows (the same closes); the intent (AA, MM) opened at row 136 closes at row 139 with
# `end_of_eligibility` (the time stop of run_05 would close it at row 144). At R = 139 all
# three pairs are tested (p 0.347131 / 0.378311 / 0.0945689: R <= L); from R = 144 only
# (ZZ, MM), on 61 observations at R = 154 (p 0.205982), selected at R = 159 (p 0.0373937). No
# `open` has AA as a leg after row 139. Wrong implementations: a mask that ignores the window
# end voids rows 150..152 (58 observations, p 0.293918 at R = 154, nothing selected at 159);
# `R < L` tests only (ZZ, MM) at R = 139; L ignored tests the AA pairs after 139.

E1: Final = WindowSpec({}, {"AA": 139})


@pytest.fixture(scope="module")
def e1_closes() -> dict[str, NDArray[np.float64]]:
    closes = closes_copy()
    closes["AA"][150:153] = np.nan
    return closes


@pytest.fixture(scope="module")
def e1(
    tmp_path_factory: pytest.TempPathFactory, e1_closes: dict[str, NDArray[np.float64]]
) -> Traced:
    strategy_params = params(eligibility_windows=session_windows(E1))
    return traced_run(tmp_path_factory.mktemp("e1") / "data", e1_closes, strategy_params)


def test_a_last_session_closes_the_intents_and_ends_the_participation(
    e1: Traced, e1_closes: dict[str, NDArray[np.float64]], tmp_path: Path
) -> None:
    baseline = traced_run(tmp_path / "data", CLOSES, params())
    cutoff = SESSIONS[139]
    assert [r for r in audit(e1) if r[1] < cutoff] == [r for r in audit(baseline) if r[1] < cutoff]
    assert ("pair-9", cutoff, "end_of_eligibility") in close_rows(e1.tables)
    counts = assert_run_follows_the_windowed_model(e1, e1_closes, E1)
    assert counts["partial"] > 0
    by_session = refit_rows(e1)
    assert [r["p_value"] for r in by_session[SESSIONS[139]]] == pytest.approx(
        [0.347131, 0.378311, 0.0945689], rel=1e-5
    )
    after = by_session[SESSIONS[144]]
    assert after[0]["p_value"] is None and after[2]["p_value"] is None
    assert after[1]["p_value"] == pytest.approx(0.0543508, rel=1e-5)
    assert by_session[SESSIONS[154]][1]["observations"] == 61
    assert by_session[SESSIONS[154]][1]["p_value"] == pytest.approx(0.205982, rel=1e-5)
    assert by_session[SESSIONS[159]][1]["p_value"] == pytest.approx(0.0373937, rel=1e-5)
    assert by_session[SESSIONS[159]][1]["selected"] is True
    for r in e1.tables.audit_records:
        if r.lifecycle.value == "open" and r.session >= cutoff:
            assert "AA" not in json.loads(r.strategy_reference or "{}")["legs"]
    assert assert_references_follow_the_model(e1, e1_closes, E1) > 0


# --- T10: a gap in an instrument that is inside its window but not yet a participant -----
#
# J1 with MM also missing in rows 120..122, inside MM's window (it has listed at row 100) and
# before MM joins (R = 164). The validity mask is one over every factor and every eligible
# instrument inside its window (D3 on #395), at a refit and at a decision alike: rows 120..122
# are invalid for every pair, so no z-score there, and the returns of the legs between the
# valid rows 119 and 123 are one multi-session return, in the levels of every later decision.
# A mask over the participants and the factors only gives the legs three more returns and the
# sessions 120..122 a z-score.


@pytest.fixture(scope="module")
def j3_closes(j1_closes: dict[str, NDArray[np.float64]]) -> dict[str, NDArray[np.float64]]:
    closes = {k: v.copy() for k, v in j1_closes.items()}
    closes["MM"][120:123] = np.nan
    return closes


def test_a_gap_in_a_non_participant_inside_its_window_voids_the_session_for_every_pair(
    tmp_path: Path, j3_closes: dict[str, NDArray[np.float64]]
) -> None:
    result = traced_run(tmp_path / "data", j3_closes, params())
    spec = WindowSpec({}, {})
    counts = assert_run_follows_the_windowed_model(result, j3_closes, spec)
    assert counts["partial"] > 0 and counts["z_scores"] > 0
    rows = [r for r in result.trace["signal"] if r["session"] in SESSIONS[120:123]]
    assert rows and all(r["z_score"] is None for r in rows)
    assert assert_references_follow_the_model(result, j3_closes, spec) > 0


# --- T11: a non-participant before the participants -----------------------------------------
#
# Four eligible instruments (XX, AA, MM, ZZ), XX listed at row 150: it takes part in no refit
# (R <= 199, a window start of 150 needs R >= 211), so the participants AA, MM, ZZ are at
# positions 0..2 of the fit and at the eligible indices 1..3. With `max_p_value` 0.002 only
# (AA, MM) is ever selected (the pair of the design with the strongest cointegration), so a
# position taken as the eligible index is in range for the pair (it reads MM and ZZ) and the
# opens' strategy references hold another instrument's values. The same fault in the factor
# fit records (a row by eligible index) reads out of range at the last participant: it is loud
# whatever the design.

E4: Final = ("XX", "AA", "MM", "ZZ")
MODEL4: Final = ModelParams(
    eligible=E4,
    factors=(FACTOR,),
    factor_lookback=60,
    factor_min_observations=40,
    half_life=30,
    hedge_lookback=61,
    hedge_min_observations=40,
    lags=1,
)


def test_a_non_participant_before_the_participants_leaves_their_positions_alone(
    tmp_path: Path,
) -> None:
    closes = closes_copy()
    closes["XX"] = design_bars(SESSIONS, ("XX", "Y1", "Y2"), FACTOR, seed=2)["XX"].copy()
    closes["XX"][:150] = np.nan
    strategy_params = params(
        pair_selection=selection(eligible=list(E4), max_pairs=1, max_p_value="0.002"),
    )
    result = traced_run(tmp_path / "data", closes, strategy_params, instruments=(*E4, FACTOR))
    spec = WindowSpec({}, {})
    counts = assert_run_follows_the_windowed_model(
        result, closes, spec, max_p_value=0.002, eligible=E4, model_params=MODEL4
    )
    assert counts["adopted"] > 0 and counts["partial"] == counts["adopted"]
    opens = assert_references_follow_the_model(
        result, closes, spec, eligible=E4, model_params=MODEL4
    )
    assert opens > 0
