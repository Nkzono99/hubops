#!/usr/bin/env python3
"""One compact view of every member project.

Shows run counts, all active runs with progress, the runs whose status changed since the
last look, and completed runs with no recorded conclusion. It reads ``runo context --json``
and ``runo list ... --brief --json`` in each member (without ``--brief`` on a runops older
than 2.7; ``obso`` in an obsops member), each run's manifest, and ``LOG.md``, ``notes/`` and
the analysis report files.

It never runs ``runo sync``; run ``./hub sync`` first for fresh states. The only thing it
writes is ``.hub/status_seen.json``, the run statuses at the last look. ``--peek`` leaves
that mark in place, for an agent that checks states in the middle of its own work.
Projects set aside (``./hub defer`` / ``archive``) are skipped and named in one line; their
last-look statuses are kept, so ``./hub restore`` does not show every run as changed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from .projects import MEMBER_TYPES, RUNOPS, member_group, member_paths, member_tool, member_type, shelf_line, shelved_projects
from .hubdir import hub_root

STATES = ["--status", "submitted", "--status", "running"]
LIST_FLAGS = {flag for kind in MEMBER_TYPES for flag in kind.list_flags}  # not every tool knows them


def seen_file() -> Path:
    return hub_root() / ".hub" / "status_seen.json"


SHOWN_IDS = 3
RECORD_SUFFIXES = {".md", ".csv", ".json"}
RECORD_LIMIT = 5_000_000  # bytes; large tables and data-URI reports hold no run ids to find
# Run ids as LOG entries write them: R20261104-0016, R20261104-0016〜0027, R20261104-0007/0008,
# R20261105-000{3..7}.
RUN_RE = re.compile(r"R(\d{8})-(\d{4})((?:\s*[〜～~–/,、・]\s*\d{4}(?!\d))*)")
RUN_BRACE_RE = re.compile(r"R(\d{8})-(\d{0,3})\{(\d+)\.\.(\d+)\}")
RUN_MORE_RE = re.compile(r"([〜～~–/,、・])\s*(\d{4})")
# A range of run numbers without the date part, read as the day of the last full id before it in
# the same line. The numbers keep their leading zero (0004〜0018), which values like 900–1450 lack.
BARE_RANGE_RE = re.compile(r"(?<![\w.\-/])(0\d{3})\s*[〜～~–]\s*(0\d{3})(?![\d])(?!\.\d)")
MAX_BARE_RANGE = 500
# Report directories below an analysis topic that are read for their Markdown files, down to
# analysis/<topic>/<a>/<b>/. Deeper files and other suffixes there are left out (outputs, tables).
REPORT_DEPTH = 3
SKIP_DIRS = {".venv", "__pycache__", "node_modules", ".git", "logs", "lib"}
LOG_ENTRY_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})(.*)$", re.MULTILINE)
BLAME_HEADER_RE = re.compile(r"^[0-9a-f]{40} \d+ \d+")  # git blame --line-porcelain: a line's commit


def members() -> list[Path]:
    return member_paths(hub_root())


def runo_json(member: Path, args: list[str]) -> tuple[int, object]:
    """``runo ARGS --json`` in a runops member, ``obso ARGS --json`` in an obsops member.

    ``obso list`` shows every run and has no scratch runs, so the runops flags that widen the
    list (``--all``, ``--scratch``) are left out there. Its rows carry the same keys the hub reads
    (id, status, run_dir, label, case, job_id, elapsed).
    """
    kind = member_type(member) or RUNOPS
    args = [a for a in args if a not in LIST_FLAGS or a in kind.list_flags]
    res = subprocess.run(
        [kind.tool, *args, "--json"], cwd=member, capture_output=True, text=True,
        env={**os.environ, "COLUMNS": "200"},
    )
    if res.returncode != 0:
        return res.returncode, None
    try:
        return 0, json.loads(res.stdout)
    except json.JSONDecodeError:
        return 1, None


def active_runs(member: Path) -> tuple[list[dict], str]:
    code, data = runo_json(member, ["list", *STATES, "--brief"])
    if code == 2:  # runops < 2.7: no --brief
        code, data = runo_json(member, ["list", *STATES])
    if code != 0 or not isinstance(data, list):
        return [], f"{member_tool(member) or 'runo'} list failed (exit {code})"
    return data, ""


def age(stamp: str) -> str:
    try:
        then = datetime.fromisoformat(stamp)
    except ValueError:
        return "?"
    seconds = int((datetime.now().astimezone() - then).total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def progress_text(progress: dict | None) -> str:
    if not progress:
        return "-"
    parts = []
    if progress.get("fraction") is not None:
        parts.append(f"{progress['fraction']:.0%}")
    else:
        parts.append(f"{progress.get('done', '?')} {progress.get('unit', '')}".strip())
    rate = progress.get("rate_recent_per_hour")
    if rate:
        parts.append(f"{3600 / rate:.3g} s/{progress.get('unit', 'unit')}")
    if progress.get("eta_hours") is not None:
        parts.append(f"eta {progress['eta_hours']:.1f}h")
    if progress.get("stalled_hours") is not None:
        parts.append(f"STALLED {progress['stalled_hours']:.1f}h")
    if progress.get("at"):
        parts.append(f"(obs {age(progress['at'])} ago)")
    return " ".join(parts)


def all_runs(member: Path) -> list[dict]:
    """Every run ``runo list`` keeps in view: scratch and archived runs stay out."""
    code, data = runo_json(member, ["list", "--all", "--brief"])
    return data if code == 0 and isinstance(data, list) else []


def run_ids_in(text: str) -> set[str]:
    found: set[str] = set()
    for day, prefix, low, high in RUN_BRACE_RE.findall(text):
        found.update(f"R{day}-{int(prefix + str(i)):04d}" for i in range(int(low), int(high) + 1))
    for day, number, more in RUN_RE.findall(text):
        current = int(number)
        found.add(f"R{day}-{current:04d}")
        for sep, value in RUN_MORE_RE.findall(more):
            last = int(value)
            first = current + 1 if sep in "〜～~–" else last
            found.update(f"R{day}-{i:04d}" for i in range(first, last + 1))
            current = last
    # A bare range later in the same line, after a full id: "（R20261122-0001〜0003、…）、`…`（0004〜0018、…）".
    for line in text.splitlines():
        ids = list(RUN_RE.finditer(line))
        if not ids:
            continue
        for match in BARE_RANGE_RE.finditer(line):
            if any(m.start() <= match.start() < m.end() for m in ids):
                continue
            before = [m for m in ids if m.end() <= match.start()]
            low, high = int(match.group(1)), int(match.group(2))
            if before and low <= high <= low + MAX_BARE_RANGE:
                day = before[-1].group(1)
                found.update(f"R{day}-{i:04d}" for i in range(low, high + 1))
    return found


def log_entries(member: Path) -> list[tuple[str, str]]:
    """``(date, text)`` of each dated LOG.md entry, leaving out status snapshots."""
    try:
        text = (member / "LOG.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    marks = list(LOG_ENTRY_RE.finditer(text))
    entries = []
    for mark, following in zip(marks, [*marks[1:], None]):
        body = text[mark.start() : following.start() if following else len(text)]
        entries.append((mark.group(1), mark.group(2), body))
    return [(day, body) for day, heading, body in entries if "進捗確認" not in heading]


def line_times(member: Path, name: str = "LOG.md") -> list[datetime] | None:
    """When each line of *name* was written, from ``git blame`` (committer time), or None outside git.

    Lines not committed yet get the file's modification time: the file was last written then,
    so they are no newer than that.
    """
    path = member / name
    try:
        res = subprocess.run(["git", "-C", str(member), "blame", "--line-porcelain", "--", name],
                             capture_output=True, text=True, timeout=60, errors="replace")
        mtime = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None  # not a repository, or the file is not tracked yet
    times: list[datetime] = []
    when, pending = mtime, False
    for line in res.stdout.splitlines():
        if line.startswith("\t"):
            times.append(mtime if pending else when)
        elif BLAME_HEADER_RE.match(line):
            pending = line.startswith("0" * 40)
        elif line.startswith("committer-time "):
            when = datetime.fromtimestamp(int(line.split()[1])).astimezone()
    return times


def log_mentions(member: Path) -> list[tuple[datetime | None, str, str]]:
    """``(written, entry date, line)`` of the lines of the dated LOG.md entries, leaving out status snapshots.

    ``written`` is when the line was written (git blame), or None when LOG.md is not in git; the
    caller then falls back to the entry's date.
    """
    try:
        text = (member / "LOG.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = text.split("\n")  # as git counts lines (splitlines would also break at U+2028 and the like)
    if lines and lines[-1] == "":
        lines.pop()
    times = line_times(member)
    if times is not None and len(times) != len(lines):
        times = None  # the file changed under blame; use the dates
    found: list[tuple[datetime | None, str, str]] = []
    day, keep = "", False
    for number, line in enumerate(lines):
        mark = LOG_ENTRY_RE.match(line)
        if mark:
            day, keep = mark.group(1), "進捗確認" not in mark.group(2)
        if keep and day:
            found.append((times[number] if times is not None else None, day, line))
    return found


def records_in(directory: Path) -> list[tuple[datetime, str]]:
    """``(modification time, text)`` of the report files directly in *directory*."""
    records = []
    for path in directory.glob("*"):
        try:
            info = path.stat()
            if path.suffix in RECORD_SUFFIXES and info.st_size <= RECORD_LIMIT:
                when = datetime.fromtimestamp(info.st_mtime).astimezone()
                records.append((when, path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
    return records


def project_records(member: Path) -> list[tuple[datetime, str]]:
    topics = [p for p in (member / "analysis").glob("*") if p.is_dir() and p.name != "lib"]
    directories = [member / "notes", *topics, *(topic / "out" for topic in topics)]
    records = [record for directory in directories for record in records_in(directory)]
    for topic in topics:
        records += markdown_below(topic)
    return records


def markdown_below(topic: Path) -> list[tuple[datetime, str]]:
    """``(modification time, text)`` of the .md files in the subdirectories of an analysis topic.

    A comparison often gets its own directory with a README (analysis/<topic>/<comparison>/README.md);
    those count as records too. ``out/`` right under the topic is read by records_in already.
    """
    found: list[tuple[datetime, str]] = []
    stack = [(topic, 0)]
    while stack:
        directory, depth = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < REPORT_DEPTH - 1 and entry.name not in SKIP_DIRS and not entry.name.startswith("."):
                        stack.append((Path(entry.path), depth + 1))
                elif depth >= 1 and entry.name.endswith(".md") and not (depth == 1 and directory.name == "out"):
                    info = entry.stat()
                    if info.st_size <= RECORD_LIMIT:
                        when = datetime.fromtimestamp(info.st_mtime).astimezone()
                        found.append((when, Path(entry.path).read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    return found


def near_records(member: Path, run: Path) -> list[tuple[datetime, str]]:
    """Reports of the run itself and of the groups it sits in."""
    directories = [run / "analysis", *(run / "analysis").glob("*")]
    for parent in run.parents:
        if parent == member:
            break
        topics = list(parent.glob("_analysis/*"))
        directories += [*topics, *(topic / "out" for topic in topics)]
    return [record for directory in directories for record in records_in(directory)]


def finished(run: Path) -> tuple[str, list[str]]:
    """Finish time of the last attempt and the times of the run's notes, from its manifest."""
    try:
        data = tomllib.loads((run / "manifest.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return "", []
    attempts = data.get("job", {}).get("attempts") or [{}]
    return attempts[-1].get("finished_at", ""), [n.get("at", "") for n in data.get("notes", [])]


def parse_when(text: object) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def unconcluded(member: Path, runs: list[dict]) -> list[tuple[str, str]]:
    """``(finish date, id)`` of completed runs that nothing mentions after they finished.

    A rough sign, derived so that it needs no one to file anything: a run counts as written
    up when its id appears, after the run finished, in a LOG.md line, ``notes/*.md`` or a report
    file of an analysis topic, or when it has a ``runo note`` written after it finished. A mention
    written before the end (the LOG line that says the run was submitted) does not count.
    LOG.md lines are timed by ``git blame``; outside git a LOG.md entry counts from the day the
    run finished. Report files are timed by their modification time.
    Runs that finished before the first LOG.md entry are left out: their records predate it.
    """
    entries = log_entries(member)
    if not entries:
        return []
    start = min(day for day, _ in entries)
    mentions = log_mentions(member)
    shared = project_records(member)
    open_runs = []
    for r in runs:
        if r.get("status") != "completed":
            continue
        run = member / r.get("run_dir", "")
        ended_text, notes = finished(run)
        day = ended_text[:10]
        ended = parse_when(ended_text)
        if not day or ended is None or day < start:
            continue
        if any(when is not None and when >= ended for when in map(parse_when, notes)):
            continue
        rid = r["id"]
        in_log = any((written >= ended if written is not None else entry_day >= day) and rid in run_ids_in(line)
                     for written, entry_day, line in mentions)
        if in_log:
            continue
        texts = [*shared, *near_records(member, run)]
        if not any(when >= ended and rid in run_ids_in(text) for when, text in texts):
            open_runs.append((day, rid))
    return sorted(open_runs)


def some_ids(ids: list[str]) -> str:
    shown = ", ".join(ids[:SHOWN_IDS])
    return f"{shown}, +{len(ids) - SHOWN_IDS}" if len(ids) > SHOWN_IDS else shown


def load_seen() -> dict:
    try:
        return json.loads(seen_file().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_seen(statuses: dict[str, dict[str, str]]) -> None:
    now = datetime.now().astimezone().isoformat(timespec="minutes")
    temporary = seen_file().with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"at": now, "runs": statuses}, indent=0), encoding="utf-8")
    temporary.replace(seen_file())


