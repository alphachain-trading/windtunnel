"""The 144 runs of the hedge estimation research and the script that runs them.

The grid is the 36 run configs of the breakeven research (research 01) without the
cointegration filter (`max_p_value` 1.0), each in four arms: the hedge `kind` {ols, pca}
times `fit_on` {levels, returns}. The baseline arm is ols on levels. Every run is at zero
commission and slippage, with a gross notional of 100000 per intent (pre-registration
https://github.com/alphachain-trading/windtunnel/issues/416, D1 to D5).

The run configs are built by research 01's `build_config`, imported unchanged; this module
replaces only the hedge group and the notional. Under "returns" the hedge `lookback` and
`min_observations` are one less than under "levels", so the hedge window covers the same
sessions in every arm and the Engle-Granger test, which runs on the levels of that window,
selects the same pairs (D3).

Run it from a clean checkout at a committed state, so that every run ID carries one code
identity:

    python research/02-hedge-estimation/hedge_sweep.py --workers 18

The runs go into the normal data root, each with the trace kinds `cointegration` and `fit`
(a run option: the run ID does not depend on it), which the notebook needs for the check
of D3. Each completed run is appended to a progress file beside this one; a restarted sweep
takes the runs listed there whose stored run and traces exist and runs the rest. At the end
the sweep writes the run index `hedge_runs.csv` beside this file (run config IDs and run
IDs, no results) and removes the progress file. This module and research 01's sweep module
are the only research modules that the worker processes import, so a change to the metrics
module or the notebook leaves the run IDs unchanged.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import itertools
import logging
import sys
import time
from collections.abc import Sequence
from concurrent.futures import Future, ProcessPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

HERE: Final = Path(__file__).resolve().parent
BREAKEVEN_DIR: Final = HERE.parent / "01-breakeven-cost"
if str(BREAKEVEN_DIR) not in sys.path:
    sys.path.insert(0, str(BREAKEVEN_DIR))

import breakeven_sweep as bs  # noqa: E402  # research 01's folder is put on the path above

from windtunnel.kernel import ComponentConfig, RunConfig, StrategyEntry  # noqa: E402  # after the path
from windtunnel.persistence import (  # noqa: E402  # after the path
    PersistenceError,
    read_run_result,
    read_trace,
    stored_run_dir,
)
from windtunnel.run import (  # noqa: E402  # after the path
    configure_console_logging,
    resolve_data_root,
    run,
    run_config_id,
)

INDEX_FILE: Final = HERE / "hedge_runs.csv"
PROGRESS_FILE: Final = HERE / "hedge_runs.progress.csv"

# D2: the grid of research 01 at max_p_value 1.0 only.
MAX_P_VALUE: Final = "1.0"
# D1: the four arms; the first is the baseline.
HEDGE_KINDS: Final = ("ols", "pca")
FIT_ONS: Final = ("levels", "returns")
BASELINE: Final = ("ols", "levels")
# D4: the gross notional of every intent, and the per-intent cap raised to match.
GROSS_NOTIONAL: Final = "100000"
# The trace kinds stored with every run: the Engle-Granger test of every candidate pair
# (the check of D3) and the level fit of every selected pair.
TRACES: Final = frozenset({"cointegration", "fit"})

INDEX_COLUMNS: Final = (
    "label",
    "formation",
    "factor_kind",
    "z_kind",
    "entry_z",
    "hedge_kind",
    "fit_on",
    "run_config_id",
    "run_id",
)


@dataclass(frozen=True, slots=True)
class Arm:
    """One hedge estimator: `kind` fitted on `fit_on`."""

    kind: str
    fit_on: str

    @property
    def label(self) -> str:
        return f"{self.kind}-{self.fit_on}"


ARMS: Final = tuple(Arm(k, f) for k, f in itertools.product(HEDGE_KINDS, FIT_ONS))


@dataclass(frozen=True, slots=True)
class HedgePoint:
    """One run of the sweep: a grid point of research 01 (at `MAX_P_VALUE`) and an arm."""

    formation: int
    factor_kind: str
    z_kind: str
    entry_z: str
    arm: Arm

    @property
    def config_label(self) -> str:
        """The label of the grid point, the same in every arm."""
        return f"f{self.formation}-{self.factor_kind}-{self.z_kind}-z{self.entry_z}"

    @property
    def label(self) -> str:
        return f"{self.config_label}-{self.arm.label}"

    @property
    def grid_point(self) -> bs.GridPoint:
        """Research 01's grid point of this run."""
        return bs.GridPoint(
            self.formation, self.factor_kind, self.z_kind, self.entry_z, MAX_P_VALUE
        )


@dataclass(frozen=True, slots=True)
class IndexRow:
    """One row of the run index."""

    point: HedgePoint
    run_config_id: str
    run_id: str


