"""Sectors of ResidualPairsTrading through Run (#396; D3.3, D3.4 on #390).

The design `sector_design` of `tests.pair_selection_support`: six eligible instruments in two
sectors (tech: ZZ, AA, MM on SF1; energy: QQ, BB, NN on SF2) listed in an interleaved
`eligible` order (QQ, ZZ, AA, BB, MM, NN), the market factor MKT common to both. MS1 has no
gap; MS2 lists SF2 at row 100 and misses SF2 on rows 172..192, ZZ on rows 128, 134 (a refit
session), 140 and 141, and SF1 on rows 170 and 171. The expected values come from the
independent numpy model of `tests.pair_selection_support`, not from windtunnel or statsmodels;
the pinned numbers to six digits come from its scratch run in the PR of #396.

A RuntimeWarning is an error in this module.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

import numpy as np
import pytest
from numpy.typing import NDArray

from tests.pair_selection_support import (
    NO_WINDOWS,
    SECTOR_ELIGIBLE,
    SECTOR_SPECS,
    model_groups,
    sector_design,
    windowed_model_refit,
)
from tests.test_eligibility_windows import HEAD, TAIL, open_references
from tests.test_pair_selection import (
    MODEL,
    SESSIONS,
    Traced,
    approx,
    assert_run_follows_the_model,
    config,
    date_of,
    params,
    pinned,
    refit_rows,
    selection,
    signals,
    traced_run,
)
from windtunnel.kernel import RunConfigError, Session
from windtunnel.run import RunError, load_run_config, run_config_id
from windtunnel.run.normalization import normalize_run_config

pytestmark = pytest.mark.filterwarnings("error::RuntimeWarning")

MODEL_MS: Final = replace(MODEL, eligible=SECTOR_ELIGIBLE, sectors=SECTOR_SPECS)
UNIVERSE: Final = (*SECTOR_ELIGIBLE, "MKT", "SF1", "SF2")
TECH: Final = {"name": "tech", "sector_factor": "SF1", "instruments": ["ZZ", "AA", "MM"]}
ENERGY: Final = {"name": "energy", "sector_factor": "SF2", "instruments": ["QQ", "BB", "NN"]}
PAIRS_MS: Final = (
    ("QQ", "BB"),
    ("QQ", "NN"),
    ("ZZ", "AA"),
    ("ZZ", "MM"),
    ("AA", "MM"),
    ("BB", "NN"),
)
ENERGY_PAIRS: Final = (("QQ", "BB"), ("QQ", "NN"), ("BB", "NN"))


def sector_params(**changes: Any) -> dict[str, Any]:
    """Tech is listed before energy, so that the sort by name differs from the listing."""
    base = params(
        pair_selection=selection(eligible=list(SECTOR_ELIGIBLE)),
        sectors=[TECH, ENERGY],
    )
    return base | changes


def ms2_closes() -> dict[str, NDArray[np.float64]]:
    closes = sector_design(SESSIONS)
    closes["SF2"][:100] = np.nan
    closes["SF2"][172:193] = np.nan
    for row in (128, 134, 140, 141):
        closes["ZZ"][row] = np.nan
    closes["SF1"][170:172] = np.nan
    return closes


MS1: Final = sector_design(SESSIONS)
MS2: Final = ms2_closes()


@pytest.fixture(scope="module")
def ms1(tmp_path_factory: pytest.TempPathFactory) -> Traced:
    root = tmp_path_factory.mktemp("sectors_ms1") / "data"
    return traced_run(root, MS1, sector_params(), instruments=UNIVERSE)


@pytest.fixture(scope="module")
def ms2(tmp_path_factory: pytest.TempPathFactory) -> Traced:
    root = tmp_path_factory.mktemp("sectors_ms2") / "data"
    return traced_run(root, MS2, sector_params(), instruments=UNIVERSE)


def candidate_pairs_of(rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(r["first_leg"], r["second_leg"]) for r in rows]


def rows_of(trace: tuple[dict[str, Any], ...], kind: str) -> dict[Session, list[dict[str, Any]]]:
    by_session: dict[Session, list[dict[str, Any]]] = {}
    for row in trace:
        by_session.setdefault(row["session"], []).append(row)
    return by_session


# --- T1: the candidate pairs -------------------------------------------------------------


def test_candidate_pairs_form_only_within_a_sector_in_eligible_order(ms1: Traced) -> None:
    expected = list(PAIRS_MS)
    for kind in ("cointegration", "fit"):
        for rows in rows_of(ms1.trace[kind], kind).values():
            assert candidate_pairs_of(rows) == expected
    for rows in rows_of(ms1.trace["signal"], "signal").values():
        assert candidate_pairs_of(rows) == expected
    # Eligible-instrument-major, the factors of the instrument's sector: the market factor,
    # then its sector factor.
    for rows in rows_of(ms1.trace["factor_fit"], "factor_fit").values():
        assert [(r["instrument"], r["factor"]) for r in rows] == [
            ("QQ", "MKT"),
            ("QQ", "SF2"),
            ("ZZ", "MKT"),
            ("ZZ", "SF1"),
            ("AA", "MKT"),
            ("AA", "SF1"),
            ("BB", "MKT"),
            ("BB", "SF2"),
            ("MM", "MKT"),
            ("MM", "SF1"),
            ("NN", "MKT"),
            ("NN", "SF2"),
        ]


# --- T2: every record equals the sector model ---------------------------------------------
#
# Both sectors refit on every session, with three participants each, so their fit IDs are the
# same strings; a cache keyed by the fit ID alone, or another sector's factor, changes values.


def test_a_two_sector_run_follows_the_sector_model(ms1: Traced) -> None:
    counts = assert_run_follows_the_model(ms1, MS1, MODEL_MS, 0.05)
    assert counts["z_scores"] == 169
    first = refit_rows(ms1)[date_of("2026-04-27")]
    by_pair = {(r["first_leg"], r["second_leg"]): r for r in first}
    for pair, p_value in (
        (("ZZ", "AA"), 0.159027),
        (("ZZ", "MM"), 0.01145),
        (("AA", "MM"), 0.003594),
        (("QQ", "BB"), 0.078851),
        (("QQ", "NN"), 0.080889),
        (("BB", "NN"), 0.004413),
    ):
        assert by_pair[pair]["p_value"] == pinned(p_value)
        assert by_pair[pair]["observations"] == 61
    assert [pair for pair, r in by_pair.items() if r["selected"]] == [("AA", "MM"), ("BB", "NN")]


# --- T3: max_pairs per sector -------------------------------------------------------------


def test_max_pairs_applies_per_sector(ms1: Traced) -> None:
    both = []
    for session, rows in refit_rows(ms1).items():
        selected = {(r["first_leg"], r["second_leg"]) for r in rows if r["selected"]}
        in_tech = [p for p in selected if p not in ENERGY_PAIRS]
        in_energy = [p for p in selected if p in ENERGY_PAIRS]
        assert len(in_tech) <= 1 and len(in_energy) <= 1
        if in_tech and in_energy:
            both.append(session)
    assert len(both) == 10 and both[0] == date_of("2026-04-27")


# --- T4: the opens carry the factors of their sector --------------------------------------


def test_an_open_carries_the_loadings_of_its_sectors_factors(ms1: Traced) -> None:
    references = open_references(ms1)
    groups = {g.name: g for g in model_groups(MODEL_MS)}
    sectors_seen = set()
    for reference in references:
        refit_session = date_of(reference["refit_session"])
        for leg, values in reference["legs"].items():
            group = next(g for g in groups.values() if leg in g.members)
            sectors_seen.add(group.name)
            model = windowed_model_refit(
                MS1, SESSIONS.index(refit_session), MODEL_MS, NO_WINDOWS, group
            )
            assert model is not None
            p = model.participants.index(leg)
            assert set(values["loadings"]) == set(model.factors)
            assert set(values["loadings"]) == {"MKT", "SF1" if group.name == "tech" else "SF2"}
            assert values["constant"] == approx(model.constants[p])
            for j, factor in enumerate(model.factors):
                assert values["loadings"][factor] == approx(model.loadings[p][j])
    assert sectors_seen == {"tech", "energy"}


# --- T5, T6: a sector takes part once its sector factor starts; it keeps its state ---------


def test_a_sector_takes_part_once_its_sector_factor_covers_the_factor_window(ms2: Traced) -> None:
    assert_run_follows_the_model(ms2, MS2, MODEL_MS, 0.05)
    # Energy is adopted from 2026-08-21 on, until its refit has too few returns (2026-10-02).
    first_energy, last_energy = date_of("2026-08-21"), date_of("2026-09-25")
    for session, rows in refit_rows(ms2).items():
        for row in rows:
            in_energy = (row["first_leg"], row["second_leg"]) in ENERGY_PAIRS
            adopted = first_energy <= session <= last_energy
            assert (row["fit_id"] is not None) == (not in_energy or adopted)
    fits = rows_of(ms2.trace["fit"], "fit")
    for session, rows in fits.items():
        for row in rows:
            in_energy = (row["first_leg"], row["second_leg"]) in ENERGY_PAIRS
            assert row["valid"] is (not in_energy or first_energy <= session <= last_energy)
    # Energy has no fitted state before it selects a pair (2026-08-28), tech does.
    for (session, pair), row in signals(ms2).items():
        if pair in ENERGY_PAIRS and session < date_of("2026-08-28"):
            assert row["fit_session"] is None
    assert any(
        row["fit_session"] is not None
        for (session, pair), row in signals(ms2).items()
        if pair == ("AA", "MM") and session < first_energy
    )


def test_a_sector_that_is_not_adopted_keeps_its_fitted_state(ms2: Traced) -> None:
    """Energy has too few returns at the refit of 2026-10-02 (SF2 misses rows 172..192): its
    records are None and not valid, its pair keeps the fit of 2026-09-25 on the decisions of
    2026-10-02 and 2026-10-09, and tech's pair is refit on 2026-10-02. Run refits no more on
    the last session of the period, so 2026-10-09 has the fit of 2026-10-02."""
    by_signal = signals(ms2)
    for row in refit_rows(ms2)[date_of("2026-10-02")]:
        in_energy = (row["first_leg"], row["second_leg"]) in ENERGY_PAIRS
        assert (row["fit_id"] is None) == in_energy
    for row in rows_of(ms2.trace["fit"], "fit")[date_of("2026-10-02")]:
        assert row["valid"] is ((row["first_leg"], row["second_leg"]) not in ENERGY_PAIRS)
    for record in rows_of(ms2.trace["factor_fit"], "factor_fit")[date_of("2026-10-02")]:
        assert (record["constant"] is None) == (record["instrument"] in {"QQ", "BB", "NN"})
    for session, z_energy, z_tech in (
        ("2026-10-02", 0.798751, 0.45976),
        ("2026-10-09", -0.137072, 1.742848),
    ):
        energy = by_signal[(date_of(session), ("BB", "NN"))]
        tech = by_signal[(date_of(session), ("AA", "MM"))]
        assert energy["fit_session"] == date_of("2026-09-25")
        assert energy["z_score"] == pinned(z_energy)
        assert tech["fit_session"] == date_of("2026-10-02")
        assert tech["z_score"] == pinned(z_tech)


# --- T7: a gap in one instrument keeps the session for the pairs without it ---------------


def test_a_gap_in_one_instrument_keeps_the_session_for_the_pairs_without_it(ms2: Traced) -> None:
    by_session = refit_rows(ms2)
    for session, zz, mm in (
        ("2026-07-03", 60, 61),
        ("2026-07-10", 59, 61),
        ("2026-07-17", 59, 61),
        ("2026-07-24", 57, 61),
    ):
        observations = {
            (r["first_leg"], r["second_leg"]): r["observations"]
            for r in by_session[date_of(session)]
        }
        assert observations[("ZZ", "AA")] == observations[("ZZ", "MM")] == zz
        assert observations[("AA", "MM")] == mm
    by_signal = signals(ms2)
    for session, fit_session, z in (
        ("2026-07-02", "2026-06-26", -2.184891),
        ("2026-07-10", "2026-07-10", 0.693159),
        ("2026-07-20", "2026-07-17", 1.115871),
        ("2026-07-21", "2026-07-17", 0.373903),
    ):
        row = by_signal[(date_of(session), ("AA", "MM"))]
        assert row["fit_session"] == date_of(fit_session)
        assert row["z_score"] == pinned(z)
    # The `levels` records follow the sector mask: none for tech on ZZ's gap sessions.
    levels = rows_of(ms2.trace["levels"], "levels")
    for row_index in (128, 134, 140, 141):
        for record in levels[SESSIONS[row_index]]:
            if record["instrument"] in {"ZZ", "AA", "MM"}:
                assert record["log_total_return_index"] is None
                assert record["cumulative_residual_return"] is None
            else:
                assert record["log_total_return_index"] is not None
    # The factor fit's sample lacks ZZ's gap rows for every tech instrument: the constants
    # equal the model's (`assert_run_follows_the_model`, above).
    assert_run_follows_the_model(ms2, MS2, MODEL_MS, 0.05)


# --- T8: a sector factor's gap voids only its sector --------------------------------------


def test_a_sector_factor_gap_voids_only_its_sector(ms2: Traced) -> None:
    by_signal = signals(ms2)
    for session, z in (("2026-08-31", 1.279171), ("2026-09-01", 1.107068)):
        assert by_signal[(date_of(session), ("AA", "MM"))]["z_score"] is None
        assert by_signal[(date_of(session), ("BB", "NN"))]["z_score"] == pinned(z)
    energy = [
        r["observations"]
        for r in refit_rows(ms2)[date_of("2026-09-04")]
        if (r["first_leg"], r["second_leg"]) in ENERGY_PAIRS
    ]
    assert energy == [58, 58, 58]


# --- T9: one sector equals no sectors with the sector factor appended ---------------------


def _factor_model(factors: list[str]) -> dict[str, Any]:
    return {
        "kind": "wls",
        "factors": factors,
        "return_type": "log",
        "lookback": 60,
        "min_observations": 40,
        "half_life": 30,
    }


def test_one_sector_equals_no_sectors_with_the_sector_factor_appended_under_engle_granger(
    tmp_path: Path,
) -> None:
    closes = {k: v for k, v in MS1.items() if k in {"ZZ", "AA", "MM", "MKT", "SF1"}}
    universe = ("ZZ", "AA", "MM", "MKT", "SF1")
    eligible = selection(eligible=["ZZ", "AA", "MM"])
    one = {"name": "tech", "sector_factor": "SF1", "instruments": ["ZZ", "AA", "MM"]}
    a = traced_run(
        tmp_path / "a" / "data",
        closes,
        params(pair_selection=eligible, factor_model=_factor_model(["MKT", "SF1"])),
        instruments=universe,
    )
    b = traced_run(
        tmp_path / "b" / "data",
        closes,
        params(pair_selection=eligible, factor_model=_factor_model(["MKT"]), sectors=[one]),
        instruments=universe,
    )
    assert a.trace == b.trace
    assert a.tables.audit_records == b.tables.audit_records
    assert any(r.lifecycle.value == "open" for r in a.tables.audit_records)


def test_one_sector_equals_no_sectors_with_the_sector_factor_appended_under_fixed(
    tmp_path: Path,
) -> None:
    from tests.test_residual_pairs_trading import (
        CASE_B,
        STEPS_1,
        Design,
        day,
        factor_model,
        traced_levels,
    )

    one = {"name": "pair", "sector_factor": "SEC", "instruments": ["BBB", "AAA"]}
    a = traced_levels(tmp_path / "a" / "data", Design(CASE_B, STEPS_1), day(19), two_factors=True)
    b = traced_levels(
        tmp_path / "b" / "data",
        Design(CASE_B, STEPS_1),
        day(19),
        factor_model=factor_model(min_observations=5),
        sectors=[one],
    )
    assert a.trace == b.trace
    assert a.tables.audit_records == b.tables.audit_records
    assert any(r.lifecycle.value == "open" for r in a.tables.audit_records)


# --- T10: the parse rules -----------------------------------------------------------------

SNAPSHOT: Final = "a" * 64


def refused(**changes: Any) -> Any:
    return config(SNAPSHOT, sector_params(**changes), instruments=UNIVERSE)


def without(sector: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in sector.items() if k != key}


REFUSED: Final = [
    (3, "sectors must be an array of tables, got 3"),
    ([3], "sectors: each sector must be a table, got 3"),
    (
        [without(TECH, "name"), ENERGY],
        "sectors: parameters must be exactly ['instruments', 'name', 'sector_factor'], "
        "got ['instruments', 'sector_factor']",
    ),
    (
        [TECH | {"extra": 1}, ENERGY],
        "sectors: parameters must be exactly ['instruments', 'name', 'sector_factor'], "
        "got ['extra', 'instruments', 'name', 'sector_factor']",
    ),
    ([TECH | {"name": ""}, ENERGY], "sectors: name must be a non-empty str, got ''"),
    (
        [TECH, ENERGY | {"name": "tech"}],
        "sectors: names must be distinct, got ['tech', 'tech']",
    ),
    (
        [TECH | {"sector_factor": "QQ"}, ENERGY],
        "sectors: 'tech': sector_factor 'QQ' must not be an eligible instrument",
    ),
    (
        [TECH | {"sector_factor": "MKT"}, ENERGY],
        "sectors: 'tech': sector_factor 'MKT' must not be one of the factors",
    ),
    (
        [TECH, ENERGY | {"sector_factor": "SF1"}],
        "sectors: sector_factors must be distinct, got ['SF1', 'SF1']",
    ),
    (
        [TECH | {"instruments": ["ZZ", "AA", "XX"]}, ENERGY],
        "sectors: 'tech': instrument 'XX' is not an eligible instrument",
    ),
    (
        [TECH | {"instruments": ["ZZ", "AA"]}, ENERGY],
        "sectors: every eligible instrument must be in a sector, missing ['MM']",
    ),
    (
        [TECH, ENERGY | {"instruments": ["QQ", "BB", "NN", "AA"]}],
        "sectors: instrument 'AA' is in two sectors: 'tech' and 'energy'",
    ),
    (
        [TECH | {"instruments": ["ZZ"]}, ENERGY],
        "sectors: 'tech': instruments must hold at least two distinct IDs, got ('ZZ',)",
    ),
    (
        [TECH | {"instruments": ["ZZ", "ZZ"]}, ENERGY],
        "sectors: 'tech': instruments must hold at least two distinct IDs, got ('ZZ', 'ZZ')",
    ),
    (
        [TECH | {"sector_factor": 3}, ENERGY],
        "sectors: 'tech': sector_factor must be an instrument ID, got 3",
    ),
    (
        [TECH | {"instruments": "ZZAA"}, ENERGY],
        "sectors: 'tech': instruments must be an array of instrument IDs",
    ),
]


@pytest.mark.parametrize(("sectors", "message"), REFUSED)
def test_sectors_are_refused_before_the_run_id(sectors: Any, message: str) -> None:
    with pytest.raises(RunConfigError) as error:
        normalize_run_config(refused(sectors=sectors))
    assert message in str(error.value)


def test_min_observations_must_cover_the_sector_factor() -> None:
    low = _factor_model(["MKT"]) | {"min_observations": 4}
    with pytest.raises(RunConfigError) as error:
        normalize_run_config(refused(factor_model=low))
    assert (
        "min_observations must satisfy number of factors + 1 sector factor + 3 = 5 <= "
        "min_observations <= lookback (60), got 4"
    ) in str(error.value)
    # Without sectors the bound is the old one: 4 is enough for one factor.
    normalize_run_config(refused(factor_model=low, sectors=[], pair_selection=selection()))


# --- T11: the normalized form -------------------------------------------------------------


def test_the_normalized_sectors_are_sorted_and_belong_to_the_run_config_id() -> None:
    ordered = refused()
    normalized = normalize_run_config(ordered).strategies[0].params["sectors"]
    assert normalized == (
        {"name": "energy", "sector_factor": "SF2", "instruments": ("QQ", "BB", "NN")},
        {"name": "tech", "sector_factor": "SF1", "instruments": ("ZZ", "AA", "MM")},
    )
    swapped = refused(
        sectors=[
            ENERGY | {"instruments": ["NN", "BB", "QQ"]},
            TECH | {"instruments": ["MM", "ZZ", "AA"]},
        ]
    )
    moved = refused(
        sectors=[
            TECH | {"instruments": ["ZZ", "MM"]},
            ENERGY | {"instruments": ["QQ", "BB", "NN", "AA"]},
        ]
    )
    assert run_config_id(ordered) == run_config_id(swapped)
    assert run_config_id(ordered) != run_config_id(moved)


# --- T12: the run config file -------------------------------------------------------------


def test_the_run_config_file_reads_the_sectors(tmp_path: Path) -> None:
    from tests.test_residual_pairs_trading import config as residual_config
    from tests.test_residual_pairs_trading import day, factor_model, windows
    from tests.test_residual_pairs_trading import params as residual_params

    head = HEAD.replace("sectors = []\n", "").replace(
        "min_observations = 4", "min_observations = 5"
    )
    blocks = (
        "eligibility_windows = { first_sessions = {}, last_sessions = {} }\n"
        "[[strategies.params.sectors]]\n"
        'name = "pair"\n'
        'sector_factor = "SEC"\n'
        'instruments = ["BBB", "AAA"]\n'
    )
    path = tmp_path / "run_config.toml"
    path.write_text(head.format(snapshot_id="ab" * 32) + blocks + TAIL, encoding="utf-8")
    expected = residual_config(
        "ab" * 32,
        day(19),
        residual_params(
            factor_model=factor_model(min_observations=5),
            eligibility_windows=windows(),
            sectors=[{"name": "pair", "sector_factor": "SEC", "instruments": ["BBB", "AAA"]}],
        ),
    )
    assert run_config_id(load_run_config(path)) == run_config_id(expected)
    # A file without `sectors` fails before the run ID.
    path.write_text(
        head.format(snapshot_id="ab" * 32)
        + "eligibility_windows = { first_sessions = {}, last_sessions = {} }\n"
        + TAIL,
        encoding="utf-8",
    )
    with pytest.raises(RunConfigError, match=re.escape("'pair_selection', 'sectors'")):
        run_config_id(load_run_config(path))


# --- T13: the sector factors are required instruments -------------------------------------


def test_a_sector_factor_outside_the_universe_fails_the_run(tmp_path: Path) -> None:
    universe = tuple(i for i in UNIVERSE if i != "SF2")
    with pytest.raises(
        RunError, match=re.escape("the strategy requires instruments not in the universe: SF2")
    ):
        traced_run(tmp_path / "data", MS1, sector_params(), instruments=universe)
