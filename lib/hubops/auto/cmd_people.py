"""The commands for people: status, start, pause, resume, stop, enable, hold, claim, approve, ..."""
from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from .. import status as hubstatus
from ..hubdir import hub_root
from ..projects import member_type, shelved_projects
from ..sections import MEMBER_NOTE_MARK, member_note, note_insert_at, block as section_block
from .base import (
    AutoError, CREATOR, HOST, Locked, POLL, auto_dir, hm, now, parse_time, read_json, stamp, tmux_session,
    write_json)
from .config import enabled, ensure_config, load_config, project_settings, set_project_table, site_settings
from .members import clean_env, list_runs, manifest, member, members, runo, split_target
from .ledger import allocation, ledger, ledger_add, usage
from .claims import (
    claim, claims, deferred, describe_claim, finish_time, held, holds, is_tick, release, session_hint, tick_time)
from .control import control, describe_loop, loop_alive, loop_state, running_tick, set_control, stopper
from .proposals import proposal, proposals, run_states, runs_line, save_proposal, went_ahead
from .research import research_or_note
from .triggers import research_line
from .gate import run_resources, submit_plans
from .records import describe_event
from .tick import run_tick
from .loop import loop, start_loop
from .digest import digest_clock, digest_line, run_digest
from .cmd_research import add_research_note, reader_lines, research_usage_lines


def cmd_digest(args) -> int:
    config = load_config()
    digest_clock(config)
    to = args.to or str(config["digest"].get("to") or "")
    if not args.no_send and not to:
        raise AutoError('no address: set [digest] to = "..." in auto/config.toml, or give --to, or use --no-send')
    result = run_digest(config, stopper({}), lambda **_: None, print, send=not args.no_send, to=to)
    return 0 if not result["problem"] else 1


# ---------------------------------------------------------------- commands for people

def cmd_status(_args) -> int:
    if not auto_dir().exists():
        print("hub auto is not set up here; choose a project with ./hub auto enable NAME")
        return 0
    config = load_config()
    print(describe_loop())
    wanted = control()
    print(f"  control: {wanted['want']}{' (now)' if wanted.get('now') else ''}"
          f"{' + kick' if wanted.get('kick') else ''} since {hm(wanted.get('at'))} by {wanted.get('by', '-')}"
          + (f" — {wanted['reason']}" if wanted.get("reason") else ""))
    last = read_json(auto_dir() / "last_tick.json", {})
    if last:
        print(f"  last tick: {last.get('tick')} {hm(last.get('started'))}–{hm(last.get('ended'))[6:]} on "
              f"{last.get('host')}: {last.get('result')}, {last.get('agents', 0)} agents, {last.get('failures', 0)} failed")
    names = enabled(config)
    print("  projects: " + (", ".join(
        f"{n} ({', '.join(k for k in ('analyze', 'continue', 'derive', 'branch') if project_settings(config, n)[k]) or 'sync only'}"
        f"{', research' if (config['projects'][n] or {}).get('mode') == 'research' else ''})"
        for n in names) or "none (./hub auto enable NAME)"))
    for name in names:
        line = research_line(config, name)
        if line:
            print(line)
    for line in reader_lines(config, brief=True):
        print(line)
    if digest_line(config):
        print(digest_line(config))
    spent = usage(config)
    budget = config["budget"]
    print(f"budget, last {budget['window_days']:g} days (core-h): total {spent['total']:,.0f}/{budget['total']:,}, "
          f"derived {spent['derived']:,.0f}/{budget['derived_total']:,}, "
          + ", ".join(f"{p} {spent['partition'].get(p, 0):,.0f}/{c:,}" for p, c in budget["partition"].items())
          + f"; cores now {spent['active_cores']}/{budget['max_cores']}"
          + (f"; approved by you {spent['approved']:,.0f}" if spent["approved"] else ""))
    left = allocation(fresh=False)
    if left:
        asked = site_settings(config)["allocation"]
        print(f"  {asked[0] if asked else 'allocation'} ({hm(left['at'])}): {left['remaining']:,.0f} of "
              f"{left['allocated']:,.0f} days left "
              f"({left['remaining'] / left['allocated']:.0%}; auto stops below {budget['floor_fraction']:.0%})")
    for event in spent["active"]:
        print(f"  running: {event['project']}/{event['run']} {event.get('kind')} job {event.get('job_id')} "
              f"{event.get('cores')} cores × {float(event.get('walltime_h') or 0):g} h")
    for item in claims():
        print(f"claim: {describe_claim(item)}")
    for key, item in holds().items():
        scope = " (submits only)" if item.get("scope") == "submits" else ""
        print(f"hold{scope}: {key} since {hm(item.get('at'))}: {item.get('why') or '-'}")
    events = ledger()
    for name in sorted({e.get("project", "") for e in events if e.get("event") == "defer"}):
        for rid, event in deferred(events, name).items():
            print(f"question: {name}/{rid} ({event.get('tick')}): {event.get('why')}")
    shown = [p for p in proposals() if p.get("status") in ("open", "accepted")]
    states = run_states(shown)
    for item in shown:
        print(f"proposal #{item['id']} [{item['status']}] {item['project']} {item.get('kind')} "
              f"~{float(item.get('core_h') or 0):,.0f} core-h: {item.get('title')}")
        line = runs_line(item, states)
        if line:
            print(f"  {line}")
    return 0


