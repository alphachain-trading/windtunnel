"""Tests for scripts/post_merge.py on the bodies of PR #28 and PR #29."""

import json
import subprocess
from pathlib import Path

import map_graph as mg
import post_merge as pm
import pytest
from test_map_graph import MAP_BODY, FakeGitHub

FIXTURES = Path(__file__).parent / "fixtures"


def _items(pr: int) -> list[pm.Item]:
    return pm.parse_followups((FIXTURES / f"pr{pr}_body.md").read_text(encoding="utf-8"))


def _by_kind(items: list[pm.Item], kind: str) -> list[pm.Item]:
    return [i for i in items if i.kind == kind]


def test_pr28_comments_are_taken_verbatim() -> None:
    comments = _by_kind(_items(28), "comment")
    assert [c.issue for c in comments] == [8, 9, 10]
    assert comments[2].text == (
        "Constraint from [#6 Snapshot](https://github.com/alphachain-trading/windtunnel/"
        "issues/6) ([ADR 0002](https://github.com/alphachain-trading/windtunnel/blob/main/"
        "docs/adr/0002-snapshot.md)): dividend bookings appear as their own line in the run "
        "result, like commission and borrow."
    )
    assert comments[0].text.count("\n- ") == 4
    assert ">" not in comments[0].text.split("\n")[2]


def test_pr28_map_items() -> None:
    items = _items(28)
    assert not _by_kind(items, "edit")
    (add,) = _by_kind(items, "map_add")
    assert add.section == "Decisions so far"
    assert add.text.startswith("- [Snapshot](")
    (check,) = _by_kind(items, "map_check")
    assert check.section == "Not yet specified"
    assert check.text.startswith("data-quality checks")
    assert check.text.endswith("earlier availability time.")
    assert not _by_kind(items, "note")


def test_pr29_comments() -> None:
    comments = _by_kind(_items(29), "comment")
    assert [c.issue for c in comments] == [8, 9, 10, 16, 17, 19, 20]
    assert comments[-1].text.startswith("Review criterion from [#7]")


def test_pr29_edits() -> None:
    items = _items(29)
    edits = [(e.issue, e.old, e.text) for e in _by_kind(items, "edit")]
    assert edits == [
        (3, "The lean own backend is part of Stage 1", "The native backend is part of Stage 1"),
        (3, "lean own backend now", "native backend now"),
        (15, "decides for a lean own backend", "decides for the native backend"),
        (16, "Backend now: a lean own backend.", "Backend now: the native backend."),
        (16, "decides for the lean backend", "decides for the native backend"),
        (17, "The lean backend is part of Stage 1", "The native backend is part of Stage 1"),
    ]
    (note,) = _by_kind(items, "note")
    assert note.text.startswith("Comments, closed tickets (#13)")


def test_pr29_map_items() -> None:
    items = _items(29)
    (add,) = _by_kind(items, "map_add")
    assert add.text.startswith("- [Decision pipeline](")
    (append,) = _by_kind(items, "map_append")
    assert (append.section, append.keyword) == ("Not yet specified", "backend")
    assert append.text.startswith("QuantConnect LEAN")


def test_footer_and_html_comments_are_ignored() -> None:
    body = (
        '## Map updates after merge\n\n<!-- "X" line:\n\n> - example -->\n\n'
        '"Decisions so far" line:\n\n> - [A](x): a\n\nFixes #1\n\n🤖 Generated'
    )
    (item,) = pm.parse_followups(body)
    assert (item.kind, item.text) == ("map_add", "- [A](x): a")


def test_comment_state() -> None:
    assert pm.comment_state("a\n\nb", ["x", "a\r\n\r\nb\n"]) == "present"
    assert pm.comment_state("a b", ["a  b"]) == "missing"


@pytest.mark.parametrize(
    ("old", "new", "body", "state"),
    [
        ("lean x", "native x", "the lean x here", "open"),
        ("lean x", "native x", "the native x here", "done"),
        ("lean x", "native x", "something else", "differs"),
        ("lean x", "native x", "lean x and lean x", "differs"),
        ("x", "x y", "a x b", "open"),
        ("x", "x y", "a x y b", "done"),
    ],
)
def test_edit_state(old: str, new: str, body: str, state: str) -> None:
    assert pm.edit_state(old, new, body) == state


MAP = "\n".join(
    [
        "## Decisions so far",
        "",
        "<!-- index -->",
        "- [One](1): one",
        "",
        "## Not yet specified",
        "",
        "- NautilusTrader as a second backend: deferred.",
        "- Cost model depth.",
        "",
        "## Out of scope",
        "",
        "- Nothing.",
    ]
)


