#!/usr/bin/env python3
"""Who the members of the hub are, and the project table in the hub AGENTS.md.

    projects.py list                             member projects in use (not set aside), one path a line
    projects.py list --tools                     the same, each line "TOOL<TAB>PATH" (runo or obso)
    projects.py add NAME SIMULATOR DESCRIPTION [GROUP]   append a row (no-op if NAME is listed)
    projects.py remove NAME                      drop the row of NAME (and its notes on the shelf)
    projects.py find NAME                        the link of NAME (in use, older layout, or set aside); exit 1 if none
    projects.py groups                           the groups under projects/, one a line
    projects.py shelf-line                       one line on what is set aside, or nothing
    projects.py papers                           one line per paper in use: track, title, sources (paper.toml)

Where a link sits says what it is (lib/hubops/shelf.py moves it: ./hub defer / archive / restore / move):

    projects/NAME, projects/GROUP/NAME, papers/NAME   in use
    deferred/projects/NAME, deferred/papers/NAME      set aside, back later
    archive/projects/NAME, archive/papers/NAME        set aside, done or stopped

Member projects may sit in groups: a real directory under ``projects/`` that is not itself a member
(``projects/dust/dust_charging``; groups may nest, ``projects/obs/moon/NAME``). A group only sorts the
links; the member is still known by its NAME alone (``./hub term NAME``, ``[projects.NAME]`` in
``auto/config.toml``, ``PROJECT/RUN`` in hub auto), so names are unique across groups. What is set
aside sits flat under ``deferred/projects/``, and its group is kept in ``.hub/shelf.toml`` for restore.

A member is a runops project (``runops.toml``, worked with ``runo``) or an obsops project
(``obsops.toml``, satellite data analysis, worked with ``obso``); ``member_type`` tells which and what
differs between them (``MemberType``), ``member_tool`` gives its command.

``member_paths`` and ``paper_paths`` return those in use unless asked for all, so every view and
loop of the hub skips what is set aside. ``.hub/shelf.toml`` keeps notes on each one set aside
(since, until, why, its row of the table in AGENTS.md), keyed by where it sits in use
(``"projects/NAME"``, ``"papers/NAME"``); the location, not the notes, decides the state.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from .hubdir import hub_root

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    sys.exit("projects.py needs Python >= 3.11 (tomllib)")

HEADER = "| dir | simulator | 内容 |"
# A group under projects/ (lower_snake_case; nested groups are "a/b").
GROUP_RE = re.compile(r"[a-z][a-z0-9_]*(?:/[a-z][a-z0-9_]*)*")
PAPER_HEADER = "| dir | source | 内容 |"
SHELVES = {"deferred": "deferred", "archived": "archive"}  # state -> the directory under the hub that holds it
KINDS = ("projects", "papers")
@dataclass(frozen=True)
class MemberType:
    """A kind of member project and what the hub does with it. What differs between runops and obsops is
    named here once; the rest of the hub asks ``member_type(path)`` instead of comparing tool names."""
    name: str                  # runops | obsops
    tool: str                  # the command that works in it: runo | obso
    marker: str                # the file at its top that marks it
    simulation_runs: bool      # it has simulation runs: hub auto submits, cancels and watches them (runops).
    #                            Without them, its analysis jobs are what research mode spends (obsops).
    safety_net: bool           # hub auto works on it outside research mode
    list_flags: tuple          # `list` flags beyond the common ones: --all (archived too), --scratch
    deploys_skills: bool       # `TOOL update` keeps its skills, and ./hub relink links them
    run_job: str               # a run's own job script, relative to the run directory
    has_origin: bool           # its manifests carry origin.created_by (obsops: read from the run's why)
    section_file: str          # the hub's copy of the hub section of its AGENTS.md (in .hub/)


RUNOPS = MemberType("runops", "runo", "runops.toml", simulation_runs=True, safety_net=True,
                    list_flags=("--all", "--scratch"), deploys_skills=True, run_job="submit/job.sh",
                    has_origin=True, section_file="member_section.md")
OBSOPS = MemberType("obsops", "obso", "obsops.toml", simulation_runs=False, safety_net=False,
                    list_flags=(), deploys_skills=False, run_job="log/job.sh",
                    has_origin=False, section_file="member_section_obsops.md")
MEMBER_TYPES = (RUNOPS, OBSOPS)
# The file that marks a member project, and the command that works in it.
MARKERS = {kind.marker: kind.tool for kind in MEMBER_TYPES}


def member_type(path: Path) -> MemberType | None:
    """RUNOPS or OBSOPS by the file that marks PATH; None for anything else."""
    for kind in MEMBER_TYPES:
        if (path / kind.marker).is_file():
            return kind
    return None


def type_of_tool(tool: str | None) -> MemberType:
    """The member type whose command is TOOL (RUNOPS for None or a tool it does not know)."""
    return next((kind for kind in MEMBER_TYPES if kind.tool == tool), RUNOPS)


def member_tool(path: Path) -> str | None:
    """``runo`` for a runops project, ``obso`` for an obsops project, None for anything else."""
    kind = member_type(path)
    return kind.tool if kind else None


# ---------------------------------------------------------------- the shelf

def shelf_file(hub: Path) -> Path:
    return hub / ".hub" / "shelf.toml"


def load_shelf(hub: Path) -> dict[str, dict]:
    """{"projects/NAME" or "papers/NAME": notes} for what is set aside. Unreadable notes read as none."""
    path = shelf_file(hub)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"!! {path} is not readable ({exc}); the notes on what is set aside are ignored", file=sys.stderr)
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def save_shelf(hub: Path, entries: dict[str, dict]) -> None:
    out = ["# Notes on the members and papers set aside (archive/, deferred/). ./hub archive / defer write them,",
           "# ./hub restore removes them. why and until may be edited by hand; where the link sits decides the state.",
           ""]
    for key in sorted(entries):
        out.append(f"[{json.dumps(key)}]")
        out += [f"{k} = {json.dumps(str(v), ensure_ascii=False)}" for k, v in entries[key].items() if v not in ("", None)]
        out.append("")
    text = "\n".join(out)
    tomllib.loads(text)  # fail loudly rather than leave a broken file
    path = shelf_file(hub)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


@contextmanager
def shelf_lock(hub: Path):
    """Hold .hub/shelf.lock while moving links and rewriting the notes."""
    (hub / ".hub").mkdir(parents=True, exist_ok=True)
    with open(hub / ".hub" / "shelf.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def shelved(hub: Path) -> list[dict]:
    """What is set aside: {state, kind ("projects" | "papers"), name, key, link}, by state, kind and name.

    A link whose target is gone is listed too, so that it can be seen and restored or removed.
    """
    found = []
    for state, top in SHELVES.items():
        for kind in KINDS:
            parent = hub / top / kind
            if not parent.is_dir():
                continue
            for link in sorted(parent.iterdir()):
                if not link.name.startswith(".") and (link.is_symlink() or link.is_dir()):
                    found.append({"state": state, "kind": kind, "name": link.name, "key": f"{kind}/{link.name}",
                                  "link": link})
    return found


def shelved_projects(hub: Path) -> set[str]:
    """Names of the member projects set aside."""
    return {item["name"] for item in shelved(hub) if item["kind"] == "projects"}


def is_due(entry: dict) -> bool:
    try:
        return bool(entry.get("until")) and date.fromisoformat(entry["until"]) <= date.today()
    except ValueError:
        return False


def shelf_line(hub: Path) -> str:
    """``shelf: deferred 2 (a until 12-01, papers/b), archived 3 — ./hub shelf``, or "" when nothing is set aside."""
    items, notes = shelved(hub), load_shelf(hub)
    parts = []
    for state in SHELVES:
        keys = [i["key"] for i in items if i["state"] == state]
        if not keys:
            continue
        if state == "deferred":
            shown = []
            for key in keys:
                label, until = key.removeprefix("projects/"), notes.get(key, {}).get("until", "")
                if until:
                    label += f" until {until[5:]}" + (", due" if is_due(notes[key]) else "")
                shown.append(label)
            parts.append(f"deferred {len(keys)} ({', '.join(shown)})")
        else:
            parts.append(f"archived {len(keys)}")
    return f"shelf: {', '.join(parts)} — ./hub shelf" if parts else ""


# ---------------------------------------------------------------- members and papers

def in_projects(hub: Path) -> list[Path]:
    """Members under projects/, its groups included, by path. A name may appear twice here (see duplicates)."""
    def walk(parent: Path) -> list[Path]:
        found = []
        for path in sorted(parent.iterdir()):
            if path.name.startswith("."):
                continue
            if member_tool(path):
                found.append(path)
            elif path.is_dir() and not path.is_symlink():  # a group; a link that is not a member is left alone
                found += walk(path)
        return found
    root = hub / "projects"
    return walk(root) if root.is_dir() else []


def member_group(hub: Path, link: Path) -> str:
    """The group of a member's link under projects/ ("" at the top, "dust", "obs/moon"); "" anywhere else."""
    try:
        rel = link.parent.relative_to(hub / "projects")
    except ValueError:
        return ""
    return rel.as_posix() if rel.parts else ""


