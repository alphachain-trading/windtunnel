"""The run config file and the run config ID (#62; ADR 0004, Format and identity).

Through the real entry points of `windtunnel.run`: `load_run_config` (structure),
`run_config_id` (normalization and identity, without a run) and `run`. Each validation
rule has one failing load. All values are invented.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.schema_pins import canonical_digest, pin_message, type_tree
from tests.synthetic_paths import constant
from tests.synthetic_snapshots import build_snapshot
from tests.test_walking_skeleton import LONG_AND_SHORT, SESSIONS, make_config
from windtunnel.backends.native import NativeBackend
from windtunnel.kernel import (
    CONFIG_SCHEMA_VERSION,
    FillConvention,
    PriceField,
    RunConfig,
    RunConfigError,
    canonical_run_config,
)
from windtunnel.persistence import read_run_result
from windtunnel.run import load_run_config, run, run_config_id

SNAPSHOT_ID = "ab" * 32
PASS_THROUGH = '"windtunnel.components.risk_manager:PassThrough"'

# The same run config as `make_config(snapshot_id, LONG_AND_SHORT)` of the walking
# skeleton, split so tests can replace the strategy entries as a whole.
TOP = """\
config_schema_version = 1
snapshot_id = "{snapshot_id}"
instruments = ["AAA", "BBB"]
history_start = 2026-03-02
period_start = 2026-03-03
period_end = 2026-03-06
fill_convention = { bar_offset = 1, price_field = "open" }
backend = "native"
initial_capital = { amount = "100000.00", currency = "USD" }
"""

STRATEGY = """
[[strategies]]
id = "scripted"
component = "tests.components.scripted_strategy:ScriptedStrategy"
refit_schedule = "never"

[strategies.params]
min_history = 1

[[strategies.params.schedule]]
session = 2026-03-03

[[strategies.params.schedule.intents]]
intent_id = "long"
lifecycle = "open"
legs = [{ instrument = "AAA", weight = 1.0 }]
strength = 1.0
strategy_reference = ""

[[strategies.params.schedule.intents]]
intent_id = "short"
lifecycle = "open"
legs = [{ instrument = "BBB", weight = -1.0 }]
strength = 1.0
strategy_reference = ""
"""

COMPONENTS = """
[portfolio_construction]
component = "windtunnel.components.portfolio_construction:EqualSize"
params = { gross_notional = "1000" }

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

BASE = TOP + STRATEGY + COMPONENTS

# The same run config with every key order reversed, the instruments reordered and the
# integral weights and strengths written as TOML integers.
REORDERED = """\
initial_capital = { currency = "USD", amount = "100000.00" }
backend = "native"
fill_convention = { price_field = "open", bar_offset = 1 }
period_end = 2026-03-06
period_start = 2026-03-03
history_start = 2026-03-02
instruments = ["BBB", "AAA"]
snapshot_id = "{snapshot_id}"
config_schema_version = 1

[slippage]
params = { bps = "0" }
component = "windtunnel.components.slippage:FixedBpsSlippage"

[borrow]
params = { day_count = "ACT/360", borrow_rate_annual = "0" }
component = "windtunnel.components.borrow:FlatBorrow"

[commission]
params = { cat_rate_per_share = "0", taf_max_per_trade = "0", taf_rate_per_share_sold = "0", \
sec_fee_rate_on_sale_value = "0", max_pct_of_trade_value = "0", min_per_order = "0", \
per_share = "0" }
component = "windtunnel.components.commission:IbkrFixed"

[risk_manager]
params = {}
component = "windtunnel.components.risk_manager:PassThrough"

[portfolio_construction]
params = { gross_notional = "1000" }
component = "windtunnel.components.portfolio_construction:EqualSize"

[[strategies]]
refit_schedule = "never"
component = "tests.components.scripted_strategy:ScriptedStrategy"
id = "scripted"

[[strategies.params.schedule]]
session = 2026-03-03

[[strategies.params.schedule.intents]]
strategy_reference = ""
strength = 1
legs = [{ weight = 1, instrument = "AAA" }]
lifecycle = "open"
intent_id = "long"

[[strategies.params.schedule.intents]]
strategy_reference = ""
strength = 1
legs = [{ weight = -1, instrument = "BBB" }]
lifecycle = "open"
intent_id = "short"

[strategies.params]
min_history = 1
"""


