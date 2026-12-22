#!/usr/bin/env python3
"""The hub section of a member's AGENTS.md (``## runops hub``), kept in step with the hub's copy.

A member's ``AGENTS.md`` carries a section the hub writes: the hub's copy of the member section
(``.hub/member_section.md`` for a runops project, ``.hub/member_section_obsops.md`` for an obsops
project; made from ``templates/`` on first use), followed by the notes hub auto adds while the
member is enabled or in research mode (``MEMBER_NOTE``, ``RESEARCH_NOTE``). The section sits
between ``<!-- hub:begin ... -->`` and ``<!-- hub:end -->``. ``./hub relink`` rewrites what lies
between the marks when the hub's copy or the text of a note changed, keeping which notes the
block holds (``./hub auto enable`` and ``research init`` add them, ``research close`` takes one
out). Lines outside the marks are the project's own and stay. A member whose AGENTS.md has no
hub section gets one (``./hub new``, ``attach``, a ``restore``d member that lost it).

A section from an older hub has ``## runops hub`` without the marks. It is left alone and
reported: put ``<!-- hub:begin -->`` before the heading and ``<!-- hub:end -->`` after the last
line the hub owns (the lines that are not in the hub's copy or a note are the project's own: move
them after the end mark), and the next relink keeps it.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .projects import member_tool, type_of_tool
from .hubdir import CODE, hub_root

REPO = CODE   # the hubops tree: hub, lib/, templates/, skills/
HEADING = "## runops hub"
BEGIN = "<!-- hub:begin: ./hub relink rewrites this block from the hub's .hub/member_section*.md -->"
BEGIN_PREFIX = "<!-- hub:begin"
END = "<!-- hub:end -->"

MEMBER_NOTE_MARK = "- hub auto may visit this project"
MEMBER_NOTE = (
    "- hub auto may visit this project on a schedule: it analyses finished runs that nothing\n"
    "  records yet, appends `[auto]` entries to `LOG.md`, and submits what\n"
    "  `{hub}/auto/config.toml` allows (`--created-by hub-auto`, tag `auto`). Leave the runs it\n"
    "  has claimed alone (see `{hub}/hub auto status`). Do not claim runs when you create them:\n"
    "  if auto could misread a run's output, write the analysis steps (script, README, columns\n"
    "  to watch) in its `why` or a `runo note` instead. Claims, approved branches and holds are\n"
    "  in `{hub}/AGENTS.md` (自動運用)."
)
MEMBER_NOTE_OBSOPS = (
    "- hub auto may visit this project on a schedule, in research mode only: its agent runs\n"
    "  analyses with `obso run ... --slurm` within `{hub}/auto/config.toml` and appends\n"
    "  `[research]` entries to `LOG.md`. Its runs are the ones whose `why` starts with\n"
    "  `[research`; do not start the `why` of your own runs that way. Holds are in\n"
    "  `{hub}/AGENTS.md` (自動運用)."
)

RESEARCH_NOTE_MARK = "- This project runs in hub auto's research mode"
RESEARCH_NOTE = (
    "- This project runs in hub auto's research mode: auto's agent leads the work within\n"
    "  `research/CHARTER.md` and `[research.{name}]` in `{hub}/auto/config.toml`. Its submissions\n"
    "  that pass the research gate (`hub auto submit --kind research|smoke|...`) are approved in\n"
    "  advance by the charter and that table. People add runs and analyses here as in any\n"
    "  project (`runo`, the hub's usual approval rules; they do not count against the research\n"
    "  budget): say in `why` what the run answers, and record results in `LOG.md` under a dated\n"
    "  heading without `[research]`. The agent reads people's new runs and LOG entries at its\n"
    "  next tick and folds them into its plan and its answers (`research/RESULTS.md` or\n"
    "  `./hub findings {name}`). It writes up people's finished runs as it does its own (claim one\n"
    "  to write it up yourself) but never continues or cancels them. `research/PLAN.md` and\n"
    "  `RESULTS.md` are the agent's: ask through `research/INBOX.md` (`./hub auto tell {name}\n"
    "  \"...\"` in the hub), and hold (`./hub auto hold {name} --why ...`) only to stop the agent.\n"
    "  Nobody but the person edits the charter."
)
RESEARCH_NOTE_OBSOPS = (
    "- This project runs in hub auto's research mode: auto's agent leads the work within\n"
    "  `research/CHARTER.md` and `[research.{name}]` in `{hub}/auto/config.toml`. Its analysis\n"
    "  jobs (`obso run ... --slurm`, the hub's analysis-job limits, counted against that table's\n"
    "  budget) are approved in advance by the charter and that table; its runs are the ones whose\n"
    "  `why` starts with `[research`. People add analyses here as in any project (`obso run`, the\n"
    "  hub's usual rules; they do not count against the research budget): say in `why` what the\n"
    "  run answers (not starting with `[research`), and record results in `LOG.md` under a dated\n"
    "  heading without `[research]`. The agent reads people's new runs and LOG entries at its\n"
    "  next tick and folds them into its plan and its answers (`research/RESULTS.md` or\n"
    "  `./hub findings {name}`). It writes up people's finished runs as it does its own but never\n"
    "  reruns them. `research/PLAN.md` and `RESULTS.md` are the agent's: ask through\n"
    "  `research/INBOX.md` (`./hub auto tell {name} \"...\"` in the hub), and hold\n"
    "  (`./hub auto hold {name} --why ...`) only to stop the agent. Nobody but the person edits\n"
    "  the charter."
)


# the notes in the hub section, by member type
MEMBER_NOTES = {"runops": MEMBER_NOTE, "obsops": MEMBER_NOTE_OBSOPS}
RESEARCH_NOTES = {"runops": RESEARCH_NOTE, "obsops": RESEARCH_NOTE_OBSOPS}


def member_note(tool: str | None, hub: Path) -> str:
    return MEMBER_NOTES[type_of_tool(tool).name].format(hub=hub)


def research_note(tool: str | None, hub: Path, name: str) -> str:
    return RESEARCH_NOTES[type_of_tool(tool).name].format(hub=hub, name=name)


def copy_path(hub: Path, tool: str | None) -> Path:
    return hub / ".hub" / type_of_tool(tool).section_file


def hub_copy(hub: Path, tool: str | None) -> str:
    """The hub's copy of the member section, made from the template on first use (``{hub}`` filled in)."""
    path = copy_path(hub, tool)
    if not path.is_file():
        template = REPO / "templates" / path.name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(template.read_text(encoding="utf-8").replace("{hub}", str(hub)), encoding="utf-8")
    return path.read_text(encoding="utf-8")