def print_changes(seen: dict, statuses: dict[str, dict[str, str]]) -> None:
    if not seen:
        print("\nchanged since last look: no earlier look recorded")
        return
    print(f"\nchanged since last look ({seen.get('at', '?')}):")
    quiet = True
    for name, now in statuses.items():
        before = seen.get("runs", {}).get(name, {})
        moved: dict[str, list[str]] = defaultdict(list)
        for run_id, state in now.items():
            if before.get(run_id) != state:
                moved[state].append(run_id)
        if moved:
            quiet = False
            text = "; ".join(f"{state} {len(ids)} ({some_ids(ids)})" for state, ids in sorted(moved.items()))
            print(f"  {name}: {text}")
    if quiet:
        print("  nothing")


def print_unconcluded(unwritten: dict[str, list[tuple[str, str]]]) -> None:
    print("\ncompleted, no run id in a later LOG entry, note or analysis file:")
    if not any(unwritten.values()):
        print("  none")
    today = date.today()
    for name, runs in unwritten.items():
        if runs:
            oldest = (today - date.fromisoformat(runs[0][0])).days
            ids = [run_id for _, run_id in runs]
            print(f"  {name}: {len(runs)} runs, oldest {oldest}d ({some_ids(ids)})")


def print_auto() -> None:
    """hub auto's state, its claims (runs to leave alone) and what waits for the person."""
    try:
        from .auto.cmd_people import summary_lines  # hub auto imports this module, so it is loaded only here
        lines = summary_lines()
    except Exception as exc:  # the status view must not fail because of auto
        lines = [f"hub auto: !! could not read auto/ ({exc})"]
    if lines:
        print()
        print("\n".join(lines))


