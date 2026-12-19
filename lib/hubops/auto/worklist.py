"""What a tick hands to the agent of one project, and the ledger kept in step with the runs."""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from .. import status as hubstatus
from .base import ACTIVE, CREATOR, ago, now, parse_time
from .config import project_settings, site_settings
from .members import clean_env, manifest, runo
from .ledger import ledger_add, used
from .claims import claimed_by_other, deferred, held, tries
from .proposals import proposals
from .research import research_state
from .triggers import people_activity, research_triggers
from .gate import approvals_in, continuation_problems, duplicate_input


# ---------------------------------------------------------------- worklist

def is_continuation(config: dict, project: Path, by_id: dict[str, dict], run: dict) -> bool:
    parent = by_id.get(run.get("parent_run", "") or "")
    if parent is None:
        return False
    return not continuation_problems(
        config, manifest(project, parent.get("run_dir", "")), manifest(project, run.get("run_dir", ""))
    )


def worklist(config: dict, name: str, project: Path, runs: list[dict], events: list[dict], holder: str,
             research: dict | None = None) -> dict:
    """What a tick hands to the agent of one project.

    In a research-mode project (RESEARCH, its settings) the agent writes the runs up, its own and
    people's, so they go to it as soon as they finish (a person keeps one with a claim); runs that finished
    before the term started do not (a project that enters research mode with a history of runs does not
    hand its old, unrecorded runs to the agent). The work also lists why the agent wakes and what people added.
    """
    settings = project_settings(config, name) or {"analyze": False}
    site = site_settings(config)
    limits = config["auto"]
    quiet = timedelta(hours=0 if research is not None else float(limits["quiet_hours"]))
    children: dict[str, list[dict]] = defaultdict(list)
    for run in runs:
        if run.get("parent_run"):
            children[run["parent_run"]].append(run)
    done = [r for r in runs if r.get("status") in ("completed", "failed")]
    unwritten = {rid for _, rid in hubstatus.unconcluded(project, [dict(r, status="completed") for r in done])}
    waiting = deferred(events, name)
    count = tries(events, name)
    items, skipped = [], []
    for run in done:
        rid = run["id"]
        if rid not in unwritten:
            continue
        if run.get("status") == "failed" and (children[rid] or run.get("superseded_by")):
            continue  # someone already retried or replaced it
        data = manifest(project, run.get("run_dir", ""))
        last = (data.get("job", {}).get("attempts") or [{}])[-1]
        ended = parse_time(last.get("finished_at", ""))
        if research is not None and ended is not None and ended < research["start_at"]:
            continue  # before the term: what came of it is in the charter's starting point, not the agent's to write up
        why = ""
        if ended is not None and now() - ended < quiet:
            why = ("quiet", f"finished {ago(ended)} ago (quiet_hours {limits['quiet_hours']})")
        for kind, text in [
            ("hold", held(name, rid)), ("claim", claimed_by_other(name, rid, holder, ended)),
            ("deferred", f"deferred: {waiting[rid].get('why', '')}" if rid in waiting else ""),
            ("given-up", f"{count[rid]} ticks did not write it up; ./hub auto release {name}/{rid} to retry"
             if count[rid] >= int(limits["give_up_after"]) else ""),
            ("analyze-off", "" if settings["analyze"] else "analyze is off"),
        ]:
            if why:
                break
            if text:
                why = (kind, text)
        if why:
            skipped.append({"id": rid, "kind": why[0], "reason": why[1]})
            continue
        notes = [n for n in data.get("notes", []) or [] if isinstance(n, dict)]
        items.append({
            "id": rid, "status": run.get("status"), "label": run.get("label", ""), "case": run.get("case", ""),
            "run_dir": run.get("run_dir", ""), "finished_at": last.get("finished_at", ""),
            "slurm_state": last.get("slurm_state", ""), "why": data.get("run", {}).get("why", ""),
            **({"pbs_state": last["pbs_state"]} if last.get("pbs_state") else {}),
            "notes": [{"at": n.get("at", ""), "by": n.get("by", ""), "text": (n.get("text", "") or "")[:800]}
                      for n in notes[-5:]],
            "approved_branches": [{k: a[k] for k in ("where", "date", "cap")} for a in approvals_in(rid, data)],
            "created_by": data.get("origin", {}).get("created_by", ""), "tags": run.get("tags", []),
            "parent_run": run.get("parent_run", ""),
            "children": [{"id": c["id"], "status": c.get("status"), "label": c.get("label", "")} for c in children[rid]],
            "resources": run.get("resources", {}), "walltime_used": run.get("walltime_used", ""),
            "core_h_used": round(used(data, site), 1),
            **({"submit_hold": held(name, rid, submits=True)} if held(name, rid, submits=True) else {}),
        })
    items.sort(key=lambda item: item["finished_at"])
    most = int(limits["max_runs_per_project"])
    skipped += [{"id": item["id"], "kind": "later", "reason": "over max_runs_per_project; next tick"}
                for item in items[most:]]
    items = items[:most]
    if items:
        waiting_runs = waiting_on(project, runs, {item["id"] for item in items})
        for item in items:
            item["created_runs_waiting_on_it"] = waiting_runs.get(item["id"], [])
    stalled = [
        {"id": r["id"], "label": r.get("label", ""), "stalled_hours": r["progress"]["stalled_hours"]}
        for r in runs if r.get("status") == "running" and (r.get("progress") or {}).get("stalled_hours")
    ]
    accepted = [p for p in proposals() if p.get("project") == name and p.get("status") == "accepted"]
    work = {"project": name, "dir": str(project), "runs": items, "skipped": skipped,
            "stalled": stalled, "proposals": accepted}
    if held(name, submits=True):
        work["submit_hold"] = held(name, submits=True)
    if research is not None:
        people = people_activity(research, project, runs, research_state(name))
        triggers, notes = research_triggers(config, research, name, project, runs, items, events, people=people)
        if notes and items:  # today's agent minutes are spent: the finished runs wait too
            work["skipped"] += [{"id": i["id"], "kind": "minutes", "reason": "today's agent minutes are spent"}
                                for i in items]
            work["runs"] = []
        work["research"] = {"triggers": triggers, "notes": notes, "people": people}
    return work


