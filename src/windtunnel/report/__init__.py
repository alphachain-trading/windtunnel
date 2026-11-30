"""`windtunnel.report`, ADR 0008 row "Report".

Writes reports, derived views of one stored run result for people to read (glossary:
Report; ADR 0006, Reports). This package may import only `windtunnel.kernel`,
`windtunnel.persistence` and `windtunnel.analysis`; no framework package imports it. Its
libraries are the optional extra `windtunnel[report]`.

See docs/adr/0008-architecture.md
"""

try:
    import pandas  # noqa: F401  # checks the extra before the report module needs it
    import quantstats  # noqa: F401  # checks the extra before the report module needs it
except ImportError as exc:  # pragma: no cover - depends on the installed extras
    raise ImportError(
        "windtunnel.report needs the extra: pip install 'windtunnel[report]'"
    ) from exc

from windtunnel.report.errors import ReportError
from windtunnel.report.quantstats_html import write_report

__all__ = ["ReportError", "write_report"]
