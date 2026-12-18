"""What a tick leaves: the commits of the agents' changes, hub auto's own records and the tick report."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from ..hubdir import hub_root
from .base import HOST, Locked, auto_dir, hm, now
from .config import project_settings
from .ledger import budget_text


def describe_event(event: dict) -> str:
    kind = event.get("event")
    hours, cost = float(event.get("walltime_h") or 0), float(event.get("reserved_core_h") or 0)
    size = (f"{event.get('partition')} {event.get('cores')} cores × {hours:.3g} h"
            f" = {cost:,.0f} core-h" if cost >= 10 else
            f"{event.get('partition')} {event.get('cores')} cores × {hours:.3g} h = {cost:.2g} core-h")
    if kind == "submit" and event.get("kind") == "analysis":
        return f"analysis job {event.get('job_id', '(tssrun)')} ({size})"
    if kind == "submit":
        return f"submitted {event.get('run')} ({event.get('kind')}, {size}, job {event.get('job_id')}): {event.get('basis', '')}"
    if kind in ("submit-failed", "submit-unknown"):
        return f"{kind} {event.get('run')}: {event.get('error', '')}"
    if kind == "review":
        by = f" by {event['reader']}" if event.get("reader") else ""
        if event.get("path"):
            return f"review{by} {event['path']} ({event.get('items', 0)} items, {event.get('minutes', 0):g} min)"
        return f"review failed{by}: exit {event.get('exit')} {event.get('reason', '')} ({event.get('minutes', 0):g} min)"
    if kind == "directions":
        if event.get("path"):
            return (f"directions by {event.get('reader')} {event['path']} ({event.get('items', 0)} items, "
                    f"{event.get('minutes', 0):g} min)")
        return f"directions: {event.get('reason', 'no reader answered')} ({event.get('minutes', 0):g} min)"
    if kind == "paper":
        return (f"paper {event.get('path', '')}: writer exit {event.get('exit')} {event.get('reason', '')} "
                f"({event.get('minutes', 0):g} min){'; ' + event['commit'] if event.get('commit') else ''}")
    if kind == "finish":
        return f"finish declared by {event.get('by', '?')}: {event.get('why', '')}"
    if kind == "reader":
        return f"reader {event.get('reader')} left out ({event.get('role')}): {event.get('why', '')}"
    if kind == "propose":
        return f"proposal #{event.get('proposal')}: {event.get('title', '')}"
    if kind == "supersede":
        return f"closed proposal #{event.get('proposal')} (superseded): {event.get('why', '')}"
    if kind == "defer":
        return f"deferred {event.get('run')}: {event.get('why', '')}"
    if kind == "cancel":
        return f"cancelled {event.get('run')}{' (own)' if event.get('own') else ''}: {event.get('why', '')}"
    return json.dumps(event, ensure_ascii=False)


def git_changes(project: Path, *only: str) -> dict[str, float] | None:
    """Changed and untracked paths of a git project with their mtimes (under ONLY, when given); None outside a repository."""
    res = subprocess.run(["git", "--literal-pathspecs", "-C", str(project), "status", "--porcelain=v1", "-z",
                          "--untracked-files=all", "--", *only], capture_output=True, check=False)
    if res.returncode != 0:
        return None
    changes: dict[str, float] = {}
    entries = iter(res.stdout.split(b"\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        code, path = entry[:2].decode(), os.fsdecode(entry[3:])
        if code[0] in "RC":
            next(entries, None)  # the original path of a rename or copy
        try:
            changes[path] = (project / path).stat().st_mtime
        except OSError:
            changes[path] = -1.0  # deleted
    return changes


def commit_agent_changes(project: Path, tick: str, before: dict[str, float] | None, push: bool = False,
                         message: str = "") -> str:
    """Commit the paths the tick's agent changed (new or changed since ``before``).

    With ``push``, push the commit when the branch has an upstream (``[auto] push_after_commit``).

    Paths that were already changed and are untouched are left for the people working there.
    Returns one line for the report, or "" when there is nothing to do.
    """
    if before is None:
        return ""
    after = git_changes(project) or {}
    paths = sorted(p for p, mtime in after.items() if before.get(p) != mtime)
    if not paths:
        return ""
    message = message or f"[auto] {tick} の記録\n\nhub auto の agent が書いた LOG・note・解析の file と run の状態。\n"
    return commit_paths(project, paths, message, push)


def commit_paths(project: Path, paths: list[str], message: str, push: bool = False) -> str:
    """Commit PATHS (relative to the repository at PROJECT) alone, leaving what else is staged; push when asked.

    Returns one line for the report.
    """
    spec = b"".join(os.fsencode(p) + b"\0" for p in paths)
    base = ["git", "--literal-pathspecs", "-C", str(project)]
    added = subprocess.run([*base, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"],
                           input=spec, capture_output=True, check=False)
    done = added.returncode == 0 and subprocess.run(
        [*base, "commit", "-q", "-m", message, "--pathspec-from-file=-", "--pathspec-file-nul"],
        input=spec, capture_output=True, check=False)
    if not done or done.returncode != 0:
        why = (added if added.returncode != 0 else done).stderr.decode(errors="replace").strip().splitlines()
        return f"git commit failed ({len(paths)} files left uncommitted): {why[-1] if why else 'unknown error'}"
    head = subprocess.run([*base, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
    line = f"git commit {head.stdout.strip()} ({len(paths)} files)"
    if push and subprocess.run([*base, "rev-parse", "--abbrev-ref", "@{u}"], capture_output=True,
                               check=False).returncode == 0:
        pushed = subprocess.run([*base, "push", "-q"], capture_output=True, text=True, check=False, timeout=300)
        why = pushed.stderr.strip().splitlines()
        line += ", pushed" if pushed.returncode == 0 else f", push failed: {why[-1] if why else 'unknown error'}"
    return line


# hub auto's records in auto/, which go into the hub's own repository after a tick and after the mail. The state
# (control, heartbeat, claims, ticks, research state, the mail's inputs) stays out, and auto/config.toml is the
# person's: they change it after pause --wait and commit it with their change.
HUB_RECORDS = ("auto/ledger.jsonl", "auto/holds.json", "auto/readers.json", "auto/reports/", "auto/proposals/")


def hub_record(path: str) -> bool:
    if any(path == r or (r.endswith("/") and path.startswith(r)) for r in HUB_RECORDS):
        return True
    parts = path.split("/")
    return len(parts) == 4 and parts[:2] == ["auto", "digest"] and parts[3] == "mail.md"


def commit_hub_records(config: dict, label: str) -> str:
    """Commit hub auto's records under auto/ when the hub directory is a git repository of its own.

    Only the records (HUB_RECORDS and the mail's ``mail.md``) are committed, and what .gitignore leaves out stays out.
    With ``[auto] push_after_commit``, the commit is pushed when the branch has an upstream.
    Returns one line for the log, or "" when there is nothing to do.
    """
    top = subprocess.run(["git", "-C", str(hub_root()), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                         check=False)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != hub_root().resolve():
        return ""   # not a repository, or the hub is a folder inside someone else's
    paths = sorted(p for p in (git_changes(hub_root(), "auto") or {}) if hub_record(p))
    if not paths:
        return ""
    message = f"[auto] {label} の台帳\n\nhub auto が auto/ に書いた台帳・提案・報告・読み手の状態・メールの本文。\n"
    return commit_paths(hub_root(), paths, message, push=bool(config["auto"].get("push_after_commit")))


def tick_report(tick: str, started: datetime, ended: datetime, works: list[dict], notes: list[str],
                results: list[dict], stop_reason: str) -> str:
    minutes = (ended - started).total_seconds() / 60
    head = f"## {started:%Y-%m-%d %H:%M} {tick} ({HOST}, {minutes:.0f} min)"
    lines = [head + (f" — stopped: {stop_reason}" if stop_reason else ""), ""]
    lines += [f"- {note}" for note in notes]
    for work in works:
        parts = []
        if work["runs"]:
            parts.append(f"{len(work['runs'])} runs for the agent ({', '.join(r['id'] for r in work['runs'])})")
        if work["proposals"]:
            parts.append(f"accepted proposals {', '.join('#' + str(p['id']) for p in work['proposals'])}")
        if work["skipped"]:
            parts.append(f"{len(work['skipped'])} left ({'; '.join(s['id'] + ': ' + s['reason'] for s in work['skipped'][:4])}"
                         + (", ..." if len(work["skipped"]) > 4 else "") + ")")
        if work["stalled"]:
            parts.append("STALLED " + ", ".join(f"{s['id']} {s['stalled_hours']:.1f} h" for s in work["stalled"]))
        research = work.get("research") or {}
        if research.get("triggers"):
            parts.append("research: " + ", ".join(t["kind"] for t in research["triggers"]))
        parts += research.get("notes", [])
        if parts:
            lines.append(f"- {work['project']}: " + "; ".join(parts))
    for result in results:
        status = f"agent exit {result.get('exit')}" + (f" ({result['reason']})" if result.get("reason") else "")
        lines += ["", f"### {result['project']} — {status}, {result.get('minutes', 0):g} min", ""]
        lines += [f"- {describe_event(e)}" for e in result.get("events", [])]
        lines += [f"- !! {line}" for line in result.get("protected", [])]
        if result.get("commit"):
            lines.append(f"- {result['commit']}")
        if result.get("events"):
            lines.append("")
        lines.append(result.get("last", "").strip() or "(no final message)")
        paper = result.get("paper")
        if paper:
            lines += ["", f"#### {result['project']} の論文（書く役）— exit {paper.get('exit')}"
                          + (f" ({paper['reason']})" if paper.get("reason") else "") + f", {paper.get('minutes', 0):g} min",
                      ""]
            if paper.get("commit"):
                lines += [f"- {paper['commit']}", ""]
            lines.append(paper.get("last", "").strip() or "(no final message)")
    return "\n".join(lines).rstrip() + "\n"


def append_report(started: datetime, text: str) -> Path:
    path = auto_dir() / "reports" / f"{started:%Y-%m}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with Locked("reports.lock"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(("\n" if path.stat().st_size else "") + text)
    return path


def prune_ticks(config: dict) -> None:
    keep = now() - timedelta(days=float(config["auto"]["keep_tick_days"]))
    for path in (auto_dir() / "ticks").glob("T*"):
        try:
            when = datetime.strptime(path.name, "T%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            continue
        if when < keep:
            shutil.rmtree(path, ignore_errors=True)


def print_worklist(config: dict, works: list[dict], notes: list[str]) -> None:
    for note in notes:
        print(f"!! {note}")
    for work in works:
        settings = project_settings(config, work["project"]) or {}
        flags = ", ".join(k for k in ("analyze", "continue", "derive", "branch") if settings.get(k)) or "nothing"
        research = work.get("research") or {}
        start = ("an agent would start" if work["runs"] or work["proposals"] or research.get("triggers")
                 else "no agent")
        print(f"===== {work['project']} ({flags}{', research' if 'research' in work else ''}): {start}")
        for trigger in research.get("triggers", []):
            print(f"  research {trigger['kind']}: {trigger.get('why', '')}")
        for note in research.get("notes", []):
            print(f"  -- {note}")
        for run in work["runs"]:
            print(f"  {run['id']}  {run['status']:<9} finished {hm(run['finished_at'])}  {run['label']}")
        for item in work["skipped"]:
            print(f"  -- {item['id']}: {item['reason']}")
        for item in work["stalled"]:
            print(f"  STALLED {item['id']} {item['label']}: {item['stalled_hours']:.1f} h")
        for item in work["proposals"]:
            print(f"  accepted proposal #{item['id']}: {item.get('title')}")
    print("\nbudget (what the agent would be told):")
    print(budget_text(config, works[0]["project"] if works else ""))
