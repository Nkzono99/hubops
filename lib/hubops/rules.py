#!/usr/bin/env python3
"""The hub's local rules: what this hub adds to the skills hubops ships, one file per rule in .hub/rules/.

``uvx hubops init`` replaces ``.hub/runtime/`` (the skills among it), so a hub has no place of its own in a
skill it uses. A local rule is that place: a workaround until hubops fixes a gap, an addition the hub
would like hubops to take, or a choice of this hub alone. ``./hub relink`` builds a copy of each skill that
has rules (``.hub/skills/NAME/``: the official SKILL.md with the rules appended, links to its other files)
and points ``.claude/skills/NAME`` and ``.agents/skills/NAME`` at it; without rules they point at the
runtime again. ``init`` (after it replaced the runtime), ``add`` and ``retire`` rebuild the copies too.

    rules.py [list] [--all]      the active and proposed rules by target (--all: the retired ones too)
    rules.py add SLUG --target skill:NAME [--section S] [--kind workaround|addition|local] --title TEXT [--source TEXT]
                                 write .hub/rules/SLUG.md (the agent writes its body), then relink the skill
    rules.py check [--seen [SLUG...]]
                                 the rules whose official text changed under them; --seen marks them reviewed
    rules.py retire SLUG --why TEXT
                                 move the rule to .hub/rules/retired/ and relink the skill
    rules.py refresh             rebuild the copies and the skill links (init)
    rules.py brief               one line (init, doctor)

A rule file:

    ---
    target: skill:hub-slides
    section: 1 枚の作り方
    kind: workaround
    state: active
    since: 2026-12-18
    hubops: 0.19.0
    base: 3f9a1c2e
    source: where it comes from (a record's heading, a date, what the person said)
    upstream:
    ---
    # what to do, in one line

    the rule in 1-3 lines, and why in one

``target`` is ``skill:NAME`` (a skill hubops ships); command and auto targets are not delivered by this
version. ``section`` is the heading in the official SKILL.md the rule adds to (``check`` watches it; the
whole file when empty). ``base`` is the hash of that section and ``hubops`` the version when the rule was
written or last reviewed. ``state`` is active, proposed (sent to hubops; ``upstream`` says where) or retired.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from .hubdir import CODE, hub_root

REPO = CODE   # the hubops tree: hub, lib/, templates/, skills/


def rules_dir() -> Path:
    return hub_root() / ".hub" / "rules"


def retired_dir() -> Path:
    return rules_dir() / "retired"


def copies_dir() -> Path:
    return hub_root() / ".hub" / "skills"


KINDS = ("workaround", "addition", "local")
STATES = ("active", "proposed", "retired")
DELIVERED = ("active", "proposed")
KEYS = ("target", "section", "kind", "state", "since", "hubops", "base", "source", "upstream")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
RULES_HEADING = "## この hub のローカルルール"


class RuleError(Exception):
    """A problem to report in one line."""


@dataclass
class Rule:
    slug: str
    path: Path
    meta: dict[str, str] = field(default_factory=dict)
    body: str = ""
    problems: list[str] = field(default_factory=list)   # the file's own form: it is not delivered

    @property
    def retired(self) -> bool:
        return self.path.parent == retired_dir()

    @property
    def delivered(self) -> bool:
        return not self.retired and not self.problems and self.meta.get("state") in DELIVERED

    @property
    def skill(self) -> str:
        target = self.meta.get("target", "")
        return target[len("skill:"):].strip() if target.startswith("skill:") else ""

    @property
    def title(self) -> str:
        for line in self.body.splitlines():
            found = HEADING_RE.match(line)
            if found:
                return found.group(2)
            if line.strip() and not line.lstrip().startswith("<!--"):
                return line.strip()
        return f"({self.slug}: no title)"


# ---------------------------------------------------------------- hubops and its skills

def hubops_version() -> str:
    """The installed hubops: .hub/runtime/VERSION (written by uvx hubops init), else the source tree's."""
    stamp = REPO / "VERSION"
    if stamp.is_file():
        return stamp.read_text(encoding="utf-8").strip()
    init = REPO / "lib" / "hubops" / "__init__.py"
    found = re.search(r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8")) if init.is_file() else None
    return found.group(1) if found else ""


def version_key(text: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.+-]", text))


def shipped_skills() -> list[str]:
    root = REPO / "skills"
    return sorted(p.name for p in root.iterdir() if (p / "SKILL.md").is_file()) if root.is_dir() else []


def official(skill: str) -> Path:
    return REPO / "skills" / skill / "SKILL.md"


def headings(text: str) -> list[str]:
    found, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        match = None if fenced else HEADING_RE.match(line)
        if match:
            found.append(match.group(2))
    return found


def section_text(text: str, title: str) -> str | None:
    """The section of TEXT under the heading TITLE, down to the next heading of its level or above."""
    lines, fenced, start = text.splitlines(), False, None
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        match = None if fenced else HEADING_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        if start is not None and level <= start[0]:
            return "\n".join(lines[start[1]:i])
        if start is None and match.group(2) == title:
            start = (level, i)
    return "\n".join(lines[start[1]:]) if start else None


def digest(text: str) -> str:
    norm = "\n".join(line.rstrip() for line in text.strip().splitlines())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:8]


