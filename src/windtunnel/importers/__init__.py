"""`windtunnel.importers`, ADR 0008 row "Importers".

The importers of real sources (glossary: Importer). Each maps its source's responses to
the snapshot format and hands them to the snapshot writer. This package may import only
`windtunnel.kernel` and `windtunnel.snapshot`; no framework package imports it. Its
libraries are the optional extra `windtunnel[yfinance]`.

See docs/adr/0008-architecture.md
"""

from windtunnel.importers.errors import SourceResponseError
from windtunnel.importers.yfinance import build_yfinance_snapshot

__all__ = ["SourceResponseError", "build_yfinance_snapshot"]
