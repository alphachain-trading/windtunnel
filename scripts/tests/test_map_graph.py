"""Tests for scripts/map_graph.py on a recorded GraphQL response for map #3."""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path
from typing import Any

import map_graph as mg
import pytest

FIXTURES = Path(__file__).parent / "fixtures"
MAP_BODY = "## Notes\n\nSome notes.\n\n## Decisions so far\n\n- [One](1): one\n"


def _response() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / "map3_graphql.json").read_text("utf-8"))
    return data


def _tickets(data: dict[str, Any] | None = None) -> list[mg.Ticket]:
    return mg.parse_response(data or _response())[1]


class FakeGitHub:
    """Stands in for the gh CLI: serves the fixture and records body writes."""

    def __init__(self, body: str, data: dict[str, Any] | None = None) -> None:
        self.body = body
        self.data = data or _response()
        self.parent: dict[str, Any] | None = {
            "number": 3,
            "state": "OPEN",
            "labels": {"totalCount": 1, "nodes": [{"name": "wayfinder:map"}]},
        }
        self.calls: list[str] = []
        self.writes: list[str] = []

    def __call__(self, *args: str, stdin: str | None = None) -> str:
        if args[:2] == ("api", "graphql") and "parent {" in args[-1]:
            self.calls.append("parent")
            return json.dumps({"data": {"repository": {"issue": {"parent": self.parent}}}})
        if args[:2] == ("api", "graphql"):
            self.calls.append("graphql")
            return json.dumps(self.data)
        if args[:2] == ("issue", "view"):
            self.calls.append("read body")
            return self.body + "\n"
        if args[:2] == ("issue", "edit"):
            assert stdin is not None
            self.calls.append("write body")
            self.writes.append(stdin)
            self.body = stdin
            return ""
        raise AssertionError(f"unexpected gh call: {args}")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    hub = FakeGitHub(MAP_BODY)
    monkeypatch.setattr(mg, "gh", hub)
    return hub


def test_statuses_from_native_data() -> None:
    map_number, tickets = mg.parse_response(_response())
    assert map_number == 3
    by_status: dict[str, list[int]] = {}
    for t in sorted(tickets, key=lambda t: t.number):
        by_status.setdefault(t.status, []).append(t.number)
    assert by_status == {
        "done": [4, 5, 6, 7, 8, 12, 13, 14],
        "ready": [9, 10],
        "blocked": [11, 16, 17, 18, 19, 20, 21],
        "deferred": [15],
    }


def test_deferred_label_wins_over_blockers_but_not_over_closed() -> None:
    base = mg.Ticket(1, "t", False, frozenset({"deferred"}), frozenset({2}), frozenset({2}))
    assert base.status == "deferred"
    closed = mg.Ticket(1, "t", True, frozenset({"deferred"}), frozenset(), frozenset())
    assert closed.status == "done"


def test_output_is_byte_identical_for_shuffled_input() -> None:
    data = _response()
    shuffled = copy.deepcopy(data)
    issue = shuffled["data"]["repository"]["issue"]
    random.Random(7).shuffle(issue["subIssues"]["nodes"])
    for node in issue["subIssues"]["nodes"]:
        random.Random(node["number"]).shuffle(node["blockedBy"]["nodes"])
    assert mg.render_block(_tickets(shuffled)) == mg.render_block(_tickets(data))


def test_edges_only_between_sub_issues_but_outside_blockers_count() -> None:
    data = _response()
    issue = data["data"]["repository"]["issue"]
    node9 = next(n for n in issue["subIssues"]["nodes"] if n["number"] == 9)
    node9["blockedBy"]["nodes"].append({"number": 999, "state": "OPEN"})
    node9["blockedBy"]["totalCount"] += 1
    tickets = _tickets(data)
    mermaid = mg.render_mermaid(tickets)
    assert "n999" not in mermaid
    assert next(t for t in tickets if t.number == 9).status == "blocked"


