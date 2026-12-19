"""The gate of ``hub auto submit``: continuation conditions, approved branches, duplicates and the budget."""
from __future__ import annotations

import json
import re
import subprocess
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .. import status as hubstatus
from ..hubdir import hub_root
from ..projects import RUNOPS, member_type, shelved_projects
from ..site import pbs_run_problems
from .base import ACTIVE, AUTONOMOUS_KINDS, CREATOR, LAYOUT_KEYS, RESEARCH_KINDS, SUBMIT_KINDS, hm, now, parse_time
from .config import project_settings, site_settings
from .members import clean_env, list_runs, manifest, runo
from .ledger import allocation, job_cores, ledger, ledger_add, reserved, usage, used, walltime_hours
from .claims import claimed_by_other, finish_time, held, is_tick, tick_time
from .control import control
from .proposals import proposal
from .research import gate_config_problems, research_cap_problems, research_gate_problems, research_or_note


def duplicate_input(first: dict, second: dict, *, compare_builds: bool) -> bool:
    if not first.get("input_hash") or first["input_hash"] != second.get("input_hash"):
        return False
    # Research runs can compare a local patch with the original on identical input.
    # Older manifests without a fingerprint keep the input-only duplicate check.
    if compare_builds and first.get("exe_hash") and second.get("exe_hash"):
        return first["exe_hash"] == second["exe_hash"]
    return True


def continuation_problems(config: dict, parent: dict, child: dict) -> list[str]:
    """Why CHILD is not a continuation of PARENT; empty when it is one.

    runops (2.13 or later) records whether a run was made with ``runo new --from PARENT --continue``
    (``origin.continued``) and the input keys it changed beyond those its adapter lets a
    continuation change, the end time and checkpoint keys (``origin.continue_extra``). A
    continuation is such a run with nothing extra that keeps the MPI/thread layout and changes
    no job key other than ``[continue].job_keys``.
    """
    origin = child.get("origin", {})
    continued = origin.get("continued")
    problems = []
    if continued is None:
        problems.append("its manifest does not record whether it was made with runo new --continue "
                        "(runops before 2.13); make it again with runops 2.13 or later")
    elif not continued:
        problems.append("it was not made with runo new --from PARENT --continue")
    else:
        extra = [str(k) for k in origin.get("continue_extra") or []]
        if extra:
            shown = ", ".join(extra[:8]) + (f" and {len(extra) - 8} more" if len(extra) > 8 else "")
            problems.append(f"it changes inputs that its adapter does not count as continuation keys: {shown}")
    pj, cj = parent.get("job", {}), child.get("job", {})
    layout = [k for k in LAYOUT_KEYS if pj.get(k) != cj.get(k)]
    if layout:
        problems.append(f"the MPI/thread layout differs from the parent: {', '.join(layout)}")
    allowed = set(config["continue"]["job_keys"]) | set(LAYOUT_KEYS)
    if "partition" in allowed:
        allowed.add("queue")   # a PBS job's queue, which runops writes as its partition too
    runtime = {"scheduler", "job_id", "attempt", "attempts", "submitted_at", "finished_at",
               "last_slurm_state", "last_pbs_state", "exit_code", "pending_reason"}
    job = [k for k in set(pj) | set(cj) if k not in (allowed | runtime) and pj.get(k) != cj.get(k)]
    if job:
        problems.append(f"job settings other than {', '.join(sorted(allowed - set(LAYOUT_KEYS)))} differ: {', '.join(sorted(job))}")
    return problems


def run_resources(site: dict, project: Path, run_dir: str, job: dict) -> tuple[dict, list[str]]:
    """The partition (a PBS job's queue), cores, walltime and cores × walltime of a run's job, as its manifest
    has them, and why its job script does not ask for that (PBS: the ``#PBS`` lines and ``[site] groups``)."""
    hours, cores = walltime_hours(job.get("walltime", "")), job_cores(job, site)
    found = {"partition": job.get("partition") or job.get("queue", ""), "cores": cores, "walltime_h": hours,
             "reserved_core_h": cores * hours}
    problems = []
    if job.get("scheduler") == "pbs":
        script = (project / run_dir / (member_type(project) or RUNOPS).run_job).resolve()
        if not script.is_relative_to(project.resolve()):
            problems.append("its job script is outside the project")
        else:
            problems += pbs_run_problems(site, script, job)
    return found, problems


