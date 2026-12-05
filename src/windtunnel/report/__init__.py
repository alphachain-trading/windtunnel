"""`windtunnel.report`, ADR 0008 row "Report".

Writes reports, derived views of one stored run result for people to read (glossary:
Report; ADR 0006, Reports). This package may import only `windtunnel.kernel`,
`windtunnel.persistence` and `windtunnel.analysis`; no framework package imports it. Its
libraries are the optional extra `windtunnel[report]`.

See docs/adr/0008-architecture.md
"""

import importlib.util

_EXTRA_MODULES = ("pandas", "quantstats", "matplotlib")
if any(importlib.util.find_spec(name) is None for name in _EXTRA_MODULES):
    # find_spec executes none of them; an ImportError raised inside an installed library
    # is not turned into this message (D6 on #234).
    raise ImportError("windtunnel.report needs the extra: pip install 'windtunnel[report]'")

from windtunnel.report.errors import ReportError  # noqa: E402  # after the check of the extra
from windtunnel.report.quantstats_html import write_report  # noqa: E402  # after the check of the extra

__all__ = ["ReportError", "write_report"]