def summary_lines() -> list[str]:
    """A few lines for ./hub status."""
    if not (auto_dir() / "config.toml").exists():
        return []
    config = load_config()
    spent = usage(config)
    lines = [describe_loop().replace("loop:", "hub auto:", 1)]
    aside = sorted(n for n in shelved_projects(hub_root()) if isinstance(config["projects"].get(n), dict))
    lines.append(f"  week: {spent['total']:,.0f}/{config['budget']['total']:,} core-h, "
                 f"cores now {spent['active_cores']}/{config['budget']['max_cores']}; "
                 f"projects: {', '.join(enabled(config)) or 'none'}"
                 + (f" (set aside, skipped: {', '.join(aside)})" if aside else ""))
    for name in enabled(config):
        line = research_line(config, name)
        if line:
            lines.append("  " + line)
    for item in claims():
        lines.append(f"  claimed (leave alone): {describe_claim(item)}")
    events = ledger()
    questions = sum(len(deferred(events, n)) for n in {e.get("project", "") for e in events})
    waiting = [p for p in proposals() if p.get("status") == "open"]
    states = run_states(waiting)
    ahead = [p for p in waiting if p.get("runs") and went_ahead(p, states) == p["runs"]]   # every run went ahead
    waiting = [p for p in waiting if p not in ahead]
    if questions or waiting or ahead:
        lines.append(f"  waiting for you: {questions} questions, {len(waiting)} proposals (./hub auto status)"
                     + (f"; {len(ahead)} more whose runs went ahead without them close at the next tick" if ahead else ""))
    return lines


def cmd_start(args) -> int:
    ensure_config()
    set_control(want="run", now=False, kick=False)
    state, beat = loop_state()
    if state != "stopped":
        print(f"the loop is already {state} on {beat.get('host')} (pid {beat.get('pid')}); control set to run")
        return 0
    if args.foreground:
        return loop()
    print(start_loop())
    if not enabled(load_config()):
        print("no project is enabled yet: ./hub auto enable NAME")
    return 0


def pause_settled() -> tuple[bool, str]:
    """Whether a pause has taken hold: no tick runs and the loop, if one is alive, says it is paused.

    The second value says what is still going on (empty when settled). A hung loop counts as settled
    only once its tick lock is free: nothing can start an agent then.
    """
    tick = running_tick()
    if tick:
        return False, tick
    state, beat = loop_state()
    if state == "running" and beat.get("state") != "paused":
        return False, f"the loop on {beat.get('host', '?')} has not answered yet ({beat.get('state', '?')})"
    return True, ""


def wait_for_pause(say=print, poll: float | None = None) -> None:
    """Block until the pause has taken hold (./hub auto pause --wait); say what it waits for when that changes."""
    step = min(POLL, 5.0) if poll is None else poll
    last = None
    while True:
        settled, doing = pause_settled()
        if settled:
            return
        if doing != last:
            say(f"waiting: {doing}")
            last = doing
        time.sleep(step)