def groups(hub: Path) -> list[str]:
    """The groups under projects/, nested ones as "a/b", empty ones too."""
    found = []
    def walk(parent: Path) -> None:
        for path in sorted(parent.iterdir()):
            if not path.name.startswith(".") and path.is_dir() and not path.is_symlink() and not member_tool(path):
                found.append(path.relative_to(hub / "projects").as_posix())
                walk(path)
    if (hub / "projects").is_dir():
        walk(hub / "projects")
    return found


def duplicates(hub: Path) -> dict[str, list[Path]]:
    """Names held by more than one link under projects/ or the shelf (the hub knows a member by its name)."""
    seen: dict[str, list[Path]] = {}
    shelf = [p for top in SHELVES.values() for p in sorted((hub / top / "projects").glob("*"))
             if (hub / top / "projects").is_dir() and (p.is_symlink() or p.is_dir())]
    for path in (*in_projects(hub), *shelf):
        seen.setdefault(path.name, []).append(path)
    return {name: paths for name, paths in seen.items() if len(paths) > 1}


def member_paths(hub: Path, shelved: bool = False) -> list[Path]:
    """Member projects (links with a runops.toml or obsops.toml) under projects/ (and its groups) and,
    from older hubs, the hub itself.

    With *shelved*, those under deferred/projects/ and archive/projects/ too. When a name sits in
    several places, projects/ wins, then the older layout; within projects/, the first by path.
    """
    parents = [hub / top / "projects" for top in SHELVES.values()] if shelved else []
    members = {}
    for parent in (*parents, hub):
        if parent.is_dir():
            for path in parent.iterdir():
                if not path.name.startswith(".") and member_tool(path):
                    members[path.name] = path
    grouped: dict[str, Path] = {}
    for path in in_projects(hub):
        grouped.setdefault(path.name, path)
    members.update(grouped)
    return [members[name] for name in sorted(members)]