def write(tmp_path: Path, text: str, snapshot_id: str = SNAPSHOT_ID) -> Path:
    path = tmp_path / "run_config.toml"
    path.write_text(text.replace("{snapshot_id}", snapshot_id), encoding="utf-8")
    return path


def replaced(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"{old!r} must occur once"
    return text.replace(old, new)


def id_of(tmp_path: Path, text: str) -> str:
    return run_config_id(load_run_config(write(tmp_path, text)))


def test_the_base_file_and_its_reordered_spelling_load(tmp_path: Path) -> None:
    # Guards the templates: every failing case below differs from a valid file in one place.
    assert load_run_config(write(tmp_path, BASE)).strategies[0].id == "scripted"
    assert load_run_config(write(tmp_path, REORDERED)).strategies[0].id == "scripted"


class TestLoadFailures:
    """One failing load per structural rule; `load_run_config` checks structure only."""

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            # The file
            ('backend = "native"', "backend = native", "invalid TOML"),
            # config_schema_version, checked first
            (
                "config_schema_version = 1",
                "config_schema_version = 2",
                "unknown config_schema_version 2",
            ),
            ("config_schema_version = 1\n", "", "missing key config_schema_version"),
            (
                "config_schema_version = 1",
                'config_schema_version = "1"',
                "unknown config_schema_version '1'",
            ),
            (
                "config_schema_version = 1",
                "config_schema_version = true",
                "unknown config_schema_version True",
            ),
            # Unknown and missing keys at the top level
            (
                'backend = "native"',
                'backend = "native"\nseed = 1',
                r"unknown keys in the run config: \['seed'\]",
            ),
            ('backend = "native"\n', "", r"missing keys in the run config: \['backend'\]"),
            # snapshot_id
            (
                'snapshot_id = "{snapshot_id}"',
                'snapshot_id = "abc"',
                "snapshot_id must be 64 lowercase hex",
            ),
            ('snapshot_id = "{snapshot_id}"', "snapshot_id = 1", "snapshot_id must be a string"),
            # instruments
            ('instruments = ["AAA", "BBB"]', "instruments = []", "instruments must not be empty"),
            ('instruments = ["AAA", "BBB"]', 'instruments = "AAA"', "instruments must be an array"),
            (
                'instruments = ["AAA", "BBB"]',
                'instruments = ["AAA", 1]',
                r"instruments\[1\] must be a string",
            ),
            ('instruments = ["AAA", "BBB"]', 'instruments = ["AAA", ""]', "non-empty"),
            (
                'instruments = ["AAA", "BBB"]',
                'instruments = ["AAA", "BBB", "AAA"]',
                "duplicate instruments",
            ),
            # Sessions: TOML local dates only
            (
                "history_start = 2026-03-02",
                'history_start = "2026-03-02"',
                "history_start must be a TOML local date",
            ),
            (
                "history_start = 2026-03-02",
                "history_start = 2026-03-02T00:00:00",
                "history_start must be a TOML local date",
            ),
            (
                "period_end = 2026-03-06",
                "period_end = 2026-03-06T00:00:00Z",
                "period_end must be a TOML local date",
            ),
            (
                "period_start = 2026-03-03",
                "period_start = 09:30:00",
                "period_start must be a TOML local date",
            ),
            (
                "history_start = 2026-03-02",
                "history_start = 2026-03-04",
                "history_start <= period_start",
            ),
            # fill_convention
            (
                'price_field = "open" }',
                'price_field = "open", slot = 1 }',
                r"unknown keys in fill_convention: \['slot'\]",
            ),
            (
                'bar_offset = 1, price_field = "open"',
                "bar_offset = 1",
                r"missing keys in fill_convention: \['price_field'\]",
            ),
            (
                'bar_offset = 1, price_field = "open"',
                'bar_offset = "1", price_field = "open"',
                "bar_offset must be an integer",
            ),
            (
                'bar_offset = 1, price_field = "open"',
                'bar_offset = 0, price_field = "open"',
                "before the decision",
            ),
            (
                'bar_offset = 1, price_field = "open"',
                'bar_offset = 1, price_field = "high"',
                "unknown price field",
            ),
            (
                'fill_convention = { bar_offset = 1, price_field = "open" }',
                'fill_convention = "1/open"',
                "fill_convention must be a table",
            ),
            # backend
            ('backend = "native"', "backend = 1", "backend must be a string"),
            # initial_capital: the amount only as a string, exact at scale 2, USD only
            (
                'amount = "100000.00"',
                "amount = 100000.0",
                "initial_capital.amount must be a string",
            ),
            ('amount = "100000.00"', "amount = 100000", "initial_capital.amount must be a string"),
            ('amount = "100000.00"', 'amount = "abc"', "not a decimal number"),
            ('amount = "100000.00"', 'amount = "NaN"', "finite"),
            ('amount = "100000.00"', 'amount = "100000.001"', "more than 2 decimal places"),
            ('amount = "100000.00"', 'amount = "0"', "initial capital must be positive, got 0$"),
            (
                'amount = "100000.00"',
                'amount = "-1000"',
                "initial capital must be positive, got -1000$",
            ),
            ('currency = "USD"', 'currency = "EUR"', "currency must be 'USD'"),
            (
                'currency = "USD" }',
                'currency = "USD", note = "x" }',
                r"unknown keys in initial_capital: \['note'\]",
            ),
        ],
    )
    def test_top_level(self, tmp_path: Path, old: str, new: str, message: str) -> None:
        with pytest.raises(RunConfigError, match=message):
            load_run_config(write(tmp_path, replaced(BASE, old, new)))

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            pytest.param(TOP + "strategies = []\n" + COMPONENTS, "exactly one strategy", id="none"),
            pytest.param(
                TOP + STRATEGY + STRATEGY.replace('id = "scripted"', 'id = "other"') + COMPONENTS,
                "exactly one strategy",
                id="two",
            ),
            pytest.param(
                TOP + 'strategies = "scripted"\n' + COMPONENTS,
                "strategies must be an array",
                id="not-an-array",
            ),
        ],
    )
    def test_strategy_count(self, tmp_path: Path, text: str, message: str) -> None:
        with pytest.raises(RunConfigError, match=message):
            load_run_config(write(tmp_path, text))

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            ('id = "scripted"\n', "", r"missing keys in strategies\[0\]: \['id'\]"),
            (
                'refit_schedule = "never"\n',
                "",
                r"missing keys in strategies\[0\]: \['refit_schedule'\]",
            ),
            (
                'refit_schedule = "never"',
                'refit_schedule = "never"\nseed = 1',
                r"unknown keys in strategies\[0\]: \['seed'\]",
            ),
            (
                'id = "scripted"',
                'id = "Fast"',
                r"strategy id must match \[a-z\]\[a-z0-9_\]\*, got 'Fast'",
            ),
            ('id = "scripted"', 'id = "1x"', r"strategy id must match .*'1x'"),
            ('id = "scripted"', 'id = "a-b"', r"strategy id must match .*'a-b'"),
            ('id = "scripted"', 'id = ""', r"strategy id must match .*''"),
            ('id = "scripted"', "id = 1", r"strategies\[0\].id must be a string"),
            (
                'refit_schedule = "never"',
                'refit_schedule = "weekly"',
                "unknown refit_schedule 'weekly'",
            ),
        ],
    )
    def test_strategy_entry(self, tmp_path: Path, old: str, new: str, message: str) -> None:
        with pytest.raises(RunConfigError, match=message):
            load_run_config(write(tmp_path, replaced(BASE, old, new)))

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            (
                '"windtunnel.components.risk_manager:PassThrough"',
                '"decimal.Decimal"',
                "must be an import path 'module:Class'",
            ),
            (
                f"component = {PASS_THROUGH}\nparams = {{}}",
                f"component = {PASS_THROUGH}",
                r"missing keys in risk_manager: \['params'\]",
            ),
            (
                "[risk_manager]\n",
                "[risk_manager]\nseed = 1\n",
                r"unknown keys in risk_manager: \['seed'\]",
            ),
            (
                f"[risk_manager]\ncomponent = {PASS_THROUGH}",
                "[risk_manager]\ncomponent = 1",
                "risk_manager.component must be a string",
            ),
            ("params = {}", "params = []", "risk_manager.params must be a table"),
            ("[strategies.params]", "[strategies.params]\nx = nan", "must be finite"),
            # A TOML time and a TOML datetime are not parameter values (decision 4 on #62).
            (
                "params = {}",
                "params = { at = 09:30:00 }",
                r"parameter params.at has an unsupported type",
            ),
            (
                "params = {}",
                "params = { at = 2026-03-02T09:30:00 }",
                r"parameter params.at has an unsupported type",
            ),
            (
                "params = {}",
                "params = { at = 2026-03-02T09:30:00Z }",
                r"parameter params.at has an unsupported type",
            ),
        ],
    )
    def test_component(self, tmp_path: Path, old: str, new: str, message: str) -> None:
        with pytest.raises(RunConfigError, match=message):
            load_run_config(write(tmp_path, replaced(BASE, old, new)))

    def test_the_error_names_the_file(self, tmp_path: Path) -> None:
        path = write(tmp_path, replaced(BASE, 'backend = "native"\n', ""))
        with pytest.raises(RunConfigError, match=f"^{path}: "):
            load_run_config(path)