def hedge_window(formation: int, fit_on: str) -> tuple[int, int]:
    """D3: the hedge `lookback` and `min_observations` of a formation lookback. Under
    "levels" they are research 01's (the formation, and its share of 125 / 126 rounded
    down); under "returns" both are one less, since n returns span n + 1 sessions."""
    lookback = formation
    min_observations = bs.window_share(formation, bs.HEDGE_SHARE)
    if fit_on == "returns":
        return lookback - 1, min_observations - 1
    if fit_on == "levels":
        return lookback, min_observations
    raise ValueError(f"unknown fit_on {fit_on!r}")


def build_config(base: RunConfig, point: HedgePoint) -> RunConfig:
    """The run config of `point`: research 01's zero-cost run config of its grid point,
    with the arm's hedge group (D1, D3) and the notional of D4. Everything else is
    research 01's."""
    config = bs.build_config(base, point.grid_point, cost=False)
    (entry,) = config.strategies
    params: dict[str, Any] = bs._thaw(entry.params)
    lookback, min_observations = hedge_window(point.formation, point.arm.fit_on)
    params["hedge"] = {
        "kind": point.arm.kind,
        "fit_on": point.arm.fit_on,
        "lookback": lookback,
        "min_observations": min_observations,
    }
    strategy = StrategyEntry(entry.id, entry.component, entry.refit_schedule, params)
    return dataclasses.replace(
        config,
        strategies=(strategy,),
        portfolio_construction=ComponentConfig(
            config.portfolio_construction.component, {"gross_notional": GROSS_NOTIONAL}
        ),
        risk_manager=ComponentConfig(
            config.risk_manager.component,
            {
                "max_gross_exposure": config.risk_manager.params["max_gross_exposure"],
                "max_intent_gross_notional": GROSS_NOTIONAL,
            },
        ),
    )


def points() -> list[HedgePoint]:
    """The 144 runs: research 01's order of the grid points (formation slowest), the four
    arms of a grid point next to each other, baseline first."""
    return [
        HedgePoint(formation, factor_kind, z_kind, entry_z, arm)
        for formation, factor_kind, z_kind, entry_z in itertools.product(
            bs.FORMATIONS, bs.FACTOR_KINDS, bs.Z_KINDS, bs.ENTRY_ZS
        )
        for arm in ARMS
    ]


def write_index(path: Path, rows: Sequence[IndexRow]) -> None:
    """Write the run index: one row per run, IDs only."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(INDEX_COLUMNS)
        writer.writerows(_index_values(row) for row in rows)


def _index_values(row: IndexRow) -> list[str | int]:
    p = row.point
    return [
        p.label,
        p.formation,
        p.factor_kind,
        p.z_kind,
        p.entry_z,
        p.arm.kind,
        p.arm.fit_on,
        row.run_config_id,
        row.run_id,
    ]


def read_index(path: Path) -> list[IndexRow]:
    """Read a run index written by `write_index` (or the progress file)."""
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != INDEX_COLUMNS:
            raise ValueError(f"{path}: columns {reader.fieldnames} are not {INDEX_COLUMNS}")
        rows = []
        for r in reader:
            point = HedgePoint(
                int(r["formation"]),
                r["factor_kind"],
                r["z_kind"],
                r["entry_z"],
                Arm(r["hedge_kind"], r["fit_on"]),
            )
            if point.label != r["label"]:
                raise ValueError(f"{path}: label {r['label']} does not match its columns")
            rows.append(IndexRow(point, r["run_config_id"], r["run_id"]))
        return rows


def check_index(rows: Sequence[IndexRow], base: RunConfig) -> None:
    """Fail naming the first run whose run config ID differs from the one the grid gives
    for it, or if the index does not hold each of the 144 runs exactly once."""
    expected = {p.label: run_config_id(build_config(base, p)) for p in points()}
    labels = [row.point.label for row in rows]
    if sorted(labels) != sorted(expected):
        missing = sorted(set(expected) - set(labels))
        extra = sorted(label for label in set(labels) if labels.count(label) > 1)
        raise ValueError(
            f"the index does not hold the {len(expected)} runs of the sweep once each; "
            f"missing {missing}, repeated {extra}"
        )
    for row in rows:
        if row.run_config_id != expected[row.point.label]:
            raise ValueError(
                f"{row.point.label}: the index has run config ID {row.run_config_id}, the "
                f"grid gives {expected[row.point.label]}"
            )


@dataclass(frozen=True, slots=True)
class Completed:
    """What a worker returns for one run."""

    label: str
    run_id: str
    code_identity: str
    reproducible: bool
    seconds: float


def _init_worker() -> None:
    # The console shows WARNING and above; the run log of each run holds the INFO lines.
    configure_console_logging(logging.WARNING)


def run_one(point: HedgePoint) -> Completed:
    """Run one run config in this process with the trace kinds `TRACES`. A run stored
    already is run again and verified (`run` refuses to skip with a trace selection)."""
    started = time.monotonic()
    config = build_config(bs.load_base_config(), point)
    completed = run(config, trace=TRACES)
    stored = read_run_result(completed.run_dir)
    code_identity = stored.provenance["code_identity"]
    if not isinstance(code_identity, str):
        raise RuntimeError(f"{point.label}: no code identity in the stored provenance")
    return Completed(
        point.label,
        completed.run_id,
        code_identity,
        stored.reproducible,
        time.monotonic() - started,
    )


def stored_with_traces(run_id: str, strategy_id: str) -> Completed | None:
    """The stored run `run_id` as a completed run of zero seconds, if it and every trace
    kind of `TRACES` are stored; otherwise None."""
    run_dir = stored_run_dir(resolve_data_root().runs_dir, run_id)
    if run_dir is None:
        return None
    try:
        for kind in TRACES:
            read_trace(run_dir, strategy_id, kind)
    except PersistenceError:
        return None
    stored = read_run_result(run_dir)
    code_identity = stored.provenance["code_identity"]
    if not isinstance(code_identity, str):
        return None
    return Completed("", run_id, code_identity, stored.reproducible, 0.0)


def resumed(path: Path, base: RunConfig) -> dict[str, Completed]:
    """The runs of an earlier, interrupted sweep listed in the progress file `path` whose
    stored run and traces exist and whose run config ID is the grid's."""
    if not path.is_file():
        return {}
    (entry,) = base.strategies
    found: dict[str, Completed] = {}
    for row in read_index(path):
        if row.run_config_id != run_config_id(build_config(base, row.point)):
            continue
        done = stored_with_traces(row.run_id, entry.id)
        if done is not None:
            found[row.point.label] = dataclasses.replace(done, label=row.point.label)
    return found


