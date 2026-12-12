"""Tests for scripts/phase_durations.py, driven through its entry point `main`."""

from __future__ import annotations

import re
from pathlib import Path

import phase_durations
import pytest

# The phases run for 0:30, 3:00, 4:00, ... so that each row has its own time; `rest` and
# `implement` come back after `owner`, and the last line has another offset.
LEDGER = """\
2026-01-05T09:00:00+01:00 rest start
2026-01-05T09:00:30+01:00 plan planner dispatched
2026-01-05T09:03:30+01:00 review-plan reviewer dispatched
2026-01-05T09:07:30+01:00 fix-plan findings to the planner
2026-01-05T09:12:30+01:00 re-review-plan re-review dispatched
2026-01-05T09:18:30+01:00 review-code code review
2026-01-05T09:25:30+01:00 fix-code findings to the implementer
2026-01-05T09:33:30+01:00 re-review-code re-review dispatched
2026-01-05T09:42:30+01:00 review-b pass B
2026-01-05T09:52:30+01:00 fix-b findings to the implementer
2026-01-05T10:03:30+01:00 re-review-b re-review dispatched
2026-01-05T10:15:30+01:00 owner question posted
2026-01-05T10:30:30+01:00 rest answer received
2026-01-05T10:31:00+01:00 implement implementer dispatched
2026-01-05T11:55:00+02:00 end
"""

TABLE = """\
| Phase | Time | Share |
|---|---|---|
| Planning (step 2) | 3:00 | 3 % |
| Plan review (step 3) | 4:00 | 4 % |
| Fix rounds, plan (step 4) | 5:00 | 5 % |
| Re-reviews, plan (step 4) | 6:00 | 6 % |
| Implementation incl. tests and gate (step 6) | 24:00 | 24 % |
| Code review (step 7) | 7:00 | 7 % |
| Fix rounds, code review (step 7) | 8:00 | 8 % |
| Re-reviews, code review (step 7) | 9:00 | 9 % |
| Pass B (step 8) | 10:00 | 10 % |
| Fix rounds, pass B (steps 9, 10) | 11:00 | 11 % |
| Re-reviews, pass B (steps 9, 10) | 12:00 | 12 % |
| Waiting for the owner | 15:00 | - |
| Rest (controller, question checks, CI wait) | 1:00 | 1 % |
| Agent time | 100:00 | - |
| Total | 115:00 | - |
"""


def run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], ledger: str
) -> tuple[int, list[str], str]:
    """Exit code, table lines and error output of `main` on `ledger`."""
    path = tmp_path / "ledger.md"
    path.write_text(ledger, encoding="utf-8")
    code = phase_durations.main([str(path)])
    out, err = capsys.readouterr()
    return code, out.splitlines(), err