class TestNormalizationFailures:
    """Rules of the components themselves, applied by Run before the run config ID."""

    @pytest.mark.parametrize(
        ("old", "new", "message"),
        [
            (
                '"windtunnel.components.slippage:FixedBpsSlippage"',
                '"windtunnel.components.nowhere:FixedBpsSlippage"',
                "cannot load component .*nowhere:FixedBpsSlippage",
            ),
            (
                '"windtunnel.components.slippage:FixedBpsSlippage"',
                '"windtunnel.components.slippage:Missing"',
                "cannot load component .*slippage:Missing",
            ),
            (
                '"windtunnel.components.slippage:FixedBpsSlippage"',
                '"decimal:ROUND_HALF_EVEN"',
                "is not a class",
            ),
            (
                '"windtunnel.components.slippage:FixedBpsSlippage"',
                '"fractions:Fraction"',
                r"'fractions:Fraction' lacks \['fill_price', 'normalize_params'\]",
            ),
            (
                '"windtunnel.components.slippage:FixedBpsSlippage"',
                '"tests.components.one_share:OneShare"',
                r"OneShare' lacks \['fill_price'\]",
            ),
            (
                '"tests.components.scripted_strategy:ScriptedStrategy"',
                '"tests.components.misbehaving_strategy:WithoutRefit"',
                r"WithoutRefit' lacks \['refit'\]",
            ),
            # Decimal parameters only as strings (decision 4 on #62); the form of every
            # parameter is checked by the kernel's shared validation (#104).
            (
                'bps = "0"',
                "bps = 2.0",
                r"FixedBpsSlippage.*bps must be a Decimal or a str, got 2\.0",
            ),
            (
                'bps = "0"',
                "bps = 2",
                "invalid parameters for .*FixedBpsSlippage.*bps must be a Decimal or a str, got 2$",
            ),
            (
                'bps = "0"',
                "bps = true",
                "FixedBpsSlippage.*bps must be a Decimal or a str, got True",
            ),
            ('bps = "0"', 'bps = "two"', "bps is not a decimal number"),
            ('bps = "0"', 'bps = "NaN"', "FixedBpsSlippage.*bps must be finite, got 'NaN'"),
            (
                'bps = "0"',
                'bps = "Infinity"',
                "FixedBpsSlippage.*bps must be finite, got 'Infinity'",
            ),
            ('bps = "0"', 'bps = "-1"', r"FixedBpsSlippage.*bps must satisfy 0 <= bps < 10000"),
            ('bps = "0"', 'bps = "10000"', r"FixedBpsSlippage.*bps must satisfy 0 <= bps < 10000"),
            (
                'bps = "0"',
                'bps = "0", extra = "1"',
                r"FixedBpsSlippage.*parameters must be exactly \['bps'\], got \['bps', 'extra'\]",
            ),
            (
                'params = { bps = "0" }',
                "params = {}",
                r"FixedBpsSlippage.*parameters must be exactly \['bps'\], got \[\]",
            ),
            (
                'gross_notional = "1000"',
                "gross_notional = 1000",
                "EqualSize.*gross_notional must be a Decimal or a str, got 1000",
            ),
            (
                'gross_notional = "1000"',
                'gross_notional = "Infinity"',
                "EqualSize.*gross_notional must be finite, got 'Infinity'",
            ),
            (
                'gross_notional = "1000"',
                'gross_notional = "NaN"',
                "EqualSize.*gross_notional must be finite, got 'NaN'",
            ),
            (
                'gross_notional = "1000"',
                'gross_notional = "0"',
                "EqualSize.*gross_notional must be positive, got '0'",
            ),
            (
                'params = { gross_notional = "1000" }',
                'params = { gross_notional = "1000", extra = "1" }',
                r"EqualSize.*parameters must be exactly \['gross_notional'\]",
            ),
            (
                'params = { gross_notional = "1000" }',
                "params = {}",
                r"EqualSize.*parameters must be exactly \['gross_notional'\], got \[\]",
            ),
            (
                'per_share = "0", ',
                "",
                r"IbkrFixed.*parameters must be exactly \[.*'per_share'.*\], got \['cat_rate",
            ),
            (
                'cat_rate_per_share = "0" }',
                'cat_rate_per_share = "0", extra = "0" }',
                r"IbkrFixed.*parameters must be exactly .*, got .*'extra'",
            ),
            (
                'per_share = "0",',
                "per_share = 0.005,",
                "IbkrFixed.*per_share must be a Decimal or a str, got 0.005",
            ),
            (
                'per_share = "0",',
                'per_share = "abc",',
                "IbkrFixed.*per_share is not a decimal number",
            ),
            ('per_share = "0",', 'per_share = "-0.005",', "IbkrFixed.*per_share must be >= 0"),
            ('per_share = "0",', 'per_share = "NaN",', "IbkrFixed.*per_share must be finite"),
            ('per_share = "0",', 'per_share = "Infinity",', "IbkrFixed.*per_share must be finite"),
            (
                'borrow_rate_annual = "0", day_count = "ACT/360"',
                'borrow_rate_annual = "0"',
                r"FlatBorrow.*parameters must be exactly \['borrow_rate_annual', 'day_count'\]",
            ),
            (
                'borrow_rate_annual = "0"',
                "borrow_rate_annual = 0.003",
                "FlatBorrow.*borrow_rate_annual must be a Decimal or a str, got 0.003",
            ),
            (
                'borrow_rate_annual = "0"',
                'borrow_rate_annual = "-0.003"',
                "FlatBorrow.*borrow_rate_annual must be >= 0",
            ),
            (
                'borrow_rate_annual = "0"',
                'borrow_rate_annual = "NaN"',
                "FlatBorrow.*borrow_rate_annual must be finite",
            ),
            (
                'borrow_rate_annual = "0"',
                'borrow_rate_annual = "Infinity"',
                "FlatBorrow.*borrow_rate_annual must be finite, got 'Infinity'",
            ),
            (
                'day_count = "ACT/360" }',
                'day_count = "ACT/360", extra = "0" }',
                r"FlatBorrow.*parameters must be exactly .*, got .*'extra'",
            ),
            ('day_count = "ACT/360"', 'day_count = "30/360"', "day_count must be one of"),
            (
                "min_history = 1",
                "min_history = true",
                "ScriptedStrategy.*min_history must be an int, got True",
            ),
            (
                "min_history = 1",
                "min_history = -1",
                "ScriptedStrategy.*min_history must be >= 0, got -1",
            ),
            (
                "min_history = 1",
                "min_history = 1\nexpected_refit_sessions = []",
                "ScriptedStrategy takes exactly",
            ),
        ],
    )
    def test_fails_before_the_id(self, tmp_path: Path, old: str, new: str, message: str) -> None:
        config = load_run_config(write(tmp_path, replaced(BASE, old, new)))
        with pytest.raises(RunConfigError, match=message):
            run_config_id(config)


