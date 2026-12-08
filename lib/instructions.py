#!/usr/bin/env python3
"""How much instruction text every session carries, at the hub, in each member and in each paper.

An agent harness puts two things into every session started in a directory: the instruction
file (``CLAUDE.md`` with its ``@file`` imports, or ``AGENTS.md``) and one name and description
per skill under ``.claude/skills`` (``.agents/skills``). A skill's body is read only when the
skill is used, so it is not counted here. A hub session that reads a file of a member or a
paper may get that directory's instruction file as well; the rows add up then.

    instructions.py            one row per place, then the largest sections of the hub AGENTS.md
    instructions.py --json     the same numbers as JSON

For a member, ``hub section`` is the part of its ``AGENTS.md`` under ``## runops hub`` (what
``./hub attach`` and ``./hub auto enable`` wrote there). What belongs in these files is in
``docs/development.md`` of the hubops repository.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import member_paths, paper_paths  # noqa: E402

# The hub directory (members, AGENTS.md, .hub/ state). ./hub exports it; run by hand, it is the cwd.
HUB = Path(os.environ.get("RUNOPS_HUB_DIR") or Path.cwd()).resolve()
SKILL_KINDS = (".claude", ".agents")
HUB_SECTION = "## runops hub"
IMPORT_RE = re.compile(r"^@(\S+)\s*$")


def size(text: str) -> int:
    return len(text.encode("utf-8"))


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def instruction_text(directory: Path, seen: set[Path] | None = None, name: str = "") -> str:
    """The instruction file a session in DIRECTORY loads: CLAUDE.md with its imports, else AGENTS.md."""
    seen = set() if seen is None else seen
    path = directory / name if name else next(
        (directory / n for n in ("CLAUDE.md", "AGENTS.md") if (directory / n).is_file()), directory / "AGENTS.md")
    try:
        real = path.resolve()
    except OSError:
        return ""
    if real in seen or not real.is_file():
        return ""
    seen.add(real)
    out = []
    for line in read(real).splitlines():
        found = IMPORT_RE.match(line)
        if found:
            target = Path(os.path.expanduser(found.group(1)))
            target = target if target.is_absolute() else real.parent / target
            out.append(instruction_text(target.parent, seen, target.name).removesuffix("\n"))
        else:
            out.append(line)
    return "\n".join(out) + "\n"


def sections(text: str, level: str = "## ") -> list[tuple[str, int]]:
    """(heading, bytes) of each LEVEL section of TEXT; what precedes the first one is headed ``(top)``."""
    found: list[tuple[str, list[str]]] = [("(top)", [])]
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if line.startswith(level) and not fenced:
            found.append((line[len(level):].strip(), []))
        found[-1][1].append(line)
    return [(head, size("\n".join(lines) + "\n")) for head, lines in found if lines]


def hub_section(text: str) -> int:
    """Bytes of the ``## runops hub`` section of a member's instruction file (0 when it has none)."""
    return sum(n for head, n in sections(text) if f"## {head}" == HUB_SECTION)


def skill_description(skill_md: Path) -> str | None:
    """Name and description from the front matter of a SKILL.md: what a session lists for the skill."""
    lines = read(skill_md).splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    kept: list[str] = []
    taking = False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key = re.match(r"^([A-Za-z_][\w-]*):(.*)$", line)
        if key:
            taking = key.group(1) in ("name", "description", "when_to_use")
            if taking:
                kept.append(key.group(2).strip().lstrip(">|-+ ").strip("\"'"))
        elif taking:
            kept.append(line.strip())
    return " ".join(part for part in kept if part)


def skills(directory: Path) -> tuple[int, int]:
    """(number of skills, bytes of their names and descriptions) a session in DIRECTORY lists."""
    for kind in SKILL_KINDS:
        root = directory / kind / "skills"
        if not root.is_dir():
            continue
        found = [d for d in (skill_description(p / "SKILL.md") for p in sorted(root.iterdir())) if d is not None]
        if found:
            return len(found), sum(size(d) for d in found)
    return 0, 0


def measure(label: str, directory: Path, member: bool = False) -> dict:
    text = instruction_text(directory)
    count, described = skills(directory)
    row = {"place": label, "path": str(directory), "instructions": size(text) if text else 0,
           "skills": count, "skill_descriptions": described}
    if member:
        row["hub_section"] = hub_section(text)
    row["every_session"] = row["instructions"] + described
    return row


def collect(hub: Path) -> dict:
    rows = [measure("hub", hub)]
    for link in member_paths(hub):
        label = str(link.relative_to(hub)) if link.is_relative_to(hub) else link.name
        rows.append(measure(label, link.resolve(), member=True))
    for link in paper_paths(hub):
        rows.append(measure(f"papers/{link.name}", link.resolve()))
    hub_text = instruction_text(hub)
    return {"rows": rows, "hub_sections": sorted(sections(hub_text), key=lambda s: -s[1])}


def kb(n: int) -> str:
    return f"{n / 1000:.1f}"


def report(data: dict) -> str:
    rows = data["rows"]
    width = max([len(r["place"]) for r in rows] + [5])
    out = [f"{'place':<{width}}  {'AGENTS kB':>9}  {'hub sect. kB':>12}  {'skills':>6}  {'descr. kB':>9}  {'every session kB':>16}"]
    for r in rows:
        section = kb(r["hub_section"]) if r.get("hub_section") else ("-" if "hub_section" in r else "")
        out.append(f"{r['place']:<{width}}  {kb(r['instructions']):>9}  {section:>12}  {r['skills']:>6}  "
                   f"{kb(r['skill_descriptions']):>9}  {kb(r['every_session']):>16}")
    top = [s for s in data["hub_sections"] if s[1] >= 1000][:6]
    if top:
        out.append("hub AGENTS.md by section: " + ", ".join(f"{head} {kb(n)}" for head, n in top))
    return "\n".join(out)


def main(argv: list[str]) -> int:
    if argv and argv != ["--json"]:
        print(__doc__)
        return 2
    data = collect(HUB)
    print(json.dumps(data, ensure_ascii=False, indent=2) if argv else report(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