def clean_section(text: str) -> str:
    return text.strip().lstrip("#").strip()


def base_of(skill: str, section: str) -> str | None:
    """The hash of SECTION of SKILL's official SKILL.md (the whole file without a section); None when gone."""
    path = official(skill)
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if section:
        text = section_text(text, section)
        if text is None:
            return None
    return digest(text)


# ---------------------------------------------------------------- rule files

def parse(path: Path) -> Rule:
    rule = Rule(slug=path.stem, path=path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        rule.problems.append(f"unreadable ({exc})")
        return rule
    lines = text.splitlines()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), 0) if lines[:1] == ["---"] else 0
    if not end:
        rule.problems.append("no header: the file starts with a line ---, key: value lines, then ---")
        rule.body = text.strip("\n")
        return rule
    for line in lines[1:end]:
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        if sep and key.strip():
            rule.meta[key.strip()] = value.strip()
        else:
            rule.problems.append(f"header line {line.strip()!r} is not key: value")
    rule.body = "\n".join(lines[end + 1:]).strip("\n")
    rule.problems += form_problems(rule.meta)
    return rule


def target_problem(target: str) -> str:
    """Why TARGET reaches nothing in this hubops (empty when it is a skill hubops ships)."""
    if not target:
        return "no target (target: skill:NAME)"
    kind, _, name = target.partition(":")
    if kind in ("command", "auto"):
        return (f"target {target}: hubops {hubops_version() or '(this version)'} delivers rules to skills only "
                f"(target: skill:NAME); a rule on a command or on hub auto's instructions reaches nothing yet")
    if kind != "skill" or not name.strip():
        return f"target {target}: not of the form skill:NAME"
    return ""


def form_problems(meta: dict[str, str]) -> list[str]:
    problems = []
    wrong = target_problem(meta.get("target", ""))
    if wrong:
        problems.append(wrong)
    if meta.get("kind", "") not in KINDS:
        problems.append(f"kind {meta.get('kind', '')!r}: one of {', '.join(KINDS)}")
    if meta.get("state", "") not in STATES:
        problems.append(f"state {meta.get('state', '')!r}: one of {', '.join(STATES)}")
    return problems


def write(path: Path, meta: dict[str, str], body: str) -> None:
    keys = [k for k in KEYS if k in meta] + [k for k in meta if k not in KEYS]
    head = "\n".join(f"{k}: {meta[k]}".rstrip() for k in keys)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(f"---\n{head}\n---\n{body.rstrip()}\n", encoding="utf-8")
    tmp.replace(path)


def load(retired: bool = False) -> list[Rule]:
    places = [rules_dir()] + ([retired_dir()] if retired else [])
    found = []
    for place in places:
        if place.is_dir():
            found += [parse(p) for p in sorted(place.glob("*.md")) if p.name != "README.md"]
    return found


def by_skill(rules: list[Rule]) -> dict[str, list[Rule]]:
    """{skill: the rules delivered to it}, for the skills hubops ships."""
    shipped = set(shipped_skills())
    out: dict[str, list[Rule]] = {}
    for rule in rules:
        if rule.delivered and rule.skill in shipped:
            out.setdefault(rule.skill, []).append(rule)
    for found in out.values():
        found.sort(key=lambda r: (r.meta.get("since", ""), r.slug))
    return out


# ---------------------------------------------------------------- what changed under a rule

def findings(rule: Rule, version: str) -> list[str]:
    """What changed in the official text under RULE since it was written or reviewed."""
    out = []
    skill, section = rule.skill, rule.meta.get("section", "")
    if not official(skill).is_file():
        out.append(f"hubops {version} no longer ships the skill {skill}")
    else:
        now = base_of(skill, section)
        if now is None:
            out.append(f"the heading {section!r} is gone from the skill {skill}")
        elif now != rule.meta.get("base", ""):
            out.append(f"{'the section ' + repr(section) if section else 'the skill'} changed "
                       f"(base {rule.meta.get('base') or '-'}, now {now})")
    seen = rule.meta.get("hubops", "")
    if version and seen and version_key(version) > version_key(seen):
        out.append(f"hubops {seen} -> {version}")
    return out


