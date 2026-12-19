"""Core-hours and the ledger (auto/ledger.jsonl): what was submitted, what it used, the week's budget."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import timedelta
from pathlib import Path

from ..site import allocation as site_allocation, pbs_job_cores
from ..texts import word
from .base import ACTIVE, AUTONOMOUS_KINDS, AutoError, Locked, auto_dir, now, parse_time, read_json, stamp, write_json
from .config import load_config, project_settings, site_settings
from .members import manifest, members


# ---------------------------------------------------------------- core-hours

def walltime_hours(text: object) -> float:
    match = re.fullmatch(r"(?:(\d+)-)?(\d+):([0-5]\d):([0-5]\d)", str(text).strip())
    if not match:
        return 0.0
    days, hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    return days * 24 + hours + minutes / 60 + seconds / 3600


def job_cores(job: dict, site: dict) -> int:
    """Physical cores of a run's job: processes × cores as runops counts them for --rsc (ntasks × cpus per
    task), or for a PBS job the CPU sockets it reserves ([site] cores_per_socket each)."""
    if job.get("scheduler") == "pbs":
        return pbs_job_cores(job, site["cores_per_socket"])
    processes = int(job.get("processes", job.get("ntasks", 1)) or 1)
    cores = int(job.get("cores", job.get("cpus_per_task", job.get("threads", 1))) or 1)
    return max(processes * cores, 1)


def reserved(job: dict, site: dict) -> float:
    """The most a run's job can use: cores × walltime."""
    return job_cores(job, site) * walltime_hours(job.get("walltime", ""))


def attempt_hours(attempt: dict, job: dict) -> float:
    """Hours one attempt of a job ran.

    Prefer the scheduler's ``elapsed`` for a finished attempt. After a timeout without an
    exit file, ``finished_at`` may be the time of a later sync. Without ``elapsed`` the span
    finish − start counts, but no more than the walltime. A running attempt counts up to now.
    """
    start = parse_time(attempt.get("started_at", ""))
    if not attempt.get("finished_at"):
        return max((now() - start).total_seconds(), 0.0) / 3600 if start else 0.0
    elapsed = str(attempt.get("elapsed", "")).strip()
    if re.fullmatch(r"(?:\d+-)?\d+:[0-5]\d:[0-5]\d", elapsed):
        return walltime_hours(elapsed)
    end = parse_time(attempt["finished_at"])
    hours = max((end - start).total_seconds(), 0.0) / 3600 if start and end else 0.0
    limit = walltime_hours(attempt.get("walltime", "") or job.get("walltime", ""))
    return min(hours, limit) if limit else hours


def used(data: dict, site: dict) -> float:
    """Core-hours a run has used: cores × the hours of its attempts (a running one up to now)."""
    job = data.get("job", {})
    return job_cores(job, site) * sum(attempt_hours(attempt, job) for attempt in job.get("attempts", []) or [])


# ---------------------------------------------------------------- ledger

def ledger_add(**event) -> dict:
    event = {"at": stamp(), **event}
    with Locked("ledger.lock"):
        with open(auto_dir() / "ledger.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def ledger() -> list[dict]:
    try:
        lines = (auto_dir() / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def outcome(event: dict, cache: dict, found: dict[str, Path]) -> tuple[float, bool]:
    """Core-hours one submission counts for now, and whether its job still waits or runs.

    A finished job counts what it used; a waiting or running one, or one whose run is gone,
    counts cores × walltime. An analysis job counts cores × walltime, except the job of an obsops
    run (the shim records its ``run_dir``), whose manifest says when it started and ended.
    """
    cost = float(event.get("reserved_core_h", 0) or 0)
    if not event.get("run_dir"):
        return cost, False
    key = (event.get("project", ""), event["run_dir"])
    if key not in cache:
        path = found.get(key[0])
        cache[key] = manifest(path, key[1]) if path else {}
    data = cache[key]
    for attempt in data.get("job", {}).get("attempts", []) or []:
        if str(attempt.get("job_id")) != str(event.get("job_id")):
            continue
        if attempt.get("finished_at"):
            return attempt_hours(attempt, data.get("job", {})) * int(event.get("cores") or 1), False
        return cost, data.get("run", {}).get("status") in ACTIVE
    return cost, False


def usage(config: dict, events: list[dict] | None = None) -> dict:
    """What auto submitted in the budget window, by kind, partition and project."""
    events = ledger() if events is None else events
    since = now() - timedelta(days=float(config["budget"]["window_days"]))
    cache: dict = {}
    found = members()
    total = derived = approved = branch = 0.0
    partition: dict[str, float] = defaultdict(float)
    project: dict[str, float] = defaultdict(float)
    cores, active = 0, []
    for event in events:
        if event.get("event") != "submit":
            continue
        cost, running = outcome(event, cache, found)
        if running and event.get("kind") in AUTONOMOUS_KINDS:
            cores += int(event.get("cores", 0) or 0)
            active.append(event)
        at = parse_time(event.get("at", ""))
        if at is None or at < since:
            continue
        if event.get("kind") == "approved":
            approved += cost
            continue
        total += cost
        if event.get("kind") == "derive":
            derived += cost
        if event.get("kind") == "branch":
            branch += cost
        partition[event.get("partition", "")] += cost
        project[event.get("project", "")] += cost
    return {
        "total": total, "derived": derived, "approved": approved, "branch": branch, "partition": dict(partition),
        "project": dict(project), "active_cores": cores, "active": active,
    }


def allocation(fresh: bool = True) -> dict | None:
    """The group's allocated and remaining time ([site] allocation: show_my_time at KUDPC), cached in
    auto/allocation.json; None when the site has no such command or it did not answer for 6 hours."""
    cache = auto_dir() / "allocation.json"
    if fresh:
        try:
            answer = site_allocation(site_settings(load_config()))
        except AutoError:
            answer = None
        if answer:
            data = {"at": stamp(), "allocated": answer[0], "remaining": answer[1]}
            try:
                write_json(cache, data)
            except OSError:
                pass
            return data
    data = read_json(cache, None)
    at = parse_time(data.get("at", "")) if isinstance(data, dict) else None
    if at is None or (fresh and now() - at > timedelta(hours=6)):
        return None
    return data


def budget_text(config: dict, name: str) -> str:
    spent = usage(config)
    budget = config["budget"]
    settings = project_settings(config, name) or {}
    research = (config["projects"].get(name) or {}).get("mode") == "research"
    lines = [
        word("budget.total", spent=f"{spent['total']:,.0f}", cap=f"{budget['total']:,}",
             left=f"{max(budget['total'] - spent['total'], 0):,.0f}"),
        word("budget.derived", spent=f"{spent['derived']:,.0f}", cap=f"{budget['derived_total']:,}",
             per_run=f"{budget['derived_per_run']:,}"),
        word("budget.continued", per_run=f"{budget['continue_per_run']:,}", factor=f"{budget['continue_parent_factor']:g}",
             chain=word("budget.chain_research") if research
             else word("budget.chain", max_chain=config["auto"]["max_auto_chain"])),
        word("budget.partitions", partitions=", ".join(
            f"{p} {spent['partition'].get(p, 0):,.0f} / {cap:,}" for p, cap in budget["partition"].items())),
        word("budget.branch", spent=f"{spent['branch']:,.0f}"),
        word("budget.cores", active=spent["active_cores"], cap=budget["max_cores"]),
    ]
    if settings.get("total"):
        lines.append(word("budget.project", spent=f"{spent['project'].get(name, 0):,.0f}", cap=f"{settings['total']:,}"))
    return "\n".join(lines)