def test_map_add_is_idempotent() -> None:
    line = "- [Two](2): two"
    assert pm.map_add_state("Decisions so far", line, MAP) == "missing"
    after = pm.apply_map_add("Decisions so far", line, MAP)
    assert after.split("\n")[3:5] == ["- [One](1): one", line]
    assert pm.map_add_state("Decisions so far", line, after) == "present"
    assert pm.map_add_state("Missing section", line, MAP) == "differs"


def test_map_append_is_idempotent() -> None:
    text = "LEAN is a candidate."
    assert pm.map_append_state("Not yet specified", "backend", text, MAP) == "open"
    after = pm.apply_map_append("Not yet specified", "backend", text, MAP)
    assert "- NautilusTrader as a second backend: deferred. LEAN is a candidate." in after
    assert pm.map_append_state("Not yet specified", "backend", text, after) == "done"
    assert pm.map_append_state("Not yet specified", "e", text, MAP) == "differs"


def test_edit_then_state_is_done() -> None:
    body = "The lean own backend is part of Stage 1."
    old, new = "The lean own backend", "The native backend"
    after = body.replace(old, new, 1)
    assert pm.edit_state(old, new, after) == "done"


def test_map_check_state() -> None:
    assert pm.map_check_state("Not yet specified", "Cost model depth.", MAP) == "present"
    assert pm.map_check_state("Not yet specified", "absent text", MAP) == "manual"


def test_heading_may_carry_a_suffix() -> None:
    body = '## Issue edits after merge ("a" → "b")\n\n- #3 Notes: "a" → "b".\n'
    (item,) = pm.parse_followups(body)
    assert (item.kind, item.issue, item.old, item.text) == ("edit", 3, "a", "b")


def test_pr_template_has_no_items() -> None:
    template = Path(__file__).parents[2] / ".github" / "pull_request_template.md"
    assert pm.parse_followups(template.read_text(encoding="utf-8")) == []


# --- map graph step, through the real entry point ------------------------------

PR_BODY = "## Comments to post after merge\n\n**On #9:**\n\n> Hello\n\nFixes #34\n"


class FakePostMergeGitHub:
    """Stands in for gh in post_merge: a merged PR with one comment follow-up."""

    def __init__(self, pr_body: str = PR_BODY) -> None:
        self.pr_body = pr_body
        self.comments: list[str] = []
        self.map_body = MAP_BODY.strip()

    def __call__(self, *args: str, stdin: str | None = None) -> str:
        if args[:2] == ("pr", "view"):
            refs = [{"number": 34}]
            body = self.pr_body
            return json.dumps({"state": "MERGED", "body": body, "closingIssuesReferences": refs})
        if args[:2] == ("issue", "view") and "state" in args:
            return "CLOSED\n"
        if args[:2] == ("issue", "view") and "comments" in args:
            return json.dumps({"comments": [{"body": c} for c in self.comments]})
        if args[:3] == ("issue", "view", "3") and "body" in args:
            return self.map_body + "\n"
        if args[:3] == ("issue", "edit", "3"):
            assert stdin is not None
            self.map_body = stdin
            return ""
        if args[:2] == ("issue", "comment"):
            assert stdin is not None
            self.comments.append(stdin)
            return ""
        if args[:2] == ("repo", "view"):
            return "windtunnel\n"
        raise AssertionError(f"unexpected gh call: {args}")


def _failing_graph_gh(*args: str, stdin: str | None = None) -> str:
    raise subprocess.CalledProcessError(1, ["gh", *args], stderr="HTTP 502: Bad Gateway\n")


@pytest.fixture
def post_merge_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[FakePostMergeGitHub, Path]:
    hub = FakePostMergeGitHub()
    monkeypatch.setattr(pm, "gh", hub)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return hub, tmp_path


def _report(home: Path) -> str:
    (path,) = (home / "claude-reports" / "windtunnel").iterdir()
    text = path.read_text(encoding="utf-8")
    path.unlink()
    return text


