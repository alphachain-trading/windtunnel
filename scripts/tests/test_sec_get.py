"""Tests for scripts/sec_get.py, driven through its entry point `main`; no test sends a request."""

from __future__ import annotations

import io
import socket
import urllib.request
from email.message import Message
from http.client import IncompleteRead
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

import pytest
import sec_get

USER_AGENT = "LOCAL-TEST-USER-AGENT"  # no contact; never sent anywhere
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/1/000000000000000001/x.txt"
API_URL = "https://data.sec.gov/submissions/CIK0000000001.json"
BODY = b"<SEC-DOCUMENT>\xff\x00 body\r\n"  # not UTF-8, has CRLF
NOT_SET = ["sec_get: SEC_USER_AGENT is not set; set it to your name and email"]


class Recorder:
    """Stands in for `urllib.request.urlopen`: records calls, returns BODY or raises."""

    def __init__(self) -> None:
        self.calls: list[tuple[urllib.request.Request, Any]] = []
        self.error: BaseException | None = None

    def __call__(self, request: urllib.request.Request, timeout: Any = None) -> io.BytesIO:
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        return io.BytesIO(BODY)


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any socket use fails, even where the `urlopen` patch is missed."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("network access in a test")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    recorder = Recorder()
    monkeypatch.setattr(urllib.request, "urlopen", recorder)
    return recorder


@pytest.fixture
def declared(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_USER_AGENT", USER_AGENT)


def captured(capsysbinary: pytest.CaptureFixture[bytes]) -> tuple[bytes, list[str]]:
    out, err = capsysbinary.readouterr()
    return out, err.decode().splitlines()


@pytest.mark.parametrize("value", [None, "", "  \t"])
@pytest.mark.parametrize("url", [ARCHIVES_URL, "http://example.invalid/x"])
def test_unset_user_agent_fails_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
    opener: Recorder,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
    value: str | None,
    url: str,
) -> None:
    if value is None:
        monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    else:
        monkeypatch.setenv("SEC_USER_AGENT", value)
    target = tmp_path / "f.txt"
    assert sec_get.main([url, "-o", str(target)]) == 2
    out, lines = captured(capsysbinary)
    assert lines == NOT_SET
    assert out == b""
    assert opener.calls == []
    assert not target.exists()


@pytest.mark.parametrize("url", [ARCHIVES_URL, API_URL, "https://WWW.SEC.GOV:443/Archives/x.txt"])
def test_the_declared_user_agent_is_sent(
    opener: Recorder, declared: None, capsysbinary: pytest.CaptureFixture[bytes], url: str
) -> None:
    assert sec_get.main([url]) == 0
    out, lines = captured(capsysbinary)
    assert out == BODY
    assert lines == []
    [(request, timeout)] = opener.calls
    assert request.full_url == url
    assert request.header_items() == [("User-agent", USER_AGENT)]
    assert timeout == sec_get.TIMEOUT


def test_surrounding_whitespace_is_not_sent(
    monkeypatch: pytest.MonkeyPatch, opener: Recorder, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    monkeypatch.setenv("SEC_USER_AGENT", f"  {USER_AGENT}\n")
    assert sec_get.main([ARCHIVES_URL]) == 0
    [(request, _)] = opener.calls
    assert request.header_items() == [("User-agent", USER_AGENT)]


def test_a_line_break_in_the_user_agent_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    # The real urlopen: http.client refuses the header before any socket is used.
    monkeypatch.setenv("SEC_USER_AGENT", "a\nb")
    assert sec_get.main([ARCHIVES_URL]) == 2
    out, lines = captured(capsysbinary)
    error = ValueError("Invalid header value b'a\\nb'")
    assert out == b""
    assert lines == [f"sec_get: request failed for {ARCHIVES_URL}: {error!r}"]


@pytest.mark.parametrize(
    "url",
    [
        "http://www.sec.gov/x",
        "https://notsec.gov/x",
        "https://sec.gov/x",
        "https://sec.gov.example.invalid/x",
    ],
)
def test_other_urls_get_no_request(
    opener: Recorder, declared: None, capsysbinary: pytest.CaptureFixture[bytes], url: str
) -> None:
    assert sec_get.main([url]) == 2
    out, lines = captured(capsysbinary)
    assert out == b""
    assert lines == [f"sec_get: only https URLs on *.sec.gov are fetched, not {url}"]
    assert opener.calls == []


def test_an_http_error_writes_nothing(
    opener: Recorder,
    declared: None,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
) -> None:
    opener.error = HTTPError(ARCHIVES_URL, 403, "Forbidden", Message(), io.BytesIO(b"denied"))
    target = tmp_path / "f.txt"
    assert sec_get.main([ARCHIVES_URL, "-o", str(target)]) == 2
    out, lines = captured(capsysbinary)
    assert lines == [f"sec_get: HTTP 403 Forbidden for {ARCHIVES_URL}"]
    assert out == b""
    assert not target.exists()


@pytest.mark.parametrize(
    "error",
    [
        URLError("offline"),
        TimeoutError("timed out"),
        IncompleteRead(b"part", 10),
    ],
    ids=["urlerror", "timeout", "incomplete-read"],
)
def test_a_failed_request_writes_nothing(
    opener: Recorder,
    declared: None,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
    error: BaseException,
) -> None:
    opener.error = error
    target = tmp_path / "f.txt"
    assert sec_get.main([ARCHIVES_URL, "-o", str(target)]) == 2
    out, lines = captured(capsysbinary)
    assert lines == [f"sec_get: request failed for {ARCHIVES_URL}: {error!r}"]
    assert out == b""
    assert not target.exists()


def test_output_is_resolved_from_the_project_root(
    monkeypatch: pytest.MonkeyPatch,
    opener: Recorder,
    declared: None,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
) -> None:
    root, cwd = tmp_path / "root", tmp_path / "cwd"
    root.mkdir()
    cwd.mkdir()
    monkeypatch.setattr(sec_get, "ROOT", root)
    monkeypatch.chdir(cwd)
    assert sec_get.main([ARCHIVES_URL, "-o", "f.txt"]) == 0
    out, _ = captured(capsysbinary)
    assert (root / "f.txt").read_bytes() == BODY
    assert not (cwd / "f.txt").exists()
    assert out == b""


def test_output_to_an_absolute_path(
    opener: Recorder,
    declared: None,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
) -> None:
    target = tmp_path / "f.txt"
    assert sec_get.main([ARCHIVES_URL, "-o", str(target)]) == 0
    out, lines = captured(capsysbinary)
    assert target.read_bytes() == BODY
    assert out == b""
    assert lines == []


def test_an_unwritable_output_exits_2(
    opener: Recorder,
    declared: None,
    capsysbinary: pytest.CaptureFixture[bytes],
    tmp_path: Path,
) -> None:
    target = tmp_path / "missing" / "f.txt"
    assert sec_get.main([ARCHIVES_URL, "-o", str(target)]) == 2
    out, lines = captured(capsysbinary)
    error = FileNotFoundError(2, "No such file or directory", str(target))
    assert lines == [f"sec_get: cannot write {target}: {error!r}"]
    assert out == b""
    assert not target.parent.exists()