def chain_depth(project: Path, by_id: dict[str, dict], run: dict) -> int:
    """1 + how many runs auto created in a row above RUN (RUN is auto's own)."""
    depth, seen = 1, {run["id"]}
    parent = run.get("parent_run", "")
    while parent and parent in by_id and parent not in seen:
        seen.add(parent)
        data = manifest(project, by_id[parent].get("run_dir", ""))
        if data.get("origin", {}).get("created_by") != CREATOR:
            break
        depth += 1
        parent = by_id[parent].get("parent_run", "")
    return depth


# A branch the person approved, as the hub's rule has the agent write it in a run's note
# (``分岐（承認 2026-11-21、上限 1,120 core-h）: ...``) or a run's why (``分岐承認 2026-11-21、上限 ...``).
# Several caps after one approval (``上限 段2 1,120 core-h・段3 12,000 core-h``) add up.
APPROVAL_RES = [
    re.compile(r"分岐\s*[（(]?\s*承認\s*(\d{4}-\d{2}-\d{2})\s*[、,，;；]\s*上限([^）)\]:：]*)"),
    re.compile(r"branch\s*\(\s*approved\s+(\d{4}-\d{2}-\d{2})\s*[,;]\s*cap([^)\]:]*)", re.I),
]
CAP_RE = re.compile(r"([\d,]+(?:\.\d+)?)\s*core-h")


def approvals_in(rid: str, data: dict, before: datetime | None = None) -> list[dict]:
    """Branches a person approved in the why or the notes of run RID.

    Auto's own words do not count: notes by hub-auto, the why of a run hub-auto made, and, with
    BEFORE (the start of the tick asking), anything written from then on.
    """
    def early(at: object) -> bool:
        when = parse_time(at)
        return before is None or (when is not None and when < before)

    texts = []
    if data.get("origin", {}).get("created_by") != CREATOR and early(data.get("run", {}).get("created_at")
                                                                    or ("" if before else "x")):
        texts.append(("why", data.get("run", {}).get("why", "") or ""))
    for note in data.get("notes", []) or []:
        if isinstance(note, dict) and note.get("by") != CREATOR and early(note.get("at")):
            texts.append((f"note {hm(note.get('at'))}", note.get("text", "") or ""))
    found = []
    for where, text in texts:
        for pattern in APPROVAL_RES:
            for match in pattern.finditer(text):
                caps = [float(c.replace(",", "")) for c in CAP_RE.findall(match.group(2)) if c.strip(",")]
                if not caps:
                    continue
                found.append({"run": rid, "where": where, "date": match.group(1), "cap": sum(caps),
                              "key": f"{match.group(1)}|{sum(caps):g}|{' '.join(match.group(0).split())}",
                              "text": " ".join(text.split())[:600]})
    return found


def branch_problems(name: str, project: Path, by_id: dict[str, dict], run_ids: list[str], branch_of: str,
                    holder: str, site: dict, before: datetime | None = None) -> tuple[dict | None, set[str], list[str]]:
    """The approval a branch submission rests on, the runs it may submit though others made them, and problems.

    The approval is looked for in ``--branch-of RUN`` first, then in the runs themselves (all of them
    must carry the same one). Runs made by a person may go when they carry the approval or are named
    in the why or notes of the branch-of run.
    """
    problems: list[str] = []
    named: set[str] = set()
    found: list[dict] = []
    if branch_of:
        source = by_id.get(branch_of)
        if source is None:
            return None, named, [f"--branch-of {branch_of}: no such run in {name}"]
        data = manifest(project, source.get("run_dir", ""))
        found = [dict(a, key=f"{branch_of}|{a['key']}") for a in approvals_in(branch_of, data, before)]
        texts = [data.get("run", {}).get("why", "") or ""] + [
            n.get("text", "") for n in data.get("notes", []) or [] if isinstance(n, dict) and n.get("by") != CREATOR]
        mentioned = set().union(*(hubstatus.run_ids_in(t) for t in texts))  # also ranges such as 0003〜0006
        named = {rid for rid in run_ids if rid in mentioned
                 or any(re.search(rf"(?<![\w-]){re.escape(rid)}(?![\w-])", t) for t in texts)}
        problems += [f"{branch_of}: {p}" for p in [held(name, branch_of, submits=True),
                                                    claimed_by_other(name, branch_of, holder, finish_time(data))] if p]
    own = {rid: approvals_in(rid, manifest(project, by_id[rid].get("run_dir", "")), before)
           for rid in run_ids if rid in by_id}
    if not found:
        # An approval the runs carry themselves is one cap for every run that carries the same words.
        keys = {a["key"] for items in own.values() for a in items}
        if not own or any(not items for items in own.values()):
            where = f"{branch_of} or the runs" if branch_of else "the runs (or give --branch-of RUN)"
            return None, named, problems + [
                f"no approved branch in the why or notes of {where}: the person writes it as "
                "分岐（承認 YYYY-MM-DD、上限 N core-h）: … (or branch (approved YYYY-MM-DD, cap N core-h): …)"]
        if len(keys) != 1:
            return None, named, problems + ["the runs carry different approvals; submit them one approval at a time"]
        found = [dict(a, key=f"own|{a['key']}") for a in next(iter(own.values()))]
    named |= {rid for rid, items in own.items() if items}
    approval = found[-1]  # the latest note wins over the why and earlier notes
    if approval["date"] > now().strftime("%Y-%m-%d"):
        problems.append(f"the approval is dated {approval['date']}, after today")
    approval["spent_runs"] = spent_under(project, by_id, set(run_ids), approval, branch_of, site)
    return approval, named, problems


