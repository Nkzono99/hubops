"""What wakes a research project's agent (its plan, INBOX, reviews, directions, BRIEF, people's runs and LOG entries)
and the files it must not change.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from pathlib import Path

from ..projects import member_type
from .base import AutoError, CREATOR, auto_dir, hm, now, parse_time, stamp
from .members import manifest, member, members
from .claims import held
from .research import (
    autonomous_left, brief_message, file_sha, last_weekly, own_active_runs, research_or_note, research_phase,
    research_settings, research_state, research_usage, save_research_state)


def plan_queue(path: Path) -> int:
    """Entries under ``## 次の実験`` in PLAN.md: list items, or table rows below a header."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return 0
    count, inside, rows = 0, False, 0
    for line in text.splitlines():
        if line.startswith("## "):
            inside, rows = line[3:].strip().startswith("次の実験"), 0
            continue
        item = line.strip()
        if not inside or not item or item.startswith("<!--"):
            if not item:
                rows = 0
            continue
        if item.startswith("|"):
            cells = [c.strip() for c in item.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            rows += 1
            if rows > 1 and any(c and c not in ("なし", "-", "（なし）") for c in cells):
                count += 1
        elif re.match(r"(?:[-*]|\d+[.)])\s+\S", item) and item.lstrip("-*0123456789.) ") not in ("なし", "（なし）"):
            count += 1
    return count


INBOX_DONE = re.compile(r"済\s*T\d{8}-\d{6}")


def inbox_open(path: Path) -> list[str]:
    """Lines the person wrote in INBOX.md that the agent has not marked 「済 T…」 yet."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [line for line in lines if line.startswith("- ") and not INBOX_DONE.search(line)]


REVIEW_ITEM = re.compile(r"^- \[[RID]\d+\]")
DIRECTIONS_NAME = re.compile(r"(\d{4}-\d\d-\d\d-T\d{8}-\d{6})-(.+)\.md")


def latest_review(project: Path) -> Path | None:
    """The newest review under research/reviews/ (named YYYY-MM-DD-TICK.md, so the names sort by time)."""
    found = sorted((project / "research" / "reviews").glob("*.md"))
    return found[-1] if found else None


def latest_directions(project: Path) -> list[Path]:
    """The files of the newest round under research/directions/ (YYYY-MM-DD-TICK-READER.md, one per reader)."""
    found = sorted(p for p in (project / "research" / "directions").glob("*.md") if DIRECTIONS_NAME.fullmatch(p.name))
    if not found:
        return []
    head = DIRECTIONS_NAME.fullmatch(found[-1].name).group(1)
    return [p for p in found if p.name.startswith(head + "-")]


def advice_files(project: Path) -> list[Path]:
    """What the research agent may still owe answers to: the newest review and the newest round of directions."""
    review = latest_review(project)
    return ([review] if review else []) + latest_directions(project)


def asked_shas(state: dict, project: Path) -> dict:
    """The advice files the research agent was already asked to answer, by path, with their hash then."""
    asked = state.get("asked")
    return asked if isinstance(asked, dict) else {}


def review_open(path: Path | None) -> list[str]:
    """Items of a review or of directions (``- [R1] …``, ``- [I1] …``, ``- [D1] …``) the research agent has
    not answered 「→ 済 T…」 yet."""
    if path is None:
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    items: list[list[str]] = []
    current: list[str] | None = None
    for line in lines:
        if REVIEW_ITEM.match(line):
            current = [line]
            items.append(current)
        elif current is not None and line.strip() and not line.startswith(("- ", "#")):
            current.append(line)  # the item wrapped onto more lines; the answer may sit at its end
        else:
            current = None
    return [item[0] for item in items if not any(INBOX_DONE.search(line) for line in item)]


def early_runs(rs: dict, project: Path, runs: list[dict], state: dict, at: datetime) -> list[dict]:
    """Auto's running runs that started early_check_min ago and have not moved yet (checked once per job)."""
    kind = member_type(project)
    if kind is not None and not kind.simulation_runs:
        return []  # an analysis job records no progress to watch
    seen = state.get("early", {}) if isinstance(state.get("early"), dict) else {}
    found = []
    for run in runs:
        if run.get("status") != "running":
            continue
        data = manifest(project, run.get("run_dir", ""))
        if data.get("origin", {}).get("created_by") != CREATOR:
            continue
        attempts = data.get("job", {}).get("attempts") or [{}]
        last = attempts[-1]
        job = str(last.get("job_id") or run.get("job_id") or "")
        started = parse_time(last.get("started_at", ""))
        if seen.get(run["id"]) == job or started is None or at - started < timedelta(minutes=float(rs["early_check_min"])):
            continue
        progress = last.get("progress") or run.get("progress") or {}
        try:
            moved = bool(progress) and float(progress.get("done", 0) or 0) > float(progress.get("start", 0) or 0)
        except (TypeError, ValueError):
            moved = False
        if moved and not progress.get("stalled_hours"):
            continue
        found.append({"id": run["id"], "label": run.get("label", ""), "run_dir": run.get("run_dir", ""), "job_id": job,
                      "started_at": last.get("started_at", ""), "progress": progress or None})
    return found


# A LOG heading the agents wrote (``## 2026-12-13 — [research] ...``, ``[auto]`` of the safety net);
# the other dated headings of the term are people's.
AGENT_HEADING = re.compile(r"\[(?:research|auto)\b")
DATED_HEADING = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2})")
DONE = {"completed", "failed", "cancelled"}


