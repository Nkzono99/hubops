"""One tick: sync the enabled projects, list the work, run the agents and record what they did."""
from __future__ import annotations

import os
import subprocess
import time
from collections import Counter
from pathlib import Path

from ..projects import type_of_tool
from .base import AutoError, HOST, auto_dir, now, stamp, try_lock, unlock, write_json
from .config import enabled
from .members import list_runs, member_cmd, members, tool_of
from .ledger import allocation, ledger, ledger_add
from .claims import claim, held, release
from .control import control, set_control
from .proposals import settle_proposals
from .research import file_sha, research_or_note
from .triggers import after_research_agent, protected_paths, restore_changed, snapshot
from .agents import run_role
from .worklist import cancel_duplicates, reconcile, worklist
from .prompts import build_prompt
from .records import (
    append_report, commit_agent_changes, commit_hub_records, git_changes, print_worklist, prune_ticks, tick_report)
from .roles import run_directions, run_review, run_writer


def run_tick(config: dict, *, dry_run: bool = False, only: str = "", agents: bool = True, sync: bool = True,
             should_stop=None, beat=None, respect_control: bool = False, say=print) -> dict:
    handle = None
    for _ in range(6):  # ./hub auto status holds the lock for an instant to see whether a tick runs
        handle = try_lock("tick.lock")
        if handle is not None:
            break
        time.sleep(0.5)
    if handle is None:
        say("another tick is running (auto/tick.lock); nothing done")
        return {"result": "busy"}
    try:
        return _tick(config, dry_run, only, agents, sync, should_stop or (lambda: ""),
                     beat or (lambda **_: None), respect_control, say)
    finally:
        unlock(handle)


def _tick(config, dry_run, only, agents, sync, should_stop, beat, respect_control, say) -> dict:
    started = now()
    tick = f"T{started:%Y%m%d-%H%M%S}"
    tick_dir = auto_dir() / "ticks" / tick
    if not dry_run:
        loop_beat = beat

        def beat(**fields) -> None:  # noqa: F811  (also shows a tick run by hand in ./hub auto status)
            write_json(auto_dir() / "current_tick.json", {"tick": tick, "host": HOST, "pid": os.getpid(),
                                                    "started": stamp(started), "at": stamp(), **fields})
            loop_beat(**fields)

        try:
            return _tick_body(config, dry_run, only, agents, sync, should_stop, beat, respect_control, say,
                              started, tick, tick_dir)
        finally:
            (auto_dir() / "current_tick.json").unlink(missing_ok=True)
    return _tick_body(config, dry_run, only, agents, sync, should_stop, beat, respect_control, say,
                      started, tick, tick_dir)


