#!/usr/bin/env python3
"""Regenerate the hub's skill symlinks and Claude Code working directories from its members.

Skills: the hub links only the skills that ship with the hub itself (`skills/` beside this
directory, e.g. hub-slides). The skills of a member or a paper stay in that directory: a session
lists every linked skill's description each time, and the hub's rule is to `cd` into the project
before using its skills, so linking them here cost every hub session their descriptions for
nothing. Links to member skills left by an older relink are removed. Only symlinks under
.claude/skills and .agents/skills are managed; a real directory there is left alone and reported.
The members' `.runops/skills.lock` files are still compared, to report a member whose copy of a
skill is older than another's (`runo update` there).

Members and papers set aside (./hub defer / archive) are left out of that comparison, but stay in the
working directories, so their data can still be read and edited from the hub without prompts.

Working directories: members, papers/* and the repositories under codes/ are symlinks to
directories outside the hub, so Claude Code counts their files as outside the working
directory and asks before every write, even in auto mode. relink keeps
`permissions.additionalDirectories` in `.claude/settings.json` equal to their real paths
plus this repository. Under codes/, NAME (or GROUP/NAME) is a link to a checkout or a
directory holding links (the checkout, the place of its worktrees); each link to a
directory counts. Other keys
and directories added by hand stay; a directory relink added earlier is removed once
it is no longer a member (the list relink manages is kept in .hub/permission_dirs.json).

Local rules: a skill the hub has rules for (.hub/rules/, lib/hubops/rules.py) is linked to its copy
.hub/skills/NAME/ (the official SKILL.md with the rules at the end, links to its other files), which
relink builds first; without rules the link points at the runtime's skill again. --check reports a copy
older than the rules or the installed skill.

Hub sections: the `## runops hub` section of each member's AGENTS.md (in use, not set aside) is
rewritten from the hub's copy (.hub/member_section*.md) and the current text of hub auto's notes, and
added where a member has none (lib/hubops/sections.py). A section without the hub:begin/end marks, from an
older hub, is left alone and reported.

    relink.py          apply: create/replace/remove symlinks, update the settings, then report
    relink.py --check  report only; exit 1 if relink would change something
    -v                 list every skill, every changed link and every working directory
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import rules as local_rules
from .projects import code_paths, duplicates, member_paths, member_type, paper_paths
from .sections import refresh_all
from .hubdir import CODE, hub_root

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    sys.exit("relink.py needs Python >= 3.11 (tomllib)")

KINDS = (".claude", ".agents")
REPO = CODE   # the hubops tree: hub, lib/, templates/, skills/


def settings_file() -> Path:
    return hub_root() / ".claude" / "settings.json"


def dirs_state_file() -> Path:
    return hub_root() / ".hub" / "permission_dirs.json"


def version_key(v: str) -> tuple:
    # (1, n) for numeric parts and (0, text) otherwise, so "local" (a project-local adapter)
    # compares with, and sorts below, a released version such as "4.22.1".
    return tuple((1, int(p)) if p.isdigit() else (0, p) for p in v.replace("-", ".").split("."))


def members() -> list[Path]:
    return member_paths(hub_root())


def load_lock(member: Path) -> list[dict]:
    kind = member_type(member)
    if kind is not None and not kind.deploys_skills:
        return []  # obsops does not deploy skills yet; its rules are in the project's AGENTS.md
    lock = member / ".runops" / "skills.lock"
    if not lock.is_file():
        print(f"!! {member.name}: no .runops/skills.lock (run `runo update` there)")
        return []
    with lock.open("rb") as f:
        return tomllib.load(f).get("skills", [])


def choose(mems: list[Path]) -> tuple[dict[str, dict], list[str]]:
    """Return {skill name: the newest copy among the members} and notes on members with an older one."""
    seen: dict[str, list[dict]] = {}
    for m in mems:
        for s in load_lock(m):
            seen.setdefault(s["name"], []).append({**s, "member": m.name, "path": m})
    chosen: dict[str, dict] = {}
    notes: list[str] = []
    for name, entries in sorted(seen.items()):
        newest = max(version_key(e["version"]) for e in entries)
        best = min((e for e in entries if version_key(e["version"]) == newest), key=lambda e: e["member"])
        chosen[name] = best
        for e in entries:
            if e is best:
                continue
            if e.get("hash") and e.get("hash") == best.get("hash"):
                continue  # same content under another label (e.g. a project-local adapter's "local")
            if version_key(e["version"]) < version_key(best["version"]):
                notes.append(f"{name}: {e['member']} has {e['version']}, {best['member']} has {best['version']}")
            elif e["version"] == best["version"] and e.get("hash") != best.get("hash"):
                notes.append(f"{name}: same version {e['version']} but different hash in {e['member']} and {best['member']}")
    return chosen, notes


def own_skills() -> list[Path]:
    """Skills of the hub itself: every directory with a SKILL.md under the code's skills/."""
    root = REPO / "skills"
    return sorted(p for p in root.iterdir() if (p / "SKILL.md").is_file()) if root.is_dir() else []