def heading_key(line: str) -> str:
    return hashlib.sha1(" ".join(line.split()).encode("utf-8")).hexdigest()[:12]


def people_activity(rs: dict, project: Path, runs: list[dict], state: dict) -> dict:
    """What people added to a research project in its term, and what the research agent has not seen.

    People's runs are the runs hub-auto did not make, made since the term started (the base run
    aside); people's LOG entries are the term's dated headings without ``[research]`` or ``[auto]``.
    The agent has seen what an earlier prompt listed (``people_runs``, ``people_headings`` in the state).
    """
    first_day = f"{rs['start_at']:%Y-%m-%d}"
    seen_runs = set(state.get("people_runs") or [])
    found, new = [], []
    for run in runs:
        data = manifest(project, run.get("run_dir", ""))
        if data.get("origin", {}).get("created_by") == CREATOR or run.get("id") == rs["base_run"]:
            continue
        made = run.get("created_at") or data.get("run", {}).get("created_at", "")
        when = parse_time(made)
        if when is None or when < rs["start_at"]:
            continue
        entry = {"id": run["id"], "status": run.get("status", ""), "label": run.get("label", ""), "created_at": made,
                 "created_by": data.get("origin", {}).get("created_by", ""),
                 "why": " ".join(str(data.get("run", {}).get("why", "") or "").split())[:300]}
        found.append(entry)
        if run["id"] not in seen_runs:
            new.append(entry)
    log = project / "LOG.md"
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines() if log.is_file() else []
    seen_headings = set(state.get("people_headings") or [])
    headings = []
    for number, line in enumerate(lines, 1):
        match = DATED_HEADING.match(line)
        if not match or match.group(1) < first_day or AGENT_HEADING.search(line):
            continue
        key = heading_key(line)
        if key not in seen_headings:
            headings.append({"line": number, "text": " ".join(line[2:].split())[:200], "key": key})
    return {"runs": found, "new_runs": new, "headings": headings}


