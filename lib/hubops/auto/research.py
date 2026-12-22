"""Research mode: a project whose agent leads the work within the person's charter ([research.NAME], research/, its
term, budget and triggers).
"""
from __future__ import annotations

import hashlib
import os
import re
import tomllib
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from ..projects import member_type
from ..texts import word
from .base import (
    ACTIVE, AUTONOMOUS_KINDS, AutoError, CREATOR, auto_dir, flat_params, hm, is_number, now, parse_time, read_json,
    same_value, write_json)
from .members import manifest, members
from .ledger import ledger, outcome
from .claims import is_tick
from .roster import reader_table


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RESEARCH_DEFAULTS: dict = {
    "charter": "research/CHARTER.md", "base_run": "", "start": "", "end": "", "partitions": [],
    "autonomy": 0.3, "week_core_h": 0, "term_core_h": 0, "per_run_core_h": 0, "per_tick_core_h": 0,
    "smoke_core_h": 20, "max_cores": 0, "plan_min_hours": 6, "weekly": "Mon 09:00",
    "agent_minutes_per_day": 240, "early_check_min": 30, "wake_min": 0, "review_hours": 24,
    "review_readers": [], "directions_hours": 72, "directions_readers": [], "fixed": {},
    "paper": "", "paper_hours": 72, "wrapup_days": 3, "final_wait_days": 2, "findings": False,
}
RESEARCH_REMOVED = ("free", "ranges")  # until 0.6: keys a run might change from the base run, and their ranges
RESEARCH_NUMBERS = ("autonomy", "week_core_h", "term_core_h", "per_run_core_h", "per_tick_core_h", "smoke_core_h",
                    "max_cores", "plan_min_hours", "agent_minutes_per_day", "early_check_min", "wake_min",
                    "review_hours", "directions_hours", "paper_hours", "wrapup_days", "final_wait_days")
SMOKE_PASS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?smoke\s*合格\s*[:：]")


def parse_day(value: object) -> datetime | None:
    try:
        day = datetime.fromisoformat(str(value)[:10])
    except ValueError:
        return None
    return day.astimezone() if day.tzinfo is None else day