# ---------------------------------------------------------------- the skill copies

def skill_source(skill: str) -> Path:
    """Where .claude/skills/SKILL should point: the copy when the skill has rules, else the runtime's skill."""
    return copies_dir() / skill if by_skill(load()).get(skill) else REPO / "skills" / skill


def demote(text: str) -> str:
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        out.append("##" + line if not fenced and HEADING_RE.match(line) else line)
    return "\n".join(out)


def render(skill: str, rules: list[Rule]) -> str:
    """The copy's SKILL.md: the official frontmatter, one line on the rules, the official body, then the rules."""
    text = official(skill).read_text(encoding="utf-8")
    lines = text.splitlines()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), 0) if lines[:1] == ["---"] else 0
    front, body = "\n".join(lines[:end + 1]) if end else "", "\n".join(lines[end + 1:] if end else lines).strip("\n")
    where = os.path.relpath(official(skill), hub_root())
    where = where if not where.startswith("..") else str(official(skill))
    parts = [front, ""] if front else []
    parts += [f"末尾に、この hub のローカルルールが {len(rules)} 件ある（`.hub/rules/`）。同じ事柄では公式の本文より優先する。",
              f"<!-- ./hub relink が作る写し。ここは直さない。公式の本文は {where}、ルールは .hub/rules/<slug>.md -->", "",
              body, "", RULES_HEADING, "",
              "この hub が `.hub/rules/` に置いた、公式の本文への上乗せ（`./hub rules`）。"]
    for rule in rules:
        text = rule.body
        lines = text.splitlines()
        first = next((i for i, line in enumerate(lines) if line.strip()), None)
        if first is not None and HEADING_RE.match(lines[first]):
            text = "\n".join(lines[first + 1:]).strip("\n")
        section = rule.meta.get("section", "")
        on = f"公式の「{section}」への上乗せ。" if section else ""
        parts += ["", f"### {rule.title}", ""]
        if text.strip():
            parts += [demote(text), ""]
        parts.append(f"（{on}{rule.meta.get('kind')}、{rule.meta.get('since', '-')}、`.hub/rules/{rule.slug}.md`）")
    return "\n".join(parts).rstrip("\n") + "\n"


def wanted_links(skill: str) -> dict[str, str]:
    """{entry: link target} of the copy's files other than SKILL.md (links to the official skill)."""
    root = REPO / "skills" / skill
    return {p.name: os.path.relpath(p, copies_dir() / skill) for p in sorted(root.iterdir()) if p.name != "SKILL.md"}


def copy_in_step(skill: str, text: str) -> bool:
    copy = copies_dir() / skill
    try:
        if (copy / "SKILL.md").read_text(encoding="utf-8") != text:
            return False
    except OSError:
        return False
    links = wanted_links(skill)
    have = {p.name for p in copy.iterdir() if p.name != "SKILL.md"}
    return have == set(links) and all((copy / n).is_symlink() and os.readlink(copy / n) == t for n, t in links.items())


def copies(apply: bool) -> dict[str, list[str]]:
    """Build the copies the rules call for and drop the others: {"built", "stale", "ok", "removed": [skills]}.

    Without APPLY, only say which copies would be built (stale) or removed."""
    want = {skill: render(skill, rules) for skill, rules in by_skill(load()).items()}
    out: dict[str, list[str]] = {"built": [], "stale": [], "ok": [], "removed": []}
    for skill, text in sorted(want.items()):
        if copy_in_step(skill, text):
            out["ok"].append(skill)
            continue
        out["stale"].append(skill)
        if not apply:
            continue
        tmp, old = copies_dir() / f".{skill}.tmp", copies_dir() / f".{skill}.old"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
        tmp.mkdir(parents=True)
        (tmp / "SKILL.md").write_text(text, encoding="utf-8")
        for name, target in wanted_links(skill).items():
            (tmp / name).symlink_to(target)
        if (copies_dir() / skill).exists() or (copies_dir() / skill).is_symlink():
            (copies_dir() / skill).rename(old)
        tmp.rename(copies_dir() / skill)
        shutil.rmtree(old, ignore_errors=True)
        out["built"].append(skill)
    if copies_dir().is_dir():
        for path in sorted(copies_dir().iterdir()):
            if path.name in want:
                continue
            out["removed"].append(path.name)
            if apply and path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif apply:
                path.unlink()
        if apply and not any(copies_dir().iterdir()):
            copies_dir().rmdir()
    if apply:
        out["stale"] = []
    return out