def waiting_on(project: Path, runs: list[dict], ids: set[str]) -> dict[str, list[dict]]:
    """Runs a person left created whose why or notes name one of IDS: the next step after that result."""
    found: dict[str, list[dict]] = defaultdict(list)
    for run in runs:
        if run.get("status") != "created":
            continue
        data = manifest(project, run.get("run_dir", ""))
        if data.get("origin", {}).get("created_by") == CREATOR:
            continue
        texts = [data.get("run", {}).get("why", "") or ""] + [
            n.get("text", "") or "" for n in data.get("notes", []) or [] if isinstance(n, dict)]
        named = {rid for rid in ids if any(rid in hubstatus.run_ids_in(t) for t in texts)}
        for rid in named:
            found[rid].append({"id": run["id"], "label": run.get("label", ""), "why": texts[0][:600],
                               "approved_branches": [{k: a[k] for k in ("where", "date", "cap")}
                                                     for a in approvals_in(run["id"], data)]})
    return found


# ---------------------------------------------------------------- tick

def reconcile(name: str, runs: list[dict], events: list[dict]) -> list[str]:
    """Settle submissions a stopped tick planned but never recorded."""
    by_id = {r["id"]: r for r in runs}
    last: dict[str, dict] = {}
    for event in events:
        if event.get("project") == name and event.get("event") in (
            "planned", "submit", "submit-failed", "submit-unknown", "abandoned"
        ):
            last[event.get("run", "")] = event
    notes = []
    keep = ("tick", "project", "run", "run_dir", "kind", "partition", "cores", "walltime_h",
            "reserved_core_h", "parent", "basis", "proposal", "branch_of", "approval_key", "approval")
    for rid, event in last.items():
        if event["event"] not in ("planned", "submit-unknown") or not rid:
            continue
        fields = {k: event[k] for k in keep if k in event}
        run = by_id.get(rid, {})
        if run.get("job_id") and run.get("status") != "created":
            ledger_add(event="submit", job_id=str(run["job_id"]), recovered=True, **fields)
            notes.append(f"{name}: {rid} was submitted (job {run['job_id']}) by a tick that stopped before recording it")
        else:
            ledger_add(event="abandoned", **fields)
            hint = (f"; check the scheduler's queue (squeue, qstat) for a job named {rid}"
                    if event["event"] == "submit-unknown" else "")
            notes.append(f"{name}: {rid} was planned by {event.get('tick')} but not submitted; left as created{hint}")
    return notes


def cancel_duplicates(config: dict, name: str, project: Path, runs: list[dict], events: list[dict]) -> list[str]:
    """Cancel auto's run when another waiting or running run does the same work.

    Same work: duplicate input, or another continuation of the same parent. Auto yields to a
    person's run; of two auto runs the later one goes.
    """
    mine = {e["run"]: e for e in events if e.get("event") == "submit" and e.get("project") == name
            and e.get("kind") in ("continue", "derive")}
    compare_builds = config["projects"].get(name, {}).get("mode") == "research"
    by_id = {r["id"]: r for r in runs}
    active = [r for r in runs if r.get("status") in ACTIVE]
    notes, gone = [], set()
    for run in active:
        own = mine.get(run["id"])
        if own is None or run["id"] in gone:
            continue
        for other in active:
            if other["id"] == run["id"] or other["id"] in gone:
                continue
            same_input = duplicate_input(run, other, compare_builds=compare_builds)
            same_step = (own.get("kind") == "continue" and run.get("parent_run")
                         and other.get("parent_run") == run.get("parent_run")
                         and is_continuation(config, project, by_id, other))
            if not (same_input or same_step):
                continue
            theirs = mine.get(other["id"])
            if theirs is not None and theirs.get("at", "") > own.get("at", ""):
                continue  # the other auto run is the later one; it goes on its own turn
            why = (f"hub auto: duplicate of {other['id']} "
                   f"({'same input' if same_input else 'another continuation of ' + run['parent_run']})")
            res = runo(project, "cancel", run["id"], "--why", why, "-y", env=clean_env())
            ledger_add(event="cancel", project=name, run=run["id"], duplicate_of=other["id"], why=why,
                       ok=res.returncode == 0)
            notes.append(f"{name}: cancelled {run['id']} — {why}" + ("" if res.returncode == 0 else
                         f" (runo cancel failed: {res.stderr.strip()[-200:]})"))
            gone.add(run["id"])
            break
    return notes