def test_graph_failure_leaves_followups_and_exit_status_alone(
    post_merge_env: tuple[FakePostMergeGitHub, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, home = post_merge_env
    monkeypatch.setattr(mg, "gh", _failing_graph_gh)
    assert pm.main(["apply", "35"]) == 0
    assert hub.comments == ["Hello"]
    report = _report(home)
    assert "| comment on #9 | Hello | missing | posted |" in report
    assert report.endswith("## Map graph\n\n- failed: HTTP 502: Bad Gateway\n")


def test_graph_runs_last_and_second_run_changes_nothing(
    post_merge_env: tuple[FakePostMergeGitHub, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, home = post_merge_env
    graph = FakeGitHub(MAP_BODY)
    order: list[str] = []

    def graph_gh(*args: str, stdin: str | None = None) -> str:
        order.append("graph")
        return graph(*args, stdin=stdin)

    def flush(self: pm.GitHub) -> None:
        order.append("followups")
        real_flush(self)

    real_flush = pm.GitHub.flush
    monkeypatch.setattr(mg, "gh", graph_gh)
    monkeypatch.setattr(pm.GitHub, "flush", flush)

    assert pm.main(["apply", "35"]) == 0
    assert order[0] == "followups"
    assert set(order[1:]) == {"graph"}
    assert _report(home).endswith("- map #3: graph updated\n")
    assert len(graph.writes) == 1

    assert pm.main(["apply", "35"]) == 0
    assert hub.comments == ["Hello"]
    assert len(graph.writes) == 1
    second = _report(home)
    assert "| comment on #9 | Hello | present | — |" in second
    assert second.endswith("- map #3: graph unchanged\n")


@pytest.mark.parametrize(
    "parent",
    [
        None,
        {"number": 2, "state": "OPEN", "labels": {"totalCount": 1, "nodes": [{"name": "epic"}]}},
        {
            "number": 3,
            "state": "CLOSED",
            "labels": {"totalCount": 1, "nodes": [{"name": "wayfinder:map"}]},
        },
    ],
    ids=["no parent", "parent without map label", "closed map"],
)
def test_graph_is_skipped_without_an_open_parent_map(
    post_merge_env: tuple[FakePostMergeGitHub, Path],
    monkeypatch: pytest.MonkeyPatch,
    parent: dict[str, object] | None,
) -> None:
    hub, home = post_merge_env
    graph = FakeGitHub(MAP_BODY)
    graph.parent = parent
    monkeypatch.setattr(mg, "gh", graph)
    assert pm.main(["apply", "35"]) == 0
    assert hub.comments == ["Hello"]
    assert graph.calls == ["parent"]
    assert graph.writes == []
    assert _report(home).endswith("## Map graph\n\n- graph: skipped (no open map)\n")


MAP_PR_BODY = PR_BODY.replace(
    "Fixes #34",
    '## Map updates after merge\n\n"Decisions so far" line:\n\n> - [Two](2): two\n\nFixes #34',
)


def test_map_followup_goes_to_the_open_parent_map(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hub = FakePostMergeGitHub(MAP_PR_BODY)
    monkeypatch.setattr(pm, "gh", hub)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    graph = FakeGitHub(MAP_BODY)
    monkeypatch.setattr(mg, "gh", graph)
    assert pm.main(["apply", "35"]) == 0
    assert hub.comments == ["Hello"]
    assert "- [One](1): one\n- [Two](2): two" in hub.map_body
    report = _report(tmp_path)
    assert '| map "Decisions so far": add line | - [Two](2): two | missing | edited |' in report
    # One lookup shared by the follow-ups and the graph step, one by the verify pass.
    assert graph.calls.count("parent") == 2


@pytest.mark.parametrize(
    "parent",
    [
        None,
        {"number": 2, "state": "OPEN", "labels": {"totalCount": 1, "nodes": [{"name": "epic"}]}},
    ],
    ids=["no parent", "parent without map label"],
)
def test_map_followup_without_open_map_is_skipped_and_listed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, parent: dict[str, object] | None
) -> None:
    hub = FakePostMergeGitHub(MAP_PR_BODY)
    monkeypatch.setattr(pm, "gh", hub)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    graph = FakeGitHub(MAP_BODY)
    graph.parent = parent
    monkeypatch.setattr(mg, "gh", graph)
    assert pm.main(["apply", "35"]) == 0
    assert hub.comments == ["Hello"]
    assert hub.map_body == MAP_BODY.strip()
    report = _report(tmp_path)
    row = '| map "Decisions so far": add line | - [Two](2): two | skipped (no open map) |'
    assert f"{row} listed for decision |" in report
    assert "## For the owner's decision" in report
    assert "(skipped (no open map)):" in report
    assert report.endswith("- graph: skipped (no open map)\n")


def test_map_lookup_failure_stops_before_writing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = FakePostMergeGitHub(MAP_PR_BODY)
    monkeypatch.setattr(pm, "gh", hub)
    monkeypatch.setattr(mg, "gh", _failing_graph_gh)
    assert pm.main(["apply", "35"]) == 1
    assert hub.comments == []
    assert "map lookup failed: HTTP 502" in capsys.readouterr().out