def test_the_table_of_a_known_ledger(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, lines, _ = run(tmp_path, capsys, LEDGER)

    assert code == 0
    assert lines == TABLE.splitlines()


def test_every_phase_has_a_row_even_without_time(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = "2026-01-05T09:00:00+01:00 rest start\n2026-01-05T09:02:00+01:00 end\n"

    _, lines, _ = run(tmp_path, capsys, ledger)

    assert [line.split(" | ")[0] for line in lines[2:-2]] == [
        line.split(" | ")[0] for line in TABLE.splitlines()[2:-2]
    ]
    assert "| Planning (step 2) | 0:00 | 0 % |" in lines
    assert "| Rest (controller, question checks, CI wait) | 2:00 | 100 % |" in lines


def test_a_share_is_rounded_to_the_nearest_percent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = """\
2026-01-05T09:00:00+01:00 plan
2026-01-05T09:00:01+01:00 implement
2026-01-05T09:00:03+01:00 end
"""

    _, lines, _ = run(tmp_path, capsys, ledger)

    assert "| Planning (step 2) | 0:01 | 33 % |" in lines
    assert "| Implementation incl. tests and gate (step 6) | 0:02 | 67 % |" in lines


def test_a_tie_is_rounded_to_the_even_percent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # 23 s and 17 s of 40 s: 57.5 % and 42.5 %.
    ledger = """\
2026-01-05T09:00:00+01:00 plan
2026-01-05T09:00:23+01:00 implement
2026-01-05T09:00:40+01:00 end
"""

    _, lines, _ = run(tmp_path, capsys, ledger)

    assert "| Planning (step 2) | 0:23 | 58 % |" in lines
    assert "| Implementation incl. tests and gate (step 6) | 0:17 | 42 % |" in lines


@pytest.mark.parametrize(
    ("ledger", "total"),
    [
        ("2026-01-05T09:00:00+01:00 rest start\n2026-01-05T09:00:00+01:00 end\n", "0:00"),
        ("2026-01-05T09:00:00+01:00 owner question\n2026-01-05T09:02:00+01:00 end\n", "2:00"),
    ],
)
def test_a_ledger_without_agent_time_has_no_shares(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], ledger: str, total: str
) -> None:
    code, lines, _ = run(tmp_path, capsys, ledger)

    assert code == 0
    assert {line.split(" | ")[2] for line in lines[2:]} == {"- |"}
    assert lines[-2:] == ["| Agent time | 0:00 | - |", f"| Total | {total} | - |"]


def test_times_are_compared_with_their_offset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The autumn clock change: the local time runs backwards, the time itself forwards.
    ledger = "2026-10-25T02:50:00+02:00 plan\n2026-10-25T02:05:00+01:00 end\n"

    code, lines, _ = run(tmp_path, capsys, ledger)

    assert code == 0
    assert "| Planning (step 2) | 15:00 | 100 % |" in lines


def test_comments_blank_lines_and_lines_after_end_are_not_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    noisy = "# Ledger run 1\n\n" + LEDGER.replace("rest start\n", "rest start\n   \n# a note\n")
    noisy += "2026-01-05T12:00:00+01:00 rest later note\nfree text\n"

    code, lines, _ = run(tmp_path, capsys, noisy)

    assert code == 0
    assert lines == TABLE.splitlines()


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("Step 1: issue saved.", "line 2: no time with offset"),
        ("2026-01-05T09:01:00 plan no offset", "line 2: no time with offset"),
        ("2026-01-05T09:01:00+01:00 reveiw-b typo", "line 2: unknown phase 'reveiw-b'"),
        ("2026-01-05T09:01:00+01:00", "line 2: unknown phase ''"),
        # Later on the local clock, earlier in time.
        ("2026-01-05T09:30:00+02:00 plan", "line 2: time earlier than the one before"),
    ],
)
def test_a_bad_line_gives_no_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], line: str, message: str
) -> None:
    ledger = f"2026-01-05T09:00:00+01:00 rest start\n{line}\n2026-01-05T09:02:00+01:00 end\n"

    code, lines, err = run(tmp_path, capsys, ledger)

    assert code == 2
    assert lines == []
    assert err == f"no phase table: {message}\n"


def test_a_ledger_without_end_gives_no_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = "2026-01-05T09:00:00+01:00 rest start\n2026-01-05T09:02:00+01:00 plan\n"

    code, lines, err = run(tmp_path, capsys, ledger)

    assert code == 2
    assert lines == []
    assert err == "no phase table: no `end` line\n"


def test_a_ledger_that_cannot_be_read_gives_no_table(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = phase_durations.main([str(tmp_path / "missing.md")])
    out, err = capsys.readouterr()

    assert code == 2
    assert out == ""
    assert err.startswith("no phase table: ")
    assert "missing.md" in err


def test_the_autopilot_doc_names_the_phases_of_the_table() -> None:
    doc = (phase_durations.ROOT / "docs/agents/autopilot.md").read_text(encoding="utf-8")
    listed = doc.split("The phase names what runs", 1)[1].split("on the last line", 1)[0]

    assert re.findall(r"`([a-z-]+)`", listed) == [*phase_durations.ROWS, phase_durations.END]


def test_a_relative_path_is_resolved_from_the_project_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "ledger.md").write_text(LEDGER, encoding="utf-8")
    monkeypatch.setattr(phase_durations, "ROOT", root)
    monkeypatch.chdir(tmp_path)

    assert phase_durations.main(["ledger.md"]) == 0
    assert capsys.readouterr().out == TABLE