class TestBackendChecks:
    """The backend name and its fill conventions, checked before the run config ID (#100)."""

    def test_an_unknown_backend_fails_before_the_id(self, tmp_path: Path) -> None:
        config = load_run_config(
            write(tmp_path, replaced(BASE, 'backend = "native"', 'backend = "nautilus"'))
        )
        with pytest.raises(RunConfigError, match="unknown backend 'nautilus'"):
            run_config_id(config)

    def test_a_fill_convention_the_backend_does_not_declare_fails_before_the_id(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The native backend declares all three conventions; one declaring fewer stands in.
        monkeypatch.setattr(
            NativeBackend, "fill_conventions", frozenset({FillConvention(1, PriceField.OPEN)})
        )
        config = load_run_config(
            write(
                tmp_path,
                replaced(
                    BASE,
                    'fill_convention = { bar_offset = 1, price_field = "open" }',
                    'fill_convention = { bar_offset = 1, price_field = "close" }',
                ),
            )
        )
        with pytest.raises(RunConfigError, match="'native' does not support fill convention"):
            run_config_id(config)


class TestTwoSpellingsOneId:
    def test_a_toml_file_and_a_python_config_have_one_id(self, tmp_path: Path) -> None:
        assert id_of(tmp_path, BASE) == run_config_id(make_config(SNAPSHOT_ID, LONG_AND_SHORT))

    def test_reordered_keys_and_instruments_and_integral_floats(self, tmp_path: Path) -> None:
        assert id_of(tmp_path, REORDERED) == id_of(tmp_path, BASE)

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ('amount = "100000.00"', 'amount = "1E+5"'),
            ('amount = "100000.00"', 'amount = "100000"'),
            ('gross_notional = "1000"', 'gross_notional = "1E+3"'),
            ('gross_notional = "1000"', 'gross_notional = "1000.000"'),
            ('bps = "0"', 'bps = "-0"'),
            ('bps = "0"', 'bps = "0E+7"'),
            ('bps = "0"', 'bps = "0.00"'),
            ('instruments = ["AAA", "BBB"]', 'instruments = ["BBB", "AAA"]'),
        ],
    )
    def test_decimal_and_order_spellings(self, tmp_path: Path, old: str, new: str) -> None:
        assert id_of(tmp_path, replaced(BASE, old, new)) == id_of(tmp_path, BASE)

    def test_one_million(self, tmp_path: Path) -> None:
        # The acceptance criterion's example: "1E+6" and "1000000" give the same ID.
        a = replaced(BASE, 'amount = "100000.00"', 'amount = "1E+6"')
        b = replaced(BASE, 'amount = "100000.00"', 'amount = "1000000"')
        assert id_of(tmp_path, a) == id_of(tmp_path, b)

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ('bps = "0"', 'bps = "2"'),
            ('amount = "100000.00"', 'amount = "100000.01"'),
            ('id = "scripted"', 'id = "scripted_b"'),
            ('refit_schedule = "never"', 'refit_schedule = "every_session"'),
            ("weight = 1.0", "weight = 0.5"),
        ],
    )
    def test_a_real_change_changes_the_id(self, tmp_path: Path, old: str, new: str) -> None:
        assert id_of(tmp_path, replaced(BASE, old, new)) != id_of(tmp_path, BASE)


