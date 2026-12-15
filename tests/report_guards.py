"""What every test that writes a report needs: the filters for the third-party warnings of
the report libraries, the network guard (#177, #167), and the fixture that sets the
caller's matplotlib backend (#186)."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import matplotlib
import pytest

# Third-party warnings raised while QuantStats builds the report (D9 on #174); applied to
# the tests that write a report, never globally.
REPORT_WARNING_FILTERS = (
    # seaborn 0.13.2 passes `vert`, deprecated in matplotlib 3.11.
    pytest.mark.filterwarnings(
        "ignore:vert. bool was deprecated:matplotlib.MatplotlibDeprecationWarning"
    ),
    # QuantStats 0.0.86 calls DataFrame.rename(inplace=...), deprecated in pandas 3.
    pytest.mark.filterwarnings("ignore:The inplace keyword:pandas.errors.Pandas4Warning"),
    # seaborn 0.13.2 calls Colormap.set_bad, pending deprecation in matplotlib 3.11.
    pytest.mark.filterwarnings("ignore:The set_bad function:PendingDeprecationWarning"),
    # QuantStats 0.0.86 sets tick labels without fixed ticks.
    pytest.mark.filterwarnings("ignore:set_ticklabels.. should only be used:UserWarning"),
)


def refuse_network(patch: pytest.MonkeyPatch) -> None:
    """Make any connection or name lookup in this process fail while `patch` is active."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise OSError("network access in a test that forbids it")

    patch.setattr(socket.socket, "connect", refuse)
    patch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def pdf_backend() -> Iterator[None]:
    """The caller's matplotlib backend is `pdf`, which needs no display; the backend and
    `backend_fallback` from before the test are restored afterwards."""
    previous = matplotlib.get_backend()
    fallback = matplotlib.rcParams["backend_fallback"]
    matplotlib.use("pdf")
    try:
        yield
    finally:
        matplotlib.use(previous)
        matplotlib.rcParams["backend_fallback"] = fallback