def find(hub: Path, name: str) -> Path | None:
    """The link of member NAME: in use under projects/, else in the older layout, else set aside."""
    for path in in_projects(hub):
        if path.name == name:
            return path
    for link in (hub / name, *(hub / top / "projects" / name for top in SHELVES.values())):
        if member_tool(link) or (link.parent != hub and link.is_symlink()):
            return link
    return None


def paper_paths(hub: Path, shelved: bool = False) -> list[Path]:
    """The directories under papers/ (links to paperops projects); with *shelved*, those set aside too."""
    parents = [hub / top / "papers" for top in SHELVES.values()] if shelved else []
    papers = {}
    for parent in (*parents, hub / "papers"):
        if parent.is_dir():
            for path in parent.iterdir():
                if path.is_dir() and not path.name.startswith("."):
                    papers[path.name] = path
    return [papers[name] for name in sorted(papers)]


def code_paths(hub: Path) -> list[Path]:
    """The links under codes/ that lead to a directory: repositories an agent develops from the hub.

    ``codes/NAME`` is a link to a checkout, or a directory of the hub (its rules, a log, scratch) that
    holds links to the checkout and to the place where its worktrees are made; such directories may sit
    in groups (``codes/GROUP/NAME``). Every link to a directory found on the way down counts, so a new
    place is added by linking it there. Links are not followed, and ``working/`` (scratch output) and
    dot names are not searched.
    """
    root = hub / "codes"
    out: list[Path] = []
    for here, dirnames, _ in os.walk(root):
        here_path = Path(here)
        kept = []
        for name in sorted(dirnames):
            path = here_path / name
            if name.startswith("."):
                continue
            if path.is_symlink():
                out.append(path)
            elif name != "working" and len(path.relative_to(root).parts) < 4:
                kept.append(name)
        dirnames[:] = kept
    return out