class TestExactNormalization:
    """Normalization never rounds (decision 3 on #62): beyond 28 significant digits too."""

    def test_amounts_that_differ_beyond_28_digits_have_different_ids(self, tmp_path: Path) -> None:
        a = replaced(BASE, 'amount = "100000.00"', 'amount = "1234567890123456789012345678.91"')
        b = replaced(BASE, 'amount = "100000.00"', 'amount = "1234567890123456789012345678.92"')
        assert id_of(tmp_path, a) != id_of(tmp_path, b)

    def test_trailing_zeros_beyond_28_digits_are_stripped(self, tmp_path: Path) -> None:
        a = replaced(BASE, 'amount = "100000.00"', 'amount = "1234567890123456789012345678.90"')
        b = replaced(BASE, 'amount = "100000.00"', 'amount = "1234567890123456789012345678.9"')
        assert id_of(tmp_path, a) == id_of(tmp_path, b)

    def test_a_parameter_beyond_28_digits_keeps_every_digit(self, tmp_path: Path) -> None:
        a = replaced(BASE, '"1000"', '"12345678901234567890123456789"')
        b = replaced(BASE, '"1000"', '"12345678901234567890123456788"')
        assert id_of(tmp_path, a) != id_of(tmp_path, b)


class TestRunFromToml:
    @pytest.fixture
    def data_root(self, tmp_path: Path) -> Path:
        return tmp_path / "data"

    @pytest.fixture
    def snapshot_id(self, data_root: Path) -> str:
        bars = constant("AAA", SESSIONS, 10.0) + constant("BBB", SESSIONS, 20.0)
        return build_snapshot(data_root / "snapshots", SESSIONS, bars)

    def test_a_run_from_a_toml_file_stores_the_normalized_canonical_form(
        self, tmp_path: Path, data_root: Path, snapshot_id: str
    ) -> None:
        text = replaced(BASE, 'gross_notional = "1000"', 'gross_notional = "1000.00"')
        config = load_run_config(write(tmp_path, text, snapshot_id))

        completed = run(config, data_root=data_root)

        stored = read_run_result(completed.run_dir)
        raw = (completed.run_dir / "run_config.json").read_bytes()
        assert stored.run_config_id == run_config_id(config)
        assert stored.run_config_id == run_config_id(make_config(snapshot_id, LONG_AND_SHORT))
        decoded = json.loads(raw)
        assert decoded["portfolio_construction"]["params"] == {"gross_notional": "1E+3"}
        assert decoded["strategies"][0]["strategy"]["params"]["min_history"] == 1
        assert len(stored.tables.fills) == 2

    def test_the_canonical_form_is_compositional(
        self, tmp_path: Path, data_root: Path, snapshot_id: str
    ) -> None:
        # Each unit's canonical bytes appear unchanged in the whole; the strategy ID sits
        # beside the strategy's configuration, so changing it leaves that unit unchanged.
        forms = []
        for strategy_id in ("scripted", "scripted_b"):
            text = replaced(BASE, 'id = "scripted"', f'id = "{strategy_id}"')
            config = load_run_config(write(tmp_path, text, snapshot_id))
            forms.append(
                (run(config, data_root=data_root).run_dir / "run_config.json").read_bytes()
            )

        def unit(value: object) -> bytes:
            return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()

        first, second = (json.loads(raw) for raw in forms)
        for name in ("portfolio_construction", "risk_manager", "commission", "borrow", "slippage"):
            assert unit(first[name]) in forms[0]
        assert unit(first["strategies"][0]["strategy"]) in forms[0]
        assert first["strategies"][0]["strategy"] == second["strategies"][0]["strategy"]
        assert first["strategies"][0]["id"] != second["strategies"][0]["id"]
        assert forms[0] != forms[1]