def research_triggers(config: dict, rs: dict, name: str, project: Path, runs: list[dict], items: list[dict],
                      events: list[dict], at: datetime | None = None,
                      people: dict | None = None) -> tuple[list[dict], list[str]]:
    """Why the research agent should wake this tick, and notes (e.g. today's agent minutes are spent)."""
    at = at or now()
    state = research_state(name)
    triggers: list[dict] = []
    phase = research_phase(rs, state, at)
    in_term = phase in ("run", "wrapup")
    if items:
        triggers.append({"kind": "completed", "why": f"{len(items)} runs finished and nothing records them yet"})
    early = early_runs(rs, project, runs, state, at)
    if early:
        triggers.append({"kind": "early", "runs": early,
                         "why": f"{len(early)} of auto's runs started {rs['early_check_min']:g} min ago or more "
                                "and show no progress yet"})
    weekly = last_weekly(rs, at)
    done = parse_time(state.get("weekly_at", ""))
    if rs["start_at"] <= weekly < rs["end_at"] and (done is None or done < weekly):
        triggers.append({"kind": "weekly", "week": f"{weekly:%G-W%V}",
                         "why": f"the weekly review of {weekly:%G-W%V} ({rs['weekly']})"})
    if phase == "ending":
        since = parse_time(state.get("finish_at", "")) or rs["end_at"]
        waited = at - since >= timedelta(days=float(rs["final_wait_days"]))
        active = own_active_runs(project, runs)
        ended = (f"the research was declared finished on {hm(state['finish_at'])}" if state.get("finish_at")
                 else f"the term ended on {rs['end']}")
        if waited or not (items or active):
            triggers.append({"kind": "final", "active": active, "why": f"{ended}: write the final report"
                             + (f" ({len(active)} of auto's runs still wait or run after "
                                f"{rs['final_wait_days']:g} days: stop them or report them as unfinished)"
                                if active else "")})
    inbox = project / "research" / "INBOX.md"
    opened = inbox_open(inbox)
    if opened and file_sha(inbox) != state.get("inbox_sha", ""):
        triggers.append({"kind": "inbox", "lines": opened[-10:], "why": f"{len(opened)} open lines in research/INBOX.md"})
    if phase in ("run", "wrapup", "ending"):
        people = people if people is not None else people_activity(rs, project, runs, state)
        if people["new_runs"] or people["headings"]:
            triggers.append({"kind": "people", "runs": [r["id"] for r in people["new_runs"]],
                             "headings": [h["key"] for h in people["headings"]],
                             "why": f"people added {len(people['new_runs'])} runs and {len(people['headings'])} "
                                    "LOG entries since the research agent last looked"})
    last_review = parse_time(state.get("review_at", ""))
    if (in_term and float(rs["review_hours"]) > 0 and file_sha(project / "LOG.md") != state.get("review_log_sha", "")
            and (last_review is None or at - last_review >= timedelta(hours=float(rs["review_hours"])))):
        triggers.append({"kind": "review", "why": "LOG.md changed since the last review"
                         + (f" ({hm(state.get('review_at'))})" if last_review else "")
                         + "; a separate agent reads the research first"})
    last_asked = parse_time(state.get("directions_at", ""))
    tried = parse_time(state.get("directions_tried_at", ""))  # a round in which no reader answered
    if (phase == "run" and float(rs["directions_hours"]) > 0
            and file_sha(project / "LOG.md") != state.get("directions_log_sha", "")
            and (last_asked is None or at - last_asked >= timedelta(hours=float(rs["directions_hours"])))
            and (tried is None or at - tried >= timedelta(hours=float(config["auto"]["reader_retry_hours"])))):
        triggers.append({"kind": "directions", "why": "LOG.md changed since the directions were last asked for"
                         + (f" ({hm(state.get('directions_at'))})" if last_asked else "")
                         + "; readers with no history say where the research could become interesting"})
    asked = asked_shas(state, project)
    for advice in advice_files(project):
        pending = review_open(advice)
        if pending and file_sha(advice) != asked.get(str(advice.relative_to(project)), ""):
            triggers.append(answer_trigger(project, advice, pending))
    if rs["paper"]:
        brief = Path(rs["paper"]) / "BRIEF.md"
        written = parse_time(state.get("paper_at", ""))
        tried = parse_time(state.get("paper_tried_at", ""))  # the writer failed then
        again = tried is None or at - tried >= timedelta(hours=float(config["auto"]["reader_retry_hours"]))
        due = (in_term and float(rs["paper_hours"]) > 0
               and file_sha(project / "LOG.md") != state.get("paper_log_sha", "")
               and (written is None or at - written >= timedelta(hours=float(rs["paper_hours"]))))
        last = phase == "ended" and not state.get("paper_final_at")
        if again and (due or last):
            triggers.append({"kind": "paper", "final": last,
                             "why": ("the final report is written: the writer brings the paper's BRIEF.md to its last state"
                                     if last else "LOG.md changed since the paper's BRIEF.md was last written"
                                     + (f" ({hm(state.get('paper_at'))})" if written else ""))})
        if in_term and brief_message(brief) and file_sha(brief) != state.get("brief_sha", ""):
            triggers.append({"kind": "brief", "path": str(brief),
                             "why": "the paper's BRIEF.md changed since the research agent last read it"})
    if in_term and not held(name, submits=True):
        spent = research_usage(config, rs, events)
        left = autonomous_left(rs, spent)
        last_plan = parse_time(state.get("plan_at", ""))
        due = last_plan is None or at - last_plan >= timedelta(hours=float(rs["plan_min_hours"]))
        own_active = own_active_runs(project, runs)
        queue = plan_queue(project / "research" / "PLAN.md")
        if left > 0 and due and (not own_active or queue):
            triggers.append({"kind": "plan", "left_core_h": round(left, 1), "queue": queue, "active": own_active,
                             "why": ("nothing of auto's own waits or runs" if not own_active else
                                     f"PLAN.md has {queue} experiments queued")
                                    + f"; {left:,.0f} core-h of the autonomous share left"})
    notes = []
    minutes = float((state.get("minutes") or {}).get(at.date().isoformat(), 0) or 0)
    if triggers and minutes >= float(rs["agent_minutes_per_day"]):
        notes.append(f"{name}: today's agent minutes are spent ({minutes:.0f} of {rs['agent_minutes_per_day']:g}); "
                     f"{', '.join(t['kind'] for t in triggers)} wait for tomorrow")
        triggers = []
    return triggers, notes