def main() -> int:
    mark = "--peek" not in sys.argv[1:]
    status = 0
    rows: list[tuple[str, ...]] = []
    statuses: dict[str, dict[str, str]] = {}
    unwritten: dict[str, list[tuple[str, str]]] = {}
    for member in members():
        name = member.name
        code, ctx = runo_json(member, ["context"])
        counts = ""
        if code == 0 and isinstance(ctx, dict):
            counts = " ".join(f"{k}={v}" for k, v in sorted(ctx.get("status_counts", {}).items()))
        else:
            counts = f"!! {member_tool(member) or 'runo'} context failed (exit {code})"
            status = 1
        runs, problem = active_runs(member)
        if problem:
            counts += f"  !! {problem}"
            status = 1
        group = member_group(hub_root(), member)
        print(f"===== {group + '/' if group else ''}{name}: {counts}")
        everything = all_runs(member)
        statuses[name] = {r["id"]: r["status"] for r in everything}
        unwritten[name] = unconcluded(member, everything)
        for r in runs:
            resources = r.get("resources", {})
            res = ":".join(
                str(resources[k]) for k in ("processes", "threads", "cores", "ntasks", "nodes")
                if k in resources
            )
            rows.append((
                name, r["id"], r["status"], r.get("label", ""), r.get("case", ""),
                r.get("job_id", ""), res, (r.get("elapsed") or "-"), progress_text(r.get("progress")),
            ))
    if rows:
        header = ("project", "id", "status", "label", "case", "job", "rsc", "elapsed", "progress")
        widths = [max(len(str(x)) for x in col) for col in zip(header, *rows)]
        print()
        for row in (header, *rows):
            print("  ".join(str(x).ljust(w) for x, w in zip(row, widths)).rstrip())
    else:
        print("\nno active runs")
    print_changes(load_seen(), statuses)
    print_unconcluded(unwritten)
    shelf = shelf_line(hub_root())
    if shelf:
        print("\n" + shelf)
    print_auto()
    if mark and status == 0:
        seen = load_seen().get("runs", {})
        kept = {name: seen[name] for name in shelved_projects(hub_root()) if name in seen and name not in statuses}
        save_seen({**kept, **statuses})
    return status


if __name__ == "__main__":
    sys.exit(main())