def spent_under(project: Path, by_id: dict[str, dict], asked: set[str], approval: dict, branch_of: str,
                site: dict) -> dict[str, float]:
    """Runs already sent under an approval, by anyone, with their cores × walltime.

    They are the runs auto submitted under it (the ledger), and the runs that were submitted since
    and either name the branch-of run in their why or notes, or carry the same approval words.
    """
    spent: dict[str, float] = {}
    for event in ledger():
        if event.get("event") == "submit" and event.get("approval_key") == approval["key"]:
            spent[event.get("run", "")] = spent.get(event.get("run", ""), 0.0) + float(event.get("reserved_core_h") or 0)
    words = approval["key"].split("|", 1)[1]
    for rid, run in by_id.items():
        if rid in asked or rid in spent or rid == branch_of or run.get("status") in ("created", "cancelled"):
            continue
        data = manifest(project, run.get("run_dir", ""))
        made = (data.get("run", {}).get("created_at", "") or "")[:10]
        if made and made < approval["date"]:
            continue  # older than the approval: not part of it
        texts = [data.get("run", {}).get("why", "") or ""] + [
            n.get("text", "") or "" for n in data.get("notes", []) or [] if isinstance(n, dict)]
        names_source = bool(branch_of) and any(branch_of in hubstatus.run_ids_in(t) for t in texts)
        if names_source or words in {a["key"] for a in approvals_in(rid, data)}:
            spent[rid] = reserved(data.get("job", {}), site)
    return spent


