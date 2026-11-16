"""Check and apply the post-merge follow-ups listed in a pull request description.

Used by the /post-merge command. Reads the sections "Comments to post after merge",
"Issue edits after merge" and "Map updates after merge" from the PR body (format in
.github/pull_request_template.md), checks every item against GitHub by content and,
in apply mode, applies only missing or open items with the exact wording from the
body. The map is the open `wayfinder:map` parent of the ticket the PR closes
(map_graph.open_map); without one, map updates are skipped and listed for the
owner's decision. It never writes its own wording, never touches items whose state differs, and
a second run changes nothing.

As its last step it refreshes the generated dependency graph (scripts/map_graph.py;
read-only in check mode) in the map that is the native parent of the ticket the PR
closes. Without an open parent map the step is skipped; closed maps are never
rewritten. A graph failure is reported in its own section and never affects the
follow-ups or the exit status.

Usage: python scripts/post_merge.py {check,apply} <PR>
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import map_graph

COMMENTS = "Comments to post after merge"
EDITS = "Issue edits after merge"
MAP = "Map updates after merge"

Kind = Literal["comment", "edit", "map_add", "map_append", "map_check", "note"]

# States that apply mode acts on; every other state is left alone.
ACTIONABLE = frozenset({"missing", "open"})
# States that need the owner's decision.
SKIPPED = "skipped (no open map)"
FOR_DECISION = frozenset({"differs", "manual", SKIPPED})

_FOOTER = re.compile(r"^(?:Fixes|Closes|Resolves|Refs) #\d*\s*$|^🤖")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_PAIR = re.compile(r'"([^"\n]+)" → "([^"\n]+)"')


@dataclass(frozen=True)
class Item:
    """One follow-up from a PR body."""

    kind: Kind
    label: str
    text: str
    issue: int | None = None
    old: str | None = None
    section: str | None = None
    keyword: str | None = None


# --- parsing -----------------------------------------------------------------


def normalize(text: str) -> str:
    """Unify line endings and strip surrounding whitespace."""
    return text.replace("\r\n", "\n").strip()


def split_sections(body: str) -> dict[str, str]:
    """Map each level-2 heading of a markdown body to its content."""
    out: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in normalize(_HTML_COMMENT.sub("", body)).split("\n"):
        heading = re.match(r"^## (.+?)\s*$", line)
        if heading:
            if current is not None:
                out[current] = "\n".join(lines).strip()
            current, lines = heading.group(1), []
        elif current is not None and not _FOOTER.match(line):
            lines.append(line)
    if current is not None:
        out[current] = "\n".join(lines).strip()
    return out


def _unquote(lines: list[str]) -> str:
    return "\n".join(re.sub(r"^> ?", "", line) for line in lines)


def split_blocks(text: str) -> list[tuple[str, str | None]]:
    """Split a section into (header line, blockquote text or None) pairs."""
    blocks: list[tuple[str, str | None]] = []
    header: str | None = None
    quote: list[str] = []

    def flush() -> None:
        if header is not None:
            blocks.append((header, _unquote(quote) if quote else None))

    for line in text.split("\n"):
        if line.startswith(">"):
            if header is None:
                raise ValueError(f"blockquote without header: {line!r}")
            quote.append(line)
        elif not line.strip():
            if quote:
                flush()
                header, quote = None, []
        else:
            flush()
            header, quote = line, []
    flush()
    return blocks


def parse_comments(text: str) -> list[Item]:
    items: list[Item] = []
    for header, quote in split_blocks(text):
        target = re.match(r"^\*\*On #(\d+):\*\*$", header)
        if target and quote:
            n = int(target.group(1))
            items.append(Item("comment", f"comment on #{n}", quote, issue=n))
        else:
            items.append(Item("note", "unparsed comment block", header))
    return items


def parse_edits(text: str) -> list[Item]:
    items: list[Item] = []
    for line in (line for line in text.split("\n") if line.strip()):
        target = re.match(r"^- #(\d+)\b", line)
        pairs = _PAIR.findall(line)
        if target and pairs:
            n = int(target.group(1))
            where = line[2 : line.index(":")] if ":" in line else f"#{n}"
            for old, new in pairs:
                items.append(Item("edit", f"edit {where}", new, issue=n, old=old))
        else:
            items.append(Item("note", "not an edit", line.removeprefix("- ")))
    return items


def parse_map(text: str) -> list[Item]:
    items: list[Item] = []
    for header, quote in split_blocks(text):
        add = re.match(r'^"(.+?)" line:$', header)
        append = re.match(r'^"(.+?)", (.+?) bullet, append:$', header)
        legacy = re.match(r'^"(.+?)" additions \(from #\d+\): (.+)$', header)
        if add and quote:
            section = add.group(1)
            items.append(Item("map_add", f'map "{section}": add line', quote, section=section))
        elif append and quote:
            section, keyword = append.group(1), append.group(2)
            label = f'map "{section}": append to {keyword} bullet'
            items.append(Item("map_append", label, quote, section=section, keyword=keyword))
        elif legacy and quote is None:
            section = legacy.group(1)
            label = f'map "{section}": additions (check only)'
            items.append(Item("map_check", label, legacy.group(2), section=section))
        else:
            items.append(Item("note", "unparsed map block", header))
    return items


def find_section(sections: dict[str, str], name: str) -> str:
    """Content of the heading `name`, also when the heading adds a suffix after it."""
    found = [text for heading, text in sections.items() if f"{heading} ".startswith(f"{name} ")]
    if len(found) > 1:
        raise ValueError(f"heading {name!r} appears more than once")
    return found[0] if found else ""


def parse_followups(body: str) -> list[Item]:
    """All follow-up items of a PR body, in the order they appear."""
    sections = split_sections(body)
    return (
        parse_comments(find_section(sections, COMMENTS))
        + parse_edits(find_section(sections, EDITS))
        + parse_map(find_section(sections, MAP))
    )


# --- states and pure edits ---------------------------------------------------


def comment_state(expected: str, comments: list[str]) -> str:
    want = normalize(expected)
    return "present" if any(want in normalize(c) for c in comments) else "missing"


def edit_state(old: str, new: str, body: str) -> str:
    count = body.count(old)
    if old in new:  # the new text contains the old one: only the new text decides
        if new in body:
            return "done"
        return "open" if count == 1 else "differs"
    if count == 1:
        return "open"
    if count == 0 and new in body:
        return "done"
    return "differs"


def _section_bounds(lines: list[str], name: str) -> tuple[int, int] | None:
    starts = [i for i, line in enumerate(lines) if line.strip() == f"## {name}"]
    if len(starts) != 1:
        return None
    end = next(
        (i for i in range(starts[0] + 1, len(lines)) if lines[i].startswith("## ")), len(lines)
    )
    return starts[0] + 1, end


def _bullets(lines: list[str], bounds: tuple[int, int]) -> list[int]:
    return [i for i in range(*bounds) if lines[i].startswith("- ")]


def map_add_state(section: str, text: str, body: str) -> str:
    lines = body.split("\n")
    bounds = _section_bounds(lines, section)
    if bounds is None:
        return "differs"
    if normalize(text) in "\n".join(lines[bounds[0] : bounds[1]]):
        return "present"
    return "missing" if _bullets(lines, bounds) else "differs"


def apply_map_add(section: str, text: str, body: str) -> str:
    lines = body.split("\n")
    bounds = _section_bounds(lines, section)
    assert bounds is not None
    last = _bullets(lines, bounds)[-1]
    return "\n".join([*lines[: last + 1], *normalize(text).split("\n"), *lines[last + 1 :]])


def _keyword_bullets(lines: list[str], bounds: tuple[int, int], keyword: str) -> list[int]:
    return [i for i in _bullets(lines, bounds) if keyword.lower() in lines[i].lower()]


def map_append_state(section: str, keyword: str, text: str, body: str) -> str:
    lines = body.split("\n")
    bounds = _section_bounds(lines, section)
    if bounds is None:
        return "differs"
    if normalize(text) in "\n".join(lines[bounds[0] : bounds[1]]):
        return "done"
    return "open" if len(_keyword_bullets(lines, bounds, keyword)) == 1 else "differs"


def apply_map_append(section: str, keyword: str, text: str, body: str) -> str:
    lines = body.split("\n")
    bounds = _section_bounds(lines, section)
    assert bounds is not None
    (target,) = _keyword_bullets(lines, bounds, keyword)
    lines[target] = f"{lines[target].rstrip()} {normalize(text)}"
    return "\n".join(lines)


def map_check_state(section: str, text: str, body: str) -> str:
    lines = body.split("\n")
    bounds = _section_bounds(lines, section)
    if bounds is not None and normalize(text) in "\n".join(lines[bounds[0] : bounds[1]]):
        return "present"
    return "manual"


# --- GitHub ------------------------------------------------------------------


def gh(*args: str, stdin: str | None = None) -> str:
    result = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, check=True)
    return result.stdout


class GitHub:
    """Cached issue bodies and comments, with writes recorded for the report."""

    def __init__(self, tickets: list[int]) -> None:
        self.tickets = tickets
        self.bodies: dict[int, str] = {}
        self.comments: dict[int, list[str]] = {}
        self.dirty: set[int] = set()
        self._map: int | None = None
        self._map_known = False

    def body(self, n: int) -> str:
        if n not in self.bodies:
            self.bodies[n] = normalize(gh("issue", "view", str(n), "--json", "body", "-q", ".body"))
        return self.bodies[n]

    def set_body(self, n: int, body: str) -> None:
        self.bodies[n] = body
        self.dirty.add(n)

    def issue_comments(self, n: int) -> list[str]:
        if n not in self.comments:
            data = json.loads(gh("issue", "view", str(n), "--json", "comments"))
            self.comments[n] = [c["body"] for c in data["comments"]]
        return self.comments[n]

    def map_issue(self) -> int | None:
        """The open parent map of the closed tickets, None without one (looked up once)."""
        if not self._map_known:
            self._map = map_graph.open_map(self.tickets)
            self._map_known = True
        return self._map

    def post_comment(self, n: int, text: str) -> None:
        gh("issue", "comment", str(n), "--body-file", "-", stdin=normalize(text))
        self.issue_comments(n).append(normalize(text))

    def flush(self) -> None:
        for n in sorted(self.dirty):
            gh("issue", "edit", str(n), "--body-file", "-", stdin=self.bodies[n])
        self.dirty.clear()


def state_of(item: Item, hub: GitHub) -> str:
    if item.kind == "comment":
        assert item.issue is not None
        return comment_state(item.text, hub.issue_comments(item.issue))
    if item.kind == "edit":
        assert item.issue is not None and item.old is not None
        return edit_state(item.old, item.text, hub.body(item.issue))
    if item.kind == "note":
        return "note"
    assert item.section is not None
    n = hub.map_issue()
    if n is None:
        return SKIPPED
    body = hub.body(n)
    if item.kind == "map_add":
        return map_add_state(item.section, item.text, body)
    if item.kind == "map_append":
        assert item.keyword is not None
        return map_append_state(item.section, item.keyword, item.text, body)
    return map_check_state(item.section, item.text, body)


def apply_item(item: Item, hub: GitHub) -> str:
    if item.kind == "comment":
        assert item.issue is not None
        hub.post_comment(item.issue, item.text)
        return "posted"
    if item.kind == "edit":
        assert item.issue is not None and item.old is not None
        hub.set_body(item.issue, hub.body(item.issue).replace(item.old, item.text, 1))
        return "edited"
    assert item.section is not None
    n = hub.map_issue()
    assert n is not None
    if item.kind == "map_add":
        hub.set_body(n, apply_map_add(item.section, item.text, hub.body(n)))
    else:
        assert item.keyword is not None
        hub.set_body(n, apply_map_append(item.section, item.keyword, item.text, hub.body(n)))
    return "edited"


# --- report ------------------------------------------------------------------


def _cell(text: str, limit: int = 90) -> str:
    flat = " ".join(text.split()).replace("|", "\\|")
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def render(pr: int, mode: str, preconditions: list[str], rows: list[tuple[Item, str, str]]) -> str:
    out = [f"# /post-merge {pr} ({mode})", "", *[f"- {p}" for p in preconditions], ""]
    out += ["| Item | Expected | State before | Action |", "|---|---|---|---|"]
    for item, state, action in rows:
        expected = f'"{item.old}" → "{item.text}"' if item.old else item.text
        out.append(f"| {_cell(item.label, 60)} | {_cell(expected)} | {state} | {action} |")
    decide = [(i, s) for i, s, _ in rows if s in FOR_DECISION]
    if decide:
        out += ["", "## For the owner's decision", ""]
        for item, state in decide:
            old = f"\n  old: {item.old}" if item.old else ""
            out.append(f"- {item.label} ({state}):{old}\n  text: {item.text}")
    return "\n".join(out) + "\n"


def refresh_graph(mode: Literal["check", "apply"], hub: GitHub) -> str:
    """Refresh the graph of the open parent map of the closed tickets.

    Any failure becomes the returned text, never an error.
    """
    try:
        n = hub.map_issue()
        if n is None:
            return f"graph: {SKIPPED}"
        return map_graph.describe(map_graph.run(mode, n))
    except Exception as exc:  # the graph must never affect the follow-ups
        detail = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else exc
        return f"failed: {' '.join(str(detail).split()) or type(exc).__name__}"


# --- entry point -------------------------------------------------------------


def preconditions(pr: int) -> tuple[bool, list[str], str, list[int]]:
    """Whether the PR is merged and its linked issues closed; notes; body; linked issues."""
    info = json.loads(gh("pr", "view", str(pr), "--json", "state,body,closingIssuesReferences"))
    notes = [f"PR #{pr} state: {info['state']}"]
    ok = info["state"] == "MERGED"
    refs = [int(r["number"]) for r in info["closingIssuesReferences"]]
    if not refs:
        notes.append("no linked issue")
        ok = False
    for n in refs:
        state = gh("issue", "view", str(n), "--json", "state", "-q", ".state").strip()
        notes.append(f"linked issue #{n}: {state}")
        ok = ok and state == "CLOSED"
    return ok, notes, str(info["body"]), refs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("mode", choices=["check", "apply"])
    parser.add_argument("pr", type=int)
    args = parser.parse_args(argv)

    ok, notes, body, closes = preconditions(args.pr)
    if args.mode == "apply" and not ok:
        print("\n".join(["Stopped: PR not merged or linked issue not closed.", *notes]))
        return 2

    hub = GitHub(closes)
    items = parse_followups(body)
    if any(i.kind.startswith("map_") for i in items):
        try:  # resolve the map before anything is written
            hub.map_issue()
        except (map_graph.GraphError, subprocess.CalledProcessError) as exc:
            detail = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else exc
            print(f"Stopped before writing anything: map lookup failed: {detail}".rstrip())
            return 1
    rows: list[tuple[Item, str, str]] = []
    for item in items:
        state = state_of(item, hub)
        action = "—"
        if args.mode == "apply" and state in ACTIONABLE:
            action = apply_item(item, hub)
        elif state in FOR_DECISION:
            action = "listed for decision"
        rows.append((item, state, action))

    if args.mode == "apply":
        hub.flush()
        verify = GitHub(closes)
        rows = [
            (i, s, a if a == "—" or state_of(i, verify) not in ACTIONABLE else "verify failed")
            for i, s, a in rows
        ]

    report = render(args.pr, args.mode, notes, rows)
    report += f"\n## Map graph\n\n- {refresh_graph(args.mode, hub)}\n"
    print(report)
    if args.mode == "apply":
        repo = gh("repo", "view", "--json", "name", "-q", ".name").strip()
        stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M")  # noqa: DTZ005  # local wall-clock time in the report file name
        path = Path.home() / "claude-reports" / repo / f"{stamp}-post-merge-{args.pr}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
        print(f"Report saved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