def answer_trigger(project: Path, review: Path, pending: list[str]) -> dict:
    return {"kind": "answer", "path": str(review.relative_to(project)), "lines": pending[:8],
            "why": f"{len(pending)} items of {review.relative_to(project)} have no answer yet"}


def after_research_agent(name: str, project: Path, work: dict, minutes: float, at: datetime) -> None:
    """Remember what this agent was woken for, so the same reason does not wake the next tick."""
    state = research_state(name)
    kinds = {t["kind"] for t in work["research"]["triggers"]}
    if "plan" in kinds:
        state["plan_at"] = stamp(at)
    if "weekly" in kinds:
        state["weekly_at"] = stamp(at)
    if "final" in kinds:
        state["final_at"] = stamp(at)
    for trigger in work["research"]["triggers"]:
        for run in trigger.get("runs", []) if trigger["kind"] == "early" else []:
            state.setdefault("early", {})[run["id"]] = run["job_id"]
    state["inbox_sha"] = file_sha(project / "research" / "INBOX.md")
    for trigger in work["research"]["triggers"]:
        if trigger["kind"] == "brief":
            state["brief_sha"] = file_sha(Path(trigger["path"]))
        if trigger["kind"] == "people":
            state["people_runs"] = sorted(set(state.get("people_runs") or []) | set(trigger["runs"]))
            state["people_headings"] = sorted(set(state.get("people_headings") or []) | set(trigger["headings"]))
    state.pop("review_sha", None)  # until 0.4: the hash of the newest review alone
    state["asked"] = {str(p.relative_to(project)): file_sha(p) for p in advice_files(project)}
    day = at.date().isoformat()
    spent = {d: m for d, m in (state.get("minutes") or {}).items() if d >= (at.date() - timedelta(days=14)).isoformat()}
    spent[day] = round(float(spent.get(day, 0) or 0) + minutes, 1)
    state["minutes"] = spent
    state["last_tick"] = work.get("tick", "")
    save_research_state(name, state)


