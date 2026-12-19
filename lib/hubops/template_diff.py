#!/usr/bin/env python3
"""Which templates changed since the hub's own copies were made from them, or were last reviewed.

``init`` copies some templates into the hub once (AGENTS.md, the member sections, the notes of
projects/ papers/ codes/ slides/ deferred/ archive/ and .hub/rules/, auto/config.toml, .gitignore, the VS Code
settings) and never overwrites them: the hub edits them. A later hubops may change a template, and
nothing would tell the hub. So ``init`` keeps the templates the copies came from in
``.hub/templates-seen/`` (on an existing hub, those of the hubops it replaces), and this compares
them with the installed ones: per file, the headings and the bold-led rules (``- **...**``) that
were added, changed (a reworded lead too) or removed, and the rules that only moved under another heading. The agent then compares each with the hub's copy, takes what the
hub lacks while keeping the hub's own rules, and marks the templates seen.

    template_diff.py            the changes, file by file
    template_diff.py --brief    one line (./hub doctor)
    template_diff.py --seen     record the installed templates as reviewed
    template_diff.py --seed DIR record DIR (a templates/ directory) when nothing is recorded yet (init)
"""
from __future__ import annotations

import difflib
import re
import shutil
import sys
from pathlib import Path
from .hubdir import CODE, hub_root

REPO = CODE   # the hubops tree: hub, lib/, templates/, skills/
TEMPLATES = REPO / "templates"
SEEN = Path(".hub") / "templates-seen"
# template (under templates/) -> the hub's file init makes from it
COPIED = {
    "AGENTS.md": "AGENTS.md",
    "member_section.md": ".hub/member_section.md",
    "member_section_obsops.md": ".hub/member_section_obsops.md",
    "hub-gitignore": ".gitignore",
    "auto_config.toml": "auto/config.toml",
    "vscode-settings.json": ".vscode/settings.json",
    **{f"dirs/{place}.md": f"{place}/README.md"
       for place in ("projects", "papers", "codes", "slides", "docs", "deferred", "archive")},
    "dirs/rules.md": ".hub/rules/README.md",
}
UNIT = re.compile(r"^(#{1,6} .+|- \*\*[^*]+\*\*)")


def units(text: str) -> dict[str, str]:
    """A markdown file cut at its headings and bold-led bullets: {label: text}, in order.

    A bold-led rule runs over its indented lines (continuations, sub-bullets, an indented code block) and
    the blank lines between them. The next unindented line that starts no unit (a paragraph, a plain
    bullet, a table, a fence) belongs to the heading again. Lines inside a fence start nothing."""
    found: dict[str, list[str]] = {}
    heading = "(top)"
    key = heading
    fenced = False
    for line in text.splitlines():
        if not fenced:
            m = UNIT.match(line)
            if m and line.startswith("#"):
                heading = key = line.lstrip("#").strip()
            elif m:
                key = f"{heading} / {m.group(1)[4:-2]}"
            elif line[:1].strip():
                key = heading
        if line.lstrip().startswith("```"):
            fenced = not fenced
        found.setdefault(key, []).append(line)
    return {k: "\n".join(v).strip() for k, v in found.items()}


def reworded(a: dict[str, str], b: dict[str, str]) -> dict[str, str]:
    """{new label: old label} for the rules whose lead was reworded: one removed and one added under the same
    heading whose texts after the lead are close (difflib ratio 0.4 or more, so a rule that also gained a
    sentence still pairs, while two unrelated rules of one section stay apart, about 0.3 at most)."""
    def after_lead(text: str) -> str:
        return UNIT.sub("", text, count=1).strip()
    gone = [k for k in a if k not in b and " / " in k]
    pairs: dict[str, str] = {}
    for new in (k for k in b if k not in a and " / " in k):
        heading, body = new.split(" / ", 1)[0], after_lead(b[new])
        scored = [(difflib.SequenceMatcher(None, after_lead(a[old]), body).ratio(), old) for old in gone
                  if old.split(" / ", 1)[0] == heading and body and after_lead(a[old])]
        if scored and max(scored)[0] >= 0.4:
            old = max(scored)[1]
            pairs[new] = old
            gone.remove(old)
    return pairs


def moved(a: dict[str, str], b: dict[str, str]) -> dict[str, str]:
    """{new label: old label} for the rules that kept their lead but now sit under another heading (a section
    split or regrouped). The lead must match exactly: a rule that both moved and was reworded stays added and
    removed."""
    gone: dict[str, list[str]] = {}
    for old in a:
        if old not in b and " / " in old:
            gone.setdefault(old.split(" / ", 1)[1], []).append(old)
    pairs: dict[str, str] = {}
    for new in b:
        lead = new.split(" / ", 1)[1] if " / " in new else ""
        if new not in a and gone.get(lead):
            pairs[new] = gone[lead].pop(0)
    return pairs