def refresh() -> dict[str, list[str]]:
    """Rebuild the copies, then point the hub's skill links at them (or back at the runtime)."""
    built = copies(apply=True)
    from . import relink   # relink imports this module; loaded here, not at the top
    changes, _ = relink.plan()
    relink.apply(changes)
    return built


# ---------------------------------------------------------------- reports

def brief() -> str:
    rules = load()
    live = [r for r in rules if r.delivered]
    bad = [r for r in rules if r.problems]
    if not rules:
        return "rules: no local rules (.hub/rules/)"
    counts: dict[str, int] = {}
    for rule in live:
        counts[rule.meta["target"]] = counts.get(rule.meta["target"], 0) + 1
    version = hubops_version()
    look = [r for r in live if findings(r, version)]
    words = f"rules: {len(live)} active ({', '.join(f'{t} {n}' for t, n in sorted(counts.items())) or 'none'})"
    if look or bad:
        words += f"; {len(look)} to look at, {len(bad)} not delivered: ./hub rules check"
    else:
        words += f"; in step with hubops {version}"
    return words


def stale_line() -> str:
    stale = copies(apply=False)
    names = stale["stale"] + stale["removed"]
    return f"!! the skill copies are older than the rules ({', '.join(names)}); ./hub relink" if names else ""


def cmd_list(args) -> int:
    rules = load(retired=args.all)
    if not [r for r in rules if not r.retired]:
        print(f"no local rules in {rules_dir()} (./hub rules add SLUG --target skill:NAME --title TEXT; "
              f"{rules_dir() / 'README.md'})")
    groups: dict[str, list[Rule]] = {}
    for rule in rules:
        if not rule.retired:
            groups.setdefault(rule.meta.get("target", "") or "(no target)", []).append(rule)
    for target, found in sorted(groups.items()):
        print(target)
        for rule in found:
            state = rule.meta.get("state", "?")
            extra = f" {state}" + (f" -> {rule.meta['upstream']}" if rule.meta.get("upstream") else "") \
                if state != "active" else ""
            section = f" [{rule.meta['section']}]" if rule.meta.get("section") else ""
            print(f"  {rule.slug}  {rule.meta.get('kind', '?')}{extra}  {rule.meta.get('since', '-')}{section}  {rule.title}")
            for problem in rule.problems:
                print(f"    !! not delivered: {problem}")
    retired = [r for r in rules if r.retired]
    if retired:
        print("retired")
        for rule in retired:
            print(f"  {rule.slug}  {rule.meta.get('retired', '-')}  {rule.title}: {rule.meta.get('retired_why', '')}")
    line = stale_line()
    if line:
        print(line)
    return 0


def cmd_add(args) -> int:
    slug = args.slug
    if not SLUG_RE.match(slug):
        raise RuleError(f"SLUG {slug!r}: lower case letters, digits and -")
    for place in (rules_dir(), retired_dir()):
        if (place / f"{slug}.md").exists():
            raise RuleError(f"{place / (slug + '.md')} exists already (choose another SLUG)")
    wrong = target_problem(args.target)
    if wrong:
        raise RuleError(wrong)
    skill = args.target.partition(":")[2].strip()
    if skill not in shipped_skills():
        raise RuleError(f"target skill:{skill}: hubops ships {', '.join(shipped_skills()) or 'no skills'}")
    section = clean_section(args.section)
    base = base_of(skill, section)
    if base is None:
        raise RuleError(f"no heading {section!r} in {official(skill)}; headings: {'; '.join(headings(official(skill).read_text(encoding='utf-8')))}")
    meta = {"target": f"skill:{skill}", "section": section, "kind": args.kind, "state": "active",
            "since": date.today().isoformat(), "hubops": hubops_version(), "base": base,
            "source": args.source, "upstream": ""}
    path = rules_dir() / f"{slug}.md"
    write(path, meta, f"# {args.title}\n\n<!-- 規則を 1〜3 行（何を、どの条件で）と、理由を 1 行。書いたら ./hub relink -->")
    refresh()
    print(f"wrote {path}; write the rule's body under its heading, then ./hub relink "
          f"(it goes at the end of {copies_dir() / skill / 'SKILL.md'}, which .claude/skills/{skill} now points at)")
    return 0