def protected_paths(config: dict, name: str, project: Path) -> list[Path]:
    """Files the agent of a research project may not change: auto/config.toml and its charter.

    Only research agents are watched: a person who edits auto/config.toml while a safety-net
    agent runs (./hub auto enable, a budget) keeps the edit.
    """
    rs, _ = research_or_note(config, name)
    return [] if rs is None else [auto_dir() / "config.toml", project / rs["charter"]]


def snapshot(paths: list[Path]) -> dict[Path, bytes | None]:
    found = {}
    for path in paths:
        try:
            found[path] = path.read_bytes()
        except OSError:
            found[path] = None
    return found


def restore_changed(saved: dict[Path, bytes | None], keep_dir: Path, name: str) -> list[str]:
    """Put back protected files the agent's run changed; keep the changed copy beside the tick."""
    lines = []
    for path, before in saved.items():
        try:
            after = path.read_bytes()
        except OSError:
            after = None
        if after == before:
            continue
        keep = keep_dir / f"{name}.changed.{path.name}"
        if after is not None:
            keep_dir.mkdir(parents=True, exist_ok=True)
            keep.write_bytes(after)
        if before is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(before)
        lines.append(f"{path} changed while the agent in {name} ran; restored the earlier version"
                     + (f" (the changed one is {keep}; if you edited it yourself meanwhile, copy it back)"
                        if after is not None else ""))
    return lines


def research_line(config: dict, name: str) -> str:
    """One line on a research project for ./hub auto status."""
    try:
        rs = research_settings(config, name)
    except AutoError as exc:
        return f"research: {name}: !! {exc}"
    if rs is None:
        return ""
    spent = research_usage(config, rs)
    state = research_state(name)
    share = float(rs["autonomy"])
    at = now()
    stage = research_phase(rs, state, at)
    day = f"day {(at - rs['start_at']).days + 1} of {(rs['end_at'] - rs['start_at']).days}"
    report = "research/REPORT.md" if name in members() and (member(name) / "research" / "REPORT.md").is_file() else "no report"
    phase = {
        "before": "before the term",
        "wrapup": f"{day}, wrapping up",
        "ending": (f"finish declared {hm(state.get('finish_at'))}" if state.get("finish_at") else "term ended")
                  + ", the final report is due when its runs are done",
        "ended": (f"finished {hm(state.get('finish_at'))}" if state.get("finish_at") else "term ended")
                 + f", {report} — decide: ./hub auto research extend {name} --end DATE | close {name}",
    }.get(stage, day)
    weekly = sorted((member(name) / "research" / "weekly").glob("*.md")) if name in members() else []
    unanswered = sum(len(review_open(p)) for p in advice_files(member(name))) if name in members() else 0
    return (f"research: {name} ({phase}, autonomy {share:g}): autonomous week {spent['week_auto']:,.0f}/"
            f"{share * rs['week_core_h']:,.0f}, term {spent['term_auto']:,.0f}/{share * rs['term_core_h']:,.0f}; "
            f"all week {spent['week_all']:,.0f}/{rs['week_core_h']:,.0f}, term {spent['term_all']:,.0f}/"
            f"{rs['term_core_h']:,.0f} core-h; cores {spent['active_cores']}"
            + (f"/{rs['max_cores']:g}" if rs["max_cores"] else "")
            + f"; last plan {hm(state.get('plan_at'))}, weekly {hm(state.get('weekly_at'))}"
            + (f", review {hm(state.get('review_at'))}" if state.get("review_at") else "")
            + (f", directions {hm(state.get('directions_at'))}" if state.get("directions_at") else "")
            + (f" ({unanswered} items unanswered)" if unanswered else "")
            + (f"; latest report {weekly[-1].name}" if weekly else "")
            + (f"; paper {Path(rs['paper']).name}" + (f" (BRIEF written {hm(state.get('paper_at'))})"
                                                      if state.get("paper_at") else "") if rs["paper"] else "")
            + ("" if rs["base_run"] else "; base_run not set (smoke only)"))