# --- run config schema pin (ADR 0004, Run config; Format and identity) ----------------------


# The reference run config of the pin: its own text, so that other tests may vary BASE
# (D10 on #109). Every field of the run config is set, each to a value of its own.
PIN_REFERENCE = """\
config_schema_version = 1
snapshot_id = "{snapshot_id}"
instruments = ["ZZZ", "YYY"]
history_start = 2026-01-05
period_start = 2026-02-02
period_end = 2026-03-02
fill_convention = { bar_offset = 0, price_field = "close" }
backend = "native"
initial_capital = { amount = "250000.50", currency = "USD" }

[[strategies]]
id = "ref_strategy"
component = "ref.strategies:Reference"
refit_schedule = "last_session_of_month"

[strategies.params]
window = 20
threshold = 1.5
label = "x"

[portfolio_construction]
component = "ref.portfolio:Construction"
params = { gross_notional = "5000" }

[risk_manager]
component = "ref.risk:Manager"
params = { limit = "0.25" }

[commission]
component = "ref.commission:Rate"
params = { per_share = "0.005" }

[borrow]
component = "ref.borrow:Rate"
params = { annual = "0.01" }

[slippage]
component = "ref.slippage:Bps"
params = { bps = "2" }
"""


def run_config_schema_digest() -> str:
    """SHA-256 of the run config's frame: the type tree of `RunConfig` (D3, D9 on #109).

    Dataclass fields, enum members and generic arguments are walked from the source, so a
    new field, class or member is covered without editing this test. Component parameters
    are not part of it: the component itself rejects an unknown or missing key (ADR 0004).
    """
    return canonical_digest(type_tree(RunConfig))


def test_the_run_config_schema_is_pinned_to_its_version(tmp_path: Path) -> None:
    # The reference text sets every field, loaded through the TOML file format (D7, D10).
    config = load_run_config(write(tmp_path, PIN_REFERENCE))
    reference = hashlib.sha256(canonical_run_config(config)).hexdigest()

    assert (CONFIG_SCHEMA_VERSION, run_config_schema_digest(), reference) == (
        1,
        "d7522b6e5ba06bde5f0c4ef616cfda2834f0252a0afb0c81dbe00a678333143c",
        "4b99a4f3eef10ba5ee98c44713b4225158db8b8f98d9087bd25ebbc6a0fd9ebf",
    ), pin_message("run config schema", "CONFIG_SCHEMA_VERSION", "ADR 0004, Run config")