def _tick_body(config, dry_run, only, agents, sync, should_stop, beat, respect_control, say,
               started, tick, tick_dir) -> dict:
    names = enabled(config)
    if only:
        if only not in names:
            raise AutoError(f"{only} is not enabled (./hub auto enable {only})")
        names = [only]
    found = members()
    events = ledger()
    notes: list[str] = []
    works: list[dict] = []
    on_hold: list[str] = []
    synced, sync_failed = 0, 0
    for name in names:
        path = found.get(name)
        if path is None:
            notes.append(f"{name}: not a member project; skipped")
            continue
        if held(name):
            on_hold.append(name)  # in the tick's summary line; not a note that makes a report every tick
            continue
        beat(state="sync", project=name, tick=tick)
        tool = tool_of(path)
        research, bad = research_or_note(config, name)
        if bad:
            notes.append(f"{name}: {bad}; skipped until the table is fixed")
            continue
        if not type_of_tool(tool).safety_net and research is None:
            notes.append(f"{name}: an {type_of_tool(tool).name} project; hub auto works on it in research mode only; "
                         "skipped")
            continue
        if sync:
            try:
                res = member_cmd(path, "sync", timeout=900)
                if res.returncode != 0:
                    sync_failed += 1
                    notes.append(f"{name}: {tool} sync failed (exit {res.returncode}): {res.stderr.strip()[-200:]}")
                else:
                    synced += 1
            except (OSError, subprocess.TimeoutExpired) as exc:
                sync_failed += 1
                notes.append(f"{name}: {tool} sync: {exc}")
        try:
            runs = list_runs(path)
        except AutoError as exc:
            notes.append(f"{name}: {exc}")
            continue
        if not dry_run:
            notes += reconcile(name, runs, events)
            notes += cancel_duplicates(config, name, path, runs, events)
            notes += settle_proposals(name, runs, tick)
        works.append(worklist(config, name, path, runs, ledger() if not dry_run else events, tick, research=research))
    summary = {
        "projects": len(names), "synced": synced, "sync_failed": sync_failed, "held": on_hold,
        "runs": sum(len(w["runs"]) for w in works),
        "left": dict(Counter(s.get("kind", "other") for w in works for s in w["skipped"])),
        "stalled": sum(len(w["stalled"]) for w in works),
    }
    if dry_run:
        for name in on_hold:
            print(f"-- {held(name)}")
        print_worklist(config, works, notes)
        return {"result": "dry-run", "tick": tick, "works": works, "summary": summary}
    busy = [w for w in works if w["runs"] or w["proposals"] or (w.get("research") or {}).get("triggers")]
    if busy or notes or any(w["skipped"] for w in works):
        tick_dir.mkdir(parents=True, exist_ok=True)
        write_json(tick_dir / "worklist.json", {"tick": tick, "host": HOST, "notes": notes, "held": on_hold,
                                                "works": works})
    if busy:
        allocation(fresh=True)
    results: list[dict] = []
    stop_reason = ""
    try:
        for work in busy:
            want = control()["want"]
            stop_reason = should_stop() or (f"hub auto is {want}" if respect_control and want != "run" else "")
            if stop_reason:
                break
            name, path = work["project"], Path(work["dir"])
            ids = [r["id"] for r in work["runs"]]
            for rid in ids:
                claim(name, rid, tick, float(config["auto"]["claim_hours"]), "hub auto tick")
            ledger_add(event="work", tick=tick, project=name, runs=ids,
                       proposals=[p["id"] for p in work["proposals"]])
            result: dict = {"project": name, "runs": ids}
            if agents:
                before = git_changes(path)
                guarded = protected_paths(config, name, path)
                saved = snapshot(guarded)
                shas = {"HUB_AUTO_CONFIG_SHA": file_sha(guarded[0]), "HUB_AUTO_CHARTER_SHA": file_sha(guarded[1])} \
                    if guarded else {}
            research_work = work.get("research") or {}
            paper_due = next((t for t in research_work.get("triggers", []) if t["kind"] == "paper"), None)
            if paper_due:  # the writer's turn comes after the research agent; it is no reason to wake that agent
                research_work["triggers"] = [t for t in research_work["triggers"] if t["kind"] != "paper"]
            if agents and any(t["kind"] == "review" for t in (work.get("research") or {}).get("triggers", [])):
                reviewed = run_review(config, work, tick, tick_dir, should_stop, beat, say)
                if reviewed["stopped"]:
                    stop_reason = reviewed["reason"]
                    break
            if agents and any(t["kind"] == "directions" for t in (work.get("research") or {}).get("triggers", [])):
                asked = run_directions(config, work, tick, tick_dir, should_stop, beat, say)
                if asked["reason"]:
                    stop_reason = asked["reason"]
                    break
            prompt = build_prompt(config, work, tick)
            (tick_dir / f"{name}.prompt.md").write_text(prompt, encoding="utf-8")
            if agents:
                why = ", ".join(t["kind"] for t in (work.get("research") or {}).get("triggers", []))
                if ids or work["proposals"] or why:
                    say(f"agent in {name} for {len(ids)} runs" + (f" (research: {why})" if why else ""))
                    beat(state="agent", project=name, tick=tick)
                    mine = len([e for e in ledger() if e.get("tick") == tick and e.get("project") == name])

                    def left_behind(path=path, name=name, mine=mine) -> str:
                        """What a failed agent left, which keeps the next agent of the role from starting over."""
                        if git_changes(path) != before:
                            return "files in the project"
                        now_mine = [e for e in ledger() if e.get("tick") == tick and e.get("project") == name]
                        return "the ledger" if len(now_mine) > mine else ""

                    try:
                        result.update(run_role(config, "experiment", name, path, tick, tick_dir, prompt, should_stop,
                                               beat, say, effect=left_behind, extra_env=shas))
                    except AutoError as exc:   # [roles] or [agents] cannot be used: no agent, a failed tick
                        result.update(exit=2, reason="", minutes=0, last=f"- {exc}", agent="")
                        say(f"agent in {name}: {exc}")
                    say(f"agent in {name} ended: exit {result['exit']} {result['reason']} ({result['minutes']} min)"
                        + (f" [{result['agent']}]" if result.get("agent") not in ("", None, "codex") else ""))
                    ledger_add(event="agent", tick=tick, project=name, runs=len(ids), exit=result["exit"],
                               reason=result["reason"], minutes=result["minutes"],
                               **({"research": why} if why else {}),
                               **({"agent": result["agent"]} if result.get("agent") not in ("", None, "codex") else {}))
                    if work.get("research") is not None:
                        after_research_agent(name, path, dict(work, tick=tick), float(result["minutes"] or 0), started)
                else:  # only a review, the directions or the writer were due: nothing for the research agent
                    result.update(exit=0, reason="", minutes=0,
                                  last="- 研究の agent は起こさない（点検・見どころに答える項目が無い、または書く役だけの回）")
                result["protected"] = restore_changed(saved, tick_dir, name)
                if result["protected"]:
                    reason = f"an agent changed a protected file in {name} ({tick}); see ./hub auto report"
                    set_control(want="paused", now=False, reason=reason)
                    ledger_add(event="protected", tick=tick, project=name, changes=result["protected"])
                    say(f"paused: {reason}")
                result["commit"] = commit_agent_changes(path, tick, before,
                                                        push=bool(config["auto"].get("push_after_commit")))
                if result["commit"]:
                    say(f"{name}: {result['commit']}")
                if paper_due and not (result.get("reason") and result["reason"] != "timeout"):
                    result["paper"] = run_writer(config, work, tick, tick_dir, paper_due, should_stop, beat, say)
                    if result["paper"]["stopped"]:
                        result["reason"] = result["paper"]["reason"]
            else:
                result.update(exit=None, reason="no agent (--no-agent)", minutes=0, last="")
            release(name, holder=tick)
            result["events"] = [e for e in ledger() if e.get("tick") == tick and e.get("project") == name
                                and e.get("event") not in ("work", "planned")]
            results.append(result)
            if result.get("reason") and result["reason"] != "timeout":
                stop_reason = result["reason"]
                break
    finally:
        for work in busy:
            release(work["project"], holder=tick)
    ended = now()
    stopped = ("pause --now", "stop --now", "signal")  # stopped on request: not a failure of the agent
    failures = sum(1 for r in results if r.get("reason") == "timeout"
                   or (r.get("exit") not in (0, None) and r.get("reason") not in stopped))
    last = {"tick": tick, "host": HOST, "started": stamp(started), "ended": stamp(ended),
            "result": "interrupted" if stop_reason else "ok", "agents": len(results), "failures": failures,
            "summary": summary}
    if busy or notes:
        report = tick_report(tick, started, ended, works, notes, results, stop_reason)
        (tick_dir / "report.md").write_text(report, encoding="utf-8")
        last["report"] = str(append_report(started, report))
    write_json(auto_dir() / "last_tick.json", last)
    ledger_add(event="tick", tick=tick, host=HOST, started=stamp(started), ended=stamp(ended),
               result=last["result"], agents=len(results), failures=failures, **summary)
    prune_ticks(config)
    committed = commit_hub_records(config, tick)
    if committed:
        say(f"hub: {committed}")
    return last


def describe_summary(summary: dict) -> str:
    """One line on what a tick found: synced projects, holds, runs for the agents and the runs left."""
    if not summary:
        return ""
    parts = [f"synced {summary.get('synced', 0)}/{summary.get('projects', 0) - len(summary.get('held', []))}"
             + (f" ({summary['sync_failed']} failed)" if summary.get("sync_failed") else "")]
    if summary.get("held"):
        parts.append("held: " + ", ".join(summary["held"]))
    left = summary.get("left") or {}
    text = f"{summary.get('runs', 0)} runs for agents"
    if left:
        text += " (left: " + ", ".join(f"{k} {v}" for k, v in sorted(left.items(), key=lambda kv: -kv[1])) + ")"
    parts.append(text)
    if summary.get("stalled"):
        parts.append(f"{summary['stalled']} stalled")
    return "; ".join(parts)