def gate(config: dict, name: str, project: Path, run_ids: list[str], kind: str,
         number: int | None = None, holder: str = "", branch_of: str = "",
         smoke: str = "") -> tuple[list[dict], list[str]]:
    """The submissions RUN_IDS would make, and every reason they may not. Submits nothing."""
    problems: list[str] = []
    settings = project_settings(config, name)
    site = site_settings(config)
    rs, bad = research_or_note(config, name)
    if bad:
        problems.append(bad)
    if kind in RESEARCH_KINDS and rs is None and not bad:
        problems.append(f"--kind {kind} is for research-mode projects; {name} is not one (mode = \"research\")")
    problems += gate_config_problems(project, rs)
    if settings is None and name in shelved_projects(hub_root()):
        problems.append(f"{name} is set aside in the hub (./hub shelf); ./hub restore {name} first")
    elif settings is None:
        problems.append(f"{name} is not enabled in auto/config.toml")
    elif kind in ("continue", "derive", "branch") and not settings[kind]:
        problems.append(f"{kind} is off for {name} in auto/config.toml; propose it instead")
    if kind not in SUBMIT_KINDS:
        problems.append(f"unknown kind {kind!r}")
    want = control()["want"]
    if want != "run":
        problems.append(f"hub auto is {want}")
    problems += [p for p in [held(name, submits=True)] if p]
    wanted = None
    if kind == "approved":
        if number is None:
            problems.append("--kind approved needs --proposal N")
        else:
            wanted = proposal(number)
            if wanted.get("project") != name or wanted.get("status") != "accepted":
                problems.append(f"proposal #{number} is {wanted.get('status')} in {wanted.get('project')}, "
                                f"not an accepted proposal of {name}")
    runs = list_runs(project)
    by_id = {r["id"]: r for r in runs}
    budget = config["budget"]
    approval, named = None, set()
    if kind == "branch":
        approval, named, more = branch_problems(name, project, by_id, run_ids, branch_of, holder, site,
                                                before=tick_time(holder) if is_tick(holder) else None)
        problems += more
    plans = []
    for rid in run_ids:
        run = by_id.get(rid)
        if run is None:
            problems.append(f"{rid}: no such run in {name}")
            continue
        data = manifest(project, run.get("run_dir", ""))
        job = data.get("job", {})
        resources, bad = run_resources(site, project, run.get("run_dir", ""), job)
        problems += [f"{rid}: {p}" for p in bad]
        cost, hours, cores = resources["reserved_core_h"], resources["walltime_h"], resources["cores"]
        parent = run.get("parent_run", "") or ""
        if run.get("status") != "created":
            problems.append(f"{rid} is {run.get('status')}; only created runs are submitted")
        if data.get("origin", {}).get("created_by") != CREATOR and not (kind == "branch" and rid in named):
            problems.append(f"{rid} was created by {data.get('origin', {}).get('created_by') or '?'}; "
                            f"auto submits only runs made with runo new --created-by {CREATOR}"
                            + (" (or, for a branch, runs that carry the approval or that the branch-of run names)"
                               if kind == "branch" else ""))
        if hours <= 0:
            problems.append(f"{rid} has no walltime")
        problems += [f"{rid}: {p}" for p in [held(name, rid, submits=True), parent and held(name, parent, submits=True)]
                     if p]
        if kind == "branch":
            other = claimed_by_other(name, rid, holder)
            if other:
                problems.append(f"{rid} is {other}")
        twins = [o["id"] for o in runs if o["id"] != rid and o.get("status") in ACTIVE | {"completed"}
                 and duplicate_input(run, o, compare_builds=rs is not None)]
        if twins:
            problems.append(f"{rid} has the same input as {', '.join(twins)}")
        if kind == "continue":
            if parent not in by_id:
                problems.append(f"{rid}: a continuation needs its parent run (runo new --from PARENT)")
            else:
                parent_data = manifest(project, by_id[parent].get("run_dir", ""))
                problems += [f"{rid}: {p}" for p in continuation_problems(config, parent_data, data)]
                busy = [o["id"] for o in runs if o["id"] != rid and o.get("parent_run") == parent
                        and o.get("status") in ACTIVE]
                if busy:
                    problems.append(f"{rid}: {parent} already has a waiting or running child ({', '.join(busy)})")
                other = claimed_by_other(name, parent, holder, finish_time(parent_data))
                if other:
                    problems.append(f"{rid}: its parent {parent} is {other}")
                limit = float(budget["continue_per_run"])
                spent = used(parent_data, site)
                if spent > 0:
                    limit = min(limit, spent * float(budget["continue_parent_factor"]))
                if cost > limit:
                    problems.append(f"{rid}: {cost:,.0f} core-h is over the continuation limit {limit:,.0f} "
                                    f"(continue_per_run, and the parent's {spent:,.0f} core-h used)")
                depth = chain_depth(project, by_id, run)
                # a research project continues its own runs as a matter of course; its week, term and per-run limits bound it
                if rs is None and depth > int(config["auto"]["max_auto_chain"]):
                    problems.append(f"{rid} would be auto's continuation number {depth} in a row "
                                    f"(max_auto_chain {config['auto']['max_auto_chain']}); propose it")
        elif kind == "derive" and cost > float(budget["derived_per_run"]):
            problems.append(f"{rid}: {cost:,.0f} core-h is over derived_per_run {budget['derived_per_run']:,}")
        if rs is not None and kind in AUTONOMOUS_KINDS:
            problems += research_gate_problems(config, rs, project, by_id, run, data, kind, cost, smoke)
        plan = {
            "project": name, "run": rid, "run_dir": run.get("run_dir", ""), "kind": kind,
            "partition": resources["partition"], "cores": cores, "walltime_h": round(hours, 3),
            "reserved_core_h": round(cost, 1), "parent": parent,
        }
        if approval is not None:
            plan.update(branch_of=branch_of or approval["run"], approval_key=approval["key"],
                        approval=f"{approval['run']} {approval['where']}: approved {approval['date']}, "
                                 f"cap {approval['cap']:,.0f} core-h")
        plans.append(plan)
    adding = sum(p["reserved_core_h"] for p in plans)
    if kind == "approved" and wanted is not None and wanted.get("core_h"):
        if adding > 1.2 * float(wanted["core_h"]):
            problems.append(f"{adding:,.0f} core-h is over 1.2 × the {wanted['core_h']:,.0f} core-h of proposal #{number}")
    if approval is not None:
        spent = approval["spent_runs"]
        before = sum(spent.values())
        if before + adding > approval["cap"]:
            shown = ", ".join(sorted(spent)[:6]) + (", ..." if len(spent) > 6 else "")
            problems.append(f"the branch would reach {before + adding:,.0f} core-h (cores × walltime; "
                            f"{before:,.0f} already sent under it{': ' + shown if spent else ''}) "
                            f"of its approved cap {approval['cap']:,.0f}; ask the person")
    if rs is not None and kind in AUTONOMOUS_KINDS and plans:
        problems += research_cap_problems(config, rs, plans, holder)
    if kind in AUTONOMOUS_KINDS and plans:
        spent = usage(config)
        if spent["total"] + adding > budget["total"]:
            problems.append(f"the week's total would reach {spent['total'] + adding:,.0f} of {budget['total']:,} core-h")
        if kind == "derive" and spent["derived"] + adding > budget["derived_total"]:
            problems.append(f"follow-ups would reach {spent['derived'] + adding:,.0f} of {budget['derived_total']:,} core-h")
        by_partition: dict[str, float] = defaultdict(float)
        for plan in plans:
            by_partition[plan["partition"]] += plan["reserved_core_h"]
        for part, amount in by_partition.items():
            cap = budget["partition"].get(part)
            if cap is None:
                problems.append(f"partition {part or '(none)'} has no budget in auto/config.toml")
            elif spent["partition"].get(part, 0) + amount > cap:
                problems.append(f"{part} would reach {spent['partition'].get(part, 0) + amount:,.0f} of {cap:,} core-h")
        cap = settings.get("total") if settings else None
        if cap and spent["project"].get(name, 0) + adding > cap:
            problems.append(f"{name} would reach {spent['project'].get(name, 0) + adding:,.0f} of its {cap:,} core-h")
        cores = sum(p["cores"] for p in plans)
        if spent["active_cores"] + cores > budget["max_cores"]:
            problems.append(f"auto's waiting and running jobs would hold {spent['active_cores'] + cores} "
                            f"of max_cores {budget['max_cores']} cores")
    floors = {p["partition"] for p in plans} & set(budget["floor_partitions"])
    if floors:
        asked = site["allocation"]
        what = asked[0] if asked else "[site] allocation (not set)"
        left = allocation(fresh=True) or allocation(fresh=False)
        if left is None:
            problems.append(f"{what} gave no remaining time; nothing goes to {', '.join(sorted(floors))}")
        elif left["remaining"] < float(budget["floor_fraction"]) * left["allocated"]:
            problems.append(f"{what}: {left['remaining']:,.0f} of {left['allocated']:,.0f} days left "
                            f"(below floor_fraction {budget['floor_fraction']})")
    return plans, problems