def cmd_pause(args) -> int:
    set_control(want="paused", now=args.now)
    state, beat = loop_state()
    if state == "stopped":
        print("paused (no loop is running)")
    elif beat.get("state") == "agent" and not args.now:
        print(f"paused: the agent in {beat.get('project')} finishes first, then the loop waits "
              "(./hub auto pause --now stops it too)")
    else:
        print(f"paused: the loop on {beat.get('host')} waits within {POLL:g} s"
              + (", stopping the running agent" if args.now and beat.get("state") == "agent" else ""))
    if args.wait:
        sys.stdout.flush()  # the lines above reach a pipe or a log before the wait starts
        try:
            wait_for_pause(say=lambda text: print(text, flush=True))
        except KeyboardInterrupt:
            print("\nstopped waiting; auto stays paused, an agent may still be running (./hub auto status)")
            return 130
        print("settled: no tick or agent is running; the charter and auto/config.toml can be edited now "
              "(./hub auto resume to go on)")
    return 0


def cmd_resume(_args) -> int:
    set_control(want="run", now=False)
    state, beat = loop_state()
    if state == "running":
        print(f"resumed: the loop on {beat.get('host')} goes on")
    elif state == "hung":
        print(describe_loop())
        return 1
    else:
        print(start_loop())
    return 0


def cmd_stop(args) -> int:
    set_control(want="stopped", now=args.now)
    state, beat = loop_state()
    if state == "stopped":
        print("no loop is running; control set to stopped")
        return 0
    if args.force:
        if beat.get("host") != HOST:
            print(f"the loop runs on {beat.get('host')}; from there: ./hub auto stop --force "
                  f"(e.g. ssh {beat.get('host')} 'cd {hub_root()} && ./hub auto stop --force')")
            return 1
        # TERM first; a loop that does not react (hung, or stopped with SIGSTOP) gets KILL after 15 s.
        for sig in (signal.SIGTERM, signal.SIGKILL):
            targets = [(os.kill, beat.get("pid"))]
            if beat.get("state") == "agent":
                targets.append((os.killpg, beat.get("agent_pid")))  # the agent has its own process group
            for kill, pid in targets:
                try:
                    kill(int(pid), sig)
                except (ProcessLookupError, PermissionError, TypeError, ValueError):
                    pass
            for _ in range(30):
                if not loop_alive():
                    break
                time.sleep(0.5)
            if not loop_alive():
                break
        subprocess.run(["tmux", "kill-session", "-t", f"={tmux_session()}"], capture_output=True)
        print(f"{'stopped' if not loop_alive() else '!! could not stop'} the loop (pid {beat.get('pid')}) on {HOST}")
        return 0 if not loop_alive() else 1
    if beat.get("state") == "agent" and not args.now:
        print(f"stopping after the agent in {beat.get('project')} finishes (--now stops it too)")
    else:
        print(f"the loop on {beat.get('host')} stops within {POLL:g} s")
    return 0


def cmd_kick(_args) -> int:
    if control()["want"] != "run":
        print(f"hub auto is {control()['want']}; ./hub auto resume first")
        return 1
    set_control(kick=True)
    state, _ = loop_state()
    print("the loop runs a tick within a few seconds" if state == "running"
          else "no loop is running; ./hub auto tick runs one in this terminal")
    return 0


def cmd_tick(args) -> int:
    ensure_config()
    config = load_config()
    if not enabled(config):
        print("no project is enabled: ./hub auto enable NAME")
        return 1
    result = run_tick(config, dry_run=args.dry_run, only=args.project or "", agents=not args.no_agent,
                      sync=not args.no_sync, should_stop=stopper({}))
    if args.dry_run or result.get("result") == "busy":
        return 0
    print(f"tick {result.get('tick')}: {result.get('result')}, {result.get('agents', 0)} agents, "
          f"{result.get('failures', 0)} failed" + (f"; report in {result['report']}" if result.get("report") else
                                                   "; nothing to do"))
    return 0