def _check(done: Completed, first: Completed) -> None:
    if done.code_identity != first.code_identity:
        raise RuntimeError(
            f"{done.label}: code identity {done.code_identity} differs from {first.label}: "
            f"{first.code_identity}"
        )
    if not done.reproducible:
        raise RuntimeError(f"{done.label}: the run is not reproducible")


def sweep(
    base: RunConfig,
    workers: int,
    selected: Sequence[HedgePoint] | None = None,
    progress: Path | None = None,
) -> list[IndexRow]:
    """Run the runs of `selected` (all 144 if None) in `workers` processes and return
    their index rows, in the order of `selected`.

    Runs listed in `progress` with a stored run and traces are taken as they are; every
    completed run is appended there. Stops at the first run whose code identity differs
    from the first completed run's, or that is not reproducible, and at the first failed
    run.
    """
    chosen = list(points() if selected is None else selected)
    results: dict[str, Completed] = {}
    if progress is not None:
        labels = {p.label for p in chosen}
        results = {k: v for k, v in resumed(progress, base).items() if k in labels}
    for done in results.values():
        _check(done, next(iter(results.values())))
    if results:
        print(f"taken from {progress}: {len(results)} runs", flush=True)
    todo = [p for p in chosen if p.label not in results]
    by_label = {p.label: p for p in chosen}
    started = time.monotonic()
    with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker) as pool:
        futures: dict[Future[Completed], str] = {pool.submit(run_one, p): p.label for p in todo}
        try:
            for future in as_completed(futures):
                done = future.result()
                results[done.label] = done
                _check(done, next(iter(results.values())))
                if progress is not None:
                    _append_progress(progress, by_label[done.label], done.run_id)
                print(
                    f"[{time.monotonic() - started:7.0f} s] {len(results)}/{len(chosen)} "
                    f"{done.label} {done.run_id[:12]} ({done.seconds:.0f} s)",
                    flush=True,
                )
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return [
        IndexRow(p, run_config_id(build_config(base, p)), results[p.label].run_id) for p in chosen
    ]


def _append_progress(path: Path, point: HedgePoint, run_id: str) -> None:
    config_id = run_config_id(build_config(bs.load_base_config(), point))
    new = not path.is_file()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        if new:
            writer.writerow(INDEX_COLUMNS)
        writer.writerow(_index_values(IndexRow(point, config_id, run_id)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the 144 runs of the hedge sweep.")
    parser.add_argument(
        "--workers", type=int, required=True, help="number of worker processes (no default)"
    )
    args = parser.parse_args(argv)
    if args.workers < 1:
        parser.error("--workers must be at least 1")
    base = bs.load_base_config()
    bs.check_period_start(base)
    rows = sweep(base, args.workers, progress=PROGRESS_FILE)
    write_index(INDEX_FILE, rows)
    PROGRESS_FILE.unlink(missing_ok=True)
    print(f"index written: {INDEX_FILE} ({len(rows)} runs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
