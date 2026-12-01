"""The snapshot requests of the golden runs, by name (ADR 0007, Golden run; D4, D9 on #67).

`scripts/regenerate_golden.py` builds each committed snapshot from its request. All
tickers and values are invented.

`stage1` runs the scripted strategy on three instruments and 20 sessions, some prices
beyond scale 6. Its schedule holds a short position on BBB over a weekend with a dividend
on the short leg, produces one internal cross from opposite intents, and meets one missing
bar (CCC on 2026-03-17) that causes an expiry and a stale mark; a second dividend falls on
AAA while it is long.

`stage2` runs PairsTrading on the pair (XXA, XXB) with a hedge window (`hedge.lookback`) of
20 sessions, at least 15 valid ones, and the z-score statistics frozen at the refit
(`z_score` `"frozen"`), entry z 2.0, exit z 0.5, a time stop after 5 sessions with the
cooldown until the next valid refit, and refits on the last session of each ISO week and
on the first session of the period. Its 50 weekday sessions from 2026-01-05 to 2026-03-13 hold
the 23 sessions of the history before the period. The schedule, as decision sessions:

- 2026-02-04, the first session of the period: a refit; z -1.98 lies between the entry
  thresholds of the sample (ddof 1, no entry) and of the population standard deviation
  (ddof 0, an entry).
- 2026-02-05: a long entry, closed by the z-score exit on 2026-02-11.
- 2026-02-17: a short entry; a dividend of 0.40 on XXA, the short leg, on 2026-02-19.
  The windows of the later refits hold the dividend.
- 2026-02-24: the time stop closes it after 5 sessions; on 2026-02-25 and 2026-02-26 z
  lies beyond the entry threshold, and the cooldown blocks an entry until the refit of
  2026-02-27.
- 2026-03-02: a long entry after that refit; XXB has no bar on 2026-03-03, so its order
  expires, XXA fills, and the strategy closes the intent on 2026-03-03 (unwind).
- 2026-03-10: a short entry on the refit of 2026-03-06, whose window holds the missing bar
  and 19 valid sessions; it is closed by the z-score exit on 2026-03-12.

Every threshold decision and every rounding to whole shares keeps a margin far beyond the
float tolerance (D3 on #166): the smallest |z - threshold| is 0.020 (2026-02-04), the
smallest distance of a quantity before rounding to the next integer 0.10 shares.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, time, timedelta
from typing import Final

from windtunnel.kernel import Instrument, Session
from windtunnel.snapshot import (
    Bar,
    CalendarParameters,
    Dividend,
    ExplicitParameters,
    SnapshotRequest,
    SyntheticParameters,
)

# --- stage1 ---------------------------------------------------------------------------

type _Prices = dict[str, tuple[tuple[float, float] | None, ...]]

_DAYS: Final = (2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20, 23, 24, 25, 26, 27)
_SESSIONS: Final = tuple(Session(date(2026, 3, day)) for day in _DAYS)

# Open and close per session; None is a missing bar.
_PRICES: Final[_Prices] = {
    "AAA": (
        (50.0, 50.1),
        (50.2, 50.15),
        (50.1234565, 50.6),
        (50.75, 50.8),
        (50.9, 51.2),
        (51.3, 51.15),
        (51.05, 50.7),
        (50.6, 50.75),
        (50.85, 51.0),
        (51.1, 51.35),
        (51.45, 51.25),
        (51.2, 51.5),
        (51.65, 51.85),
        (51.9, 51.8),
        (51.7, 51.95),
        (52.05, 52.2),
        (52.3, 52.25),
        (52.15, 52.3),
        (52.4, 52.55),
        (52.65, 52.7),
    ),
    "BBB": (
        (30.0, 30.1),
        (30.15, 30.0),
        (30.05, 29.95),
        (29.9, 29.8),
        (29.75, 29.6),
        (29.4, 29.45),
        (29.55, 29.6123455),
        (29.7, 29.65),
        (29.6, 29.4),
        (29.35, 29.45),
        (29.5, 29.6),
        (29.65, 29.75),
        (29.8, 29.9),
        (29.95, 29.75),
        (29.7, 29.6),
        (29.55, 29.45),
        (29.4, 29.3),
        (29.25, 29.4),
        (29.45, 29.55),
        (29.6, 29.5),
    ),
    "CCC": (
        (80.0, 80.2),
        (80.3, 80.15),
        (80.1, 79.9),
        (79.8, 80.35),
        (80.45, 80.8),
        (80.9, 81.1),
        (81.2, 81.25),
        (81.15, 81.5),
        (81.6, 81.4),
        (81.3, 81.0),
        (80.95, 81.1),
        None,
        (80.7, 80.95),
        (81.05, 81.3),
        (81.4, 81.65),
        (81.75, 81.55),
        (81.5, 81.35),
        (81.2, 81.55),
        (81.65, 81.8),
        (81.9, 82.0),
    ),
}


def _bars(sessions: tuple[Session, ...], prices_by_instrument: _Prices) -> tuple[Bar, ...]:
    return tuple(
        Bar(
            instrument=Instrument(instrument),
            session=session,
            open=prices[0],
            high=max(prices),
            low=min(prices),
            close=prices[1],
            volume=1000.0,
        )
        for instrument, rows in prices_by_instrument.items()
        for session, prices in zip(sessions, rows, strict=True)
        if prices is not None
    )


_STAGE1: Final = SnapshotRequest(
    instruments=tuple(Instrument(instrument) for instrument in _PRICES),
    period_start=_SESSIONS[0],
    period_end=_SESSIONS[-1],
    exchange="SYNTH",
    source_parameters=SyntheticParameters(
        generator="explicit",
        seed=0,
        generator_parameters=ExplicitParameters(
            calendar=CalendarParameters(
                sessions=_SESSIONS,
                open_time=time(9, 30),
                close_time=time(16, 0),
                timezone="America/New_York",
            ),
            bars=_bars(_SESSIONS, _PRICES),
            dividends=(
                Dividend(Instrument("BBB"), Session(date(2026, 3, 9)), 0.2345675),
                Dividend(Instrument("AAA"), Session(date(2026, 3, 19)), 0.15),
            ),
            splits=(),
            instrument_attributes={
                Instrument(instrument): {"currency": "USD"} for instrument in _PRICES
            },
        ),
    ),
)


# --- stage2 ---------------------------------------------------------------------------

_STAGE2_SESSIONS: Final = tuple(
    Session(date(2026, 1, 5) + timedelta(days=offset))
    for offset in range(68)
    if (date(2026, 1, 5) + timedelta(days=offset)).weekday() < 5
)

# Open and close per session, from a seeded random walk of XXB with XXA at 0.8 times its
# log price plus a spread with shocks at the decision sessions, rounded to cents; None is
# a missing bar.
_STAGE2_PRICES: Final[_Prices] = {
    "XXA": (
        (49.21, 49.26),
        (49.36, 49.85),
        (49.75, 52.01),
        (52.11, 51.02),
        (50.92, 50.51),
        (50.61, 50.23),
        (50.13, 50.57),
        (50.67, 50.51),
        (50.41, 49.08),
        (49.18, 51.6),
        (51.5, 51.18),
        (51.28, 52.23),
        (52.13, 50.95),
        (51.05, 50.11),
        (50.01, 49.9),
        (50.0, 50.12),
        (50.02, 50.17),
        (50.27, 50.42),
        (50.32, 51.07),
        (51.17, 53.98),
        (53.87, 54.89),
        (55.0, 55.8),
        (55.69, 54.23),
        (54.34, 53.58),
        (53.47, 54.59),
        (54.7, 55.49),
        (55.38, 55.66),
        (55.77, 57.78),
        (57.66, 56.78),
        (56.89, 57.71),
        (57.59, 57.42),
        (57.53, 59.46),
        (59.34, 60.67),
        (60.79, 60.37),
        (60.25, 62.07),
        (62.19, 62.93),
        (62.8, 61.86),
        (61.98, 61.57),
        (61.45, 62.82),
        (62.95, 59.69),
        (59.57, 55.77),
        (55.88, 58.45),
        (58.33, 59.6),
        (59.72, 59.75),
        (59.63, 59.48),
        (59.6, 59.92),
        (59.8, 66.28),
        (66.41, 65.72),
        (65.59, 60.47),
        (60.59, 59.83),
    ),
    "XXB": (
        (29.69, 29.74),
        (29.78, 30.15),
        (30.1, 30.73),
        (30.78, 30.55),
        (30.5, 30.68),
        (30.73, 30.38),
        (30.33, 30.15),
        (30.2, 30.08),
        (30.03, 30.37),
        (30.42, 30.64),
        (30.59, 31.33),
        (31.38, 31.74),
        (31.69, 30.55),
        (30.6, 30.32),
        (30.27, 29.92),
        (29.96, 30.02),
        (29.97, 30.05),
        (30.1, 30.83),
        (30.78, 31.6),
        (31.65, 32.51),
        (32.46, 33.16),
        (33.21, 33.98),
        (33.93, 34.64),
        (34.69, 34.82),
        (34.77, 35.42),
        (35.47, 35.93),
        (35.88, 35.84),
        (35.89, 35.95),
        (35.9, 35.81),
        (35.86, 36.47),
        (36.42, 35.98),
        (36.03, 35.89),
        (35.84, 36.71),
        (36.77, 36.64),
        (36.59, 37.89),
        (37.95, 38.45),
        (38.39, 37.54),
        (37.6, 36.59),
        (36.54, 37.33),
        (37.39, 37.28),
        (37.22, 36.91),
        None,
        (37.04, 38.03),
        (38.09, 38.08),
        (38.02, 37.57),
        (37.63, 38.35),
        (38.29, 38.35),
        (38.41, 38.52),
        (38.46, 38.36),
        (38.42, 37.85),
    ),
}

_STAGE2: Final = SnapshotRequest(
    instruments=(Instrument("XXA"), Instrument("XXB")),
    period_start=_STAGE2_SESSIONS[0],
    period_end=_STAGE2_SESSIONS[-1],
    exchange="SYNTH",
    source_parameters=SyntheticParameters(
        generator="explicit",
        seed=0,
        generator_parameters=ExplicitParameters(
            calendar=CalendarParameters(
                sessions=_STAGE2_SESSIONS,
                open_time=time(9, 30),
                close_time=time(16, 0),
                timezone="America/New_York",
            ),
            bars=_bars(_STAGE2_SESSIONS, _STAGE2_PRICES),
            dividends=(Dividend(Instrument("XXA"), Session(date(2026, 2, 19)), 0.40),),
            splits=(),
            instrument_attributes={
                Instrument(instrument): {"currency": "USD"} for instrument in _STAGE2_PRICES
            },
        ),
    ),
)

SNAPSHOT_REQUESTS: Final[Mapping[str, SnapshotRequest]] = {"stage1": _STAGE1, "stage2": _STAGE2}
