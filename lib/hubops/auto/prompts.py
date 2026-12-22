"""The prompts of the agents (tick, research, review, directions, writer) from templates/auto_*.md."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from string import Template

from ..hubdir import TEMPLATES, hub_root
from .. import findings
from ..texts import file, table, word
from .base import AutoError, CREATOR, hm, now, parse_time
from .config import project_settings, site_settings
from .members import list_runs, manifest, tool_of
from .ledger import budget_text
from .research import brief_message, research_budget_text, research_phase, research_settings, research_state
from .triggers import DONE, latest_directions, latest_review


def submit_words(config: dict) -> dict:
    """The prompts' words for the site's submit tools: the one an agent must not send a simulation with
    (``submit_tool``), all of them (``submit_tools``), and how it sends an analysis job (``analysis_submit``)."""
    site = site_settings(config)
    tools = site["submit_tools"] or ["sbatch"]
    words = {"submit_tool": tools[0], "submit_tools": word("submit.joiner").join(tools),
             "analysis_submit": word("submit.analysis", tool=tools[0])}
    if site["scheduler"] == "pbs":
        groups = word("submit.pbs_groups_joiner").join(site["groups"]) or word("submit.pbs_no_groups")
        words["analysis_submit"] = word("submit.pbs_analysis", groups=groups,
                                        relay=word("submit.pbs_relay") if site["relay_submits"] else "")
    return words


def analysis_limit(config: dict) -> str:
    limits = config["analysis"]
    site = site_settings(config)
    per_socket = (word("submit.pbs_per_socket", cores_per_socket=site["cores_per_socket"])
                  if site["scheduler"] == "pbs" else "")
    return word("submit.analysis_limit", partitions="/".join(limits["partitions"]), max_cores=limits["max_cores"],
                per_socket=per_socket, max_hours=f"{limits['max_hours']:g}")


def build_prompt(config: dict, work: dict, tick: str) -> str:
    settings = project_settings(config, work["project"]) or {}
    accepted = "\n".join(
        word("tick.accepted", id=p["id"], kind=p.get("kind"), core_h=f"{float(p.get('core_h') or 0):,.0f}",
             title=p.get("title"), why=p.get("why"))
        for p in work["proposals"]
    ) or word("common.none")
    on, off = word("tick.on"), word("tick.off")
    hold = work.get("submit_hold", "")
    if hold:
        off = word("tick.hold", hold=hold)
    mapping = {
        "project": work["project"], "project_dir": work["dir"], "tick": tick,
        "today": now().strftime("%Y-%m-%d"), "hub_auto": f"{hub_root()}/hub auto",
        "analysis_limit": analysis_limit(config), **submit_words(config),
        "continue_state": on if settings.get("continue") and not hold else off,
        "derive_state": on if settings.get("derive") and not hold else off,
        "branch_state": on if settings.get("branch") and not hold else off,
        "hold_state": hold or word("common.none"),
        "derived_per_run": f"{config['budget']['derived_per_run']:,}",
        "window_days": f"{config['budget']['window_days']:g}", "budget": budget_text(config, work["project"]),
        "accepted": accepted, "quiet_hours": f"{config['auto']['quiet_hours']:g}",
        "worklist": json.dumps(work["runs"], ensure_ascii=False, indent=1),
    }
    if work.get("research") is not None:
        rs = research_settings(config, work["project"])
        mapping.update(research_mapping(config, rs, work, tick))
        tool = tool_of(Path(work["dir"]))
        mapping.update({k: word(f"tool.{tool}.{k}", tick=tick) for k in table(f"tool.{tool}")})
        text = tool_blocks((TEMPLATES / "auto_research.md").read_text(encoding="utf-8"), tool)
        return Template(answer_blocks(text, rs)).safe_substitute(mapping)
    return Template((TEMPLATES / "auto_tick.md").read_text(encoding="utf-8")).safe_substitute(mapping)


TOOL_BLOCK = re.compile(r"(?ms)^<!-- tool:(\w+) -->\n(.*?)^<!-- /tool -->\n")

def tool_blocks(text: str, tool: str) -> str:
    """Keep the ``<!-- tool:TOOL -->`` … ``<!-- /tool -->`` blocks of TOOL (without the markers), drop the others."""
    return TOOL_BLOCK.sub(lambda m: m.group(2) if m.group(1) == tool else "", text)


ANSWER_BLOCK = re.compile(r"(?ms)^<!-- answers:(\w+) -->\n(.*?)^<!-- /answers -->\n")
ANSWERS_BYTES = 60_000    # the list of answers a prompt carries (about 170 of them)


def answer_blocks(text: str, rs: dict) -> str:
    """Keep the ``<!-- answers:findings -->`` or ``<!-- answers:results -->`` blocks, by where [research.NAME] has
    the answers: ``./hub findings`` (``findings = true``) or ``research/RESULTS.md``."""
    kept = "findings" if rs["findings"] else "results"
    return ANSWER_BLOCK.sub(lambda m: m.group(2) if m.group(1) == kept else "", text)


def answers_mapping(rs: dict, project: Path) -> dict:
    """The answers in force, in the prompt itself: a reader without a shell cannot run ./hub findings."""
    if not rs["findings"]:
        return {}
    return {"hub_findings": f"{hub_root()}/hub findings",
            "answers": findings.answers(rs["name"], project.resolve(), ANSWERS_BYTES, word("answers.narrower"))
            or word("common.none_item")}


def people_text(work: dict) -> str:
    """People's runs and LOG entries for the research prompt: what is new, then their runs that still wait or run."""
    people = work["research"].get("people") or {}
    woke = any(t["kind"] == "people" for t in work["research"]["triggers"])
    lines, shown = [], set()
    for run in (people.get("new_runs") or [])[:15] if woke else []:
        shown.add(run["id"])
        lines.append(word("people.new_run", id=run["id"], status=run["status"], label=run["label"],
                          created=hm(run["created_at"]), by=run["created_by"] or "?",
                          why=run["why"][:200] or word("people.no_why")))
    for heading in (people.get("headings") or [])[:15] if woke else []:
        lines.append(word("people.new_heading", line=heading["line"], text=heading["text"]))
    waiting = [r for r in people.get("runs") or [] if r["id"] not in shown and r["status"] not in DONE]
    for run in waiting[:15]:
        lines.append(word("people.run", id=run["id"], status=run["status"], label=run["label"],
                          why=run["why"][:200] or word("people.no_why")))
    return "\n".join(lines) or word("common.none_item")


