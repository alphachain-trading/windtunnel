"""Tests for scripts/post_merge.py on the bodies of PR #28 and PR #29."""

from pathlib import Path

import post_merge as pm
import pytest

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