def add_member_note(path: Path, tool: str = "runo") -> bool:
    """Put the hub auto note into the member's ``## runops hub`` section, or bring an older one up to date."""
    agents = path / "AGENTS.md"
    text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
    note = member_note(tool, hub_root())
    lines = text.splitlines()
    # Look for the note itself: the hub section mentions hub auto in other rules too.
    first = next((i for i, line in enumerate(lines) if line.startswith(MEMBER_NOTE_MARK)), None)
    if first is not None:
        last = first + 1
        while last < len(lines) and lines[last].startswith("  ") and lines[last].strip():
            last += 1
        if lines[first:last] == note.splitlines():
            return False
        lines[first:last] = note.splitlines()
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True
    at = note_insert_at(lines)  # inside the hub:begin/end marks, or at the end of an older section
    if at is not None:
        lines[at:at] = note.splitlines()
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:  # no hub section yet: the whole of it, marks and the hub's copy included
        lines = (lines + [""] if text.strip() else []) + section_block(hub_root(), path, ["member"])
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def cmd_enable(args) -> int:
    path = member(args.name)
    kind = member_type(path)
    if kind is None:
        raise AutoError(f"{args.name} is neither a runops nor an obsops project")
    tool = kind.tool
    table = {"analyze": not args.no_analyze, "continue": not args.no_continue, "derive": not args.no_derive}
    mode = (load_config()["projects"].get(args.name) or {}).get("mode")
    if not kind.safety_net:
        # An obsops project has analysis jobs only: no runs to continue or derive, and no safety net
        # (the tick prompt is written for runops). Its research agent runs `obso run ... --slurm`.
        if mode != "research":
            raise AutoError(f"{args.name} is an {kind.name} project: hub auto works on it in research mode only. Write "
                            f"[projects.{args.name}] mode = \"research\" and a [research.{args.name}] table in "
                            f"{auto_dir() / 'config.toml'} first (./hub auto research init {args.name} makes the charter)")
        table = {"analyze": True, "continue": False, "derive": False}
    if mode:
        table = {"mode": mode, **table}  # enable again keeps a research project in research mode
    table["branch"] = not args.no_branch and (table["continue"] or table["derive"])
    if args.total:
        table["total"] = args.total
    set_project_table(args.name, table)
    print(f"enabled {args.name}: " + ", ".join(f"{k}={'on' if v else 'off'}" if isinstance(v, bool) else f"{k}={v}"
                                               for k, v in table.items()))
    if add_member_note(path, tool):
        print(f"added the hub auto note to {path / 'AGENTS.md'} (## runops hub)")
    if mode == "research" and add_research_note(path, args.name):
        print(f"brought the research-mode note of {path / 'AGENTS.md'} up to date")
    return 0


def cmd_disable(args) -> int:
    set_project_table(args.name, None)
    print(f"disabled {args.name}; its runs, claims and ledger entries stay as they are")
    return 0


def cmd_hold(args, on: bool) -> int:
    project, run = split_target(args.target)
    member(project)
    key = f"{project}/{run}" if run else project
    by = f"{os.environ.get('USER', '?')}@{HOST}"
    if on and not args.why.strip():
        raise AutoError("hold needs --why TEXT: the reason is what the next person and the tick's agent read")
    with Locked("holds.lock"):
        found = holds()
        if on:
            found[key] = {"at": stamp(), "why": args.why, "by": by,
                          **({"scope": "submits"} if args.submits_only else {})}
        elif found.pop(key, None) is None:
            print(f"{key} was not on hold")
            return 1
        write_json(auto_dir() / "holds.json", found)
    ledger_add(event="hold" if on else "unhold", project=project, run=run, by=by,
               **({"why": args.why, "scope": "submits" if args.submits_only else "all"} if on else {}))
    what = "holding the submissions of" if on and args.submits_only else "holding" if on else "released hold on"
    print(f"{what} {key}")
    return 0


def cmd_claim(args) -> int:
    project, run = split_target(args.target)
    if not run:
        raise AutoError("claim takes PROJECT/RUN")
    if not args.why.strip():
        raise AutoError("claim needs --why TEXT (what you will do with the run in this session). If auto could "
                        "misread its output, write the analysis steps in its why or a runo note instead")
    member(project)
    config = load_config()
    session = session_hint()
    if args.session:
        session = {**session, "name": args.session}
    holder = f"{os.environ.get('USER', '?')}@{HOST}"
    hours = args.hours if args.hours is not None else float(config["auto"]["claim_after_end_hours"])
    data = claim(project, run, holder, hours, args.why, after_end=True,
                 max_days=float(config["auto"]["claim_max_days"]), session=session)
    ledger_add(event="claim", project=project, run=run, holder=holder, why=args.why, after_end_hours=hours,
               until=data["until"], session=session)
    print(f"claimed {describe_claim(data)}")
    return 0