def research_mapping(config: dict, rs: dict, work: dict, tick: str) -> dict:
    """The research template's fields: why the agent woke, the research budget and the charter's numbers."""
    lines = []
    kinds = table("trigger")
    for trigger in work["research"]["triggers"]:
        lines.append(f"- {kinds.get(trigger['kind'], trigger['kind'])}: {trigger.get('why', '')}")
        if trigger["kind"] == "early":
            lines += [word("trigger_detail.early_run", id=r["id"], label=r["label"], job_id=r["job_id"],
                           started=hm(r["started_at"]),
                           progress=json.dumps(r["progress"], ensure_ascii=False) if r["progress"] else word("common.none"))
                      for r in trigger["runs"]]
        if trigger["kind"] == "inbox":
            lines += [f"  - {line[2:]}" for line in trigger.get("lines", [])]
        if trigger["kind"] == "answer":
            what = word("trigger_detail.answer_directions" if "/directions/" in trigger["path"]
                        else "trigger_detail.answer_review")
            lines.append(word("trigger_detail.answer_head", what=what, path=trigger["path"]))
            lines += [f"    - {line[2:][:160]}" for line in trigger.get("lines", [])]
        if trigger["kind"] == "final" and trigger.get("active"):
            lines.append(word("trigger_detail.final_active", runs=", ".join(trigger["active"])))
    state = research_state(rs["name"])
    phase = research_phase(rs, state)
    days_left = max((rs["end_at"] - now()).total_seconds() / 86400, 0.0)
    phase_note = word(f"phase.{phase if phase in ('wrapup', 'ending', 'ended') else 'running'}",
                      days_left=f"{days_left:.1f}", wrapup_days=f"{rs['wrapup_days']:g}",
                      final_answers=word("answers.final_findings" if rs["findings"] else "answers.final_results"))
    brief = Path(rs["paper"]) / "BRIEF.md" if rs["paper"] else None
    claim = brief_message(brief) if brief else ""
    paper_note = word("paper_note.none")
    if brief:
        paper_note = word("paper_note.linked", paper=rs["paper"],
                          claim=word("paper_note.claim", claim=claim[:300], brief=brief) if claim
                          else word("paper_note.no_brief"))
    fixed = "\n".join(f"  - `{k}` = {v!r}" for k, v in rs["fixed"].items()) or word("numbers.fixed_none")
    numbers = "\n".join([
        word("numbers.base_run", base_run=rs["base_run"] or word("numbers.base_unset")),
        word("numbers.fixed"), fixed, word("numbers.others"),
    ])
    week = now()
    return {
        "charter": rs["charter"], "base_run": rs["base_run"] or word("numbers.base_unset_short"),
        "triggers": "\n".join(lines) or word("common.none_item"),
        "research_budget": research_budget_text(config, rs, tick), "charter_numbers": numbers,
        "smoke_core_h": f"{rs['smoke_core_h']:g}", "weekly_path": f"research/weekly/{week:%G-W%V}.md",
        "phase_note": phase_note, "paper_note": paper_note, "people": people_text(work),
        **answers_mapping(rs, Path(work["dir"])),
    }


