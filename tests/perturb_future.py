"""Perturb the future of a run (test helper, #164, #197; R7 on #164).

The run's snapshot is built again with every value after a cut point changed. The copy
also holds the caller's added dividends, each after the cut point. The run config reruns
on it with only the snapshot ID swapped. The helper knows nothing about the strategy's
parameters.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from windtunnel.kernel import ResultTables, RunConfig, Session
from windtunnel.persistence import read_run_result
from windtunnel.run import run
from windtunnel.snapshot import (
    Bar,
    Dividend,
    SyntheticParameters,
    build_snapshot,
    read_snapshot,
)

# Close to 1, so the perturbed bars add no data-quality finding, and never 1.
BAR_FACTORS: Final = (1.06, 0.94, 1.03, 0.97, 1.08, 0.92)
# Not a bar factor: scaling close and dividend alike would leave D/close, and with it the
# total-return index's step, unchanged (D2 on #164).
DIVIDEND_FACTOR: Final = 1.5


@dataclass(frozen=True, slots=True)
class PerturbedRun:
    """The snapshot ID and result tables the stored run result of the perturbed run holds,
    so a check on that snapshot is a check on the data the run read."""

    snapshot_id: str
    tables: ResultTables


def run_on_perturbed_future(
    run_config: RunConfig,
    cut: Session,
    *,
    added_dividends: tuple[Dividend, ...],
    data_root: Path,
) -> PerturbedRun:
    """Rerun `run_config` on its snapshot with the data after `cut` perturbed.

    Only the snapshot ID of the run config is swapped. The copy also holds
    `added_dividends`, each with ex-session after `cut`.
    """
    snapshot_id = _perturbed_snapshot(
        data_root / "snapshots", run_config.snapshot_id, cut, added_dividends
    )
    completed = run(replace(run_config, snapshot_id=snapshot_id), data_root=data_root)
    stored = read_run_result(completed.run_dir)
    return PerturbedRun(stored.snapshot_id, stored.tables)


def _perturbed_snapshot(
    store: Path, snapshot_id: str, cut: Session, added_dividends: tuple[Dividend, ...]
) -> str:
    """Build the perturbed copy of a synthetic snapshot; returns its snapshot ID.

    The copy comes from the original's snapshot request, so its manifest describes the
    data it holds (D3 on #164). Every field of a bar after `cut` is scaled by one factor
    that varies with the instrument and the session; the amounts of dividends with
    ex-session after `cut` are scaled by `DIVIDEND_FACTOR`. `added_dividends` are appended
    unscaled. Calendar and splits stay.
    """
    assert all(d.ex_session > cut for d in added_dividends), f"not after {cut}: {added_dividends}"
    request = read_snapshot(store, snapshot_id).manifest.snapshot_request
    source = request.source_parameters
    assert isinstance(source, SyntheticParameters), f"not a synthetic snapshot: {request.source}"
    original = source.generator_parameters
    sessions, instruments = original.calendar.sessions, request.instruments

    def scaled(bar: Bar) -> Bar:
        i, j = sessions.index(bar.session), instruments.index(bar.instrument)
        # Up to six instruments get different factors on one session.
        factor = BAR_FACTORS[(i + 3 * j + j // 2) % len(BAR_FACTORS)]
        open_, high, low, close, volume = (
            None if value is None else value * factor
            for value in (bar.open, bar.high, bar.low, bar.close, bar.volume)
        )
        return Bar(bar.instrument, bar.session, open_, high, low, close, volume)

    def scaled_dividend(dividend: Dividend) -> Dividend:
        return replace(dividend, cash_per_share=dividend.cash_per_share * DIVIDEND_FACTOR)

    perturbed = replace(
        original,
        bars=tuple(scaled(b) if b.session > cut else b for b in original.bars),
        dividends=(
            *(scaled_dividend(d) if d.ex_session > cut else d for d in original.dividends),
            *added_dividends,
        ),
    )
    return build_snapshot(
        store, replace(request, source_parameters=replace(source, generator_parameters=perturbed))
    )