def cmd_release(args) -> int:
    if args.all:
        count = release()
        print(f"released {count} claims")
        return 0
    if not args.target:
        raise AutoError("release takes PROJECT/RUN, PROJECT or --all")
    project, run = split_target(args.target)
    count = release(project, run)
    ledger_add(event="release", project=project, run=run, by=f"{os.environ.get('USER', '?')}@{HOST}")
    print(f"released {count} claims on {project}{'/' + run if run else ''}; auto may take it up again")
    return 0


def cmd_proposals(args) -> int:
    shown = [p for p in proposals() if args.all or p.get("status") in ("open", "accepted")]
    states = run_states([p for p in shown if p.get("status") in ("open", "accepted")])
    for item in shown:
        print(f"#{item['id']} [{item.get('status')}] {item.get('project')} {item.get('kind')} "
              f"~{float(item.get('core_h') or 0):,.0f} core-h ({hm(item.get('at'))}, {item.get('tick', '-')})")
        print(f"   {item.get('title')}")
        print(f"   {item.get('why')}")
        if item.get("status") in ("open", "accepted") and item.get("runs"):
            print(f"   {runs_line(item, states)}")
        elif item.get("runs"):
            print(f"   runs: {', '.join(item['runs'])}")
        if item.get("supersedes"):
            print(f"   supersedes {', '.join('#' + str(n) for n in item['supersedes'])}")
        if item.get("status") == "superseded":
            print(f"   closed {hm(item.get('decided_at'))} by {item.get('closed_by', '-')}: {item.get('closed_why', '')}")
    if not shown:
        print("no proposals waiting" if not args.all else "no proposals")
    return 0


def confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        raise AutoError(f"{question} — answer with --yes (no terminal to ask in)")
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def cmd_approve(args) -> int:
    item = proposal(args.number)
    if item.get("status") != "open":
        raise AutoError(f"proposal #{args.number} is {item.get('status')}")
    path = member(item["project"])
    item["decided_at"] = stamp()
    if not item.get("runs"):
        item["status"] = "accepted"
        save_proposal(item)
        print(f"accepted #{args.number}: no runs are attached, so the next tick in {item['project']} creates them "
              f"and submits up to 1.2 × {float(item.get('core_h') or 0):,.0f} core-h")
        return 0
    by_id = {r["id"]: r for r in list_runs(path)}
    ahead = {rid: by_id[rid].get("status") if rid in by_id else "gone" for rid in item["runs"]
             if by_id.get(rid, {}).get("status") != "created"}
    if ahead:
        rest = [rid for rid in item["runs"] if rid not in ahead]
        raise AutoError(f"{', '.join(f'{rid} is {state}' for rid, state in ahead.items())}: submitted or deleted outside "
                        f"proposal #{args.number}, so nothing was submitted. Close the proposal with "
                        f"./hub auto reject {args.number} --keep-runs"
                        + (f", then submit {', '.join(rest)} with runo submit if still wanted" if rest else ""))
    site = site_settings(load_config())
    plans, problems = [], []
    for rid in item["runs"]:
        run = by_id[rid]
        job = manifest(path, run.get("run_dir", "")).get("job", {})
        resources, bad = run_resources(site, path, run.get("run_dir", ""), job)
        problems += [f"{rid}: {p}" for p in bad]
        print(f"  {rid} {run.get('label', '')}: {resources['partition']} {resources['cores']} cores × "
              f"{resources['walltime_h']:g} h = {resources['reserved_core_h']:,.0f} core-h")
        plans.append({"project": item["project"], "run": rid, "run_dir": run.get("run_dir", ""), "kind": "approved",
                      "partition": resources["partition"], "cores": resources["cores"],
                      "walltime_h": round(resources["walltime_h"], 3),
                      "reserved_core_h": round(resources["reserved_core_h"], 1), "parent": run.get("parent_run", "")})
    if problems:
        raise AutoError("nothing submitted:\n  - " + "\n  - ".join(problems))
    total = sum(plan["reserved_core_h"] for plan in plans)
    if not confirm(f"submit {len(item['runs'])} runs of #{args.number} ({total:,.0f} core-h)?", args.yes):
        print("nothing submitted")
        return 1
    events = submit_plans(item["project"], path, plans, tick="approve", basis=f"proposal #{args.number} approved",
                          number=args.number)
    item["status"] = "approved"
    item["jobs"] = {e["run"]: e.get("job_id", "") for e in events}
    save_proposal(item)
    for event in events:
        print(f"  {describe_event(event)}")
    return 0 if all(e.get("event") == "submit" for e in events) else 1


