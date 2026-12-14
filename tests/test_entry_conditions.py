"""Hand cases of the entry condition `z_reversal` (#304; D11), through the parser and the
condition's `evaluate`. The values are exactly representable, so the declines are exact."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any, Final

import pytest

from windtunnel.components.strategy.entry_conditions import EntryInput, entry_conditions
from windtunnel.kernel import ParamValue

Z_THRESHOLD: dict[str, ParamValue] = {"kind": "z_threshold", "entry_z": "2"}


def evaluate_reversal(
    min_decline: str, z: float, previous: float | None
) -> tuple[bool, float | None]:
    """`passed` and the recorded `decline` of a `z_reversal` at z-score `z` after `previous`."""
    spec: dict[str, ParamValue] = {"kind": "z_reversal", "min_decline": min_decline}
    conditions = entry_conditions((Z_THRESHOLD, spec))
    entry = EntryInput(
        z_score=z,
        previous_z_score=previous,
        spread=0.0,
        mean=0.0,
        fit_id="hedge-test",
        hedge_ratio=1.0,
        legs=(),
        cost_estimate=None,  # type: ignore[arg-type]  # `z_reversal` does not read it
    )
    result = conditions[1].evaluate(entry)
    assert result.kind == "z_reversal"
    decline = result.record["decline"]
    assert decline is None or isinstance(decline, float)
    assert result.record["previous_z_score"] == previous
    assert result.record["z_score"] == z
    assert result.record["min_decline"] == float(min_decline)
    assert result.record["passed"] is result.passed
    return result.passed, decline


# (z_previous, z, decline, passed) with min_decline 0 unless stated.
HAND_CASES: Final = [
    pytest.param(-3.0, 2.5, -5.5, False, "0", id="crossing negative to positive fails"),
    pytest.param(3.0, -2.5, -5.5, False, "0", id="crossing positive to negative fails"),
    pytest.param(-3.0, -2.0, 1.0, True, "0", id="decline toward the mean, negative side"),
    pytest.param(3.0, 2.0, 1.0, True, "0", id="decline toward the mean, positive side"),
    pytest.param(-3.0, -2.0, 1.0, False, "1", id="decline equal to min_decline fails"),
    pytest.param(3.0, 2.0, 1.0, False, "1", id="decline equal to min_decline fails, positive"),
    pytest.param(-3.0, -2.0, 1.0, True, "0.5", id="decline above min_decline passes"),
    pytest.param(-3.0, -3.5, -0.5, False, "0", id="moving away on the negative side fails"),
    pytest.param(3.0, 3.5, -0.5, False, "0", id="moving away on the positive side fails"),
    pytest.param(-1.5, 0.0, 0.0, False, "0", id="z = 0 gives decline 0 and fails"),
    pytest.param(1.5, 0.0, 0.0, False, "0", id="z = 0 from above gives decline 0 and fails"),
]


@pytest.mark.parametrize(("previous", "z", "decline", "passed", "min_decline"), HAND_CASES)
def test_z_reversal_decline_points_toward_the_mean_on_the_side_being_opened(
    previous: float, z: float, decline: float, passed: bool, min_decline: str
) -> None:
    got_passed, got_decline = evaluate_reversal(min_decline, z, previous)
    assert got_decline == decline
    assert got_passed is passed


def test_z_reversal_without_a_previous_z_score_fails_with_null_decline() -> None:
    assert evaluate_reversal("0", -3.0, None) == (False, None)


def test_the_parser_gives_the_decimal_min_decline() -> None:
    (_, reversal) = entry_conditions((Z_THRESHOLD, {"kind": "z_reversal", "min_decline": "0.25"}))
    params: Any = reversal.normalized()
    assert params == {"kind": "z_reversal", "min_decline": Decimal("0.25")}


@pytest.mark.parametrize("previous", [-1.5, 1.5])
def test_z_reversal_records_an_exact_zero_decline_as_positive_zero(previous: float) -> None:
    passed, decline = evaluate_reversal("0", 0.0, previous)
    assert (passed, decline) == (False, 0.0)
    assert decline is not None
    assert math.copysign(1.0, decline) == 1.0
