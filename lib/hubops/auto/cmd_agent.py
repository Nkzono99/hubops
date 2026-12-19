"""The commands for the agent inside a tick: submit, propose, defer."""
from __future__ import annotations

import os
from pathlib import Path

from ..projects import member_type
from .base import AutoError, CREATOR, Locked
from .config import load_config, site_settings
from .members import here, list_runs, manifest
from .ledger import ledger_add, reserved
from .proposals import add_proposal, close_proposal, proposal, save_proposal, settle_proposals, to_supersede
from .gate import gate, submit_plans
from .records import describe_event


# ---------------------------------------------------------------- commands for the agent

def no_runs_for_obsops(name: str, path: Path, what: str) -> None:
    """Refuse WHAT in a member without simulation runs (obsops: its analysis jobs are all it submits)."""
    kind = member_type(path)
    if kind is not None and not kind.simulation_runs:
        raise AutoError(f"{name} is an {kind.name} project: {what}. Its analyses run with `{kind.tool} run ... --slurm` "
                        "within the analysis-job limits, which also count against the research budget")


def cmd_submit(args) -> int:
    name, path = here(args.project)
    no_runs_for_obsops(name, path, "there are no simulation runs to submit")
    tick = os.environ.get("HUB_AUTO_TICK", "")
    if not tick and not args.check:
        raise AutoError("hub auto submit is the door for the tick's agent; people submit with runo submit "
                        "or ./hub auto approve N (add --check to only check)")
    replaced = to_supersede(name, args.supersedes, keep=args.proposal)
    config = load_config()
    with Locked("budget.lock"):
        plans, problems = gate(config, name, path, args.runs, args.kind, args.proposal, holder=tick,
                               branch_of=args.branch_of, smoke=args.smoke)
        for plan in plans:
            print(f"  {plan['run']} {plan['kind']}: {plan['partition']} {plan['cores']} cores × "
                  f"{plan['walltime_h']:g} h = {plan['reserved_core_h']:,.0f} core-h")
        if problems:
            print("refused, nothing submitted:\n  - " + "\n  - ".join(problems))
            return 3
        if args.check:
            print("the check passes; nothing submitted (--check)")
            return 0
        events = submit_plans(name, path, plans, tick, args.basis, args.proposal)
    if args.kind == "approved" and args.proposal is not None:
        item = proposal(args.proposal)
        item["status"] = "approved"
        item["jobs"] = {e["run"]: e.get("job_id", "") for e in events}
        save_proposal(item)
    for event in events:
        print(f"  {describe_event(event)}")
    ok = all(e.get("event") == "submit" for e in events)
    for old in replaced if ok else []:
        close_proposal(old, tick, f"superseded by the submission of {', '.join(args.runs)}: {args.basis}")
        print(f"  closed proposal #{old['id']} (superseded)")
    if replaced and not ok:
        print(f"  proposals {', '.join('#' + str(o['id']) for o in replaced)} stay open: a submission failed")
    try:   # an open proposal whose runs this submitted waits for nobody now
        for note in settle_proposals(name, list_runs(path), tick):
            print(f"  {note}")
    except AutoError:
        pass
    return 0 if ok else 1


def cmd_propose(args) -> int:
    name, path = here(args.project)
    cost = args.core_h
    if args.run:
        site = site_settings(load_config())
        no_runs_for_obsops(name, path, "a proposal carries no runs; give --core-h with an estimate")
        by_id = {r["id"]: r for r in list_runs(path)}
        total = 0.0
        for rid in args.run:
            run = by_id.get(rid)
            if run is None or run.get("status") != "created":
                raise AutoError(f"{rid}: attach only created runs (it is {run.get('status') if run else 'missing'})")
            data = manifest(path, run.get("run_dir", ""))
            if data.get("origin", {}).get("created_by") != CREATOR:
                raise AutoError(f"{rid} was not created by hub auto (runo new --created-by {CREATOR})")
            total += reserved(data.get("job", {}), site)
        cost = cost or round(total, 1)
    elif not cost:
        raise AutoError("without --run, give --core-h with an estimate")
    replaced = to_supersede(name, args.supersedes)
    item = add_proposal(project=name, tick=os.environ.get("HUB_AUTO_TICK", ""), kind=args.kind,
                        title=args.title, why=args.why, runs=args.run or [], core_h=cost,
                        **({"supersedes": [o["id"] for o in replaced]} if replaced else {}))
    ledger_add(event="propose", tick=item["tick"], project=name, proposal=item["id"], title=args.title,
               runs=item["runs"], core_h=cost)
    print(f"proposal #{item['id']} written ({cost:,.0f} core-h); the person approves it with ./hub auto approve {item['id']}")
    for old in replaced:
        close_proposal(old, item["tick"] or "propose", f"superseded by #{item['id']}: {args.title}",
                       superseded_by=item["id"])
        kept = [rid for rid in old.get("runs") or [] if rid not in item["runs"]]
        print(f"closed #{old['id']} (superseded by #{item['id']})"
              + (f"; its runs {', '.join(kept)} stay created (delete them with runo delete if nothing uses them)"
                 if kept else ""))
    return 0


def cmd_defer(args) -> int:
    name, _ = here(args.project)
    for rid in args.runs:
        ledger_add(event="defer", tick=os.environ.get("HUB_AUTO_TICK", ""), project=name, run=rid, why=args.why)
    print(f"deferred {', '.join(args.runs)}; auto leaves them until ./hub auto release {name}/RUN")
    return 0