def cmd_reject(args) -> int:
    item = proposal(args.number)
    if item.get("status") not in ("open", "accepted"):
        raise AutoError(f"proposal #{args.number} is {item.get('status')}")
    item.update(status="rejected", decided_at=stamp())
    save_proposal(item)
    print(f"rejected #{args.number}")
    if item.get("runs") and not args.keep_runs:
        path = member(item["project"])
        by_id = {r["id"]: r for r in list_runs(path)}
        doomed = [rid for rid in item["runs"] if by_id.get(rid, {}).get("status") == "created"
                  and manifest(path, by_id[rid].get("run_dir", "")).get("origin", {}).get("created_by") == CREATOR]
        if doomed:
            res = runo(path, "delete", *doomed, "-y")
            print(f"deleted the created runs {', '.join(doomed)}" if res.returncode == 0
                  else f"!! runo delete failed: {res.stderr.strip()[-300:]}")
    return 0


def cmd_cancel(args) -> int:
    config = load_config()
    active = usage(config)["active"]
    if not active:
        print("no simulation auto submitted is waiting or running")
        return 0
    for event in active:
        print(f"  {event['project']}/{event['run']} {event.get('kind')} job {event.get('job_id')}")
    if not confirm(f"cancel these {len(active)} runs?", args.yes):
        return 1
    found = members()
    for event in active:
        res = runo(found[event["project"]], "cancel", event["run"], "--why", "hub auto cancel (by the person)", "-y",
                   env=clean_env())
        ledger_add(event="cancel", project=event["project"], run=event["run"], why="./hub auto cancel",
                   ok=res.returncode == 0)
        print(f"  {'cancelled' if res.returncode == 0 else '!! failed to cancel'} {event['project']}/{event['run']}")
    return 0


def cmd_report(args) -> int:
    files = sorted((auto_dir() / "reports").glob("*.md"))
    sections: list[str] = []
    for path in files[-2:]:
        text = path.read_text(encoding="utf-8")
        sections += ["## " + s for s in re.split(r"(?m)^## ", text) if s.strip()]
    if not sections:
        print("no tick has reported yet")
        return 0
    print("\n".join(s.rstrip() + "\n" for s in sections[-args.n:]))
    return 0


def cmd_log(args) -> int:
    path = auto_dir() / "loop.log"
    if not path.exists():
        print("no loop log yet")
        return 0
    os.execvp("tail", ["tail", "-n", str(args.n), *(["-f"] if args.follow else []), str(path)])
    return 0


def reported_agents() -> dict[tuple[str, str], dict]:
    """``(tick, project) -> {exit, reason, minutes}`` from the monthly reports (ticks before the ledger had them)."""
    found: dict[tuple[str, str], dict] = {}
    for path in sorted((auto_dir() / "reports").glob("*.md")):
        tick = ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            head = re.match(r"## \S+ \S+ (T\d{8}-\d{6}) ", line)
            if head:
                tick = head.group(1)
                continue
            agent = re.match(r"### (\S+) — agent exit (\S+?)(?: \(([^)]*)\))?, ([\d.]+) min", line)
            if agent and tick:
                found[(tick, agent.group(1))] = {"exit": agent.group(2), "reason": agent.group(3) or "",
                                                 "minutes": float(agent.group(4))}
    return found


def logged_ticks() -> dict[str, dict]:
    """Ticks the loop's log closed (``tick T…: ok, N agents, M failed``), for ticks before the ledger had them."""
    try:
        text = (auto_dir() / "loop.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    return {m.group(1): {"result": m.group(2), "agents": int(m.group(3)), "failures": int(m.group(4))}
            for m in re.finditer(r"tick (T\d{8}-\d{6}): (\w+), (\d+) agents, (\d+) failed", text)}