def compare(old: str, new: str, markdown: bool) -> str:
    """What changed between two versions of a template, in a few words."""
    if not markdown:
        lines = [line for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
                 if line[:1] in "+-" and not line.startswith(("+++", "---"))]
        return f"{len(lines)} line(s) added or removed"
    a, b = units(old), units(new)
    shifted = moved(a, b)
    renamed = reworded({k: v for k, v in a.items() if k not in shifted.values()},
                       {k: v for k, v in b.items() if k not in shifted})
    heading = lambda label: label.split(" / ", 1)[0]  # noqa: E731
    lead = lambda label: label.split(" / ", 1)[1]  # noqa: E731
    moves: dict[tuple[str, str], list[str]] = {}       # the rules that moved as they were, by (from, to)
    for new, was in shifted.items():
        if a[was] == b[new]:
            moves.setdefault((heading(was), heading(new)), []).append(lead(new))
    parts = []
    for word, keys in (("added", [k for k in b if k not in a and k not in renamed and k not in shifted]),
                       ("changed", [k for k in b if k in a and a[k] != b[k]]
                        + [f"{k} (was: {lead(renamed[k])})" for k in renamed]
                        + [f"{k} (moved from {heading(was)})" for k, was in shifted.items() if a[was] != b[k]]),
                       ("removed", [k for k in a if k not in b and k not in renamed.values()
                                    and k not in shifted.values()]),
                       ("moved", [f"{', '.join(leads)} ({src} → {dst})" for (src, dst), leads in moves.items()])):
        if keys:
            parts.append(f"{word}: " + "; ".join(keys))
    return " | ".join(parts) or "whitespace only"


def changes(hub: Path, templates: Path = TEMPLATES) -> list[tuple[str, str, str]] | None:
    """(template, hub file, what changed) for each copied template that differs from the one seen.
    None when nothing was recorded (a hub from before this check)."""
    seen = hub / SEEN
    if not seen.is_dir():
        return None
    found = []
    for rel, target in COPIED.items():
        new, old = templates / rel, seen / rel
        if not new.is_file():
            if old.is_file():
                found.append((rel, target, "no longer shipped"))
            continue
        if not old.is_file():
            found.append((rel, target, "new template"))
            continue
        before, after = old.read_text(encoding="utf-8"), new.read_text(encoding="utf-8")
        if before != after:
            found.append((rel, target, compare(before, after, rel.endswith(".md"))))
    return found


def record(hub: Path, templates: Path) -> None:
    """Keep the copied templates of *templates* as the ones the hub's copies are in step with."""
    seen = hub / SEEN
    tmp = seen.with_name(seen.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    for rel in COPIED:
        if (templates / rel).is_file():
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(templates / rel, tmp / rel)
    tmp.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(seen, ignore_errors=True)
    tmp.rename(seen)


def seed(hub: Path, templates: Path) -> bool:
    """``record`` *templates* unless something is recorded already; True when it recorded."""
    if (hub / SEEN).is_dir() or not templates.is_dir():
        return False
    record(hub, templates)
    return True


def main(argv: list[str]) -> int:
    hub = hub_root()
    if "--seed" in argv:
        i = argv.index("--seed")
        if i + 1 >= len(argv):
            print("usage: template_diff.py --seed TEMPLATES_DIR", file=sys.stderr)
            return 2
        seed(hub, Path(argv[i + 1]))
        return 0
    if "--seen" in argv:
        record(hub, TEMPLATES)
        print(f"recorded the templates of {REPO} as reviewed ({SEEN})")
        return 0
    found = changes(hub)
    if found is None:
        print(f"templates: nothing recorded in {SEEN} (a hub made before hubops kept it). Compare the hub's "
              f"AGENTS.md, .hub/member_section*.md and the README of each place with {TEMPLATES}, "
              "then ./hub templates --seen")
        return 0
    if "--brief" in argv:
        if found:
            print(f"templates: {len(found)} changed since the hub's copies were reviewed "
                  f"({', '.join(rel for rel, _, _ in found)}); ./hub templates")
        else:
            print("templates: the hub's copies are reviewed against the installed templates")
        return 0
    if not found:
        print("the installed templates are the ones the hub's copies were reviewed against")
        return 0
    print(f"templates changed since the hub's copies were reviewed ({SEEN}):")
    for rel, target, what in found:
        print(f"  {rel} (the hub's {target}): {what}")
    print(f"For each, read `diff -u {hub / SEEN}/FILE {TEMPLATES}/FILE`, bring into the hub's file what it lacks "
          "and keep the hub's own rules (a template stays general; the hub's file has the hub's choices), "
          "then ./hub templates --seen. The hub's member sections reach the members at the next ./hub relink.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