def test_mermaid_shape() -> None:
    lines = mg.render_mermaid(_tickets()).split("\n")
    assert lines[0] == "flowchart TD"
    assert lines[1] == '    n4["#4 Layers and module boundaries"]'
    assert '    n15["#15 Spike: NautilusTrader behind the draft…"]' in lines
    edges = [line for line in lines if "-->" in line]
    assert edges[0] == "    n4 --> n7"
    assert "    n20 --> n21" in edges
    assert "    class n15 deferred" in lines


def test_label_escaping_and_short_title() -> None:
    t = mg.Ticket(1, 'Say "hi" & bye', False, frozenset(), frozenset(), frozenset())
    assert '#quot;hi#quot; #amp; bye"]' in mg.render_mermaid([t])
    assert mg.short_title("a" * 50) == "a" * 40 + "…"
    assert mg.short_title("short title") == "short title"


def test_truncated_page_is_an_error() -> None:
    data = _response()
    data["data"]["repository"]["issue"]["subIssues"]["totalCount"] = 101
    with pytest.raises(mg.GraphError, match="page size"):
        mg.parse_response(data)


def test_check_writes_nothing(fake: FakeGitHub, capsys: pytest.CaptureFixture[str]) -> None:
    assert mg.main(["check", "3"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("```mermaid\nflowchart TD\n")
    assert out.rstrip().endswith("map #3: graph would change")
    assert fake.writes == []


def test_apply_inserts_once_then_changes_nothing(
    fake: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    assert mg.main(["apply", "3"]) == 0
    assert fake.calls == ["graphql", "read body", "write body"]
    (body,) = fake.writes
    assert body.index("## Dependency graph") < body.index("## Decisions so far")
    assert body.count(mg.GRAPH_START) == 1
    assert body.replace(mg.render_block(_tickets()) + "\n\n", "").replace(
        "## Dependency graph\n\n", ""
    ) == MAP_BODY.rstrip("\n")
    assert "map #3: graph updated" in capsys.readouterr().out

    assert mg.main(["apply", "3"]) == 0
    assert len(fake.writes) == 1
    assert "map #3: graph unchanged" in capsys.readouterr().out


def test_apply_replaces_only_the_block_and_rereads_the_body(fake: FakeGitHub) -> None:
    stale = f"{mg.GRAPH_START}\nold graph\n{mg.GRAPH_END}"
    fake.body = f"intro\n\n{stale}\n\nedited by someone else\n"
    assert mg.main(["apply", "3"]) == 0
    (body,) = fake.writes
    assert body == f"intro\n\n{mg.render_block(_tickets())}\n\nedited by someone else"


def test_malformed_markers_fail_without_writing(
    fake: FakeGitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.body = f"{mg.GRAPH_START}\nx\n{mg.GRAPH_START}\n{mg.GRAPH_END}"
    assert mg.main(["apply", "3"]) == 1
    assert fake.writes == []
    assert "malformed graph markers" in capsys.readouterr().err


def test_insert_at_end_without_decisions_heading() -> None:
    body = mg.replace_block("## Notes\n\nx\n", "BLOCK")
    assert body == "## Notes\n\nx\n\n## Dependency graph\n\nBLOCK\n"


@pytest.mark.parametrize(
    ("state", "labels"),
    [("OPEN", ["wayfinder:task"]), ("CLOSED", ["wayfinder:map"])],
    ids=["non-map issue", "closed map"],
)
def test_argument_must_be_an_open_map(
    fake: FakeGitHub, capsys: pytest.CaptureFixture[str], state: str, labels: list[str]
) -> None:
    issue = fake.data["data"]["repository"]["issue"]
    issue["state"] = state
    issue["labels"] = {"totalCount": len(labels), "nodes": [{"name": n} for n in labels]}
    assert mg.main(["apply", "3"]) == 1
    assert fake.writes == []
    assert "#3 is not an open wayfinder:map issue" in capsys.readouterr().err


def test_map_number_is_required() -> None:
    with pytest.raises(SystemExit):
        mg.main(["apply"])