def plan() -> tuple[list[tuple], list[str]]:
    """Return (changes, warnings) for the hub's own skills. A change is (action, link_path, target_or_None)."""
    changes: list[tuple] = []
    warnings: list[str] = []
    for kind in KINDS:
        skills_dir = hub_root() / kind / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)
        # a skill with local rules (.hub/rules/) is linked to its copy with the rules (lib/hubops/rules.py)
        wanted = {src.name: os.path.relpath(local_rules.skill_source(src.name), skills_dir) for src in own_skills()}
        for name, target in wanted.items():
            link = skills_dir / name
            if link.is_symlink():
                if os.readlink(link) != target:
                    changes.append(("replace", link, target))
            elif link.exists():
                warnings.append(f"{kind}/skills/{name} is a real directory (hub-local); left alone")
            else:
                changes.append(("create", link, target))
        for link in sorted(skills_dir.iterdir()):
            if not link.is_symlink() or link.name in wanted:
                continue
            raw = os.readlink(link)
            if raw.startswith(os.path.join("..", "..")):
                changes.append(("remove", link, None))  # a member's skill, linked by an older relink
            else:
                warnings.append(f"{kind}/skills/{link.name} -> {raw} is not a link relink made; left alone")
    return changes, warnings


def apply(changes: list[tuple]) -> None:
    for action, link, target in changes:
        if action in ("replace", "remove"):
            link.unlink()
        if action in ("replace", "create"):
            link.symlink_to(target)


def work_dirs(mems: list[Path]) -> list[str]:
    """Real paths an agent working from the hub writes to: members, papers/*, codes/, this repository.

    MEMS are the members to include (relink passes those set aside too). Papers set aside stay.
    A path inside the hub is already part of the working directory and is left out.
    """
    paths = [m.resolve() for m in mems]
    paths += [p.resolve() for p in paper_paths(hub_root(), shelved=True)]
    paths += [p.resolve() for p in code_paths(hub_root())]
    paths.append(REPO)
    out: list[str] = []
    for p in paths:
        if p == hub_root() or hub_root() in p.parents or str(p) in out:
            continue
        out.append(str(p))
    return out