def research_settings(config: dict, name: str) -> dict | None:
    """The research limits of project NAME, or None when it is not in research mode.

    Raises AutoError with every problem of a bad table, so a tick skips the project and the gate
    refuses rather than guessing.
    """
    table = config["projects"].get(name)
    mode = table.get("mode", "") if isinstance(table, dict) else ""
    if mode in ("", "safety-net"):
        return None
    if mode != "research":
        raise AutoError(f"[projects.{name}] mode = {mode!r}: write \"research\" or leave it out")
    given = config.get("research", {}).get(name)
    if not isinstance(given, dict):
        raise AutoError(f"{name} has mode = \"research\" but auto/config.toml has no [research.{name}] table")
    problems = [f"{k} is no longer used (the gate checks the input against [research.{name}.fixed] alone): delete it"
                if k in RESEARCH_REMOVED else f"unknown key {k}"
                for k in sorted(set(given) - set(RESEARCH_DEFAULTS))]
    rs = {**RESEARCH_DEFAULTS, **{k: v for k, v in given.items() if k in RESEARCH_DEFAULTS}, "name": name}
    for key in ("start", "end", "partitions", "week_core_h", "term_core_h", "per_run_core_h"):
        if not rs[key]:
            problems.append(f"{key} is required")
    for key in RESEARCH_NUMBERS:
        if not is_number(rs[key]) or rs[key] < 0:
            problems.append(f"{key} must be a number >= 0 (it is {rs[key]!r})")
    if is_number(rs["autonomy"]) and rs["autonomy"] > 1:
        problems.append(f"autonomy is a share between 0 and 1 (it is {rs['autonomy']})")
    if not isinstance(rs["partitions"], list) or not all(isinstance(p, str) for p in rs["partitions"]):
        problems.append("partitions must be a list of partition names")
    try:
        known = reader_table(config)
    except AutoError as exc:
        known = None
        problems.append(str(exc))
    for key in ("review_readers", "directions_readers"):
        if not isinstance(rs[key], list) or not all(isinstance(r, str) for r in rs[key]):
            problems.append(f"{key} must be a list of reader names")
        elif known is not None:
            problems += [f"{key}: no reader {r!r} (the readers are {', '.join(known)}; add [readers.{r}])"
                         for r in rs[key] if r not in known]
    if not isinstance(rs["base_run"], str) or not isinstance(rs["charter"], str) or not rs["charter"]:
        problems.append("base_run and charter are strings")
    if not isinstance(rs["paper"], str) or (rs["paper"] and not Path(rs["paper"]).is_absolute()):
        problems.append("paper is the absolute path of the paper's directory (a paperops project)")
    if not isinstance(rs["findings"], bool):
        problems.append("findings is true (answers in ./hub findings) or false (in research/RESULTS.md)")
    start, end = parse_day(rs["start"]), parse_day(rs["end"])
    if rs["start"] and start is None:
        problems.append(f"start {rs['start']!r} is not a date (YYYY-MM-DD)")
    if rs["end"] and end is None:
        problems.append(f"end {rs['end']!r} is not a date (YYYY-MM-DD)")
    if start and end and end < start:
        problems.append("end is before start")
    match = re.fullmatch(r"\s*([A-Za-z]{3})[A-Za-z]*\s+(\d{1,2}):(\d{2})\s*", str(rs["weekly"]))
    if not match or match.group(1).lower() not in WEEKDAYS or int(match.group(2)) > 23 or int(match.group(3)) > 59:
        problems.append(f"weekly {rs['weekly']!r} is not like \"Mon 09:00\"")
    else:
        rs["weekly_at"] = (WEEKDAYS.index(match.group(1).lower()), int(match.group(2)), int(match.group(3)))
    if not isinstance(rs["fixed"], dict):
        problems.append("[research.NAME.fixed] must be a table of key = value")
    if problems:
        raise AutoError(f"[research.{name}] in auto/config.toml: " + "; ".join(problems))
    rs["start_at"] = start
    rs["end_at"] = end + timedelta(days=1)  # the end day is part of the term
    return rs


def research_phase(rs: dict, state: dict, at: datetime | None = None) -> str:
    """Where a research term stands: before, run, wrapup, ending or ended.

    ``wrapup`` is the last ``wrapup_days`` of the term: no new lines of work, only runs that end
    within the term. ``ending`` starts when the term is over or the agent (``hub auto finish``) or
    the person (``research finish``) declared it finished: nothing more is submitted and the final
    report waits for the agent's own runs. ``ended`` is after the final report, until the person
    extends the term or closes the research.
    """
    at = at or now()
    if state.get("final_at"):
        return "ended"
    if state.get("finish_at") or at >= rs["end_at"]:
        return "ending"
    if at < rs["start_at"]:
        return "before"
    if at >= rs["end_at"] - timedelta(days=float(rs["wrapup_days"])):
        return "wrapup"
    return "run"


def brief_message(path: Path) -> str:
    """The claim under ``## 主張`` of a paper's BRIEF.md ("" while it is the empty skeleton or missing)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r"(?ms)^## 主張[^\n]*\n(.*?)(?=^## |\Z)", text)
    body = re.sub(r"(?s)<!--.*?-->", "", match.group(1)) if match else ""
    return " ".join(body.split())


def own_active_runs(project: Path, runs: list[dict]) -> list[str]:
    """Auto's own runs that wait or run."""
    return [r["id"] for r in runs if r.get("status") in ACTIVE
            and manifest(project, r.get("run_dir", "")).get("origin", {}).get("created_by") == CREATOR]


def research_or_note(config: dict, name: str) -> tuple[dict | None, str]:
    try:
        return research_settings(config, name), ""
    except AutoError as exc:
        return None, str(exc)


def research_state(name: str) -> dict:
    data = read_json(auto_dir() / "research" / f"{name}.json", {})
    return data if isinstance(data, dict) else {}


def save_research_state(name: str, data: dict) -> None:
    write_json(auto_dir() / "research" / f"{name}.json", data)