def bullet_end(lines: list[str], first: int) -> int:
    """The index after a bullet that starts at *first* and goes on in lines indented by two spaces."""
    last = first + 1
    while last < len(lines) and lines[last].startswith("  ") and lines[last].strip():
        last += 1
    return last


def section_span(lines: list[str]) -> tuple[int, int] | None:
    """(first, end) of the hub section: the begin mark (or the heading of an unmarked section) up to the
    end mark (included) or, without marks, the next ``## `` heading. None when there is no hub section."""
    begin = next((i for i, line in enumerate(lines) if line.startswith(BEGIN_PREFIX)), None)
    if begin is not None:
        end = next((i for i in range(begin + 1, len(lines)) if lines[i].strip() == END), None)
        return (begin, end + 1) if end is not None else None
    if HEADING not in lines:
        return None
    start = lines.index(HEADING)
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return start, end


def note_insert_at(lines: list[str]) -> int | None:
    """Where a new note goes: before the end mark, or after the last line of an unmarked section."""
    span = section_span(lines)
    if span is None:
        return None
    start, end = span
    if lines[end - 1].strip() == END:
        end -= 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def notes_in(lines: list[str]) -> list[str]:
    """The kinds of hub auto note in *lines* ("member", "research"), in their order."""
    kinds = []
    for line in lines:
        if line.startswith(MEMBER_NOTE_MARK):
            kinds.append("member")
        elif line.startswith(RESEARCH_NOTE_MARK):
            kinds.append("research")
    return kinds


def block(hub: Path, member: Path, kinds: list[str], name: str | None = None) -> list[str]:
    """The hub section as it should read: the marks around the hub's copy and the notes of *kinds*.
    *name* is the member's name in the hub (default: the name of the link *member*)."""
    tool = member_tool(member)
    name = name or member.name
    lines = [BEGIN] + hub_copy(hub, tool).rstrip("\n").splitlines()
    for kind in kinds:
        note = member_note(tool, hub) if kind == "member" else research_note(tool, hub, name)
        lines += note.splitlines()
    return lines + [END]


def refresh(hub: Path, member: Path, check: bool = False) -> str:
    """Bring the hub section of *member* (a link under the hub) in step; return what happened:
    ``ok`` (already in step), ``rewritten``, ``added`` (there was none; AGENTS.md is made when
    missing), ``unmarked`` (an older section without the marks, left alone) or ``broken`` (a begin
    mark without an end mark, left alone). With *check*, nothing is written."""
    agents = member / "AGENTS.md"
    text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
    lines = text.splitlines()
    if any(line.startswith(BEGIN_PREFIX) for line in lines):
        span = section_span(lines)
        if span is None:
            return "broken"
        start, end = span
        wanted = block(hub, member, notes_in(lines[start:end]))
        if lines[start:end] == wanted:
            return "ok"
        new = lines[:start] + wanted + lines[end:]
        state = "rewritten"
    elif HEADING in lines:
        return "unmarked"
    else:
        new = (lines + [""] if text.strip() else []) + block(hub, member, [])
        state = "added"
    if not check:
        agents.write_text("\n".join(new) + "\n", encoding="utf-8")
    return state


def refresh_all(hub: Path, members: list[Path], check: bool = False) -> dict[str, list[str]]:
    """``refresh`` every member; the member names by what happened."""
    found: dict[str, list[str]] = {}
    for member in members:
        found.setdefault(refresh(hub, member, check), []).append(member.name)
    return found


if __name__ == "__main__":  # pragma: no cover - a manual check: python3 sections.py [--check]
    from .projects import member_paths
    root = hub_root()
    print(refresh_all(root, member_paths(root), "--check" in sys.argv))