def paper_lines(hub: Path) -> list[str]:
    """One line per paper in use: where it is, its track, title and sources, read from its ``paper.toml``."""
    out = []
    for link in paper_paths(hub):
        try:
            with open(link / "paper.toml", "rb") as f:
                data = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            out.append(f"papers/{link.name}  !! paper.toml not read ({type(exc).__name__})")
            continue
        paper = data.get("paper") or {}
        sources = [str(s.get("name") or s.get("path") or "?") for s in data.get("sources") or [] if isinstance(s, dict)]
        out.append(f"papers/{link.name}  {paper.get('track') or 'track unset'}  {paper.get('title') or '(no title)'}"
                   + (f"  <- {', '.join(sources)}" if sources else ""))
    return out


# ---------------------------------------------------------------- the tables in AGENTS.md

def rows(lines: list[str], header: str = HEADER) -> tuple[int, int]:
    """Index of the header line and one past the last table row."""
    start = lines.index(header)
    end = start + 2  # header + separator
    while end < len(lines) and lines[end].startswith("| `"):
        end += 1
    return start, end


def descriptions(hub: Path) -> dict[str, str]:
    """Member name and its description from the project table in AGENTS.md."""
    try:
        lines = (hub / "AGENTS.md").read_text(encoding="utf-8").splitlines()
        start, end = rows(lines)
    except (OSError, ValueError):
        return {}
    found = {}
    for line in lines[start + 2:end]:
        cells = [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if len(cells) == 3 and cells[0].endswith("/`"):
            found[cells[0].strip("`/").split("/")[-1]] = cells[2]
    return found


def row_pattern(key: str) -> re.Pattern:
    """How a table row of the member or paper at KEY (``projects/NAME``, ``papers/NAME``) starts.

    A member's row may name it in a group (``projects/dust/NAME/``) or in the older layout (``NAME/``).
    """
    name = re.escape(key.split("/")[-1])
    if key.startswith("papers/"):
        return re.compile(rf"\| `papers/{name}/` ")
    return re.compile(rf"\| `(?:projects/(?:[^`/|]+/)*)?{name}/` ")


def row_path(name: str, group: str = "") -> str:
    """The dir cell of a member's row: ``projects/NAME/`` or ``projects/GROUP/NAME/``."""
    return f"projects/{group}/{name}/" if group else f"projects/{name}/"


def take_row(hub: Path, key: str) -> tuple[str, str]:
    """Remove the row of KEY from its table in the hub AGENTS.md. Returns (the row or "", a note when there was none)."""
    agents, header = hub / "AGENTS.md", PAPER_HEADER if key.startswith("papers/") else HEADER
    try:
        lines = agents.read_text(encoding="utf-8").splitlines()
        start, end = rows(lines, header)
    except (OSError, ValueError):
        return "", f"no table headed {header!r} in {agents}; no row was moved"
    found = [i for i in range(start + 2, end) if row_pattern(key).match(lines[i])]
    if not found:
        return "", f"no row for {key} in the table of {agents}"
    row = lines.pop(found[0])
    agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return row, ""


def put_row(hub: Path, key: str, row: str) -> str:
    """Append ROW to its table in the hub AGENTS.md unless KEY already has one. Returns a note when it could not."""
    agents, header = hub / "AGENTS.md", PAPER_HEADER if key.startswith("papers/") else HEADER
    try:
        lines = agents.read_text(encoding="utf-8").splitlines()
        start, end = rows(lines, header)
    except (OSError, ValueError):
        return f"no table headed {header!r} in {agents}; add this row by hand:\n  {row}"
    if any(row_pattern(key).match(line) for line in lines[start:end]):
        return ""
    lines.insert(group_end(lines, start, end, row) or end, row)
    agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ""


def group_end(lines: list[str], start: int, end: int, row: str) -> int | None:
    """One past the last row of ROW's group in the table (so a group's rows stay together); None if it has none."""
    found = re.match(r"\| `projects/((?:[^`/|]+/)+)[^`/|]+/` ", row)
    if found:
        prefix = f"| `projects/{found.group(1)}"
        same = [i for i in range(start + 2, end) if lines[i].startswith(prefix)]
        if same:
            return same[-1] + 1
    return None


def set_row_path(hub: Path, name: str, group: str) -> str:
    """Point the row of member NAME at ``projects/GROUP/NAME/`` and keep it with its group. A note when it could not."""
    agents = hub / "AGENTS.md"
    try:
        lines = agents.read_text(encoding="utf-8").splitlines()
        start, end = rows(lines)
    except (OSError, ValueError):
        return f"no table headed {HEADER!r} in {agents}; change the row of {name} by hand"
    found = [i for i in range(start + 2, end) if row_pattern(f"projects/{name}").match(lines[i])]
    if not found:
        return f"no row for projects/{name} in the table of {agents}"
    old = lines.pop(found[0])
    row = re.sub(r"^\| `[^`]*` ", lambda _: f"| `{row_path(name, group)}` ", old, count=1)
    lines.insert(group_end(lines, start, end - 1, row) or found[0], row)  # the first of its group stays where it was
    agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ""


def main(argv: list[str]) -> int:
    hub = hub_root()
    if argv == ["list"]:
        for member in member_paths(hub):
            print(member)
        return 0
    if argv == ["list", "--tools"]:
        for member in member_paths(hub):
            print(f"{member_tool(member)}\t{member}")
        return 0
    if len(argv) == 2 and argv[0] == "find":
        link = find(hub, argv[1])
        if link is None:
            return 1
        print(link)
        return 0
    if argv == ["groups"]:
        for group in groups(hub):
            print(group)
        return 0
    if argv == ["papers"]:
        lines = paper_lines(hub)
        if lines:
            print("===== papers (track, title <- sources; from each paper.toml)")
            print("\n".join(lines))
        return 0
    if argv == ["shelf-line"]:
        line = shelf_line(hub)
        if line:
            print(line)
        return 0
    agents = hub_root() / "AGENTS.md"
    lines = agents.read_text(encoding="utf-8").splitlines()
    try:
        start, end = rows(lines)
    except ValueError:
        print(f"!! project table header not found in {agents}; edit the table by hand")
        return 1
    if len(argv) in (4, 5) and argv[0] == "add":
        name, sim, desc = argv[1:4]
        group = argv[4] if len(argv) == 5 else ""
        if any(row_pattern(f"projects/{name}").match(line) for line in lines[start:end]):
            return 0
        row = f"| `{row_path(name, group)}` | {sim} | {desc} |"
        lines.insert(group_end(lines, start, end, row) or end, row)
    elif len(argv) == 2 and argv[0] == "remove":
        name = argv[1]
        lines = [
            line
            for i, line in enumerate(lines)
            if not (start < i < end and row_pattern(f"projects/{name}").match(line))
        ]
        with shelf_lock(hub):
            entries = load_shelf(hub)
            gone = [k for k in (f"projects/{name}", name) if entries.pop(k, None) is not None]
            if gone:
                save_shelf(hub, entries)
    else:
        print(__doc__)
        return 2
    agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