def file_sha(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def research_usage(config: dict, rs: dict, events: list[dict] | None = None, tick: str = "") -> dict:
    """What the research project submitted: autonomous (auto's own kinds) and all (with approved proposals).

    ``week_*`` counts the budget window, ``term_*`` the time since the term started; finished
    jobs count what they used, the rest cores × walltime (as usage()). ``tick`` is what TICK
    submitted, by reservation.
    """
    events = ledger() if events is None else events
    week_from = now() - timedelta(days=float(config["budget"]["window_days"]))
    out = {"week_auto": 0.0, "week_all": 0.0, "term_auto": 0.0, "term_all": 0.0, "tick": 0.0,
           "active_cores": 0, "kinds": Counter(), "kind_core_h": defaultdict(float)}
    cache: dict = {}
    found = members()
    # An obsops project has no simulation runs: its analysis jobs are what the research spends.
    kind = member_type(found[rs["name"]]) if rs["name"] in found else None
    analysis = kind is not None and not kind.simulation_runs
    for event in events:
        if event.get("event") != "submit" or event.get("project") != rs["name"]:
            continue
        if event.get("kind") == "analysis" and not analysis:
            continue
        cost, running = outcome(event, cache, found)
        own = event.get("kind") in AUTONOMOUS_KINDS or event.get("kind") == "analysis"
        if running:
            out["active_cores"] += int(event.get("cores", 0) or 0)
        if tick and own and event.get("tick") == tick:
            out["tick"] += float(event.get("reserved_core_h") or 0)
        at = parse_time(event.get("at", ""))
        if at is None:
            continue
        if at >= rs["start_at"]:
            out["term_all"] += cost
            out["term_auto"] += cost if own else 0.0
            out["kinds"][event.get("kind", "?")] += 1
            out["kind_core_h"][event.get("kind", "?")] += cost
        if at >= week_from:
            out["week_all"] += cost
            out["week_auto"] += cost if own else 0.0
    return out


def autonomous_left(rs: dict, spent: dict) -> float:
    return min(rs["autonomy"] * rs["week_core_h"] - spent["week_auto"],
               rs["autonomy"] * rs["term_core_h"] - spent["term_auto"])


def effective_input(project: Path, run_dir: str, data: dict) -> dict:
    """A run's input as it will run, flat: the TOML files in its ``input/`` over the manifest's params.

    The manifest keeps only the overrides of ``runo new --set`` and sweeps; a run made from an
    edited case has none, so the charter is checked against the files the simulator reads. One
    TOML file gives its keys as they are (``species.0.wp``); several are prefixed with their stem.
    """
    flat = flat_params(data.get("params", {}))
    folder = project / run_dir / "input" if run_dir else None
    files = sorted(folder.glob("*.toml")) if folder is not None and folder.is_dir() else []
    for path in files:
        try:
            content = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        flat.update(flat_params(content, "" if len(files) == 1 else path.stem))
    return flat


def charter_problems(config: dict, rs: dict, project: Path, by_id: dict[str, dict], data: dict, kind: str,
                     run_dir: str = "") -> list[str]:
    """Where a run's input leaves the charter: the fixed values. Every other key is the agent's to choose.

    Until there is a base run (a smoke a person passed) only smoke runs go, and a run uses the base run's adapter.
    """
    flat = effective_input(project, run_dir, data)
    problems = []
    for key, want in rs["fixed"].items():
        if key not in flat:
            problems.append(f"the charter fixes {key} = {want!r}, but the run's input has no {key}")
        elif not same_value(flat[key], want):
            problems.append(f"the charter fixes {key} = {want!r}; the run has {flat[key]!r}")
    base_id = rs["base_run"]
    if not base_id:
        if kind != "smoke":
            problems.append(f"base_run is not set in [research.{rs['name']}]; only smoke runs go until it is")
        return problems
    base = by_id.get(base_id)
    if base is None:
        return problems + [f"base_run {base_id} is not a run of {rs['name']}"]
    base_data = manifest(project, base.get("run_dir", ""))
    adapter = data.get("simulator", {}).get("adapter", "")
    if adapter != base_data.get("simulator", {}).get("adapter", ""):
        problems.append(f"the run uses {adapter or '?'}, the base run {base_data.get('simulator', {}).get('adapter') or '?'}")
    return problems


def why_problems(kind: str, why: str) -> list[str]:
    """The run's why must say what it answers before it runs (doc §6)."""
    problems = []
    if not re.search(r"Q\d", why):
        problems.append("its why names no question of the charter (Q1, Q2, ...)")
    words = ("確かめる",) if kind == "smoke" else ("予想", "判定")
    problems += [f"its why has no 「{w}」" for w in words if w not in why]
    return problems


def smoke_problems(rs: dict, project: Path, by_id: dict[str, dict], smoke: str, cost: float) -> list[str]:
    """A run larger than a smoke needs a smoke run that passed (tag smoke, a hub-auto note 「smoke 合格:」)."""
    if cost <= float(rs["smoke_core_h"]):
        return []
    if not smoke:
        return [f"{cost:,.0f} core-h is over smoke_core_h {rs['smoke_core_h']:g}; name the smoke run that passed "
                "with --smoke RUN"]
    run = by_id.get(smoke)
    if run is None:
        return [f"--smoke {smoke}: no such run"]
    problems = []
    if run.get("status") != "completed":
        problems.append(f"--smoke {smoke} is {run.get('status')}, not completed")
    if "smoke" not in (run.get("tags") or []):
        problems.append(f"--smoke {smoke} has no tag smoke")
    notes = manifest(project, run.get("run_dir", "")).get("notes", []) or []
    if not any(isinstance(n, dict) and n.get("by") == CREATOR and SMOKE_PASS.search(n.get("text", "") or "")
               for n in notes):
        problems.append(f"--smoke {smoke} has no hub-auto note 「smoke 合格: <what was checked and the values>」")
    return problems


def research_gate_problems(config: dict, rs: dict, project: Path, by_id: dict[str, dict], run: dict, data: dict,
                           kind: str, cost: float, smoke: str) -> list[str]:
    """The research limits on one run of a research-mode project."""
    rid = run["id"]
    job = data.get("job", {})
    problems = []
    if job.get("partition", "") not in rs["partitions"]:
        problems.append(f"{rid}: partition {job.get('partition') or '(none)'} is not in the research partitions "
                        f"({', '.join(rs['partitions'])})")
    cap = float(rs["smoke_core_h"] if kind == "smoke" else rs["per_run_core_h"])
    if cost > cap:
        problems.append(f"{rid}: {cost:,.0f} core-h is over {'smoke_core_h' if kind == 'smoke' else 'per_run_core_h'} "
                        f"{cap:,.0f}")
    if kind == "smoke" and "smoke" not in (run.get("tags") or []):
        problems.append(f"{rid}: a smoke run carries the tag smoke (runo new ... --tag smoke)")
    if kind in ("research", "smoke", "derive", "branch"):
        problems += [f"{rid}: {p}" for p in charter_problems(config, rs, project, by_id, data, kind,
                                                                    run.get("run_dir", ""))]
    if kind in ("research", "smoke", "derive"):
        problems += [f"{rid}: {p}" for p in why_problems(kind, data.get("run", {}).get("why", "") or "")]
    if kind in ("research", "derive"):
        problems += [f"{rid}: {p}" for p in smoke_problems(rs, project, by_id, smoke, cost)]
    return problems


def research_cap_problems(config: dict, rs: dict, plans: list[dict], holder: str) -> list[str]:
    """The week, term, tick and core limits of a research project, with the autonomous share."""
    at = now()
    problems = []
    if at < rs["start_at"]:
        problems.append(f"the research term of {rs['name']} starts on {rs['start']}")
    state = research_state(rs["name"])
    phase = research_phase(rs, state, at)
    if state.get("finish_at"):
        problems.append(f"the research of {rs['name']} was declared finished on {hm(state['finish_at'])} "
                        f"({state.get('finish_why') or '-'}); nothing more is submitted")
    elif at >= rs["end_at"]:
        problems.append(f"the research term of {rs['name']} ended on {rs['end']}; write the final report")
    elif phase == "wrapup":
        late = [p["run"] for p in plans if at + timedelta(hours=float(p.get("walltime_h") or 0)) > rs["end_at"]]
        if late:
            problems.append(f"{', '.join(late)}: the walltime runs past the end of the term ({rs['end']}); in the last "
                            f"{rs['wrapup_days']:g} days only runs that end within the term go")
    spent = research_usage(config, rs, tick=holder if is_tick(holder) else "")
    adding = sum(p["reserved_core_h"] for p in plans)
    share = float(rs["autonomy"])
    for label, used_, cap in (
        ("the autonomous share of the week", spent["week_auto"], share * rs["week_core_h"]),
        ("the autonomous share of the term", spent["term_auto"], share * rs["term_core_h"]),
        ("the project's week", spent["week_all"], rs["week_core_h"]),
        ("the project's term", spent["term_all"], rs["term_core_h"]),
    ):
        if used_ + adding > cap + 1e-6:
            problems.append(f"{label} would reach {used_ + adding:,.0f} of {cap:,.0f} core-h"
                            + ("; propose the rest (hub auto propose --run RUN ...)" if "autonomous" in label else ""))
    if rs["per_tick_core_h"] and is_tick(holder) and spent["tick"] + adding > rs["per_tick_core_h"] + 1e-6:
        problems.append(f"this tick would submit {spent['tick'] + adding:,.0f} of per_tick_core_h "
                        f"{rs['per_tick_core_h']:,.0f} core-h")
    cores = sum(p["cores"] for p in plans)
    if rs["max_cores"] and spent["active_cores"] + cores > rs["max_cores"]:
        problems.append(f"{rs['name']}'s waiting and running jobs would hold {spent['active_cores'] + cores} "
                        f"of max_cores {rs['max_cores']:g} cores")
    return problems


def gate_config_problems(project: Path, rs: dict | None) -> list[str]:
    """Inside an agent's run: auto/config.toml and the charter must be as they were when it started."""
    problems = []
    want = os.environ.get("HUB_AUTO_CONFIG_SHA", "")
    if want and file_sha(auto_dir() / "config.toml") != want:
        problems.append("auto/config.toml changed since this agent started; nothing goes until a person checks it")
    want = os.environ.get("HUB_AUTO_CHARTER_SHA", "")
    if want and rs is not None and file_sha(project / rs["charter"]) != want:
        problems.append(f"{rs['charter']} changed since this agent started; the charter is the person's")
    return problems


def last_weekly(rs: dict, at: datetime) -> datetime:
    weekday, hour, minute = rs["weekly_at"]
    day = at - timedelta(days=(at.weekday() - weekday) % 7)
    when = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return when if when <= at else when - timedelta(days=7)


def research_budget_text(config: dict, rs: dict, tick: str = "") -> str:
    spent = research_usage(config, rs, tick=tick)
    share = float(rs["autonomy"])
    days_left = max((rs["end_at"] - now()).total_seconds() / 86400, 0.0)
    return "\n".join([
        word("research_budget.autonomy", share=f"{share:g}", window_days=f"{config['budget']['window_days']:g}",
             week=f"{spent['week_auto']:,.0f}", week_cap=f"{share * rs['week_core_h']:,.0f}",
             term=f"{spent['term_auto']:,.0f}", term_cap=f"{share * rs['term_core_h']:,.0f}",
             left=f"{max(autonomous_left(rs, spent), 0):,.0f}"),
        word("research_budget.whole", week=f"{spent['week_all']:,.0f}", week_cap=f"{rs['week_core_h']:,.0f}",
             term=f"{spent['term_all']:,.0f}", term_cap=f"{rs['term_core_h']:,.0f}"),
        word("research_budget.per_run", per_run=f"{rs['per_run_core_h']:,.0f}", smoke=f"{rs['smoke_core_h']:g}",
             per_tick=word("research_budget.per_tick", per_tick=f"{rs['per_tick_core_h']:,.0f}", spent=f"{spent['tick']:,.0f}")
             if rs["per_tick_core_h"] else ""),
        word("research_budget.cores", partitions=", ".join(rs["partitions"]), active=spent["active_cores"],
             cap=f" / {rs['max_cores']:g}" if rs["max_cores"] else ""),
        word("research_budget.term", start=rs["start"], end=rs["end"], days_left=f"{days_left:.1f}"),
    ])