def cmd_check(args) -> int:
    version = hubops_version()
    rules = load()
    if args.seen is not None:
        return mark_seen(rules, args.seen, version)
    look = [(r, findings(r, version)) for r in rules if r.delivered]
    look = [(r, f) for r, f in look if f]
    bad = [r for r in rules if r.problems]
    for rule in bad:
        print(f"!! {rule.path.name} is not delivered: {'; '.join(rule.problems)}")
    if not look:
        live = sum(1 for r in rules if r.delivered)
        print(f"the {live} active rules are in step with hubops {version or '?'} (their sections as when reviewed)")
        return 1 if bad else 0
    print(f"rules whose official text changed since they were written or reviewed (hubops {version or '?'}):")
    for rule, found in look:
        section = f", {rule.meta['section']}" if rule.meta.get("section") else ""
        print(f"  {rule.slug} ({rule.meta.get('target')}{section}): {'; '.join(found)}")
    print("For each, read the section in the installed skill (.hub/runtime/skills/NAME/SKILL.md). If hubops now does "
          "what the rule says, ./hub rules retire SLUG --why TEXT; if the rule is still needed, ./hub rules check --seen SLUG.")
    return 1


def mark_seen(rules: list[Rule], slugs: list[str], version: str) -> int:
    known = {r.slug: r for r in rules if r.delivered}
    unknown = [s for s in slugs if s not in known]
    if unknown:
        raise RuleError(f"no active rule {', '.join(unknown)} in {rules_dir()}")
    status = 0
    for rule in [known[s] for s in slugs] if slugs else list(known.values()):
        base = base_of(rule.skill, rule.meta.get("section", ""))
        if base is None:
            print(f"!! {rule.slug}: its section or skill is gone; change section: in {rule.path} or retire it")
            status = 1
            continue
        if rule.meta.get("base") == base and rule.meta.get("hubops") == version:
            continue
        rule.meta.update(base=base, hubops=version)
        write(rule.path, rule.meta, rule.body)
        print(f"{rule.slug}: reviewed against hubops {version} (base {base})")
    return status


def cmd_retire(args) -> int:
    path = rules_dir() / f"{args.slug}.md"
    if not path.is_file():
        gone = retired_dir() / f"{args.slug}.md"
        raise RuleError(f"{args.slug} is retired already ({gone})" if gone.is_file() else f"no rule {path}")
    rule = parse(path)
    rule.meta.update(state="retired", retired=date.today().isoformat(), retired_why=args.why)
    write(retired_dir() / path.name, rule.meta, rule.body)
    path.unlink()
    refresh()
    where = f"; .claude/skills/{rule.skill} -> {os.path.relpath(skill_source(rule.skill), hub_root())}" \
        if rule.skill in shipped_skills() else ""
    print(f"retired {args.slug} -> {retired_dir() / path.name}{where}")
    return 0


def cmd_refresh(_args) -> int:
    built = refresh()
    if built["built"] or built["removed"]:
        print(f"skill copies: built {', '.join(built['built']) or 'none'}, removed {', '.join(built['removed']) or 'none'}")
    print(brief())
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub rules", description="the hub's local rules on the skills hubops ships (.hub/rules/)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("list", help="the active and proposed rules by target")
    p.add_argument("--all", action="store_true", help="the retired ones too")
    p = sub.add_parser("add", help="write .hub/rules/SLUG.md (the agent writes its body) and relink the skill")
    p.add_argument("slug", help="SLUG: the file's name, lower case letters, digits and -")
    p.add_argument("--target", required=True, help="skill:NAME (a skill hubops ships)")
    p.add_argument("--section", default="", help="the heading of the official SKILL.md the rule adds to")
    p.add_argument("--kind", default="workaround", choices=KINDS)
    p.add_argument("--title", required=True, help="what to do, in one line (the rule's heading)")
    p.add_argument("--source", default="", help="where it comes from: a record's heading, a date, what the person said")
    p = sub.add_parser("check", help="the rules whose official text changed under them")
    p.add_argument("--seen", nargs="*", default=None, metavar="SLUG",
                   help="mark these rules (all, without SLUG) reviewed against the installed hubops")
    p = sub.add_parser("retire", help="move the rule to .hub/rules/retired/ and relink the skill")
    p.add_argument("slug")
    p.add_argument("--why", required=True)
    sub.add_parser("refresh", help="rebuild the skill copies and links (init)")
    sub.add_parser("brief", help="one line (init, doctor)")
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["list", *argv]   # ./hub rules [--all]
    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            return cmd_add(args)
        if args.cmd == "check":
            return cmd_check(args)
        if args.cmd == "retire":
            return cmd_retire(args)
        if args.cmd == "refresh":
            return cmd_refresh(args)
        if args.cmd == "brief":
            print(brief())
            return 0
        return cmd_list(args)
    except RuleError as exc:
        print(f"!! {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