def plan_dirs(wanted: list[str]) -> tuple[dict | None, list[str], list[str], str | None]:
    """Return (settings to write or None when unchanged, added, removed, error)."""
    settings: dict = {}
    if settings_file().exists():
        try:
            settings = json.loads(settings_file().read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return None, [], [], f".claude/settings.json is not readable JSON ({exc}); working directories left alone"
    perms = settings.get("permissions", {}) if isinstance(settings, dict) else None
    current = perms.get("additionalDirectories", []) if isinstance(perms, dict) else None
    if not isinstance(current, list):
        return None, [], [], ".claude/settings.json has an unexpected shape; working directories left alone"
    managed: list[str] = []
    if dirs_state_file().is_file():
        try:
            managed = json.loads(dirs_state_file().read_text(encoding="utf-8")).get("dirs", [])
        except (OSError, json.JSONDecodeError, AttributeError):
            managed = []
    removed = [d for d in current if d in managed and d not in wanted]
    kept = [d for d in current if d not in removed]
    added = [d for d in wanted if d not in kept]
    if not added and not removed:
        return None, [], [], None
    new_perms = {**perms, "additionalDirectories": kept + added}
    return {**settings, "permissions": new_perms}, added, removed, None


def apply_dirs(new_settings: dict | None, wanted: list[str]) -> None:
    if new_settings is not None:
        settings_file().parent.mkdir(parents=True, exist_ok=True)
        tmp = settings_file().with_name(settings_file().name + ".tmp")
        tmp.write_text(json.dumps(new_settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(settings_file())
    dirs_state_file().parent.mkdir(parents=True, exist_ok=True)
    dirs_state_file().write_text(json.dumps({"dirs": wanted}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list[str]) -> int:
    check = "--check" in argv
    mems = members()
    chosen, notes = choose(mems)
    copies = local_rules.copies(apply=not check)   # before plan(): the links may point at a copy made here
    changes, warnings = plan()
    wanted = work_dirs(member_paths(hub_root(), shelved=True))
    new_settings, added, removed, dirs_error = plan_dirs(wanted)
    if dirs_error:
        warnings.append(dirs_error)
    for name, links in sorted(duplicates(hub_root()).items()):  # the hub, auto and term know a member by its name alone
        warnings.append(f"{name} is held by {len(links)} links ({', '.join(str(p.relative_to(hub_root())) for p in links)}); "
                        "the hub knows a member by its name alone, so keep one (detach the other or attach it under another name)")
    if not check:
        apply(changes)
        if not dirs_error:
            apply_dirs(new_settings, wanted)
    sections = refresh_all(hub_root(), mems, check)

    verbose = "-v" in argv
    groups: dict[tuple, list[str]] = {}
    for e in chosen.values():
        groups.setdefault((e["source"], e["version"], e["member"]), []).append(e["name"])
    print(f"members: {', '.join(m.name for m in mems)}")
    aside = sorted({m.name for m in member_paths(hub_root(), shelved=True)} - {m.name for m in mems})
    aside += [f"papers/{p.name}" for p in paper_paths(hub_root(), shelved=True) if p not in paper_paths(hub_root())]
    if aside:
        print(f"  set aside (working directories kept): {', '.join(aside)}")
    own = [p.name for p in own_skills()]
    print(f"skills linked into the hub: {len(own)} ({', '.join(own) or 'none'}) from {REPO / 'skills'}; "
          "member and paper skills stay in their own directories")
    ruled = local_rules.by_skill(local_rules.load())
    redo = copies["built"] + copies["stale"]
    if ruled or copies["removed"]:
        print("skill copies with the hub's local rules (.hub/skills/, ./hub rules): "
              + (", ".join(f"{s} ({len(r)} rules)" for s, r in sorted(ruled.items())) or "none")
              + (f"; {'would rebuild' if check else 'rebuilt'} {', '.join(redo)}" if redo else "")
              + (f"; {'would remove' if check else 'removed'} {', '.join(copies['removed'])}" if copies["removed"] else ""))
    for rule in local_rules.load():
        if rule.problems:
            warnings.append(f".hub/rules/{rule.path.name} is not delivered: {'; '.join(rule.problems)}")
    for (source, version, member), names in sorted(groups.items()) if verbose else []:
        print(f"  newest {source} {version} in {member} ({len(names)} skills, not linked): {', '.join(sorted(names))}")
    if notes:
        print("version skew between members:")
        for n in notes:
            print("  -", n)
    for w in warnings:
        print("!!", w)
    verb = "would change" if check else "changed"
    print(f"{verb}: {len(changes)} link(s)")
    for action, link, target in changes if verbose or len(changes) <= 8 else []:
        rel = link.relative_to(hub_root())
        print(f"  {action:<7} {rel}" + (f" -> {target}" if target else ""))
    print(f"working directories (.claude/settings.json permissions.additionalDirectories): {len(wanted)}, "
          f"{verb} {len(added) + len(removed)}")
    for d in added:
        print(f"  add     {d}")
    for d in removed:
        print(f"  remove  {d}")
    if verbose:
        for d in wanted:
            print(f"      {d}")
    edited = sections.get("rewritten", []) + sections.get("added", [])
    print(f"hub sections (## runops hub in each member's AGENTS.md): {len(sections.get('ok', []))} in step, "
          f"{verb} {len(edited)}" + (f" ({', '.join(edited)}; commit AGENTS.md there)" if edited and not check else
                                     f" ({', '.join(edited)})" if edited else ""))
    if sections.get("unmarked"):
        print(f"!! hub sections without the hub:begin/end marks, left alone: {', '.join(sections['unmarked'])}. "
              f"Compare each with {hub_root() / '.hub'}/member_section*.md, put `<!-- hub:begin -->` before "
              "`## runops hub` and `<!-- hub:end -->` after the hub's lines (the project's own lines go after it), "
              "then relink again")
    if sections.get("broken"):
        print(f"!! hub sections with a begin mark but no `<!-- hub:end -->`, left alone: {', '.join(sections['broken'])}")
    return 1 if (check and (changes or added or removed or edited or redo or copies["removed"])) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