def claimed_in_worklists(since: datetime) -> dict[tuple[str, str], str]:
    """Runs a person's claim kept from a tick since SINCE, with the holder, from the saved worklists."""
    found: dict[tuple[str, str], str] = {}
    for path in (auto_dir() / "ticks").glob("T*/worklist.json"):
        when = tick_time(path.parent.name)
        if when is None or when < since:
            continue
        data = read_json(path, {})
        for work in data.get("works", []) if isinstance(data, dict) else []:
            for item in work.get("skipped", []):
                match = re.match(r"claimed by (\S+)", item.get("reason", ""))
                if match and not is_tick(match.group(1)):
                    found[(work.get("project", ""), item.get("id", ""))] = match.group(1)
    return found


def who_wrote_up(config: dict, since: datetime, cut: datetime, handed: set[tuple[str, str]],
                 claimed: set[tuple[str, str]]) -> list[dict]:
    """For each runops member and each obsops member in research mode: the runs that finished between SINCE
    and CUT, by who wrote them up."""
    rows = []
    for name, path in sorted(members().items()):
        kind = member_type(path)
        if name in shelved_projects(hub_root()) or kind is None:
            continue
        if not kind.safety_net and research_or_note(config, name)[0] is None:
            continue  # auto works on an obsops project in research mode only
        try:
            runs = list_runs(path)
        except AutoError as exc:
            rows.append({"project": name, "error": str(exc)})
            continue
        done = []
        for run in runs:
            if run.get("status") not in ("completed", "failed"):
                continue
            ended = finish_time(manifest(path, run.get("run_dir", "")))
            if ended is not None and since <= ended <= cut:
                done.append(run)
        unwritten = {rid for _, rid in hubstatus.unconcluded(path, [dict(r, status="completed") for r in done])}
        count: Counter = Counter()
        for run in done:
            key = (name, run["id"])
            count["finished"] += 1
            count["claimed"] += key in claimed
            if key in handed:
                count["auto"] += 1
            elif run.get("status") == "failed":
                count["failed"] += 1
            elif run["id"] in unwritten:
                count["nobody"] += 1
            else:
                count["people"] += 1
        settings = project_settings(config, name)
        mode = ("off" if settings is None else
                ",".join(k for k in ("analyze", "continue", "derive", "branch") if settings[k]) or "sync")
        if settings is not None and held(name):
            mode += " (held)"
        elif settings is not None and held(name, submits=True):
            mode += " (submits held)"
        rows.append({"project": name, "mode": mode, **count})
    return rows