def submit_plans(name: str, project: Path, plans: list[dict], tick: str, basis: str,
                 number: int | None = None) -> list[dict]:
    """runo submit the planned runs and record each outcome in the ledger."""
    extra = {"tick": tick, "basis": basis, **({"proposal": number} if number is not None else {})}
    for plan in plans:
        ledger_add(event="planned", **extra, **plan)
    ids = [p["run"] for p in plans]
    try:
        res = runo(project, "submit", *ids, "--json", "-y", timeout=900, env=clean_env())
        out, err = res.stdout, res.stderr
    except subprocess.TimeoutExpired:
        out, err = "", "runo submit timed out"
    try:
        results = {r.get("id"): r for r in json.loads(out) if isinstance(r, dict)}
    except (ValueError, TypeError):
        results = {}
    recorded = []
    for plan in plans:
        result = results.get(plan["run"], {})
        if result.get("job_id"):
            event = ledger_add(event="submit", job_id=str(result["job_id"]), **extra, **plan)
            try:
                runo(project, "note", plan["run"],
                     f"[auto {tick}] submitted by hub auto ({plan['kind']}): {basis}", "--by", CREATOR, env=clean_env())
            except (OSError, subprocess.TimeoutExpired):
                pass
        else:
            what = "submit-unknown" if result.get("result") == "unknown" else "submit-failed"
            event = ledger_add(event=what, error=(result.get("error") or err.strip())[-500:], **extra, **plan)
        recorded.append(event)
    return recorded
