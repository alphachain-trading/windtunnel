"""The parameter group `factor_model` of the StatArb pair strategy (glossary: Factor; D4, D11,
D14 on #19; #195; module `param_groups`, #213), plain library code a strategy calls (ADR 0005);
not a component path. Its kinds `"wls"` (decay weights) and `"ols"` (unit weights) and their
normalized forms are parsed here; the fit itself, the log returns and the residual returns
are feature functions in module `features` (ADR 0010), public from `windtunnel.components`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from windtunnel.components.strategy.param_groups import group_param
from windtunnel.kernel import ParamValue, int_param

# The fit name of the factor-model fit: the name of its parameter group (glossary: Fit).
FACTOR_MODEL: Final = "factor_model"
_WLS: Final = "wls"
_WLS_KEYS: Final = frozenset(
    {"kind", "factors", "return_type", "lookback", "min_observations", "half_life"}
)
_OLS: Final = "ols"
_OLS_KEYS: Final = frozenset({"kind", "factors", "return_type", "lookback", "min_observations"})
# The only return type so far (D1 on #195); another enters when it is implemented.
_RETURN_TYPES: Final = ("log",)


@dataclass(frozen=True, slots=True)
class WlsFactorModel:
    """The parameter group `factor_model` of kind `"wls"` (D3 on #212), with `return_type`
    `"log"`, the only value so far: the factors, the regression window in returns (the last
    `lookback` + 1 calendar sessions), the returns in it a refit needs, and the decay
    half-life in calendar sessions."""

    factors: tuple[str, ...]
    lookback: int
    min_observations: int
    half_life: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` and `return_type` included."""
        return {
            "kind": _WLS,
            "factors": self.factors,
            "return_type": _RETURN_TYPES[0],
            "lookback": self.lookback,
            "min_observations": self.min_observations,
            "half_life": self.half_life,
        }


@dataclass(frozen=True, slots=True)
class OlsFactorModel:
    """The parameter group `factor_model` of kind `"ols"` (#286): as `WlsFactorModel` with
    unit weights, so without `half_life`."""

    factors: tuple[str, ...]
    lookback: int
    min_observations: int

    def normalized(self) -> Mapping[str, ParamValue]:
        """The group in its normalized form, `kind` and `return_type` included."""
        return {
            "kind": _OLS,
            "factors": self.factors,
            "return_type": _RETURN_TYPES[0],
            "lookback": self.lookback,
            "min_observations": self.min_observations,
        }


type FactorModelParams = WlsFactorModel | OlsFactorModel


def factor_model_param(
    value: ParamValue, eligible: tuple[str, ...], sector_factors: int
) -> FactorModelParams:
    """The parameter group `factor_model` (module `param_groups`): `kind` `"wls"` (decay
    weights) or `"ols"` (unit weights, no `half_life`); `factors` a non-empty array of
    distinct instrument IDs, none of them one of the `eligible` instruments of a pair
    selection, the legs of its candidate pairs (D4, D6 on #19); `lookback` an int;
    `min_observations` an int with number of regressors + 3 ≤ `min_observations` ≤ `lookback`,
    the regressors being `factors` and, in a strategy with sectors, the sector factor of each
    regression (`sector_factors`, 0 or 1; #396);
    under `"wls"` `half_life` an int ≥ 1 (D3 on #195); `return_type` `"log"` (D1 on #195).
    Refuses anything else with a `ValueError`."""
    return group_param(
        value,
        FACTOR_MODEL,
        {_WLS: _WLS_KEYS, _OLS: _OLS_KEYS},
        lambda group: _factor_model(group, eligible, sector_factors),
    )


def _factor_model(
    group: Mapping[str, ParamValue], eligible: tuple[str, ...], sector_factors: int
) -> FactorModelParams:
    factors = _factors(group["factors"], eligible)
    lookback = int_param(group["lookback"], "lookback")
    min_observations = int_param(group["min_observations"], "min_observations")
    # Enough returns for two residual degrees of freedom after the constant and the
    # loadings: with one, both legs' residual returns are multiples of one vector, their
    # cumulative residual returns are collinear and the level fit's spread is rounding
    # noise (#288). This also bounds `lookback` from below.
    lower = len(factors) + sector_factors + 3
    if not lower <= min_observations <= lookback:
        count = "number of factors + 1 sector factor" if sector_factors else "number of factors"
        raise ValueError(
            f"min_observations must satisfy {count} + 3 = {lower} <= "
            f"min_observations <= lookback ({lookback}), got {min_observations!r}"
        )
    if group["kind"] == _OLS:
        _check_return_type(group["return_type"])
        return OlsFactorModel(factors, lookback, min_observations)
    half_life = int_param(group["half_life"], "half_life")
    if half_life < 1:
        raise ValueError(f"half_life must be >= 1, got {half_life!r}")
    _check_return_type(group["return_type"])
    return WlsFactorModel(factors, lookback, min_observations, half_life)


def _check_return_type(return_type: ParamValue) -> None:
    if not isinstance(return_type, str) or return_type not in _RETURN_TYPES:
        raise ValueError(f"return_type must be one of {list(_RETURN_TYPES)}, got {return_type!r}")


def _factors(value: ParamValue, eligible: tuple[str, ...]) -> tuple[str, ...]:
    """The key `factors`: a non-empty array of distinct instrument IDs, none of them an eligible
    instrument (D4, D6 on #19). Refuses anything else with a `ValueError`."""
    if not (isinstance(value, tuple) and value and all(isinstance(i, str) for i in value)):
        raise ValueError(f"factors must be a non-empty array of instrument IDs, got {value!r}")
    factors = tuple(str(i) for i in value)
    if len(set(factors)) != len(factors):
        raise ValueError(f"factors must hold distinct instrument IDs, got {value!r}")
    if set(factors) & set(eligible):
        raise ValueError(
            f"factors must not hold any of the eligible instruments {eligible!r}, got {value!r}"
        )
    return factors