def cmd_usage(args) -> int:
    """What auto did in the last N days, and who wrote up the runs that finished meanwhile."""
    if not auto_dir().exists():
        print("hub auto is not set up here")
        return 0
    config = load_config()
    since = now() - timedelta(days=args.days)
    events = [e for e in ledger() if (parse_time(e.get("at", "")) or since - timedelta(1)) >= since]
    print(f"hub auto, last {args.days:g} days ({hm(stamp(since))} – {hm(stamp())})")
    ticks = {t: v for t, v in logged_ticks().items() if (tick_time(t) or since) >= since}
    ticks.update({e["tick"]: e for e in events if e.get("event") == "tick"})
    work = [e for e in events if e.get("event") == "work"]
    for event in work:  # a tick run by hand in a terminal leaves no line in the loop's log
        ticks.setdefault(event.get("tick", ""), {"result": "by hand", "agents": 1, "failures": 0})
    with_agents = {e.get("tick") for e in work}
    results = Counter(v.get("result", "?") for v in ticks.values())
    share = f", {len(with_agents) / len(ticks):.0%}" if ticks else ""
    print(f"  ticks: {len(ticks)} ({', '.join(f'{k} {v}' for k, v in results.most_common()) or '-'}); "
          f"an agent ran in {len(with_agents)}{share}")
    reported = reported_agents()
    agents = {(e.get("tick"), e.get("project")): e for e in events if e.get("event") == "agent"}
    minutes, failed = 0.0, 0
    for event in work:
        key = (event.get("tick"), event.get("project"))
        info = agents.get(key) or reported.get(key) or {}
        minutes += float(info.get("minutes") or 0)
        failed += str(info.get("exit", "0")) not in ("0", "None") or bool(info.get("reason"))
    handed = {(e.get("project", ""), rid) for e in work for rid in e.get("runs", [])}
    by_day: Counter = Counter()
    for event in work:
        by_day[hm(event.get("at"))[:5]] += len(event.get("runs", []))
    print(f"  agents: {len(work)} ({minutes:.0f} min, {failed} failed or stopped); runs handed to them: {len(handed)}"
          + (" (" + ", ".join(f"{d} {n}" for d, n in sorted(by_day.items())) + ")" if by_day else ""))
    submits = [e for e in events if e.get("event") == "submit"]
    kinds: dict[str, list[float]] = defaultdict(list)
    for event in submits:
        kinds[event.get("kind", "?")].append(float(event.get("reserved_core_h") or 0))
    bad = sum(1 for e in events if e.get("event") in ("submit-failed", "submit-unknown"))
    print("  submitted: " + ", ".join(
        f"{k} {len(kinds.get(k, []))} ({sum(kinds.get(k, [])):,.0f} core-h)"
        for k in ("analysis", "continue", "derive", "branch", "approved")) + (f"; {bad} failed" if bad else ""))
    proposed = [e for e in events if e.get("event") == "propose"]
    asked = [e for e in events if e.get("event") == "defer"]
    questions: dict[tuple, float | None] = {}
    everything = ledger()
    for event in asked:
        at = parse_time(event.get("at", "")) or now()
        later = [t for t in (parse_time(e.get("at", "")) for e in everything
                             if e.get("event") in ("release", "hold") and e.get("project") == event.get("project")
                             and e.get("run") in ("", event.get("run"))) if t and t > at]
        hours = (min(later) - at).total_seconds() / 3600 if later else None
        key = (event.get("project"), event.get("why"))
        if key not in questions or (hours is not None and (questions[key] is None or hours < questions[key])):
            questions[key] = hours
    answered = [h for h in questions.values() if h is not None]
    print(f"  proposals: {len(proposed)}; questions: {len(questions)} ({len(asked)} runs)"
          + (f", answered after {', '.join(f'{h:.0f} h' for h in answered)}" if answered else "")
          + (f", {len(questions) - len(answered)} still waiting" if len(questions) > len(answered) else ""))
    claimed_events = [e for e in events if e.get("event") == "claim"]
    blocked = claimed_in_worklists(since)
    claimed = {(e.get("project", ""), e.get("run", "")) for e in claimed_events} | set(blocked)
    print(f"  claims by people: {len(claimed_events)} claim commands in the ledger; a person's claim kept "
          f"{len(blocked)} runs from a tick" + (f"; live now: {len(claims())}" if claims() else ""))
    for key, item in holds().items():
        scope = "submits only" if item.get("scope") == "submits" else "all"
        print(f"  hold ({scope}): {key} since {hm(item.get('at'))}: {item.get('why') or '-'}")
    research = research_usage_lines(config, since, events)
    if research:
        print("  research mode:")
        print("\n".join(research))
    if args.no_runs:
        return 0
    quiet = float(config["auto"]["quiet_hours"])
    cut = now() - timedelta(hours=quiet)
    print(f"\nruns that finished {hm(stamp(since))} – {hm(stamp(cut))} (quiet_hours before now), and who wrote them up")
    print("  people: a LOG entry, note or analysis file named it before auto took it up; nobody: nothing names it yet")
    head = f"  {'project':<32} {'auto mode':<28} {'finished':>8} {'auto':>5} {'people':>6} {'nobody':>6} {'failed':>6} {'claimed':>7}"
    print(head)
    total: Counter = Counter()
    for row in who_wrote_up(config, since, cut, handed, claimed):
        if row.get("error"):
            print(f"  {row['project']:<32} !! {row['error']}")
            continue
        counts = [row.get(k, 0) for k in ("finished", "auto", "people", "nobody", "failed", "claimed")]
        if row["mode"] != "off":
            total.update(dict(zip(("finished", "auto", "people", "nobody", "failed", "claimed"), counts)))
        print(f"  {row['project']:<32} {row['mode']:<28} " + " ".join(
            f"{v:>{w}}" for v, w in zip(counts, (8, 5, 6, 6, 6, 7))))
    if total["finished"]:
        print(f"  auto wrote up {total['auto']} of the {total['finished']} runs that finished in the projects "
              f"it works on ({total['auto'] / total['finished']:.0%}); people {total['people']}, "
              f"nobody {total['nobody']}, failed {total['failed']}")
    return 0