def review_head(tick: str, at: datetime, reader: str) -> str:
    """The heading above a reader's review (research/reviews/TICK-READER.md)."""
    return file("research/review_head.md", tick=tick, at=f"{at:%Y-%m-%d %H:%M}", reader=reader)


def directions_head(tick: str, at: datetime, reader: str) -> str:
    """The heading above a listener's directions (research/directions/TICK-READER.md)."""
    return file("research/directions_head.md", tick=tick, at=f"{at:%Y-%m-%d %H:%M}", reader=reader)


def review_runs_table(project: Path, runs: list[dict], base: str, limit: int = 60,
                      start: datetime | None = None) -> str:
    """hub-auto's runs, people's runs made since START and the base run, newest first as runo lists them."""
    rows = word("runs_table.head").splitlines()
    for run in runs:
        data = manifest(project, run.get("run_dir", ""))
        own = data.get("origin", {}).get("created_by") == CREATOR
        made = parse_time(run.get("created_at") or data.get("run", {}).get("created_at", ""))
        people = start is not None and made is not None and made >= start
        if not own and run.get("id") != base and not people:
            continue
        who = word("runs_table.by_auto" if own else "runs_table.by_base" if run.get("id") == base else "runs_table.by_people")
        res = run.get("resources") or {}
        size = (word("runs_table.size", processes=res.get("processes", "?"), cores=res.get("cores", "?"),
                     walltime=res.get("walltime") or run.get("walltime", ""))
                if "topic" not in run else word("runs_table.analysis", scope=run.get("scope", "")))  # obsops: an analysis job
        why = " ".join(str(data.get("run", {}).get("why", "") or "").split()).replace("|", "/")
        rows.append(f"| {run.get('id')} | {who} | {run.get('status', '')} | {run.get('run_dir', '')} | {size} | "
                    f"{run.get('parent_run') or '-'} | {why[:200]}{'…' if len(why) > 200 else ''} |")
        if len(rows) - 2 >= limit:
            break
    return "\n".join(rows) if len(rows) > 2 else word("common.not_yet")


def review_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict) -> str:
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    last = latest_review(project)
    lines = int(state.get("review_log_lines") or 0)
    try:
        runs = list_runs(project)
    except AutoError:
        runs = []
    mapping = {
        "project": name, "project_dir": str(project), "tick": tick, "today": now().strftime("%Y-%m-%d"),
        "charter": rs["charter"],
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else word("common.not_yet"),
        "last_review": f"`{last.relative_to(project)}`" if last else word("common.first_time"),
        "log_since": (word("review.log_since", at=hm(state.get("review_at")), line=lines + 1) if last and lines
                      else word("review.first")),
        "research_budget": research_budget_text(config, rs),
        "runs_table": review_runs_table(project, runs, rs["base_run"], start=rs["start_at"]),
        **answers_mapping(rs, project),
    }
    return Template(answer_blocks((TEMPLATES / "auto_review.md").read_text(encoding="utf-8"), rs)).safe_substitute(mapping)


def directions_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict) -> str:
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    last = latest_directions(project)
    try:
        runs = list_runs(project)
    except AutoError:
        runs = []
    mapping = {
        "project": name, "project_dir": str(project), "tick": tick, "today": now().strftime("%Y-%m-%d"),
        "charter": rs["charter"],
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else word("common.not_yet"),
        "last_directions": (word("directions.last", at=hm(state.get("directions_at")),
                                 files=word("common.joiner").join(f"`{p.relative_to(project)}`" for p in last))
                            if last else word("common.first_time")),
        "research_budget": research_budget_text(config, rs),
        "runs_table": review_runs_table(project, runs, rs["base_run"], start=rs["start_at"]),
        **answers_mapping(rs, project),
    }
    return Template(answer_blocks((TEMPLATES / "auto_directions.md").read_text(encoding="utf-8"), rs)).safe_substitute(mapping)


def paper_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict, final: bool) -> str:
    paper = Path(rs["paper"])
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    claim = brief_message(paper / "BRIEF.md")
    if final:
        turn = word("writer.final")
    elif claim:
        turn = word("writer.update", by=hm(state.get("paper_at")) if state.get("paper_at") else word("writer.by_unknown"))
    else:
        turn = word("writer.first")
    mapping = {
        "project": name, "project_dir": str(project), "paper_dir": str(paper), "tick": tick,
        "today": now().strftime("%Y-%m-%d"), "charter": rs["charter"], "turn": turn,
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else word("common.not_yet"),
        "research_budget": research_budget_text(config, rs),
        "phase": research_phase(rs, state),
        **answers_mapping(rs, project),
    }
    return Template(answer_blocks((TEMPLATES / "auto_paper.md").read_text(encoding="utf-8"), rs)).safe_substitute(mapping)
