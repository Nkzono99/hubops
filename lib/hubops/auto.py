#!/usr/bin/env python3
"""hub auto: a periodic agent for the member projects.

Every ``interval_min`` the loop syncs the enabled projects (``runo sync``) and lists the runs
that completed or failed at least ``quiet_hours`` ago and that nothing records yet (the sign
``./hub status`` uses). When a project has such runs, the tick claims them and starts one agent
there (``codex exec`` in the project, sandboxed to the project and ``auto/``). The agent analyses
them, appends its conclusions to ``LOG.md``, and submits the follow-up runs that are clearly
needed through ``hub auto submit``. That gate checks the budget, the conditions of a
continuation and duplicates before it calls ``runo submit``; what does not pass becomes a
proposal for ``./hub auto approve``. A tick without such runs starts no agent.

All state is in files under ``<hub>/auto/`` on the shared file system, so every login node sees
the same state and can pause, resume or stop the loop:

    config.toml         what to do and how much (``enable``/``disable`` edit ``[projects.*]``)
    control.json        what the person wants: run, paused or stopped (``now``: stop the agent too)
    heartbeat.json      what the loop is doing, rewritten every few seconds
    ledger.jsonl        submissions (planned, submitted, failed), hand-overs, deferrals, releases
    claims/P/RUN.json   runs that a tick or a person holds, each with an expiry
    holds.json          projects and runs auto leaves alone
    proposals/N.json    follow-ups beyond the automatic limits: open until approved, rejected or superseded
                        (by a later proposal, or because its runs went ahead without it)
    reports/YYYY-MM.md  what each tick did
    research/NAME.json  a research project's state: last plan, weekly review, INBOX hash, agent minutes,
                        people's runs and LOG entries the agent was shown
    ticks/ID/           worklist, prompt, agent events and final message of one tick
    loop.log            the loop's own output
    bin/                sbatch and tssrun wrappers put first on the agent's PATH

A project with ``mode = "research"`` (and a ``[research.NAME]`` table) is one where the agent
leads the work within the person's charter: see the "research mode" section below.

Run ``./hub auto help`` for the commands.
"""
from __future__ import annotations

import argparse
import fcntl
import getpass
import hashlib
import html
import json
import os
import random
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import tomllib
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from email.message import EmailMessage
from string import Template

LIB = Path(__file__).resolve().parent
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import status as hubstatus  # noqa: E402  (finished runs nothing records, as ./hub status finds them)
from projects import member_paths, member_tool, shelved_projects  # noqa: E402
from sections import (MEMBER_NOTE, MEMBER_NOTE_MARK, MEMBER_NOTE_OBSOPS, RESEARCH_NOTE,  # noqa: E402,F401
                      RESEARCH_NOTE_MARK, RESEARCH_NOTE_OBSOPS, member_note, note_insert_at, research_note)
from sections import block as section_block  # noqa: E402

CODE = LIB.parent
TEMPLATES = CODE / "templates"
# The hub directory. ./hub exports it; run by hand, it is the cwd.
HUB = Path(os.environ.get("RUNOPS_HUB_DIR") or Path.cwd()).resolve()
AUTO = HUB / "auto"
POLL = float(os.environ.get("HUB_AUTO_POLL", "10"))  # seconds between looks at control.json
STALE = max(12 * POLL, 120.0)  # a heartbeat older than this (seconds) means the loop is gone or hung
# One tmux session per hub directory, so two hubs on one node do not replace each other's loop.
TMUX_SESSION = "hub-auto-" + re.sub(r"[^A-Za-z0-9_-]", "-", HUB.name) + "-" + hashlib.sha1(str(HUB).encode()).hexdigest()[:4]
CREATOR = "hub-auto"  # runo new --created-by of the runs auto may submit
# obso run has no --created-by: an obsops run is auto's own when its why starts like this (the research
# template has the agent write "[research T…] ..."); every other obsops run is a person's.
OBSOPS_OWN = "[research"
ACTIVE = {"submitted", "running"}
LAYOUT_KEYS = ("processes", "threads", "cores", "nodes", "ntasks", "cpus_per_task")
HOST = socket.gethostname()

DEFAULTS: dict = {
    "auto": {
        "interval_min": 120, "quiet_hours": 6, "claim_hours": 3, "agent_timeout_min": 90,
        "claim_after_end_hours": 12, "claim_max_days": 7,
        "max_runs_per_project": 8, "max_auto_chain": 3, "give_up_after": 2,
        "pause_after_failures": 3, "runner": ["codex", "exec"], "runner_args": [],
        "sandbox": "workspace-write", "keep_tick_days": 30, "push_after_commit": False,
        "reader_timeout_min": 45, "reader_retry_hours": 6,
    },
    # [readers.NAME]: the models the read-only roles (review, directions) may use; see reader_table
    "readers": {},
    "budget": {
        "window_days": 7, "total": 50000, "derived_total": 10000, "derived_per_run": 500,
        "continue_per_run": 12000, "continue_parent_factor": 1.0, "max_cores": 560,
        "floor_fraction": 0.10, "floor_partitions": ["gr20001a"],
        "partition": {"gr20001a": 20000, "hpa": 30000, "gr10451a": 30000},
    },
    "analysis": {"partitions": ["gr10451a"], "max_cores": 32, "max_hours": 1.0},
    "research": {},  # [research.NAME]: the limits of a project with mode = "research" (see research_settings)
    # The input keys a continuation may change come from each adapter (runops >= 2.13 records
    # origin.continued and origin.continue_extra); the hub says only which job keys may change.
    "continue": {
        "job_keys": ["walltime", "partition", "pre_commands", "memory", "job_name"],
    },
    "projects": {},
    # [digest]: one mail a day, written by an agent (see run_digest); off while "to" is empty
    "digest": {
        "to": "", "from": "", "at": "06:00", "subject_prefix": "[hub]", "max_images": 6, "max_image_mb": 3,
        "retry_hours": 2, "timeout_min": 40, "sendmail": ["/usr/sbin/sendmail", "-t", "-i"],
    },
}

# The notes hub auto adds to a member's hub section live in sections.py with the section itself.

USAGE = """usage: ./hub auto COMMAND [args]

for people (any login node; the state lives in auto/ on the shared file system)
  status                       loop, budget used, claims, holds, questions, proposals (default)
  start [--foreground]         start the loop in a detached tmux session on this node (hub-auto-<hub>-xxxx)
  pause [--now] [--wait]       let the running agent finish, then wait (--now: stop it too; --wait: return
                               only when no tick or agent runs, e.g. before editing a charter or config.toml)
  resume                       go on; starts the loop on this node when none is running
  stop [--now] [--force]       end the loop (--force: also kill it when it runs on this node)
  kick                         run the next tick now instead of at the next interval
  tick [--dry-run] [--project P] [--no-agent] [--no-sync]
                               one tick in this terminal (--dry-run: only show the worklist)
  usage [--days N] [--no-runs] what auto did: ticks, agents, submissions, questions, claims, and who
                               wrote up the runs that finished (auto, people, nobody)
  enable NAME [--no-analyze] [--no-continue] [--no-derive] [--no-branch] [--total CORE_H]
  disable NAME                 choose the projects auto works on (auto/config.toml)
  hold TARGET --why TEXT [--submits-only]
                               keep auto away from PROJECT or PROJECT/RUN (--submits-only: it still
                               analyses and writes up, but submits nothing there);  unhold TARGET
  claim PROJECT/RUN --why TEXT [--hours H] [--session TEXT]
                               hold one run for yourself until H hours (default 12) after it finishes
  release PROJECT/RUN | --all  drop claims; also lets auto try a deferred or given-up run again
  proposals [--all]            proposals waiting for you, with the state of their runs now (--all: closed ones too)
  approve N [--yes]            submit the runs of proposal N (or let the next tick make them)
  reject N [--keep-runs]       drop proposal N (and delete its created runs)
                               (a tick closes an open proposal whose runs were all submitted or deleted without it)
  cancel [--yes]               runo cancel every simulation auto submitted that waits or runs
  report [-n N]                the last N tick reports
  digest [--no-send] [--to ADDRESS]
                               write and send the daily mail now ([digest] in auto/config.toml; the loop sends
                               it once a day at "at"); --no-send only writes auto/digest/DATE/mail.md
  log [-f] [-n N]              the loop's own log

research mode (a project with mode = "research" and a [research.NAME] table in auto/config.toml)
  research init NAME           make research/CHARTER.md (skeleton), PLAN.md, INBOX.md, weekly/ (never overwrites)
  research status NAME         the project's research budget and state
  research finish NAME --why TEXT
                               end the research before the term does: nothing more is submitted, the final
                               report follows when the agent's own runs are done
  research extend NAME --end DATE [--term CORE_H] [--week CORE_H]
                               after the final report (or to take back a finish): a new end and limits; the
                               report moves to research/reports/ (not while a tick runs)
  research close NAME          after the final report: back to the safety net
  tell NAME TEXT               add a dated line to NAME's research/INBOX.md; the next tick reads it
  readers [--check [NAME...]]  the models of the read-only roles (review, directions) and which are left out;
                               --check asks each for one word and lifts or sets the leave-out

for the agent inside a tick (run in its project)
  submit RUN... --kind continue|derive|approved|branch|research|smoke --basis TEXT [--proposal N]
                [--branch-of RUN] [--smoke RUN] [--check] [--supersedes N]...
  cancel-own RUN... --why TEXT  stop auto's own waiting or running runs (research-mode projects)
  finish --why TEXT            research mode: the charter's way to end is met (the picture is drawn, the term's
                               core-hours are spent); nothing more is submitted and the final report follows
  propose --kind continue|derive|other --title TEXT --why TEXT [--run RUN]... [--core-h N] [--supersedes N]...
                               (--supersedes N: this proposal or submission takes the place of open proposal N,
                               which is closed)
  defer RUN... --why TEXT      leave runs to the person (a question); release lifts it
"""


class AutoError(Exception):
    """A problem to report in one line, without a traceback."""


# ---------------------------------------------------------------- time, files, locks

def now() -> datetime:
    return datetime.now().astimezone()


def stamp(when: datetime | None = None) -> str:
    return (when or now()).isoformat(timespec="seconds")


def parse_time(text: object) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return when if when.tzinfo else when.astimezone()


def hm(text: object) -> str:
    """``MM-DD HH:MM`` of a time stamp, for the status lines."""
    when = parse_time(text)
    return when.strftime("%m-%d %H:%M") if when else "-"


def ago(when: datetime | None) -> str:
    if when is None:
        return "?"
    seconds = int((now() - when).total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if abs(seconds) >= size:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{HOST}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    temporary.replace(path)


def try_lock(name: str, block: bool = False):
    """An exclusive flock on ``auto/NAME``, or ``None`` when another process holds it.

    Coordination across hosts requires a shared filesystem with cross-host flock support.
    The kernel releases the lock when the process exits, even after a crash.
    """
    AUTO.mkdir(parents=True, exist_ok=True)
    handle = open(AUTO / name, "a+")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
    except OSError:
        handle.close()
        return None
    return handle


def unlock(handle) -> None:
    try:
        fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        handle.close()


class Locked:
    """``with Locked("x.lock"):`` waits for the lock."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.handle = None

    def __enter__(self):
        self.handle = try_lock(self.name, block=True)
        if self.handle is None:
            raise AutoError(f"cannot lock auto/{self.name}")
        return self.handle

    def __exit__(self, *exc) -> None:
        unlock(self.handle)


def log(message: str) -> None:
    print(f"{stamp()} {message}", flush=True)


# ---------------------------------------------------------------- configuration

def ensure_config() -> Path:
    path = AUTO / "config.toml"
    if not path.exists():
        AUTO.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TEMPLATES / "auto_config.toml", path)
    return path


def load_config() -> dict:
    """auto/config.toml over the defaults; a table given in the file replaces the default one."""
    path = AUTO / "config.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    config = {}
    for section, default in DEFAULTS.items():
        given = data.get(section, {})
        config[section] = {**default, **given} if isinstance(given, dict) else default
    return config


def project_settings(config: dict, name: str) -> dict | None:
    """What auto does in project NAME, or None when it is not enabled.

    Keys left out of a hand-written table mean: analyse, but submit nothing. ``branch`` (carry out
    a branch the person approved in a run's note) follows ``continue`` or ``derive`` unless given.
    A project set aside in the hub (./hub defer / archive) counts as not enabled until ./hub
    restore; its table stays.
    """
    table = config["projects"].get(name)
    if not isinstance(table, dict) or not table.get("enabled", True) or name in shelved_projects(HUB):
        return None
    settings = {
        "analyze": bool(table.get("analyze", True)),
        "continue": bool(table.get("continue", False)),
        "derive": bool(table.get("derive", False)),
        "total": table.get("total"),
    }
    settings["branch"] = bool(table.get("branch", settings["continue"] or settings["derive"]))
    return settings


def enabled(config: dict) -> list[str]:
    return [name for name in sorted(config["projects"]) if project_settings(config, name)]


def toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value), ensure_ascii=False)


def set_project_table(name: str, table: dict | None) -> None:
    """Write (or with None remove) ``[projects.NAME]`` in auto/config.toml, keeping the rest."""
    path = ensure_config()
    text = path.read_text(encoding="utf-8")
    block = re.compile(rf"^\[projects\.{re.escape(name)}\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|$))*", re.M)
    new = ""
    if table is not None:
        new = f"[projects.{name}]\n" + "".join(f"{k} = {toml_value(v)}\n" for k, v in table.items()) + "\n"
    if block.search(text):
        text = block.sub(lambda _: new, text, count=1)
    elif table is not None:
        text = text.rstrip("\n") + "\n\n" + new
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
    tomllib.loads(path.read_text(encoding="utf-8"))  # fail loudly rather than leave a broken file


# ---------------------------------------------------------------- members and runs

def members() -> dict[str, Path]:
    """Every member, with those set aside: what auto submitted there still counts and can be cancelled."""
    return {path.name: path.resolve() for path in member_paths(HUB, shelved=True)}


def member(name: str) -> Path:
    found = members().get(name)
    if found is None:
        raise AutoError(f"{name} is not a member project of {HUB}")
    return found


def here(name: str = "") -> tuple[str, Path]:
    """The project an agent command acts in: --project, the tick's project, or the cwd."""
    found = members()
    name = name or os.environ.get("HUB_AUTO_PROJECT", "")
    if name:
        if name not in found:
            raise AutoError(f"{name} is not a member project of {HUB}")
        return name, found[name]
    cwd = Path.cwd().resolve()
    for each, path in found.items():
        if cwd == path or path in cwd.parents:
            return each, path
    raise AutoError("run this inside a member project, or give --project NAME")


def split_target(text: str) -> tuple[str, str]:
    """``PROJECT/RUN``, ``PROJECT``, or ``RUN`` in the current project."""
    if "/" in text:
        project, run = text.split("/", 1)
        return project, run
    if text in members():
        return text, ""
    return here()[0], text


def runo(project: Path, *args: str, timeout: float = 600, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["runo", *args], cwd=project, capture_output=True, text=True, timeout=timeout,
        env={**(env if env is not None else os.environ), "COLUMNS": "200"},
    )


def tool_of(project: Path) -> str:
    """The member's command line tool: ``runo`` (runops) or ``obso`` (obsops, analysis only)."""
    return member_tool(project) or "runo"


def member_cmd(project: Path, *args: str, timeout: float = 600) -> subprocess.CompletedProcess:
    """``runo`` or ``obso`` ARGS in the project, whichever it is worked with."""
    return subprocess.run(
        [tool_of(project), *args], cwd=project, capture_output=True, text=True, timeout=timeout,
        env={**os.environ, "COLUMNS": "200"},
    )


def list_runs(project: Path) -> list[dict]:
    """Every run in view (not archived, not scratch): ``runo list --all --brief --json``, ``obso list --brief --json``."""
    tool = tool_of(project)
    args = ["list", "--all", "--brief", "--json"] if tool == "runo" else ["list", "--brief", "--json"]
    try:
        res = member_cmd(project, *args)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AutoError(f"{tool} list in {project}: {exc}") from None
    if res.returncode != 0:
        raise AutoError(f"{tool} list in {project} failed: {(res.stderr or res.stdout).strip()[-300:]}")
    try:
        data = json.loads(res.stdout)
    except ValueError:
        raise AutoError(f"{tool} list in {project} printed no JSON") from None
    return data if isinstance(data, list) else []


def manifest(project: Path, run_dir: str) -> dict:
    """A run's manifest.toml. An obsops manifest gets the ``origin.created_by`` it lacks (see OBSOPS_OWN)."""
    if not run_dir:
        return {}
    try:
        data = tomllib.loads((project / run_dir / "manifest.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    if "origin" not in data and member_tool(project) == "obso":
        why = str(data.get("run", {}).get("why", "") or "").lstrip()
        data["origin"] = {"created_by": CREATOR if why.startswith(OBSOPS_OWN) else ""}
    return data


def clean_env() -> dict:
    """The environment without auto's wrappers: for runo submit and the real sbatch."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("HUB_AUTO_")}
    shims = (AUTO / "bin").resolve()
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if p and Path(p).resolve() != shims
    )
    return env


# ---------------------------------------------------------------- core-hours

def walltime_hours(text: object) -> float:
    match = re.fullmatch(r"(?:(\d+)-)?(\d+):([0-5]\d):([0-5]\d)", str(text).strip())
    if not match:
        return 0.0
    days, hours, minutes, seconds = (int(g) if g else 0 for g in match.groups())
    return days * 24 + hours + minutes / 60 + seconds / 3600


def job_cores(job: dict) -> int:
    """Physical cores of a run's job, as runops counts them for --rsc: processes × cores."""
    processes = int(job.get("processes", job.get("ntasks", 1)) or 1)
    cores = int(job.get("cores", job.get("cpus_per_task", job.get("threads", 1))) or 1)
    return max(processes * cores, 1)


def reserved(job: dict) -> float:
    """The most a run's job can use: cores × walltime."""
    return job_cores(job) * walltime_hours(job.get("walltime", ""))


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


def used(data: dict) -> float:
    """Core-hours a run has used: cores × the hours of its attempts (a running one up to now)."""
    job = data.get("job", {})
    return job_cores(job) * sum(attempt_hours(attempt, job) for attempt in job.get("attempts", []) or [])


# ---------------------------------------------------------------- ledger

def ledger_add(**event) -> dict:
    event = {"at": stamp(), **event}
    with Locked("ledger.lock"):
        with open(AUTO / "ledger.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def ledger() -> list[dict]:
    try:
        lines = (AUTO / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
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
    """``show_my_time``'s allocated and remaining time, cached in auto/allocation.json."""
    cache = AUTO / "allocation.json"
    if fresh:
        try:
            res = subprocess.run(["show_my_time"], capture_output=True, text=True, timeout=60)
            text = res.stdout
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        given = re.search(r"Allocated time\s*:\s*([\d.]+)", text)
        left = re.search(r"Remaining time\s*:\s*(-?[\d.]+)", text)
        if given and left and float(given.group(1)) > 0:
            data = {"at": stamp(), "allocated": float(given.group(1)), "remaining": float(left.group(1))}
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


# ---------------------------------------------------------------- claims, holds, deferrals

TICK_ID = re.compile(r"T\d{8}-\d{6}")


def is_tick(holder: object) -> bool:
    return bool(TICK_ID.fullmatch(str(holder or "")))


def finish_time(data: dict) -> datetime | None:
    """When the last attempt in a run's manifest finished; None while it waits or runs."""
    attempts = data.get("job", {}).get("attempts") or [{}]
    return parse_time(attempts[-1].get("finished_at", ""))


def proc_stat(pid: int) -> list[str] | None:
    """Fields of /proc/PID/stat after the command name: [state, ppid, ...]; None when gone."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return text.rsplit(")", 1)[1].split()


def session_hint() -> dict:
    """The agent session (a claude or codex process) this command runs under, if any."""
    pid = os.getppid()
    for _ in range(16):
        fields = proc_stat(pid) if pid > 1 else None
        if fields is None:
            break
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
        except OSError:
            break
        if comm in ("claude", "codex"):
            return {"host": HOST, "pid": pid, "agent": comm, "start": fields[19], "cwd": os.getcwd()}
        pid = int(fields[1])
    return {}


def session_alive(info: dict) -> bool | None:
    """Whether a claim's session still runs; None when this node cannot tell."""
    if not isinstance(info, dict) or info.get("host") != HOST or not info.get("pid"):
        return None
    fields = proc_stat(int(info["pid"]))
    return fields is not None and fields[19] == str(info.get("start"))


def claim_file(project: str, run: str) -> Path:
    return AUTO / "claims" / project / f"{run}.json"


def drop_claim(path: Path, data: object, why: str) -> None:
    """Remove a claim that ended; a person's claim leaves a line in the ledger."""
    try:
        path.unlink()
    except FileNotFoundError:
        return  # someone else removed it first
    if isinstance(data, dict) and not is_tick(data.get("holder")):
        ledger_add(event="claim-ended", project=data.get("project", ""), run=data.get("run", ""),
                   holder=data.get("holder", ""), why=why)


def claims() -> list[dict]:
    """Live claims; the ones past their last hour are removed on the way."""
    found = []
    for path in sorted((AUTO / "claims").glob("*/*.json")):
        data = read_json(path, None)
        until = parse_time(data.get("until", "")) if isinstance(data, dict) else None
        if until is None or until < now():
            drop_claim(path, data, "past its last hour")
            continue
        found.append(data)
    return found


def claim(project: str, run: str, holder: str, hours: float, why: str = "", *,
          after_end: bool = False, max_days: float = 7, session: dict | None = None) -> dict:
    """Hold PROJECT/RUN for HOLDER.

    Without ``after_end`` the claim lasts HOURS from now (a tick's own claims). With it, the claim
    lasts until HOURS after the run finishes (or after the claim, if that is later), and at most
    MAX_DAYS from now; a claim whose session has ended on this node ends with the run.
    """
    data = {"project": project, "run": run, "holder": holder, "at": stamp(), "why": why}
    if after_end:
        data.update(until=stamp(now() + timedelta(days=max_days)), after_end_hours=hours)
    else:
        data["until"] = stamp(now() + timedelta(hours=hours))
    if session:
        data["session"] = session
    write_json(claim_file(project, run), data)
    return data


def claim_end(data: dict, ended: datetime | None) -> tuple[datetime | None, str]:
    """When a claim ends, given when its run finished (None: not yet), and why if it has ended."""
    until = parse_time(data.get("until", ""))
    if until is None or until < now():
        return None, "past its last hour"
    after = data.get("after_end_hours")
    if after is None or ended is None:
        return until, ""
    if session_alive(data.get("session") or {}) is False:
        return None, "the session that claimed it has ended and the run has finished"
    start = max(ended, parse_time(data.get("at", "")) or ended)
    end = min(until, start + timedelta(hours=float(after)))
    return (end, "") if end > now() else (None, f"{float(after):g} h after the run finished")


def claimed_by_other(project: str, run: str, holder: str, ended: datetime | None = None) -> str:
    """Why RUN is someone else's for now; "" when it is free. A claim that has ended is removed."""
    path = claim_file(project, run)
    data = read_json(path, None)
    if not isinstance(data, dict) or data.get("holder") == holder:
        return ""
    end, why = claim_end(data, ended)
    if end is None:
        drop_claim(path, data, why)
        return ""
    reason = f"claimed by {data.get('holder')} until {hm(stamp(end))}"
    return reason + (f" ({data['why']})" if data.get("why") else "")


def describe_claim(data: dict) -> str:
    until = hm(data.get("until"))
    if data.get("after_end_hours") is not None:
        when = f"until {float(data['after_end_hours']):g} h after the run finishes (at most {until})"
    else:
        when = f"until {until}"
    session = data.get("session") or {}
    alive = session_alive(session)
    who = data.get("holder", "?")
    if session:
        who += f" [{session.get('agent')} pid {session.get('pid')}{'' if alive is not False else ', ended'}]"
    return f"{data.get('project')}/{data.get('run')} by {who} {when}" + (f": {data['why']}" if data.get("why") else "")


def release(project: str = "", run: str = "", holder: str = "") -> int:
    count = 0
    for path in (AUTO / "claims").glob(f"{project or '*'}/{run or '*'}.json"):
        data = read_json(path, {})
        if holder and data.get("holder") != holder:
            continue
        path.unlink(missing_ok=True)
        count += 1
    return count


def holds() -> dict:
    data = read_json(AUTO / "holds.json", {})
    return data if isinstance(data, dict) else {}


def held(project: str, run: str = "", submits: bool = False) -> str:
    """Why auto leaves PROJECT (or PROJECT/RUN) alone; "" when it does not.

    A hold with ``scope = "submits"`` only stops submissions: it counts when SUBMITS is true.
    """
    found = holds()
    for key in (project, f"{project}/{run}" if run else ""):
        item = found.get(key) if key else None
        if not isinstance(item, dict):
            continue
        only_submits = item.get("scope") == "submits"
        if only_submits and not submits:
            continue
        what = "has its submissions on hold" if only_submits else "is on hold"
        return f"{key} {what} ({item.get('why') or 'no reason given'})"
    return ""


def deferred(events: list[dict], project: str) -> dict[str, dict]:
    """Runs an agent left to the person and nobody released since."""
    waiting: dict[str, dict] = {}
    for event in events:
        if event.get("project") != project:
            continue
        if event.get("event") == "defer":
            waiting[event.get("run", "")] = event
        elif event.get("event") == "release":
            if event.get("run"):
                waiting.pop(event["run"], None)
            else:
                waiting.clear()
    return waiting


def tries(events: list[dict], project: str) -> Counter:
    """How many ticks handed each run to an agent since it was last released."""
    count: Counter = Counter()
    for event in events:
        if event.get("project") != project:
            continue
        if event.get("event") == "work":
            count.update(event.get("runs", []))
        elif event.get("event") == "release":
            if event.get("run"):
                count.pop(event["run"], None)
            else:
                count.clear()
    return count


# ---------------------------------------------------------------- control and heartbeat

def control() -> dict:
    data = read_json(AUTO / "control.json", {})
    return {"want": "run", "now": False, "kick": False, **(data if isinstance(data, dict) else {})}


def set_control(**changes) -> dict:
    with Locked("control.lock"):
        data = control()
        if "want" in changes:
            data.pop("reason", None)
        data.update(changes)
        data.update(at=stamp(), by=f"{os.environ.get('USER', '?')}@{HOST}")
        write_json(AUTO / "control.json", data)
    return data


def heartbeat() -> dict:
    data = read_json(AUTO / "heartbeat.json", {})
    return data if isinstance(data, dict) else {}


def loop_alive() -> bool:
    """Whether a loop holds auto/loop.lock (on any login node)."""
    handle = try_lock("loop.lock")
    if handle is None:
        return True
    unlock(handle)
    return False


def loop_state() -> tuple[str, dict]:
    """``running``, ``hung`` (the lock is held but the heartbeat stopped) or ``stopped``."""
    beat = heartbeat()
    at = parse_time(beat.get("at", ""))
    fresh = at is not None and (now() - at).total_seconds() <= STALE
    if loop_alive():
        return ("running" if fresh else "hung"), beat
    return "stopped", beat


def running_tick() -> str:
    """A tick in progress (the loop's or one run by hand), from auto/current_tick.json."""
    handle = try_lock("tick.lock")
    if handle is not None:
        unlock(handle)
        return ""
    data = read_json(AUTO / "current_tick.json", {})
    doing = f", {data.get('state')} in {data.get('project')}" if data.get("project") else ""
    return (f"tick {data.get('tick', '?')} running on {data.get('host', '?')} (pid {data.get('pid', '?')}) "
            f"since {hm(data.get('started'))}{doing}")


def describe_loop() -> str:
    state, beat = loop_state()
    where = f"{beat.get('host', '?')} (pid {beat.get('pid', '?')}, {beat.get('session', '?')})"
    if state == "stopped":
        last = f", last seen {ago(parse_time(beat.get('at', '')))} ago on {beat.get('host')}" if beat else ""
        tick = running_tick()
        return f"loop: not running{last}" + (f"; {tick} (by hand)" if tick else "")
    if state == "hung":
        return (f"loop: HUNG? it holds auto/loop.lock on {where} but its heartbeat is "
                f"{ago(parse_time(beat.get('at', '')))} old; on that node: ./hub auto stop --force")
    doing = beat.get("state", "?")
    if doing == "waiting":
        doing = f"waiting, next tick {hm(beat.get('next_tick'))}"
    elif doing in ("agent", "sync"):
        doing = f"{doing} in {beat.get('project')} (tick {beat.get('tick')})"
    return f"loop: running on {where} — {doing}"


# ---------------------------------------------------------------- proposals

def proposals() -> list[dict]:
    found = []
    for path in sorted((AUTO / "proposals").glob("*.json")):
        data = read_json(path, None)
        if isinstance(data, dict):
            found.append(data)
    return found


def save_proposal(data: dict) -> None:
    write_json(AUTO / "proposals" / f"{int(data['id']):04d}.json", data)


def add_proposal(**fields) -> dict:
    with Locked("proposals.lock"):
        number = max((int(p.get("id", 0)) for p in proposals()), default=0) + 1
        data = {"id": number, "at": stamp(), "status": "open", **fields}
        save_proposal(data)
    return data


def proposal(number: int) -> dict:
    data = read_json(AUTO / "proposals" / f"{int(number):04d}.json", None)
    if not isinstance(data, dict):
        raise AutoError(f"no proposal #{number}")
    return data


def close_proposal(item: dict, by: str, why: str, *, runs: dict[str, str] | None = None,
                   superseded_by: int | None = None) -> None:
    """Mark ITEM superseded: it waits for nobody any more (unlike rejected, nobody turned it down)."""
    item.update(status="superseded", decided_at=stamp(), closed_by=by, closed_why=why)
    if runs is not None:
        item["run_states"] = runs
    if superseded_by is not None:
        item["superseded_by"] = superseded_by
    save_proposal(item)
    ledger_add(event="supersede", tick=by if is_tick(by) else "", project=item.get("project", ""),
               proposal=item["id"], by=by, why=why, **({"runs": runs} if runs is not None else {}),
               **({"superseded_by": superseded_by} if superseded_by is not None else {}))


def settle_proposals(name: str, runs: list[dict], by: str) -> list[str]:
    """Close NAME's open proposals whose runs all went ahead without them (submitted by a gate or a person,
    or deleted): nothing in them waits for approval. One with some runs still created stays open."""
    if not runs:
        return []   # an empty list says nothing about the proposal's runs
    known = {r["id"]: r.get("status") or "?" for r in runs}
    notes = []
    for item in proposals():
        if item.get("project") != name or item.get("status") != "open" or not item.get("runs"):
            continue
        states = {rid: known.get(rid, "gone") for rid in item["runs"]}
        if "created" in states.values():
            continue
        why = "its runs went ahead without it: " + ", ".join(f"{rid} {state}" for rid, state in states.items())
        close_proposal(item, by, why, runs=states)
        notes.append(f"{name}: closed proposal #{item['id']} ({item.get('title')}); {why}")
    return notes


def to_supersede(name: str, numbers: list[int], keep: int | None = None) -> list[dict]:
    """The open proposals of NAME that --supersedes names; refuses anything else before a thing is done."""
    found = []
    for number in dict.fromkeys(numbers):
        item = proposal(number)
        if number == keep or item.get("project") != name or item.get("status") != "open":
            raise AutoError(f"--supersedes {number}: proposal #{number} is {item.get('status')} in "
                            f"{item.get('project')}; only another open proposal of {name} can be superseded")
        found.append(item)
    return found


def run_states(items: list[dict]) -> dict[str, dict[str, str] | None]:
    """{project: {run: its status now}} for the projects of ITEMS that have runs (None when runo list fails)."""
    out: dict[str, dict[str, str] | None] = {}
    for name in sorted({p.get("project", "") for p in items if p.get("runs")}):
        try:
            out[name] = {r["id"]: r.get("status") or "?" for r in list_runs(member(name))}
        except AutoError:
            out[name] = None
    return out


def went_ahead(item: dict, states: dict[str, dict[str, str] | None]) -> list[str] | None:
    """The runs of ITEM that are no longer created (None when their state is unknown)."""
    known = states.get(item.get("project", ""))
    if known is None or not item.get("runs"):
        return None
    return [rid for rid in item["runs"] if known.get(rid, "gone") != "created"]


def runs_line(item: dict, states: dict[str, dict[str, str] | None]) -> str:
    """The runs of a proposal and their state now, and what that means for the person."""
    runs = item.get("runs") or []
    if not runs:
        return ""
    known = states.get(item.get("project", ""))
    text = "runs: " + ", ".join(f"{rid} {known.get(rid, 'gone') if known is not None else '?'}" for rid in runs)
    ahead = went_ahead(item, states)
    if item.get("status") != "open" or not ahead:
        return text
    if len(ahead) == len(runs):
        return (text + f" — none waits for approval: they went ahead without the proposal (the next tick closes it; "
                f"./hub auto reject {item['id']} --keep-runs closes it now)")
    return (text + f" — {len(ahead)} of {len(runs)} went ahead without the proposal; approve refuses while they are "
            f"not created (./hub auto reject {item['id']} --keep-runs, then runo submit the rest if still wanted)")


# ---------------------------------------------------------------- the gate

def flat_params(value, prefix: str = "") -> dict:
    """Params as dotted keys, the form of case params and ``--set``: ``jobcon.nstep``, ``species.0.wp``.

    Adapters record params either flat (beach: ``run.batch_count``) or as nested tables
    (emses: ``jobcon = {nstep = ...}``); both come out the same. A list of tables is indexed,
    any other list is one value.
    """
    if isinstance(value, dict):
        items = [(str(k), v) for k, v in value.items()]
    elif isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        items = [(str(i), v) for i, v in enumerate(value)]
    else:
        return {prefix: value}
    out: dict = {}
    for key, sub in items:
        out.update(flat_params(sub, f"{prefix}.{key}" if prefix else key))
    return out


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
    runtime = {"scheduler", "job_id", "attempt", "attempts", "submitted_at", "finished_at",
               "last_slurm_state", "exit_code", "pending_reason"}
    job = [k for k in set(pj) | set(cj) if k not in (allowed | runtime) and pj.get(k) != cj.get(k)]
    if job:
        problems.append(f"job settings other than {', '.join(sorted(allowed - set(LAYOUT_KEYS)))} differ: {', '.join(sorted(job))}")
    return problems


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
                    holder: str, before: datetime | None = None) -> tuple[dict | None, set[str], list[str]]:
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
    approval["spent_runs"] = spent_under(project, by_id, set(run_ids), approval, branch_of)
    return approval, named, problems


def spent_under(project: Path, by_id: dict[str, dict], asked: set[str], approval: dict, branch_of: str) -> dict[str, float]:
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
            spent[rid] = reserved(data.get("job", {}))
    return spent


# ---------------------------------------------------------------- readers
# Research mode has three roles. The experiments (analysis, plans, submissions) are run by
# ``[auto] runner``. The two read-only roles, the review (点検) and the directions (聞き役: where
# the research could become interesting), may be given to other models, so that the research is
# read by more than the model that runs it. ``[readers.NAME]`` in auto/config.toml names a model
# and how to call it:
#
#   kind = "codex"   the runner's command line with --sandbox read-only (reads the project itself)
#   kind = "claude"  ``claude -p`` with only the Read, Grep and Glob tools (reads the project itself)
#   kind = "agy"     ``agy -p`` (Antigravity; no read-only switch), run in a copy of the project's
#                    records under the tick's directory
#
# A reader ``codex`` (the runner itself) is always there. A reader whose command is missing, or
# that failed (not signed in, a usage limit, a timeout, an answer not in the asked form) is left
# out for ``reader_retry_hours`` and the role goes on with the others (auto/readers.json).

READER_KINDS: dict[str, list[str]] = {"codex": [], "claude": ["claude"], "agy": ["agy"]}
READER_KEYS = {"kind", "command", "args", "timeout_min"}
READER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]*")
PICK = random.Random()
# what a reader without a read-only mode gets to read (a copy; simulation output stays out)
READER_COPY_DIRS = ("research", "analysis", "notes")
READER_COPY_SKIP_DIRS = {"logs", "__pycache__", ".git", "node_modules"}
READER_COPY_SKIP_SUFFIXES = {".h5", ".hdf5", ".nc", ".npy", ".npz", ".bin", ".pyc", ".pkl", ".out", ".err", ".mp4"}
READER_COPY_FILE_MAX = 3 * 1024 * 1024
READER_COPY_TOTAL_MAX = 400 * 1024 * 1024


def reader_table(config: dict) -> dict[str, dict]:
    """The readers by name: ``codex`` (the runner) and those of ``[readers.NAME]``."""
    settings = config["auto"]
    timeout = settings["reader_timeout_min"]
    table = {"codex": {"kind": "codex", "command": list(settings["runner"]), "args": list(settings["runner_args"]),
                       "timeout_min": timeout}}
    problems = []
    for name, spec in (config.get("readers") or {}).items():
        if not isinstance(spec, dict):
            problems.append(f"[readers.{name}] must be a table")
            continue
        if not READER_NAME.fullmatch(name):
            problems.append(f"[readers.{name}]: a reader's name is letters, digits, _ and .")
            continue
        problems += [f"[readers.{name}]: unknown key {k}" for k in sorted(set(spec) - READER_KEYS)]
        kind = spec.get("kind", name if name in READER_KINDS else "")
        if kind not in READER_KINDS:
            problems.append(f"[readers.{name}] kind = {kind!r}: write one of {', '.join(READER_KINDS)}")
            continue
        own = kind == "codex" and "command" not in spec  # the runner with other arguments, e.g. another model
        command = spec.get("command", settings["runner"] if kind == "codex" else READER_KINDS[kind])
        args = spec.get("args", settings["runner_args"] if own else [])
        limit = spec.get("timeout_min", timeout)
        if (not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command)
                or not isinstance(args, list) or not all(isinstance(a, str) for a in args)):
            problems.append(f"[readers.{name}]: command and args are lists of strings")
            continue
        if not is_number(limit) or limit <= 0:
            problems.append(f"[readers.{name}]: timeout_min must be a number > 0")
            continue
        table[name] = {"kind": kind, "command": list(command), "args": list(args), "timeout_min": limit}
    if problems:
        raise AutoError("auto/config.toml: " + "; ".join(problems))
    return table


def reader_blocks() -> dict:
    data = read_json(AUTO / "readers.json", {})
    return data if isinstance(data, dict) else {}


def reader_block(config: dict, reader: str, why: str) -> None:
    """Leave READER out for reader_retry_hours (it failed: no sign-in, a usage limit, a timeout, …)."""
    with Locked("readers.lock"):
        data = reader_blocks()
        data[reader] = {"until": stamp(now() + timedelta(hours=float(config["auto"]["reader_retry_hours"]))),
                        "why": " ".join(why.split())[:300], "at": stamp()}
        write_json(AUTO / "readers.json", data)


def reader_clear(reader: str) -> None:
    with Locked("readers.lock"):
        data = reader_blocks()
        if data.pop(reader, None) is not None:
            write_json(AUTO / "readers.json", data)


def reader_unusable(spec: dict, block: dict | None, at: datetime | None = None) -> str:
    """Why a reader is left out now, or "" when it can be asked."""
    program = spec["command"][0]
    if shutil.which(program) is None:
        return f"{program} is not installed (not on PATH)"
    until = parse_time((block or {}).get("until", ""))
    if until and until > (at or now()):
        return f"left out until {hm(block['until'])} ({block.get('why', '')})"
    return ""


def pick_readers(config: dict, names: list[str], shuffle: bool) -> tuple[list[str], list[str]]:
    """The readers of NAMES that can be asked now (in a random order with SHUFFLE), and notes on the rest."""
    table = reader_table(config)
    blocks = reader_blocks()
    usable, notes = [], []
    for reader in dict.fromkeys(names or ["codex"]):
        why = reader_unusable(table[reader], blocks.get(reader))
        if why:
            notes.append(f"reader {reader}: {why}")
        else:
            usable.append(reader)
    if shuffle:
        PICK.shuffle(usable)
    return usable, notes


def reader_copy(project: Path, dest: Path) -> int:
    """Copy the project's records (top-level text, research/, analysis/, notes/) to DEST; returns the bytes."""
    total = 0
    dest.mkdir(parents=True, exist_ok=True)

    def take(source: Path, target: Path) -> None:
        nonlocal total
        try:
            size = source.stat().st_size
        except OSError:
            return
        if (source.suffix.lower() in READER_COPY_SKIP_SUFFIXES or size > READER_COPY_FILE_MAX
                or total + size > READER_COPY_TOTAL_MAX):
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(source, target)
        except OSError:
            return
        total += size

    for item in sorted(project.iterdir()):
        if item.is_file() and item.suffix.lower() in (".md", ".toml", ".txt"):
            take(item, dest / item.name)
    for top in READER_COPY_DIRS:
        for root, dirs, files in os.walk(project / top):
            dirs[:] = sorted(d for d in dirs if d not in READER_COPY_SKIP_DIRS and not d.startswith("."))
            for name in sorted(files):
                source = Path(root) / name
                take(source, dest / source.relative_to(project))
    return total


# ---------------------------------------------------------------- research mode
#
# A project with ``mode = "research"`` in ``[projects.NAME]`` is one where auto's agent leads the
# work within a charter the person wrote (``research/CHARTER.md``) and the limits of
# ``[research.NAME]``. The agent wakes for its own finished runs (no quiet hours), an early check
# of a run that does not move, a plan when nothing of its own waits or runs (or PLAN.md has a
# queue), the weekly review, a line the person wrote in INBOX.md, and runs or LOG entries people
# added. People work in the project too: the agent writes up their finished runs as it does its
# own but never continues or cancels them, and they are outside the research budget. ``autonomy`` is the share of
# the week's and the term's core-hours it may submit on its own; beyond that it proposes.
# With ``wake_min`` the loop looks at the queue every that many minutes between ticks and runs a
# tick in that project alone as soon as one of auto's own jobs has left it.

RESEARCH_KINDS = ("research", "smoke")
AUTONOMOUS_KINDS = ("continue", "derive", "branch", "research", "smoke")
SUBMIT_KINDS = ("continue", "derive", "approved", "branch", "research", "smoke")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
RESEARCH_DEFAULTS: dict = {
    "charter": "research/CHARTER.md", "base_run": "", "start": "", "end": "", "partitions": [],
    "autonomy": 0.3, "week_core_h": 0, "term_core_h": 0, "per_run_core_h": 0, "per_tick_core_h": 0,
    "smoke_core_h": 20, "max_cores": 0, "plan_min_hours": 6, "weekly": "Mon 09:00",
    "agent_minutes_per_day": 240, "early_check_min": 30, "wake_min": 0, "review_hours": 24,
    "review_readers": [], "directions_hours": 72, "directions_readers": [], "fixed": {},
    "paper": "", "paper_hours": 72, "wrapup_days": 3, "final_wait_days": 2,
}
RESEARCH_REMOVED = ("free", "ranges")  # until 0.6: keys a run might change from the base run, and their ranges
RESEARCH_NUMBERS = ("autonomy", "week_core_h", "term_core_h", "per_run_core_h", "per_tick_core_h", "smoke_core_h",
                    "max_cores", "plan_min_hours", "agent_minutes_per_day", "early_check_min", "wake_min",
                    "review_hours", "directions_hours", "paper_hours", "wrapup_days", "final_wait_days")
SMOKE_PASS = re.compile(r"^\s*(?:\[[^\]]*\]\s*)?smoke\s*合格\s*[:：]")
MISSING = object()


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def same_value(a: object, b: object) -> bool:
    if is_number(a) and is_number(b):
        return a == b or abs(float(a) - float(b)) <= 1e-9 * max(abs(float(a)), abs(float(b)))
    return a == b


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
    data = read_json(AUTO / "research" / f"{name}.json", {})
    return data if isinstance(data, dict) else {}


def save_research_state(name: str, data: dict) -> None:
    write_json(AUTO / "research" / f"{name}.json", data)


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
    analysis = rs["name"] in found and member_tool(found[rs["name"]]) == "obso"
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
    if want and file_sha(AUTO / "config.toml") != want:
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
    if member_tool(project) == "obso":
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
    return [] if rs is None else [AUTO / "config.toml", project / rs["charter"]]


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


def research_budget_text(config: dict, rs: dict, tick: str = "") -> str:
    spent = research_usage(config, rs, tick=tick)
    share = float(rs["autonomy"])
    days_left = max((rs["end_at"] - now()).total_seconds() / 86400, 0.0)
    return "\n".join([
        f"- 自律の枠（autonomy {share:g}）: 直近 {config['budget']['window_days']:g} 日 {spent['week_auto']:,.0f} / "
        f"{share * rs['week_core_h']:,.0f}、期間 {spent['term_auto']:,.0f} / {share * rs['term_core_h']:,.0f}。"
        f"残り {max(autonomous_left(rs, spent), 0):,.0f}。超える分は提案にする",
        f"- この project の全体（承認された提案を含む）: 週 {spent['week_all']:,.0f} / {rs['week_core_h']:,.0f}、"
        f"期間 {spent['term_all']:,.0f} / {rs['term_core_h']:,.0f}",
        f"- 1 本の上限 {rs['per_run_core_h']:,.0f}（smoke は {rs['smoke_core_h']:g}）"
        + (f"、1 回の tick {rs['per_tick_core_h']:,.0f}（この tick で投入済み {spent['tick']:,.0f}）"
           if rs["per_tick_core_h"] else ""),
        f"- partition: {', '.join(rs['partitions'])}。この project の待機・実行中のコア {spent['active_cores']}"
        + (f" / {rs['max_cores']:g}" if rs["max_cores"] else ""),
        f"- 期間: {rs['start']} 〜 {rs['end']}（残り {days_left:.1f} 日）",
    ])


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


def gate(config: dict, name: str, project: Path, run_ids: list[str], kind: str,
         number: int | None = None, holder: str = "", branch_of: str = "",
         smoke: str = "") -> tuple[list[dict], list[str]]:
    """The submissions RUN_IDS would make, and every reason they may not. Submits nothing."""
    problems: list[str] = []
    settings = project_settings(config, name)
    rs, bad = research_or_note(config, name)
    if bad:
        problems.append(bad)
    if kind in RESEARCH_KINDS and rs is None and not bad:
        problems.append(f"--kind {kind} is for research-mode projects; {name} is not one (mode = \"research\")")
    problems += gate_config_problems(project, rs)
    if settings is None and name in shelved_projects(HUB):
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
        approval, named, more = branch_problems(name, project, by_id, run_ids, branch_of, holder,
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
        cost, hours, cores = reserved(job), walltime_hours(job.get("walltime", "")), job_cores(job)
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
                spent = used(parent_data)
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
            "partition": job.get("partition", ""), "cores": cores, "walltime_h": round(hours, 3),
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
        left = allocation(fresh=True) or allocation(fresh=False)
        if left is None:
            problems.append(f"show_my_time gave no remaining time; nothing goes to {', '.join(sorted(floors))}")
        elif left["remaining"] < float(budget["floor_fraction"]) * left["allocated"]:
            problems.append(f"show_my_time: {left['remaining']:,.0f} of {left['allocated']:,.0f} days left "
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


# ---------------------------------------------------------------- sbatch / tssrun wrapper

SBATCH_FLAGS = {
    "--parsable", "--test-only", "-W", "--wait", "-H", "--hold", "-Q", "--quiet", "--requeue",
    "--no-requeue", "--exclusive", "-v", "--verbose", "-h", "--help", "-V", "--version", "--usage",
    "--ignore-pbs", "--spread-job", "--use-min-nodes", "-O", "--overcommit", "--contiguous",
    "--get-user-env", "--no-kill", "-k",
}
INFO_FLAGS = {"-h", "--help", "-V", "--version", "--usage", "--test-only"}
SBATCH_NAMES = {
    "-p": "partition", "--partition": "partition", "-t": "time", "--time": "time", "--rsc": "rsc",
    "-n": "ntasks", "--ntasks": "ntasks", "-c": "cpus", "--cpus-per-task": "cpus", "--wrap": "wrap",
}


def parse_options(args: list[str], flags: set[str]) -> tuple[dict[str, str], list[str]]:
    """Leading options of a command line as {option: value}, and the rest from the first operand."""
    found: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return found, args[i + 1:]
        if not arg.startswith("-") or arg == "-":
            return found, args[i:]
        if arg in flags:
            found[arg] = ""
            i += 1
        elif arg.startswith("--") and "=" in arg:
            key, _, value = arg.partition("=")
            found[key] = value
            i += 1
        elif not arg.startswith("--") and len(arg) > 2:
            found[arg[:2]] = arg[2:]
            i += 1
        else:
            found[arg] = args[i + 1] if i + 1 < len(args) else ""
            i += 2
    return found, []


def directives(script: Path) -> list[str]:
    """The ``#SBATCH`` options of a job script (Slurm reads them up to the first command)."""
    words: list[str] = []
    try:
        lines = script.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return words
    for line in lines[1:] if lines and lines[0].startswith("#!") else lines:
        text = line.strip()
        if not text:
            continue
        if not text.startswith("#"):
            break
        if text.startswith("#SBATCH"):
            try:
                words += shlex.split(text[len("#SBATCH"):], comments=True)
            except ValueError:
                continue
    return words


def slurm_hours(text: str, tssrun: bool = False) -> float:
    """Hours of a Slurm time limit (minutes, M:S, H:M:S, D-H[:M[:S]]); tssrun -t is H:M."""
    text = text.strip()
    if not text or text.upper() in ("UNLIMITED", "INFINITE", "-1"):
        return float("inf")
    try:
        if tssrun:
            parts = [int(x) for x in text.split(":")]
            return parts[0] + (parts[1] / 60 if len(parts) > 1 else 0)
        days = 0
        if "-" in text:
            head, text = text.split("-", 1)
            days = int(head)
            parts = [int(x) for x in text.split(":")] + [0, 0]
            return days * 24 + parts[0] + parts[1] / 60 + parts[2] / 3600
        parts = [int(x) for x in text.split(":")]
    except ValueError:
        return float("inf")
    if len(parts) == 1:
        return parts[0] / 60
    if len(parts) == 2:
        return parts[0] / 60 + parts[1] / 3600
    return parts[0] + parts[1] / 60 + parts[2] / 3600


def job_request(tool: str, args: list[str]) -> dict:
    """Partition, cores, hours and script of an sbatch or tssrun command line."""
    if tool == "tssrun":
        found: dict[str, str] = {}
        i = 0
        while i < len(args):
            arg = args[i]
            if arg in ("-p", "--rsc", "-t", "-stdin"):
                found[arg] = args[i + 1] if i + 1 < len(args) else ""
                i += 2
            elif arg.startswith("--rsc="):
                found["--rsc"] = arg.split("=", 1)[1]
                i += 1
            elif arg.startswith("-") and arg not in ("-sopt",):
                i += 1
            else:
                break
        request = {"partition": found.get("-p", ""), "rsc": found.get("--rsc", ""), "script": ""}
        hours = slurm_hours(found["-t"], tssrun=True) if found.get("-t") else None
    else:
        options, rest = parse_options(args, SBATCH_FLAGS)
        named = {SBATCH_NAMES[k]: v for k, v in options.items() if k in SBATCH_NAMES}
        script = rest[0] if rest and "wrap" not in named else ""
        request = {}
        if script:
            inner, _ = parse_options(directives(Path(script)), SBATCH_FLAGS)
            request.update({SBATCH_NAMES[k]: v for k, v in inner.items() if k in SBATCH_NAMES})
        request.update(named)
        request["script"] = script
        hours = slurm_hours(request["time"]) if request.get("time") else None
    if request.get("rsc"):
        fields = dict(part.split("=", 1) for part in request["rsc"].split(":") if "=" in part)
        try:
            cores = int(fields.get("p", 1)) * int(fields.get("c", fields.get("t", 1)))
        except ValueError:
            cores = 10**6
    else:
        try:
            cores = int(request.get("ntasks") or 1) * int(request.get("cpus") or 1)
        except ValueError:
            cores = 10**6
    return {"partition": request.get("partition", ""), "cores": cores, "hours": hours,
            "script": request.get("script", ""), "wrap": request.get("wrap", "")}


def is_run_job(script: str) -> bool:
    """A runops run's own job script (``<run>/submit/job.sh``)."""
    if not script:
        return False
    path = Path(script).resolve()
    return path.parent.name == "submit" and (path.parent.parent / "manifest.toml").is_file()


def analysis_problems(config: dict, request: dict) -> list[str]:
    limits = config["analysis"]
    problems = []
    if is_run_job(request["script"]):
        problems.append("this is a run's job script; simulation runs go through `hub auto submit`")
    if request["partition"] not in limits["partitions"]:
        problems.append(f"partition {request['partition'] or '(not given)'} is not one of "
                        f"{', '.join(limits['partitions'])} (give -p)")
    if request["cores"] > int(limits["max_cores"]):
        problems.append(f"{request['cores']} cores is over {limits['max_cores']}")
    hours = 1.0 if request["hours"] is None else request["hours"]  # the partitions' DefTime is 1 h
    if hours > float(limits["max_hours"]):
        problems.append(f"{hours:g} h is over {limits['max_hours']:g} h")
    return problems


def obsops_run_dir(name: str, script: str) -> str:
    """The run directory (relative to the project) of an obsops run's job script ``<run>/log/job.sh``; "" otherwise."""
    path = members().get(name) if name and script else None
    if path is None or member_tool(path) != "obso":
        return ""
    job = Path(script) if Path(script).is_absolute() else Path.cwd() / script
    run = job.resolve().parent.parent
    if job.parent.name != "log" or not (run / "manifest.toml").is_file():
        return ""
    try:
        return str(run.relative_to(path.resolve()))
    except ValueError:
        return ""


def research_analysis_problems(config: dict, name: str, core_h: float) -> list[str]:
    """An obsops research project's analysis job against its research budget, term and hold.

    Its analysis jobs are all the research submits (research_usage counts them), so the autonomous
    week and term limits and a submits-only hold apply to them as the gate applies them to runs.
    """
    path = members().get(name) if name else None
    if path is None or member_tool(path) != "obso":
        return []
    rs, bad = research_or_note(config, name)
    if rs is None:
        return [bad] if bad else []
    problems = []
    if held(name, submits=True):
        problems.append(held(name, submits=True))
    phase = research_phase(rs, research_state(name))
    if phase in ("ending", "ended"):
        problems.append("the research term is over (or its end was declared): no more jobs")
    left = autonomous_left(rs, research_usage(config, rs))
    if core_h > left:
        problems.append(f"{core_h:.1f} core-h is over what the research has left ({max(left, 0):.1f} core-h: "
                        f"autonomy {rs['autonomy']:g} of week {rs['week_core_h']:g} and term {rs['term_core_h']:g})")
    return problems


def find_real(tool: str) -> str:
    shims = (AUTO / "bin").resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or Path(entry).resolve() == shims:
            continue
        candidate = Path(entry) / tool
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def write_shims() -> Path:
    """auto/bin/{sbatch,tssrun}: wrappers that send an agent's jobs through the analysis check."""
    directory = AUTO / "bin"
    directory.mkdir(parents=True, exist_ok=True)
    for tool in ("sbatch", "tssrun"):
        path = directory / tool
        text = (f"#!/bin/sh\n# hub auto: {tool} inside a tick goes through the analysis-job check\n"
                f"exec {shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} "
                f"shim {tool} \"$@\"\n")
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    return directory


def shim(tool: str, args: list[str]) -> int:
    real = find_real(tool)
    if not real:
        print(f"hub auto: no {tool} on PATH", file=sys.stderr)
        return 127
    env = clean_env()
    if not os.environ.get("HUB_AUTO_TICK") or INFO_FLAGS & set(args):
        os.execve(real, [real, *args], env)
    request = job_request(tool, args)
    config = load_config()
    hours = 1.0 if request["hours"] is None else request["hours"]
    problems = analysis_problems(config, request)
    problems += research_analysis_problems(config, os.environ.get("HUB_AUTO_PROJECT", ""), request["cores"] * hours)
    if problems:
        limits = config["analysis"]
        print(f"hub auto refused this {tool}:\n  - " + "\n  - ".join(problems) +
              f"\n  Inside a tick, agents may submit analysis jobs only ({', '.join(limits['partitions'])}, "
              f"<= {limits['max_cores']} cores, <= {limits['max_hours']:g} h). Simulation runs go through "
              "`hub auto submit`; anything else, `hub auto propose`.", file=sys.stderr)
        return 1
    event = {
        "tick": os.environ.get("HUB_AUTO_TICK", ""), "project": os.environ.get("HUB_AUTO_PROJECT", ""),
        "kind": "analysis", "tool": tool, "partition": request["partition"], "cores": request["cores"],
        "walltime_h": hours, "reserved_core_h": round(request["cores"] * hours, 1),
        "script": request["script"] or request["wrap"][:200], "cwd": os.getcwd(),
    }
    run_dir = obsops_run_dir(event["project"], request["script"])
    if run_dir:
        event["run_dir"] = run_dir  # what the job used is read from this run's manifest (outcome)
    if tool == "tssrun":
        ledger_add(event="submit", **event)
        os.execve(real, [real, *args], env)
    res = subprocess.run([real, *args], env=env, capture_output=True, text=True)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    match = re.search(r"Submitted batch job (\d+)", res.stdout) or re.match(r"\s*(\d+)\s*(?:;|$)", res.stdout)
    if res.returncode == 0 and match:
        ledger_add(event="submit", job_id=match.group(1), **event)
    return res.returncode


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
            "notes": [{"at": n.get("at", ""), "by": n.get("by", ""), "text": (n.get("text", "") or "")[:800]}
                      for n in notes[-5:]],
            "approved_branches": [{k: a[k] for k in ("where", "date", "cap")} for a in approvals_in(rid, data)],
            "created_by": data.get("origin", {}).get("created_by", ""), "tags": run.get("tags", []),
            "parent_run": run.get("parent_run", ""),
            "children": [{"id": c["id"], "status": c.get("status"), "label": c.get("label", "")} for c in children[rid]],
            "resources": run.get("resources", {}), "walltime_used": run.get("walltime_used", ""),
            "core_h_used": round(used(data), 1),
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
            hint = f"; check squeue for a job named {rid}" if event["event"] == "submit-unknown" else ""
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


def budget_text(config: dict, name: str) -> str:
    spent = usage(config)
    budget = config["budget"]
    settings = project_settings(config, name) or {}
    lines = [
        f"- 合計: {spent['total']:,.0f} / {budget['total']:,}（残り {max(budget['total'] - spent['total'], 0):,.0f}）",
        f"- うち派生: {spent['derived']:,.0f} / {budget['derived_total']:,}。派生 1 本は {budget['derived_per_run']:,} 以下",
        f"- 継続 1 本: {budget['continue_per_run']:,} 以下、かつ親 run の実績 × {budget['continue_parent_factor']:g} 以下。"
        + ("継続の回数の上限は研究モードには無い" if (config["projects"].get(name) or {}).get("mode") == "research"
           else f"auto の継続が続くのは {config['auto']['max_auto_chain']} 回まで"),
        "- partition ごと: " + ", ".join(
            f"{p} {spent['partition'].get(p, 0):,.0f} / {cap:,}" for p, cap in budget["partition"].items()
        ) + "（ここに無い partition には投入できない）",
        f"- 承認済みの分岐: 承認に書かれた上限まで（上の合計・partition・コアの枠にも入る）。これまでの分岐 {spent['branch']:,.0f}",
        f"- auto が投入して待機・実行中のコア: {spent['active_cores']} / {budget['max_cores']}",
    ]
    if settings.get("total"):
        lines.append(f"- この project: {spent['project'].get(name, 0):,.0f} / {settings['total']:,}")
    return "\n".join(lines)


def build_prompt(config: dict, work: dict, tick: str) -> str:
    settings = project_settings(config, work["project"]) or {}
    limits = config["analysis"]
    accepted = "\n".join(
        f"- #{p['id']}（{p.get('kind')}、見積もり {float(p.get('core_h') or 0):,.0f} core-h）{p.get('title')}: {p.get('why')}"
        for p in work["proposals"]
    ) or "なし"
    off = "この project では無効。必要なら提案に回す"
    hold = work.get("submit_hold", "")
    if hold:
        off = f"投入は hold 中（{hold}）。解析と記録は進め、継続・派生・分岐は作らない。hold の理由に反しない提案と質問はよい"
    mapping = {
        "project": work["project"], "project_dir": work["dir"], "tick": tick,
        "today": now().strftime("%Y-%m-%d"), "hub_auto": f"{HUB}/hub auto",
        "analysis_limit": f"{'/'.join(limits['partitions'])}、{limits['max_cores']} コア以内、{limits['max_hours']:g} 時間以内",
        "continue_state": "この project では有効" if settings.get("continue") and not hold else off,
        "derive_state": "この project では有効" if settings.get("derive") and not hold else off,
        "branch_state": "この project では有効" if settings.get("branch") and not hold else off,
        "hold_state": hold or "なし",
        "derived_per_run": f"{config['budget']['derived_per_run']:,}",
        "window_days": f"{config['budget']['window_days']:g}", "budget": budget_text(config, work["project"]),
        "accepted": accepted, "quiet_hours": f"{config['auto']['quiet_hours']:g}",
        "worklist": json.dumps(work["runs"], ensure_ascii=False, indent=1),
    }
    if work.get("research") is not None:
        rs = research_settings(config, work["project"])
        mapping.update(research_mapping(config, rs, work, tick))
        tool = tool_of(Path(work["dir"]))
        mapping.update({k: v.replace("$tick", tick) for k, v in TOOL_WORDS[tool].items()})
        text = tool_blocks((TEMPLATES / "auto_research.md").read_text(encoding="utf-8"), tool)
        return Template(text).safe_substitute(mapping)
    return Template((TEMPLATES / "auto_tick.md").read_text(encoding="utf-8")).safe_substitute(mapping)


TOOL_BLOCK = re.compile(r"(?ms)^<!-- tool:(\w+) -->\n(.*?)^<!-- /tool -->\n")

# The research template's words that differ between a runops project and an obsops one (analysis jobs only).
TOOL_WORDS = {
    "runo": {
        "tool_name": "runops", "context_cmd": "runo context",
        "run_writes": "`runo new` で作る run、自分の run と仕事の一覧の run への `runo note RUN \"...\" --by hub-auto`",
        "stop_own": "`cancel-own` で止めるか、",
    },
    "obso": {
        "tool_name": "obsops", "context_cmd": "obso context",
        "run_writes": "`obso run`・`obso rerun` で作る run（`--why` は `[research $tick]` で始める。hub auto はこの頭で自分の run と"
                      "人の run を見分ける）、自分の run と仕事の一覧の run への `obso note RUN \"...\" --by hub-auto`",
        "stop_own": "",
    },
}


def tool_blocks(text: str, tool: str) -> str:
    """Keep the ``<!-- tool:TOOL -->`` … ``<!-- /tool -->`` blocks of TOOL (without the markers), drop the others."""
    return TOOL_BLOCK.sub(lambda m: m.group(2) if m.group(1) == tool else "", text)


TRIGGER_WORDS = {
    "completed": "completed（記録の無い run の完了・失敗。自分の run も人の run も解析する）",
    "early": "early（起動後に進捗が動かない run。2 節）",
    "plan": "plan（次の実験を計画して投入する。3 節）",
    "weekly": "weekly（週の振り返り。7 節）",
    "inbox": "inbox（人の書き込み。5 節）",
    "people": "people（人が run か LOG の記録を足した。下の「人が足した run と記録」と 5 節）",
    "answer": "answer（別の agent の点検・見どころに答える。6 節）",
    "final": "final（期間が終わった、または終わりを申告した。8 節の最終報告だけを書く）",
    "brief": "brief（結び付いた論文の BRIEF が変わった。9 節）",
}


def people_text(work: dict) -> str:
    """People's runs and LOG entries for the research prompt: what is new, then their runs that still wait or run."""
    people = work["research"].get("people") or {}
    woke = any(t["kind"] == "people" for t in work["research"]["triggers"])
    lines, shown = [], set()
    for run in (people.get("new_runs") or [])[:15] if woke else []:
        shown.add(run["id"])
        lines.append(f"- 新しい run {run['id']}（{run['status']}、{run['label']}、作成 {hm(run['created_at'])}、"
                     f"{run['created_by'] or '?'}）: {run['why'][:200] or 'why なし'}")
    for heading in (people.get("headings") or [])[:15] if woke else []:
        lines.append(f"- 新しい記録 LOG.md {heading['line']} 行目: {heading['text']}")
    waiting = [r for r in people.get("runs") or [] if r["id"] not in shown and r["status"] not in DONE]
    for run in waiting[:15]:
        lines.append(f"- 人の run {run['id']}（{run['status']}、{run['label']}）: {run['why'][:200] or 'why なし'}")
    return "\n".join(lines) or "- なし"


def research_mapping(config: dict, rs: dict, work: dict, tick: str) -> dict:
    """The research template's fields: why the agent woke, the research budget and the charter's numbers."""
    lines = []
    for trigger in work["research"]["triggers"]:
        lines.append(f"- {TRIGGER_WORDS.get(trigger['kind'], trigger['kind'])}: {trigger.get('why', '')}")
        if trigger["kind"] == "early":
            lines += [f"  - {r['id']}（{r['label']}、job {r['job_id']}、開始 {hm(r['started_at'])}、進捗 "
                      f"{json.dumps(r['progress'], ensure_ascii=False) if r['progress'] else 'なし'}）" for r in trigger["runs"]]
        if trigger["kind"] == "inbox":
            lines += [f"  - {line[2:]}" for line in trigger.get("lines", [])]
        if trigger["kind"] == "answer":
            what = "見どころ" if "/directions/" in trigger["path"] else "点検"
            lines.append(f"  - {what}の file: `{trigger['path']}`。答えていない項目の書き出し:")
            lines += [f"    - {line[2:][:160]}" for line in trigger.get("lines", [])]
        if trigger["kind"] == "final" and trigger.get("active"):
            lines.append(f"  - まだ待機・実行中の自分の run: {', '.join(trigger['active'])}")
    state = research_state(rs["name"])
    phase = research_phase(rs, state)
    days_left = max((rs["end_at"] - now()).total_seconds() / 86400, 0.0)
    phase_note = {
        "wrapup": f"収束（期間の終わりまで {days_left:.1f} 日）。新しい問いと新しい線は開かない。結論の幅を確かめる計算と、保存済みの出力の"
                  "解析を先にする。walltime が期間の終わりを越える run は gate が通さない。`research/RESULTS.md` を最終の形に近づける",
        "ending": "終わり（期間が終わった、または終わりを申告した）。投入はできない。残った自分の run の解析と記録だけをし、"
                  "final が来たら最終報告を書く",
        "ended": "最終報告の後。人が延長するか終えるかを決めるまで、遅れて終わった run の解析と INBOX への応答だけをする",
    }.get(phase, f"進行中（期間の終わりまで {days_left:.1f} 日。最後の {rs['wrapup_days']:g} 日は収束にあて、新しい線を開かない）")
    brief = Path(rs["paper"]) / "BRIEF.md" if rs["paper"] else None
    claim = brief_message(brief) if brief else ""
    paper_note = "なし（この研究に論文は結び付いていない）"
    if brief:
        paper_note = (f"`{rs['paper']}`（読むだけ。書くのは別の agent「書く役」）。"
                      + (f"いまの主張: 「{claim[:300]}」。`{brief}` の「主要な発見」「載せないもの」「これから要る計算」を、"
                         "次の一手を決める前に読む（9 節）" if claim else "BRIEF はまだ書かれていない"))
    fixed = "\n".join(f"  - `{k}` = {v!r}" for k, v in rs["fixed"].items()) or "  - なし"
    numbers = "\n".join([
        f"- 基準 run: {rs['base_run'] or '未設定（smoke だけ投入できる）'}",
        "- 固定する値:", fixed,
        "- 固定する値のほかの key は、どれも変えてよい",
    ])
    week = now()
    return {
        "charter": rs["charter"], "base_run": rs["base_run"] or "（未設定）", "triggers": "\n".join(lines) or "- なし",
        "research_budget": research_budget_text(config, rs, tick), "charter_numbers": numbers,
        "smoke_core_h": f"{rs['smoke_core_h']:g}", "weekly_path": f"research/weekly/{week:%G-W%V}.md",
        "phase_note": phase_note, "paper_note": paper_note, "people": people_text(work),
    }


REVIEW_HEAD = """# 点検 {tick}（{at:%Y-%m-%d %H:%M}、{reader}）

hub auto が研究の agent とは別に起こした点検者（{reader}。読み取りだけ、前の経緯を持たない）が、charter・PLAN・LOG・run の一覧を
外から読んで挙げた点。合否ではない。研究の agent は各項目の末尾に「→ 済 T…（採る: … / 採らない: …）」を足して答える。

"""

DIRECTIONS_HEAD = """# 見どころ {tick}（{at:%Y-%m-%d %H:%M}、{reader}）

hub auto が研究の agent とは別に起こした聞き役（{reader}。読み取りだけ、前の経緯を持たない）が、ここまでの結果を外から読み、
この先どこへ進むと面白い成果になるかを挙げたもの。指示ではない。研究の agent は各項目の末尾に
「→ 済 T…（採る: … / 採らない: …）」を足して答える。同じ回のほかの聞き役の file は同じ directory にある。

"""


def review_runs_table(project: Path, runs: list[dict], base: str, limit: int = 60,
                      start: datetime | None = None) -> str:
    """hub-auto's runs, people's runs made since START and the base run, newest first as runo lists them."""
    rows = ["| run | 作成 | 状態 | run_dir | 資源（p×c、walltime） | 親 | why（先頭） |", "|---|---|---|---|---|---|---|"]
    for run in runs:
        data = manifest(project, run.get("run_dir", ""))
        own = data.get("origin", {}).get("created_by") == CREATOR
        made = parse_time(run.get("created_at") or data.get("run", {}).get("created_at", ""))
        people = start is not None and made is not None and made >= start
        if not own and run.get("id") != base and not people:
            continue
        who = "auto" if own else "基準" if run.get("id") == base else "人"
        res = run.get("resources") or {}
        size = (f"{res.get('processes', '?')}×{res.get('cores', '?')}、{res.get('walltime') or run.get('walltime', '')}"
                if "topic" not in run else f"解析 {run.get('scope', '')}")  # an obsops run: an analysis job
        why = " ".join(str(data.get("run", {}).get("why", "") or "").split()).replace("|", "/")
        rows.append(f"| {run.get('id')} | {who} | {run.get('status', '')} | {run.get('run_dir', '')} | {size} | "
                    f"{run.get('parent_run') or '-'} | {why[:200]}{'…' if len(why) > 200 else ''} |")
        if len(rows) - 2 >= limit:
            break
    return "\n".join(rows) if len(rows) > 2 else "（まだ無い）"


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
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else "（まだ無い）",
        "last_review": f"`{last.relative_to(project)}`" if last else "（初回なので無い）",
        "log_since": (f"前回の点検（{hm(state.get('review_at'))}）の後に足されたのは {lines + 1} 行目から。そこを中心に、"
                      "結論が前の見出しに頼っていれば前も読む。" if last and lines else "初回なので全体の見出しを読む。"),
        "research_budget": research_budget_text(config, rs),
        "runs_table": review_runs_table(project, runs, rs["base_run"], start=rs["start_at"]),
    }
    return Template((TEMPLATES / "auto_review.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def add_reader_minutes(name: str, at: datetime, minutes: float, **changes) -> None:
    state = research_state(name)
    state.update(changes)
    day = at.date().isoformat()
    spent = dict(state.get("minutes") or {})
    spent[day] = round(float(spent.get(day, 0) or 0) + float(minutes or 0), 1)
    state["minutes"] = spent
    save_research_state(name, state)


def replace_answers(research: dict, project: Path, folder: str, kind: str, files: list[Path]) -> None:
    """Drop the KIND trigger and the answer triggers of research/FOLDER/, then ask for answers to FILES."""
    kept = [t for t in research["triggers"]
            if t["kind"] != kind and not (t["kind"] == "answer" and f"/{folder}/" in f"/{t.get('path', '')}")]
    research["triggers"] = kept + [answer_trigger(project, path, review_open(path)) for path in files if review_open(path)]


def run_review(config: dict, work: dict, tick: str, tick_dir: Path, should_stop, beat, say) -> dict:
    """A separate agent with no history and a read-only sandbox reads the research before the research agent does.

    One reader of ``review_readers`` is taken at random (the next one when it fails). Its last
    message becomes research/reviews/DATE-TICK.md; the items it lists ([R1] …, [I1] …) go to the
    research agent of the same tick as an ``answer`` trigger. The review is advice, never a gate.
    """
    name, project = work["project"], Path(work["dir"])
    rs = research_settings(config, name)
    state = research_state(name)
    prompt = review_prompt(config, rs, name, project, tick, state)
    (tick_dir / f"{name}.review.prompt.md").write_text(prompt, encoding="utf-8")
    log = project / "LOG.md"
    log_sha, log_lines = file_sha(log), len(log.read_text(encoding="utf-8", errors="replace").splitlines()) \
        if log.is_file() else 0
    readers, notes = pick_readers(config, rs["review_readers"], shuffle=True)
    for note in notes:
        say(f"review in {name}: {note}")
    result = {"exit": 1, "reason": "", "minutes": 0.0, "last": "", "reader": "", "stopped": False,
              "failed": "no reader can be asked now"}
    minutes = 0.0
    for reader in readers:
        result = ask_reader(config, reader, "review", "## 1.", name, project, tick, tick_dir, prompt,
                            should_stop, beat, say)
        minutes += float(result["minutes"] or 0)
        if result["stopped"] or not result["failed"]:
            break
    at = now()
    text = result["last"].strip()
    items = [line for line in text.splitlines() if REVIEW_ITEM.match(line)]
    path = ""
    if not result["stopped"] and not result["failed"]:
        out = project / "research" / "reviews" / f"{at:%Y-%m-%d}-{tick}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(REVIEW_HEAD.format(tick=tick, at=at, reader=result["reader"]) + text + "\n", encoding="utf-8")
        path = str(out.relative_to(project))
    add_reader_minutes(name, at, minutes, review_at=stamp(at), review_log_sha=log_sha, review_log_lines=log_lines)
    ledger_add(event="review", tick=tick, project=name, exit=result["exit"],
               reason=result["reason"] or result["failed"], minutes=round(minutes, 1), items=len(items), path=path,
               reader=result["reader"])
    say(f"review in {name} ended: exit {result['exit']} {result['reason'] or result['failed']} "
        f"({minutes:g} min, {len(items)} items)")
    if path:
        replace_answers(work["research"], project, "reviews", "review", [project / path])
    else:
        work["research"]["triggers"] = [t for t in work["research"]["triggers"] if t["kind"] != "review"]
    return {**result, "minutes": round(minutes, 1), "path": path, "items": len(items)}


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
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else "（まだ無い）",
        "last_directions": ("、".join(f"`{p.relative_to(project)}`" for p in last)
                            + f"（{hm(state.get('directions_at'))}）" if last else "（初回なので無い）"),
        "research_budget": research_budget_text(config, rs),
        "runs_table": review_runs_table(project, runs, rs["base_run"], start=rs["start_at"]),
    }
    return Template((TEMPLATES / "auto_directions.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def run_directions(config: dict, work: dict, tick: str, tick_dir: Path, should_stop, beat, say) -> dict:
    """Readers with no history say where the research could become interesting (聞き役), before the research agent.

    Every reader of ``directions_readers`` that can be asked is asked the same open question, one
    after the other. Each answer becomes research/directions/DATE-TICK-READER.md; its items
    ([D1] …) go to the research agent of the same tick as ``answer`` triggers. Directions are
    suggestions: the research agent takes them into PLAN.md or says why not.
    """
    name, project = work["project"], Path(work["dir"])
    rs = research_settings(config, name)
    prompt = directions_prompt(config, rs, name, project, tick, research_state(name))
    (tick_dir / f"{name}.directions.prompt.md").write_text(prompt, encoding="utf-8")
    log_sha = file_sha(project / "LOG.md")
    readers, notes = pick_readers(config, rs["directions_readers"], shuffle=False)
    for note in notes:
        say(f"directions in {name}: {note}")
    files: list[Path] = []
    minutes, reason = 0.0, ""
    for reader in readers:
        result = ask_reader(config, reader, "directions", "## 見どころ", name, project, tick, tick_dir, prompt,
                            should_stop, beat, say)
        minutes += float(result["minutes"] or 0)
        if result["stopped"]:
            reason = result["reason"]
            break
        if result["failed"]:
            continue
        at = now()
        text = result["last"].strip()
        out = project / "research" / "directions" / f"{at:%Y-%m-%d}-{tick}-{reader}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(DIRECTIONS_HEAD.format(tick=tick, at=at, reader=reader) + text + "\n", encoding="utf-8")
        files.append(out)
        ledger_add(event="directions", tick=tick, project=name, reader=reader, minutes=result["minutes"],
                   items=sum(1 for line in text.splitlines() if REVIEW_ITEM.match(line)),
                   path=str(out.relative_to(project)))
    at = now()
    if files:
        add_reader_minutes(name, at, minutes, directions_at=stamp(at), directions_log_sha=log_sha,
                           directions_tried_at="")
        replace_answers(work["research"], project, "directions", "directions", files)
    else:
        if not reason:
            ledger_add(event="directions", tick=tick, project=name, reader="", minutes=round(minutes, 1), items=0,
                       path="", reason="no reader answered")
        add_reader_minutes(name, at, minutes, directions_tried_at=stamp(at))
        work["research"]["triggers"] = [t for t in work["research"]["triggers"] if t["kind"] != "directions"]
    say(f"directions in {name} ended: {len(files)} of {len(readers)} readers answered ({minutes:g} min)")
    return {"reason": reason, "minutes": round(minutes, 1), "paths": [str(f.relative_to(project)) for f in files]}


def paper_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict, final: bool) -> str:
    paper = Path(rs["paper"])
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    claim = brief_message(paper / "BRIEF.md")
    if final:
        turn = ("最終。研究の期間が終わり、実験の agent が `research/REPORT.md` を書いた。それも読み、BRIEF を期間の終わりの状態にする"
                "（発見の状態、載せないもの、「これから要る計算」は投稿前に要る確認だけを残す）")
    elif claim:
        turn = (f"更新。前に書いたのは {hm(state.get('paper_at')) if state.get('paper_at') else '対話の session か人'}。"
                "それより後の結果で BRIEF を直す")
    else:
        turn = "初回。BRIEF はまだ雛形なので、いま手元にある結果から初めて書く"
    mapping = {
        "project": name, "project_dir": str(project), "paper_dir": str(paper), "tick": tick,
        "today": now().strftime("%Y-%m-%d"), "charter": rs["charter"], "turn": turn,
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else "（まだ無い）",
        "research_budget": research_budget_text(config, rs),
        "phase": research_phase(rs, state),
    }
    return Template((TEMPLATES / "auto_paper.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def run_writer(config: dict, work: dict, tick: str, tick_dir: Path, trigger: dict, should_stop, beat, say) -> dict:
    """The writer (書く役): a separate agent in the paper's directory brings its BRIEF.md up to the results.

    It reads the research project and writes only the paper (the sandbox's workspace is the paper;
    hub auto commits what it changed). The research agent reads the new BRIEF.md at its next tick
    (the ``brief`` trigger): what the claim needs comes back to the experiments that way.
    """
    name, project = work["project"], Path(work["dir"])
    rs = research_settings(config, name)
    paper = Path(rs["paper"])
    state = research_state(name)
    at = now()
    if not (paper / "BRIEF.md").is_file():
        ledger_add(event="paper", tick=tick, project=name, exit=1, minutes=0, reason="no BRIEF.md", path=str(paper))
        add_reader_minutes(name, at, 0, paper_tried_at=stamp(at))
        say(f"paper of {name}: {paper} has no BRIEF.md (pops init); skipped")
        return {"exit": 1, "reason": "", "minutes": 0.0, "last": f"{paper} has no BRIEF.md", "commit": "", "stopped": False}
    final = bool(trigger.get("final"))
    prompt = paper_prompt(config, rs, name, project, tick, state, final)
    (tick_dir / f"{name}.paper.prompt.md").write_text(prompt, encoding="utf-8")
    log_sha = file_sha(project / "LOG.md")
    before = git_changes(paper)
    say(f"writer in the paper of {name} ({paper.name})")
    beat(state="agent", project=name, tick=tick)
    result = run_agent(config, name, paper, tick, tick_dir, prompt, should_stop, beat, label=f"{name}.paper",
                       add_dirs=[])
    stopped = result["reason"] in ("pause --now", "stop --now", "signal")
    ok = result["exit"] == 0 and not result["reason"]
    at = now()
    if ok:
        add_reader_minutes(name, at, result["minutes"], paper_at=stamp(at), paper_log_sha=log_sha, paper_tried_at="",
                           **({"paper_final_at": stamp(at)} if final else {}))
    else:
        add_reader_minutes(name, at, result["minutes"], paper_tried_at=stamp(at))
    commit = commit_agent_changes(
        paper, tick, before, push=bool(config["auto"].get("push_after_commit")),
        message=f"[auto] {tick} BRIEF の更新\n\nhub auto の書く役が {name} の結果から書いた。\n")
    ledger_add(event="paper", tick=tick, project=name, exit=result["exit"], reason=result["reason"],
               minutes=result["minutes"], final=final, path=str(paper), commit=commit)
    say(f"writer in the paper of {name} ended: exit {result['exit']} {result['reason']} ({result['minutes']} min)"
        + (f"; {commit}" if commit else ""))
    return {**result, "commit": commit, "stopped": stopped}


def stop_group(proc: subprocess.Popen) -> None:
    """TERM the agent's process group, then KILL what is left after 20 s."""
    for sig, wait in ((signal.SIGTERM, 20), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue


def run_process(command: list[str], cwd: Path, stdin: str, out: Path, err: Path, timeout_min: float,
                name: str, tick: str, should_stop, beat, env: dict | None = None) -> dict:
    """Run one agent's command line to its end, a stop request or the time limit; stdout and stderr go to files."""
    start = time.monotonic()
    reason = ""
    with open(out, "w", encoding="utf-8") as stdout, open(err, "w", encoding="utf-8") as stderr:
        try:
            proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE, stdout=stdout, stderr=stderr,
                                    text=True, env=env, start_new_session=True)
        except OSError as exc:
            return {"exit": 127, "reason": "", "minutes": 0.0, "error": f"could not start {command[0]}: {exc}"}
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        deadline = start + float(timeout_min) * 60
        try:
            while proc.poll() is None:
                reason = should_stop() or ("timeout" if time.monotonic() > deadline else "")
                if reason:
                    stop_group(proc)
                    break
                beat(state="agent", project=name, tick=tick, agent_pid=proc.pid)
                try:
                    proc.wait(timeout=POLL)
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            stop_group(proc)
            raise
        code = proc.wait()
    return {"exit": code, "reason": reason, "minutes": round((time.monotonic() - start) / 60, 1), "error": ""}


def run_agent(config: dict, name: str, project: Path, tick: str, tick_dir: Path, prompt: str,
              should_stop, beat, extra_env: dict | None = None, label: str = "", sandbox: str = "",
              runner: list[str] | None = None, runner_args: list[str] | None = None,
              timeout_min: float | None = None, add_dirs: list[Path] | None = None) -> dict:
    settings = config["auto"]
    label = label or name
    last = tick_dir / f"{label}.last.md"
    more = [arg for folder in ([AUTO] if add_dirs is None else add_dirs) for arg in ("--add-dir", str(folder))]
    command = [
        *(runner or settings["runner"]), "--skip-git-repo-check", "--cd", str(project),
        "--sandbox", sandbox or settings["sandbox"], *more, "--output-last-message", str(last),
        "--json", *(settings["runner_args"] if runner_args is None else runner_args), "-",
    ]
    env = {
        **os.environ, "PATH": f"{write_shims()}{os.pathsep}{os.environ.get('PATH', '')}",
        "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, "RUNOPS_HUB_DIR": str(HUB), **(extra_env or {}),
    }
    result = run_process(command, project, prompt, tick_dir / f"{label}.events.jsonl", tick_dir / f"{label}.stderr.txt",
                         timeout_min or settings["agent_timeout_min"], name, tick, should_stop, beat, env)
    if result["exit"] == 127 and result["error"]:
        return {"exit": 127, "reason": result["error"], "minutes": 0.0, "last": ""}
    message = last.read_text(encoding="utf-8", errors="replace") if last.is_file() else ""
    return {"exit": result["exit"], "reason": result["reason"], "minutes": result["minutes"], "last": message}


def reader_answer(kind: str, raw: str) -> tuple[str, str]:
    """The answer in a reader's JSON output (claude: ``result``, agy: ``response``) and, if it reports one, its error."""
    data = None
    for text in (raw.strip(), (raw.strip().splitlines() or [""])[-1]):
        try:
            data = json.loads(text)
            break
        except ValueError:
            continue
    if not isinstance(data, dict):
        return raw.strip(), ""
    if kind == "claude":
        text = str(data.get("result") or "")
        return text, (text or "the reader reports an error") if data.get("is_error") else ""
    text = str(data.get("response") or "")
    status = str(data.get("status") or "SUCCESS")
    return text, "" if status == "SUCCESS" else f"status {status}: {text or data.get('error', '')}"


def run_reader(config: dict, reader: str, spec: dict, name: str, project: Path, tick: str, tick_dir: Path,
               prompt: str, should_stop, beat, label: str) -> dict:
    """Ask one reader, read-only. Returns exit, reason (a stop request or "timeout"), minutes, last, error."""
    kind = spec["kind"]
    err = tick_dir / f"{label}.stderr.txt"
    if kind == "codex":
        result = run_agent(config, name, project, tick, tick_dir, prompt, should_stop, beat, label=label,
                           sandbox="read-only", runner=spec["command"], runner_args=spec["args"],
                           timeout_min=spec["timeout_min"])
        if result["exit"] == 127 and result["reason"].startswith("could not start"):
            result.update(error=result["reason"], reason="")
        result.setdefault("error", "")
    else:
        out = tick_dir / f"{label}.events.jsonl"
        copy = None
        if kind == "claude":  # only the reading tools are allowed; anything else is refused in print mode
            command = [*spec["command"], "-p", *spec["args"], "--output-format", "json",
                       "--allowedTools", "Read,Grep,Glob"]
            cwd, stdin = project, prompt
        else:  # agy has no read-only mode: it works in a copy of the records
            copy = tick_dir / f"{label}.copy"
            shutil.rmtree(copy, ignore_errors=True)
            reader_copy(project, copy)
            command = [*spec["command"], "-p", prompt.replace(str(project), str(copy)), *spec["args"],
                       "--disable-slash-commands", "--output-format", "json"]
            cwd, stdin = copy, ""
        env = {**os.environ, "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, "RUNOPS_HUB_DIR": str(HUB)}
        try:
            result = run_process(command, cwd, stdin, out, err, spec["timeout_min"], name, tick, should_stop, beat, env)
            raw = out.read_text(encoding="utf-8", errors="replace") if out.is_file() else ""
            text, bad = reader_answer(kind, raw)
            if copy is not None:
                text = text.replace(f"file://{copy}/", f"file://{project}/").replace(str(copy), str(project))
        finally:
            if copy is not None:
                shutil.rmtree(copy, ignore_errors=True)
        (tick_dir / f"{label}.last.md").write_text(text, encoding="utf-8")
        result = {"exit": result["exit"] or (1 if bad else 0), "reason": result["reason"], "minutes": result["minutes"],
                  "last": text, "error": result["error"] or bad}
    if result["exit"] != 0 and not result["error"]:
        try:
            result["error"] = err.read_text(encoding="utf-8", errors="replace").strip()[-300:]
        except OSError:
            pass
    result["reader"] = reader
    return result


def ask_reader(config: dict, reader: str, role: str, marker: str, name: str, project: Path, tick: str,
               tick_dir: Path, prompt: str, should_stop, beat, say) -> dict:
    """Ask READER in ROLE and judge the answer: ``stopped`` (a stop request) or ``failed`` (why it is no answer).

    A reader that failed is left out for reader_retry_hours, so a model without a subscription or
    over its limit costs one try, not one per tick.
    """
    spec = reader_table(config)[reader]
    say(f"{role} in {name} by {reader}")
    beat(state="agent", project=name, tick=tick)
    result = run_reader(config, reader, spec, name, project, tick, tick_dir, prompt, should_stop, beat,
                        label=f"{name}.{role}.{reader}")
    stopped = result["reason"] not in ("", "timeout")
    failed = ""
    if not stopped:
        if result["reason"] == "timeout":
            failed = f"no answer in {spec['timeout_min']:g} min"
        elif result["exit"] != 0:
            failed = f"exit {result['exit']}: {' '.join(result['error'].split())[-200:]}".rstrip(": ")
        elif marker not in result["last"]:
            failed = "the answer is not in the asked form"
    if failed:
        reader_block(config, reader, failed)
        ledger_add(event="reader", tick=tick, project=name, reader=reader, role=role, why=failed,
                   minutes=result["minutes"])
        say(f"{role} in {name}: reader {reader} left out: {failed}")
    result.update(stopped=stopped, failed=failed)
    return result


def describe_event(event: dict) -> str:
    kind = event.get("event")
    hours, cost = float(event.get("walltime_h") or 0), float(event.get("reserved_core_h") or 0)
    size = (f"{event.get('partition')} {event.get('cores')} cores × {hours:.3g} h"
            f" = {cost:,.0f} core-h" if cost >= 10 else
            f"{event.get('partition')} {event.get('cores')} cores × {hours:.3g} h = {cost:.2g} core-h")
    if kind == "submit" and event.get("kind") == "analysis":
        return f"analysis job {event.get('job_id', '(tssrun)')} ({size})"
    if kind == "submit":
        return f"submitted {event.get('run')} ({event.get('kind')}, {size}, job {event.get('job_id')}): {event.get('basis', '')}"
    if kind in ("submit-failed", "submit-unknown"):
        return f"{kind} {event.get('run')}: {event.get('error', '')}"
    if kind == "review":
        by = f" by {event['reader']}" if event.get("reader") else ""
        if event.get("path"):
            return f"review{by} {event['path']} ({event.get('items', 0)} items, {event.get('minutes', 0):g} min)"
        return f"review failed{by}: exit {event.get('exit')} {event.get('reason', '')} ({event.get('minutes', 0):g} min)"
    if kind == "directions":
        if event.get("path"):
            return (f"directions by {event.get('reader')} {event['path']} ({event.get('items', 0)} items, "
                    f"{event.get('minutes', 0):g} min)")
        return f"directions: {event.get('reason', 'no reader answered')} ({event.get('minutes', 0):g} min)"
    if kind == "paper":
        return (f"paper {event.get('path', '')}: writer exit {event.get('exit')} {event.get('reason', '')} "
                f"({event.get('minutes', 0):g} min){'; ' + event['commit'] if event.get('commit') else ''}")
    if kind == "finish":
        return f"finish declared by {event.get('by', '?')}: {event.get('why', '')}"
    if kind == "reader":
        return f"reader {event.get('reader')} left out ({event.get('role')}): {event.get('why', '')}"
    if kind == "propose":
        return f"proposal #{event.get('proposal')}: {event.get('title', '')}"
    if kind == "supersede":
        return f"closed proposal #{event.get('proposal')} (superseded): {event.get('why', '')}"
    if kind == "defer":
        return f"deferred {event.get('run')}: {event.get('why', '')}"
    if kind == "cancel":
        return f"cancelled {event.get('run')}{' (own)' if event.get('own') else ''}: {event.get('why', '')}"
    return json.dumps(event, ensure_ascii=False)


def git_changes(project: Path, *only: str) -> dict[str, float] | None:
    """Changed and untracked paths of a git project with their mtimes (under ONLY, when given); None outside a repository."""
    res = subprocess.run(["git", "--literal-pathspecs", "-C", str(project), "status", "--porcelain=v1", "-z",
                          "--untracked-files=all", "--", *only], capture_output=True, check=False)
    if res.returncode != 0:
        return None
    changes: dict[str, float] = {}
    entries = iter(res.stdout.split(b"\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        code, path = entry[:2].decode(), os.fsdecode(entry[3:])
        if code[0] in "RC":
            next(entries, None)  # the original path of a rename or copy
        try:
            changes[path] = (project / path).stat().st_mtime
        except OSError:
            changes[path] = -1.0  # deleted
    return changes


def commit_agent_changes(project: Path, tick: str, before: dict[str, float] | None, push: bool = False,
                         message: str = "") -> str:
    """Commit the paths the tick's agent changed (new or changed since ``before``).

    With ``push``, push the commit when the branch has an upstream (``[auto] push_after_commit``).

    Paths that were already changed and are untouched are left for the people working there.
    Returns one line for the report, or "" when there is nothing to do.
    """
    if before is None:
        return ""
    after = git_changes(project) or {}
    paths = sorted(p for p, mtime in after.items() if before.get(p) != mtime)
    if not paths:
        return ""
    message = message or f"[auto] {tick} の記録\n\nhub auto の agent が書いた LOG・note・解析の file と run の状態。\n"
    return commit_paths(project, paths, message, push)


def commit_paths(project: Path, paths: list[str], message: str, push: bool = False) -> str:
    """Commit PATHS (relative to the repository at PROJECT) alone, leaving what else is staged; push when asked.

    Returns one line for the report.
    """
    spec = b"".join(os.fsencode(p) + b"\0" for p in paths)
    base = ["git", "--literal-pathspecs", "-C", str(project)]
    added = subprocess.run([*base, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"],
                           input=spec, capture_output=True, check=False)
    done = added.returncode == 0 and subprocess.run(
        [*base, "commit", "-q", "-m", message, "--pathspec-from-file=-", "--pathspec-file-nul"],
        input=spec, capture_output=True, check=False)
    if not done or done.returncode != 0:
        why = (added if added.returncode != 0 else done).stderr.decode(errors="replace").strip().splitlines()
        return f"git commit failed ({len(paths)} files left uncommitted): {why[-1] if why else 'unknown error'}"
    head = subprocess.run([*base, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
    line = f"git commit {head.stdout.strip()} ({len(paths)} files)"
    if push and subprocess.run([*base, "rev-parse", "--abbrev-ref", "@{u}"], capture_output=True,
                               check=False).returncode == 0:
        pushed = subprocess.run([*base, "push", "-q"], capture_output=True, text=True, check=False, timeout=300)
        why = pushed.stderr.strip().splitlines()
        line += ", pushed" if pushed.returncode == 0 else f", push failed: {why[-1] if why else 'unknown error'}"
    return line


# hub auto's records in auto/, which go into the hub's own repository after a tick and after the mail. The state
# (control, heartbeat, claims, ticks, research state, the mail's inputs) stays out, and auto/config.toml is the
# person's: they change it after pause --wait and commit it with their change.
HUB_RECORDS = ("auto/ledger.jsonl", "auto/holds.json", "auto/readers.json", "auto/reports/", "auto/proposals/")


def hub_record(path: str) -> bool:
    if any(path == r or (r.endswith("/") and path.startswith(r)) for r in HUB_RECORDS):
        return True
    parts = path.split("/")
    return len(parts) == 4 and parts[:2] == ["auto", "digest"] and parts[3] == "mail.md"


def commit_hub_records(config: dict, label: str) -> str:
    """Commit hub auto's records under auto/ when the hub directory is a git repository of its own.

    Only the records (HUB_RECORDS and the mail's ``mail.md``) are committed, and what .gitignore leaves out stays out.
    With ``[auto] push_after_commit``, the commit is pushed when the branch has an upstream.
    Returns one line for the log, or "" when there is nothing to do.
    """
    top = subprocess.run(["git", "-C", str(HUB), "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                         check=False)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != HUB.resolve():
        return ""   # not a repository, or the hub is a folder inside someone else's
    paths = sorted(p for p in (git_changes(HUB, "auto") or {}) if hub_record(p))
    if not paths:
        return ""
    message = f"[auto] {label} の台帳\n\nhub auto が auto/ に書いた台帳・提案・報告・読み手の状態・メールの本文。\n"
    return commit_paths(HUB, paths, message, push=bool(config["auto"].get("push_after_commit")))


def tick_report(tick: str, started: datetime, ended: datetime, works: list[dict], notes: list[str],
                results: list[dict], stop_reason: str) -> str:
    minutes = (ended - started).total_seconds() / 60
    head = f"## {started:%Y-%m-%d %H:%M} {tick} ({HOST}, {minutes:.0f} min)"
    lines = [head + (f" — stopped: {stop_reason}" if stop_reason else ""), ""]
    lines += [f"- {note}" for note in notes]
    for work in works:
        parts = []
        if work["runs"]:
            parts.append(f"{len(work['runs'])} runs for the agent ({', '.join(r['id'] for r in work['runs'])})")
        if work["proposals"]:
            parts.append(f"accepted proposals {', '.join('#' + str(p['id']) for p in work['proposals'])}")
        if work["skipped"]:
            parts.append(f"{len(work['skipped'])} left ({'; '.join(s['id'] + ': ' + s['reason'] for s in work['skipped'][:4])}"
                         + (", ..." if len(work["skipped"]) > 4 else "") + ")")
        if work["stalled"]:
            parts.append("STALLED " + ", ".join(f"{s['id']} {s['stalled_hours']:.1f} h" for s in work["stalled"]))
        research = work.get("research") or {}
        if research.get("triggers"):
            parts.append("research: " + ", ".join(t["kind"] for t in research["triggers"]))
        parts += research.get("notes", [])
        if parts:
            lines.append(f"- {work['project']}: " + "; ".join(parts))
    for result in results:
        status = f"agent exit {result.get('exit')}" + (f" ({result['reason']})" if result.get("reason") else "")
        lines += ["", f"### {result['project']} — {status}, {result.get('minutes', 0):g} min", ""]
        lines += [f"- {describe_event(e)}" for e in result.get("events", [])]
        lines += [f"- !! {line}" for line in result.get("protected", [])]
        if result.get("commit"):
            lines.append(f"- {result['commit']}")
        if result.get("events"):
            lines.append("")
        lines.append(result.get("last", "").strip() or "(no final message)")
        paper = result.get("paper")
        if paper:
            lines += ["", f"#### {result['project']} の論文（書く役）— exit {paper.get('exit')}"
                          + (f" ({paper['reason']})" if paper.get("reason") else "") + f", {paper.get('minutes', 0):g} min",
                      ""]
            if paper.get("commit"):
                lines += [f"- {paper['commit']}", ""]
            lines.append(paper.get("last", "").strip() or "(no final message)")
    return "\n".join(lines).rstrip() + "\n"


def append_report(started: datetime, text: str) -> Path:
    path = AUTO / "reports" / f"{started:%Y-%m}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    with Locked("reports.lock"):
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(("\n" if path.stat().st_size else "") + text)
    return path


def prune_ticks(config: dict) -> None:
    keep = now() - timedelta(days=float(config["auto"]["keep_tick_days"]))
    for path in (AUTO / "ticks").glob("T*"):
        try:
            when = datetime.strptime(path.name, "T%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            continue
        if when < keep:
            shutil.rmtree(path, ignore_errors=True)


def print_worklist(config: dict, works: list[dict], notes: list[str]) -> None:
    for note in notes:
        print(f"!! {note}")
    for work in works:
        settings = project_settings(config, work["project"]) or {}
        flags = ", ".join(k for k in ("analyze", "continue", "derive", "branch") if settings.get(k)) or "nothing"
        research = work.get("research") or {}
        start = ("an agent would start" if work["runs"] or work["proposals"] or research.get("triggers")
                 else "no agent")
        print(f"===== {work['project']} ({flags}{', research' if 'research' in work else ''}): {start}")
        for trigger in research.get("triggers", []):
            print(f"  research {trigger['kind']}: {trigger.get('why', '')}")
        for note in research.get("notes", []):
            print(f"  -- {note}")
        for run in work["runs"]:
            print(f"  {run['id']}  {run['status']:<9} finished {hm(run['finished_at'])}  {run['label']}")
        for item in work["skipped"]:
            print(f"  -- {item['id']}: {item['reason']}")
        for item in work["stalled"]:
            print(f"  STALLED {item['id']} {item['label']}: {item['stalled_hours']:.1f} h")
        for item in work["proposals"]:
            print(f"  accepted proposal #{item['id']}: {item.get('title')}")
    print("\nbudget (what the agent would be told):")
    print(budget_text(config, works[0]["project"] if works else ""))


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
    tick_dir = AUTO / "ticks" / tick
    if not dry_run:
        loop_beat = beat

        def beat(**fields) -> None:  # noqa: F811  (also shows a tick run by hand in ./hub auto status)
            write_json(AUTO / "current_tick.json", {"tick": tick, "host": HOST, "pid": os.getpid(),
                                                    "started": stamp(started), "at": stamp(), **fields})
            loop_beat(**fields)

        try:
            return _tick_body(config, dry_run, only, agents, sync, should_stop, beat, respect_control, say,
                              started, tick, tick_dir)
        finally:
            (AUTO / "current_tick.json").unlink(missing_ok=True)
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
        if tool == "obso" and research is None:
            notes.append(f"{name}: an obsops project; hub auto works on it in research mode only; skipped")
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
                    result.update(run_agent(config, name, path, tick, tick_dir, prompt, should_stop, beat,
                                            extra_env=shas))
                    say(f"agent in {name} ended: exit {result['exit']} {result['reason']} ({result['minutes']} min)")
                    ledger_add(event="agent", tick=tick, project=name, runs=len(ids), exit=result["exit"],
                               reason=result["reason"], minutes=result["minutes"],
                               **({"research": why} if why else {}))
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
    write_json(AUTO / "last_tick.json", last)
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


# ---------------------------------------------------------------- the loop

def next_due(config: dict) -> datetime:
    last = read_json(AUTO / "last_tick.json", {})
    started = parse_time(last.get("started", "")) if isinstance(last, dict) else None
    if started is None or last.get("result") == "interrupted":
        return now()
    # a wake tick (one research project, between ticks) keeps the time the next full tick was due
    return parse_time(last.get("due", "")) or started + timedelta(minutes=float(config["auto"]["interval_min"]))


WAKE_TRIES = 3  # wake ticks for one job; after that the next full tick takes the run


def queue_jobs() -> set[str] | None:
    """The ids of this user's jobs in the queue (waiting or running); None when squeue did not answer."""
    try:
        res = subprocess.run(["squeue", "-h", "-u", getpass.getuser(), "-o", "%A"], capture_output=True, text=True,
                             timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return set(res.stdout.split())


def own_active_jobs(project: Path, runs: list[dict]) -> dict[str, str]:
    """Job id -> run id of auto's own runs that wait or run, as the manifests have them."""
    jobs = {}
    for run in runs:
        if run.get("status") not in ACTIVE:
            continue
        data = manifest(project, run.get("run_dir", ""))
        if data.get("origin", {}).get("created_by") != CREATOR:
            continue
        last = (data.get("job", {}).get("attempts") or [{}])[-1]
        job = str(last.get("job_id") or run.get("job_id") or "")
        if job:
            jobs[job] = run["id"]
    return jobs


def wake_projects(config: dict, seen: dict, at: datetime | None = None) -> list[tuple[str, list[str]]]:
    """Research projects to tick now, between ticks: one of auto's own jobs left the queue.

    Only projects with ``wake_min`` in their research table, looked at every ``wake_min`` minutes
    (SEEN remembers when, and how often each job has woken a tick). Each is (project, ["RUN (job N)"]).
    A queue that does not answer wakes nothing; the next full tick finds the run anyway.
    """
    at = at or now()
    found = members()
    queue: set[str] | None = None
    asked = False
    woken = []
    for name in enabled(config):
        rs, _bad = research_or_note(config, name)
        path = found.get(name)
        if rs is None or path is None or not float(rs["wake_min"]) or held(name):
            continue
        looked = seen.setdefault("looked", {})
        if name in looked and at - looked[name] < timedelta(minutes=float(rs["wake_min"])):
            continue
        looked[name] = at
        try:
            jobs = own_active_jobs(path, list_runs(path))
        except AutoError:
            continue
        if not jobs:
            continue
        if not asked:
            queue, asked = queue_jobs(), True
        if queue is None:
            continue
        tries = seen.setdefault("tries", {})
        gone = [job for job in jobs if job not in queue and tries.get(job, 0) < WAKE_TRIES]
        for job in gone:
            tries[job] = tries.get(job, 0) + 1
        if gone:
            woken.append((name, [f"{jobs[job]} (job {job})" for job in gone]))
    return woken


def wake_tick(config: dict, name: str, gone: list[str], should_stop, beat, say) -> dict:
    """A tick in project NAME alone, because its own jobs GONE left the queue; the full tick stays due when it was."""
    due = next_due(config)
    say(f"wake: {name}: {', '.join(gone)} left the queue")
    ledger_add(event="wake", project=name, runs=gone)
    result = run_tick(config, only=name, should_stop=should_stop, beat=beat, respect_control=True, say=say)
    if result.get("result") == "ok":
        last = read_json(AUTO / "last_tick.json", {})
        if isinstance(last, dict) and last.get("tick") == result.get("tick"):
            write_json(AUTO / "last_tick.json", {**last, "due": stamp(due), "wake": name})
    return result


def stopper(flag: dict):
    def check() -> str:
        if flag.get("signal"):
            return "signal"
        wanted = control()
        if wanted["want"] != "run" and wanted.get("now"):
            return "pause --now" if wanted["want"] == "paused" else "stop --now"
        return ""
    return check


def loop() -> int:
    handle = None
    for _ in range(6):  # a status check may hold the lock for an instant
        handle = try_lock("loop.lock")
        if handle is not None:
            break
        time.sleep(0.5)
    if handle is None:
        beat = heartbeat()
        log(f"another loop holds auto/loop.lock ({beat.get('host', '?')} pid {beat.get('pid', '?')}); exiting")
        return 1
    flag: dict = {}

    def on_signal(signum, _frame) -> None:
        flag["signal"] = signum

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, on_signal)
    started = stamp()
    session = TMUX_SESSION if os.environ.get("TMUX") else "foreground"

    def beat(**fields) -> None:
        write_json(AUTO / "heartbeat.json", {"host": HOST, "pid": os.getpid(), "session": session,
                                             "started": started, "at": stamp(), **fields})

    log(f"loop started on {HOST} pid {os.getpid()} ({session})")
    failures = 0
    idle_until = now()
    wake_seen: dict = {}
    try:
        while not flag.get("signal"):
            try:
                config = load_config()
            except (OSError, tomllib.TOMLDecodeError) as exc:
                beat(state="config-error", error=str(exc))
                log(f"auto/config.toml: {exc}")
                time.sleep(POLL)
                continue
            wanted = control()
            if wanted["want"] == "stopped":
                break
            if wanted["want"] == "paused":
                beat(state="paused", since=wanted.get("at"), by=wanted.get("by"))
                time.sleep(POLL)
                continue
            try:
                if digest_due(config):
                    run_digest(config, stopper(flag), beat, log)
            except Exception as exc:  # a broken mail must not end the loop
                log(f"digest failed: {exc!r}\n{traceback.format_exc()}")
                write_json(AUTO / "digest" / "state.json", {**digest_state(), "tried_at": stamp()})
            due = max(next_due(config), idle_until)
            if not wanted.get("kick") and now() < due:
                beat(state="waiting", next_tick=stamp(due))
                try:
                    for name, gone in wake_projects(config, wake_seen):
                        result = wake_tick(config, name, gone, stopper(flag), beat, log)
                        log(f"wake tick {result.get('tick')}: {result.get('result')}, {result.get('agents', 0)} agents, "
                            f"{result.get('failures', 0)} failed")
                except Exception as exc:  # a broken wake must not end the loop; the full tick still comes
                    log(f"wake failed: {exc!r}\n{traceback.format_exc()}")
                time.sleep(POLL)
                continue
            if wanted.get("kick"):
                set_control(kick=False)
            log("tick")
            try:
                result = run_tick(config, should_stop=stopper(flag), beat=beat, respect_control=True, say=log)
            except Exception as exc:  # a broken tick must not end the loop
                log(f"tick failed: {exc!r}\n{traceback.format_exc()}")
                result = {"result": "error", "agents": 1, "failures": 1}
                write_json(AUTO / "last_tick.json", {"tick": "-", "host": HOST, "started": stamp(),
                                                     "ended": stamp(), "result": "error", "error": repr(exc)})
            if result.get("result") == "busy":
                idle_until = now() + timedelta(minutes=5)
                continue
            line = describe_summary(result.get("summary") or {})
            log(f"tick {result.get('tick')}: {result.get('result')}, {result.get('agents', 0)} agents, "
                f"{result.get('failures', 0)} failed" + (f"; {line}" if line else ""))
            if result.get("agents"):
                failures = failures + 1 if result.get("failures") == result.get("agents") else 0
            if failures >= int(config["auto"]["pause_after_failures"]):
                set_control(want="paused", now=False,
                            reason=f"{failures} ticks in a row where every agent failed; see auto/ticks/{result.get('tick')}")
                log("paused: agents keep failing")
                failures = 0
    finally:
        beat(state="stopped", signal=flag.get("signal"))
        log("loop stopped")
        unlock(handle)
    return 0


def start_loop() -> str:
    """Start the loop in a detached tmux session on this node; returns what happened."""
    if shutil.which("tmux") is None:
        raise AutoError("tmux is not on PATH; run ./hub auto start --foreground under nohup instead")
    subprocess.run(["tmux", "kill-session", "-t", f"={TMUX_SESSION}"], capture_output=True)
    command = " ".join(shlex.quote(x) for x in [
        "env", f"PATH={os.environ.get('PATH', '')}", f"RUNOPS_HUB_DIR={HUB}",
        sys.executable, str(Path(__file__).resolve()), "loop",
    ]) + f" >> {shlex.quote(str(AUTO / 'loop.log'))} 2>&1"
    res = subprocess.run(["tmux", "new-session", "-d", "-s", TMUX_SESSION, "-c", str(HUB), command],
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise AutoError(f"tmux new-session failed: {res.stderr.strip()}")
    for _ in range(40):
        time.sleep(0.5)
        beat = heartbeat()
        if loop_alive() and beat.get("host") == HOST and beat.get("state") != "stopped":
            return f"started the loop in tmux session {TMUX_SESSION} on {HOST} (pid {beat.get('pid')})"
    raise AutoError(f"the loop did not come up; see {AUTO / 'loop.log'}")


# ---------------------------------------------------------------- the daily mail

IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif"}
MAIL_IMAGE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")


def digest_clock(config: dict) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(config["digest"].get("at", "")))
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        raise AutoError(f"[digest] at = {config['digest'].get('at')!r}: write the time of day as \"HH:MM\"")
    return int(match.group(1)), int(match.group(2))


def digest_boundary(config: dict, at: datetime) -> datetime:
    """The last time the clock passed ``[digest] at``: a mail sent after it is today's."""
    hour, minute = digest_clock(config)
    edge = at.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return edge if at >= edge else edge - timedelta(days=1)


def digest_state() -> dict:
    state = read_json(AUTO / "digest" / "state.json", {})
    return state if isinstance(state, dict) else {}


def digest_due(config: dict, at: datetime | None = None) -> bool:
    """True once a day, from ``[digest] at`` on, until the mail is sent (a failed try waits ``retry_hours``)."""
    settings = config["digest"]
    if not settings.get("to"):
        return False
    at = at or now()
    edge = digest_boundary(config, at)
    state = digest_state()
    sent, tried = parse_time(state.get("sent_at", "")), parse_time(state.get("tried_at", ""))
    if sent and sent >= edge:
        return False
    return not (tried and tried >= edge and at - tried < timedelta(hours=float(settings["retry_hours"])))


def command_text(command: list[str], timeout: int = 300) -> str:
    try:
        res = subprocess.run(command, cwd=HUB, capture_output=True, text=True, timeout=timeout,
                             env={**os.environ, "RUNOPS_HUB_DIR": str(HUB)})
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"({' '.join(command)} did not answer: {exc})\n"
    return res.stdout + (f"\n(stderr)\n{res.stderr}" if res.returncode != 0 and res.stderr else "")


def digest_inputs(folder: Path, since: datetime) -> None:
    """What every mail starts from, written for the agent: the status of the hub and the tick reports since the last mail."""
    inputs = folder / "input"
    inputs.mkdir(parents=True, exist_ok=True)
    (inputs / "status.txt").write_text(command_text([str(HUB / "hub"), "status", "--peek"]), encoding="utf-8")
    (inputs / "auto-status.txt").write_text(command_text([str(HUB / "hub"), "auto", "status"]), encoding="utf-8")
    reports = []
    for path in sorted((AUTO / "ticks").glob("*/report.md")):
        try:
            when = datetime.strptime(path.parent.name[:16], "T%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            continue
        if when >= since:
            reports.append(path.read_text(encoding="utf-8", errors="replace").rstrip())
    (inputs / "ticks.md").write_text("\n\n---\n\n".join(reports) + "\n" if reports else "（この間に報告のある tick は無い）\n",
                                     encoding="utf-8")


def digest_prompt(config: dict, folder: Path, since: datetime, previous: str) -> str:
    settings = config["digest"]
    research = []
    for name in enabled(config):
        rs = research_settings(config, name)
        if rs:
            path = next((p.resolve() for p in member_paths(HUB) if p.name == name), name)
            research.append(f"- `{name}`: {path}" + (f"（論文 {rs['paper']}）" if rs.get("paper") else ""))
    mapping = {
        "hub": str(HUB), "folder": str(folder), "today": now().strftime("%Y-%m-%d %H:%M"),
        "since": since.strftime("%Y-%m-%d %H:%M"), "max_images": int(settings["max_images"]),
        "max_image_mb": settings["max_image_mb"], "previous": previous or "（まだ無い。今回が初回）",
        "research": "\n".join(research) or "（研究モードの project は無い）",
    }
    return Template((TEMPLATES / "auto_digest.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def mail_html(line: str) -> str:
    text = html.escape(line)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    return re.sub(r"(https?://[^\s<）)]+)", r'<a href="\1">\1</a>', text)


def build_mail(config: dict, folder: Path, to: str) -> tuple[EmailMessage, list[str]]:
    """The mail of ``folder/mail.md``: plain text and an HTML part that shows the figures where the text names them.

    ``![caption](figures/NAME.png)`` on a line of its own places a figure. A figure the text does not
    name follows at the end; one over the size limit, or past ``max_images``, is left out and named
    in the returned notes.
    """
    settings = config["digest"]
    source = (folder / "mail.md").read_text(encoding="utf-8").strip().splitlines()
    subject = now().strftime("%m-%d") + " の進捗"
    if source and re.match(r"^(件名|Subject)\s*[:：]", source[0]):
        subject = re.split(r"[:：]", source[0], maxsplit=1)[1].strip() or subject
        source = source[1:]
    limit, room = float(settings["max_image_mb"]) * 1e6, int(settings["max_images"])
    notes, images, plain, rich = [], [], [], []

    def take(path: Path) -> str | None:
        if path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
            notes.append(f"{path.name}: not an image file here")
        elif path.stat().st_size > limit:
            notes.append(f"{path.name}: over {settings['max_image_mb']} MB, left out")
        elif len(images) >= room:
            notes.append(f"{path.name}: more than {room} figures, left out")
        else:
            images.append(path)
            return f"fig{len(images)}"
        return None

    placed = set()
    for line in source:
        match = MAIL_IMAGE.match(line.strip())
        if not match:
            plain.append(line)
            if line.startswith("#"):
                rich.append(f"<h3>{mail_html(line.lstrip('# '))}</h3>")
            else:
                rich.append(mail_html(line) + "<br>")
            continue
        caption, path = match.group(1), (folder / match.group(2)).resolve()
        cid = None if path in placed or folder.resolve() not in path.parents else take(path)
        placed.add(path)
        plain.append(f"［図 {path.name}］{caption}")
        if cid:
            rich.append(f'<p><img src="cid:{cid}" alt="{html.escape(path.name)}" style="max-width:100%"><br>'
                        f"<small>{mail_html(caption)}（{html.escape(path.name)}）</small></p>")
        else:
            rich.append(f"<p><small>［図 {html.escape(path.name)}］{mail_html(caption)}</small></p>")
    for path in sorted((folder / "figures").glob("*")):
        if path.resolve() not in placed and path.suffix.lower() in IMAGE_TYPES:
            cid = take(path.resolve())
            if cid:
                plain.append(f"［図 {path.name}］")
                rich.append(f'<p><img src="cid:{cid}" alt="{html.escape(path.name)}" style="max-width:100%"><br>'
                            f"<small>{html.escape(path.name)}</small></p>")
    message = EmailMessage()
    message["To"] = to
    if settings.get("from"):
        message["From"] = str(settings["from"])
    message["Subject"] = f"{settings['subject_prefix']} {subject}".strip()
    message.set_content("\n".join(plain) + "\n")
    message.add_alternative('<div style="font-family:sans-serif;line-height:1.6">' + "\n".join(rich) + "</div>",
                            subtype="html")
    page = message.get_payload()[1]
    for index, path in enumerate(images, 1):
        page.add_related(path.read_bytes(), "image", IMAGE_TYPES[path.suffix.lower()], cid=f"<fig{index}>",
                         filename=path.name, disposition="inline")
    return message, notes


def run_digest(config: dict, should_stop, beat, say, send: bool = True, to: str = "") -> dict:
    """Have an agent write the day's mail (progress of every project, what waits for the person, what to do next) and send it.

    The agent works in ``auto/digest/DATE/`` and writes only there (``mail.md`` and ``figures/``); it
    reads the hub, the projects and the papers. hub auto builds the mail and hands it to sendmail:
    the address comes from ``[digest] to`` and never from the agent.
    """
    settings = config["digest"]
    to = to or str(settings.get("to") or "")
    at = now()
    state = digest_state()
    since = parse_time(state.get("sent_at", "")) or at - timedelta(days=1)
    since = max(since, at - timedelta(days=7))
    folder = AUTO / "digest" / at.strftime("%Y-%m-%d")
    logs = folder / "log"
    for path in (logs, folder / "figures"):
        path.mkdir(parents=True, exist_ok=True)
    (folder / "mail.md").unlink(missing_ok=True)
    for old in (folder / "figures").iterdir():   # a second mail on one day starts clean
        if old.is_file():
            old.unlink()
    label = "D" + at.strftime("%Y%m%d-%H%M%S")
    say(f"digest {label}: collecting the status")
    beat(state="digest", tick=label)
    digest_inputs(folder, since)
    prompt = digest_prompt(config, folder, since, str(state.get("mail") or ""))
    (logs / "digest.prompt.md").write_text(prompt, encoding="utf-8")
    result = run_agent(config, "digest", folder, label, logs, prompt, should_stop, beat, label="digest", add_dirs=[],
                       timeout_min=float(settings["timeout_min"]))
    problem = result["reason"] or ("" if result["exit"] == 0 else f"agent exit {result['exit']}")
    mail = folder / "mail.md"
    if not problem and not (mail.is_file() and mail.read_text(encoding="utf-8").strip()):
        problem = "the agent wrote no mail.md"
    notes: list[str] = []
    sent = False
    if not problem:
        message, notes = build_mail(config, folder, to or "nobody@localhost")
        (folder / "mail.eml").write_bytes(message.as_bytes())
        if send and to:
            try:
                res = subprocess.run([str(x) for x in settings["sendmail"]], input=message.as_bytes(),
                                     capture_output=True, timeout=120)
                if res.returncode != 0:
                    problem = f"sendmail exit {res.returncode}: {res.stderr.decode(errors='replace').strip()[:200]}"
                sent = res.returncode == 0
            except (OSError, subprocess.TimeoutExpired) as exc:
                problem = f"sendmail: {exc}"
    done = now()
    state = {**state, "tried_at": stamp(done)}
    if sent:
        state.update(sent_at=stamp(done), mail=str(mail))
    write_json(AUTO / "digest" / "state.json", state)
    ledger_add(event="digest", tick=label, exit=result["exit"], reason=problem, minutes=result["minutes"], sent=sent,
               path=str(folder), notes=notes)
    say(f"digest {label}: " + (f"sent ({result['minutes']} min)" if sent else
                               f"not sent: {problem}" if problem else f"written, not sent ({mail})")
        + ("; " + "; ".join(notes) if notes else ""))
    committed = commit_hub_records(config, label)
    if committed:
        say(f"hub: {committed}")
    return {"sent": sent, "problem": problem, "folder": str(folder), "notes": notes, "minutes": result["minutes"]}


def digest_line(config: dict) -> str:
    settings = config["digest"]
    if not settings.get("to"):
        return ""
    state = digest_state()
    return (f"digest: daily mail at {settings['at']}; last sent {hm(state.get('sent_at'))}"
            + (f" (last try {hm(state.get('tried_at'))})" if state.get("tried_at", "") > state.get("sent_at", "") else ""))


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
    if not AUTO.exists():
        print("hub auto is not set up here; choose a project with ./hub auto enable NAME")
        return 0
    config = load_config()
    print(describe_loop())
    wanted = control()
    print(f"  control: {wanted['want']}{' (now)' if wanted.get('now') else ''}"
          f"{' + kick' if wanted.get('kick') else ''} since {hm(wanted.get('at'))} by {wanted.get('by', '-')}"
          + (f" — {wanted['reason']}" if wanted.get("reason") else ""))
    last = read_json(AUTO / "last_tick.json", {})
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
        print(f"  show_my_time ({hm(left['at'])}): {left['remaining']:,.0f} of {left['allocated']:,.0f} days left "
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
    if not (AUTO / "config.toml").exists():
        return []
    config = load_config()
    spent = usage(config)
    lines = [describe_loop().replace("loop:", "hub auto:", 1)]
    aside = sorted(n for n in shelved_projects(HUB) if isinstance(config["projects"].get(n), dict))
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
                  f"(e.g. ssh {beat.get('host')} 'cd {HUB} && ./hub auto stop --force')")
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
        subprocess.run(["tmux", "kill-session", "-t", f"={TMUX_SESSION}"], capture_output=True)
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
    note = member_note(tool, HUB)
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
        lines = (lines + [""] if text.strip() else []) + section_block(HUB, path, ["member"])
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def cmd_enable(args) -> int:
    path = member(args.name)
    tool = member_tool(path)
    if tool not in ("runo", "obso"):
        raise AutoError(f"{args.name} is neither a runops nor an obsops project")
    table = {"analyze": not args.no_analyze, "continue": not args.no_continue, "derive": not args.no_derive}
    mode = (load_config()["projects"].get(args.name) or {}).get("mode")
    if tool == "obso":
        # An obsops project has analysis jobs only: no runs to continue or derive, and no safety net
        # (the tick prompt is written for runops). Its research agent runs `obso run ... --slurm`.
        if mode != "research":
            raise AutoError(f"{args.name} is an obsops project: hub auto works on it in research mode only. Write "
                            f"[projects.{args.name}] mode = \"research\" and a [research.{args.name}] table in "
                            f"{AUTO / 'config.toml'} first (./hub auto research init {args.name} makes the charter)")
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
        write_json(AUTO / "holds.json", found)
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
    total = 0.0
    for rid in item["runs"]:
        run = by_id[rid]
        job = manifest(path, run.get("run_dir", "")).get("job", {})
        total += reserved(job)
        print(f"  {rid} {run.get('label', '')}: {job.get('partition')} {job_cores(job)} cores × "
              f"{walltime_hours(job.get('walltime', '')):g} h = {reserved(job):,.0f} core-h")
    if not confirm(f"submit {len(item['runs'])} runs of #{args.number} ({total:,.0f} core-h)?", args.yes):
        print("nothing submitted")
        return 1
    plans = []
    for rid in item["runs"]:
        run = by_id[rid]
        job = manifest(path, run.get("run_dir", "")).get("job", {})
        plans.append({"project": item["project"], "run": rid, "run_dir": run.get("run_dir", ""), "kind": "approved",
                      "partition": job.get("partition", ""), "cores": job_cores(job),
                      "walltime_h": round(walltime_hours(job.get("walltime", "")), 3),
                      "reserved_core_h": round(reserved(job), 1), "parent": run.get("parent_run", "")})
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
    files = sorted((AUTO / "reports").glob("*.md"))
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
    path = AUTO / "loop.log"
    if not path.exists():
        print("no loop log yet")
        return 0
    os.execvp("tail", ["tail", "-n", str(args.n), *(["-f"] if args.follow else []), str(path)])
    return 0


def tick_time(tick: object) -> datetime | None:
    try:
        return datetime.strptime(str(tick), "T%Y%m%d-%H%M%S").astimezone()
    except ValueError:
        return None


def reported_agents() -> dict[tuple[str, str], dict]:
    """``(tick, project) -> {exit, reason, minutes}`` from the monthly reports (ticks before the ledger had them)."""
    found: dict[tuple[str, str], dict] = {}
    for path in sorted((AUTO / "reports").glob("*.md")):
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
        text = (AUTO / "loop.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    return {m.group(1): {"result": m.group(2), "agents": int(m.group(3)), "failures": int(m.group(4))}
            for m in re.finditer(r"tick (T\d{8}-\d{6}): (\w+), (\d+) agents, (\d+) failed", text)}


def claimed_in_worklists(since: datetime) -> dict[tuple[str, str], str]:
    """Runs a person's claim kept from a tick since SINCE, with the holder, from the saved worklists."""
    found: dict[tuple[str, str], str] = {}
    for path in (AUTO / "ticks").glob("T*/worklist.json"):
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
        if name in shelved_projects(HUB) or not member_tool(path):
            continue
        if member_tool(path) == "obso" and research_or_note(config, name)[0] is None:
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
    if not AUTO.exists():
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


# ---------------------------------------------------------------- commands for the agent

def no_runs_for_obsops(name: str, path: Path, what: str) -> None:
    if member_tool(path) == "obso":
        raise AutoError(f"{name} is an obsops project: {what}. Its analyses run with `obso run ... --slurm` "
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
            total += reserved(data.get("job", {}))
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



# ---------------------------------------------------------------- research mode: commands

CHARTER_SKELETON = """# charter: {name}

人が書き、hub auto の研究モードの agent は読むだけにする（変えると tick の後に戻され、hub auto が pause する）。
数値で照らす部分（固定値、予算、期間）は hub の `auto/config.toml` の `[research.{name}]` に置く。
「必須」と書いた節は gate か人が守る。それ以外は目安で、agent は理由を LOG に書けば外れてよい。
project の中で、決めた計算資源の枠の中なら、必須でない規則は強くしない。

## 目的

## 問い（目安）

- Q1: …（答えが出たとする判定: 指標、閾値、比べる対照）
- Q2: …

## 固定する条件（必須）

問いを決める物理パラメータの値と単位、simulator、基準 run（人が smoke を通したもの）。
入力の値で照合する固定値（`[research.{name}.fixed]`）は、問いそのものを決める値だけにする。条件を変えた比較が研究の中身なら
置かなくてよく、そのときは「何を対象にし、結論をどの値に直して書くか」をここに書く。

## 動かしてよいもの

固定する条件のほかは agent が決める（格子、箱、境界、時間、粒子数、数値解法、診断、project 内のパッチ）。

## 対照として成り立つ条件（目安）

smoke の合否にする物理条件の初めの案。agent は物理の根拠（独立解、見積もり）があれば直してよく、直した基準と根拠を
LOG に書いてから使う。

## 成果物

LOG、notes、解析 README、いまの答えの表（`research/RESULTS.md`）、週報（`research/weekly/`）、
最終報告（`research/REPORT.md`）。論文は agent が書かない。論文を結び付けたとき（`[research.{name}]` の `paper`）は、
別の agent（書く役）が論文の `BRIEF.md` を結果から書き、研究の agent はそれを読んで計画に反映する。

## agent が決めないこと（必須）

charter と `auto/config.toml` の変更、固定する条件を変えた計算、枠を超える投入、共有の simulator や他の project・論文への変更。

## 終わり方

- 目的に答える絵が描けたら、終わりを申告して（`hub auto finish`）REPORT を書く。絵とは、(a) 閾値の内か外かではなく曲線とその幅で示し、
  (b) なぜそうなるかの機構を基準になる解や見積もりと照らして説明し、(c) 幾何・箱・時刻などの近似に頼る結論を区別したもの。
- 問いの判定を満たしただけでは終えない。判定は進み具合の目安で、満たした後も、PLAN の「面白くなりそうな線」から採った問いが
  残り、枠と期間があれば続ける。残す問いは、残す理由を REPORT に書く。
- 期間が終わった、総額を使った（総額を使い切ったら終わりを申告する）。
- 2 週続けてどの問いにも進展が無い。そのときは自分の投入を hold して人に方針を聞く。
- 最終報告の後、延長するか終えるかは人が決める（`./hub auto research extend`・`close`）。
"""

PLAN_SKELETON = """# 計画（最終更新: まだ無い）

hub auto の研究モードの agent が毎回書き直す（200 行以内）。

## 問いの状態

## 今の仮説

## 点検

## 面白くなりそうな線

## 次の実験

## 今週の配分

## 人の答え待ちの線
"""

INBOX_SKELETON = """# INBOX

人から研究モードの agent への書き込み。1 件を `- ` で始まる 1 行で書く（`./hub auto tell {name} "..."` でも足せる）。
agent は次の tick で読み、対応した行の末尾に「→ 済 T…（対応）」を足す。
"""

def add_research_note(path: Path, name: str) -> bool:
    """Put the research-mode note into the member's ``## runops hub`` section, or bring an older one up to date."""
    agents = path / "AGENTS.md"
    text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
    note = research_note(member_tool(path), HUB, name)
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.startswith(RESEARCH_NOTE_MARK)), None)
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
        lines = (lines + [""] if text.strip() else []) + section_block(HUB, path, ["research"], name)
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def declare_finish(config: dict, name: str, why: str, by: str) -> None:
    rs = research_settings(config, name)
    if rs is None:
        raise AutoError(f"{name} is not in research mode")
    if not why.strip():
        raise AutoError("--why is required")
    state = research_state(name)
    phase = research_phase(rs, state)
    if phase in ("ending", "ended"):
        raise AutoError(f"the research of {name} is already over ({phase}); ./hub auto research status {name}")
    state.update(finish_at=stamp(), finish_why=" ".join(why.split())[:500], finish_by=by)
    save_research_state(name, state)
    ledger_add(event="finish", tick=os.environ.get("HUB_AUTO_TICK", ""), project=name, by=by, why=state["finish_why"])
    print(f"{name}: finish declared; nothing more is submitted, and the final report is written once auto's own "
          f"runs are done (at most {rs['final_wait_days']:g} days). To take it back: "
          f"./hub auto research extend {name} --end {rs['end']}")


def cmd_finish(args) -> int:
    name, _ = here(args.project)
    if not os.environ.get("HUB_AUTO_TICK"):
        raise AutoError(f"hub auto finish is for the research agent inside a tick; people use "
                        f"./hub auto research finish {name} --why ...")
    declare_finish(load_config(), name, args.why, CREATOR)
    return 0


def research_block(text: str, name: str) -> re.Match | None:
    """The ``[research.NAME]`` table of auto/config.toml as text, up to the next table."""
    return re.search(rf"(?m)^\[research\.{re.escape(name)}\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|$))*", text)


def set_research_values(name: str, values: dict) -> None:
    """Rewrite ``key = value`` lines of ``[research.NAME]`` in auto/config.toml, keeping comments and the rest."""
    path = AUTO / "config.toml"
    text = path.read_text(encoding="utf-8")
    found = research_block(text, name)
    if found is None:
        raise AutoError(f"auto/config.toml has no [research.{name}] table")
    block = found.group(0)
    for key, value in values.items():
        line = re.compile(rf"(?m)^({re.escape(key)}\s*=\s*)(\"[^\"\n]*\"|[^\s#]+)")
        if line.search(block):
            block = line.sub(lambda m: m.group(1) + toml_value(value), block, count=1)
        else:
            head, rest = block.split("\n", 1)
            block = f"{head}\n{key} = {toml_value(value)}\n{rest}"
    new = text[:found.start()] + block + text[found.end():]
    tomllib.loads(new)  # fail loudly rather than leave a broken file
    path.write_text(new, encoding="utf-8")


def remove_research_note(path: Path) -> bool:
    """Take the research-mode note out of the member's AGENTS.md (the bullet and its continuation lines)."""
    agents = path / "AGENTS.md"
    lines = agents.read_text(encoding="utf-8").splitlines() if agents.is_file() else []
    first = next((i for i, line in enumerate(lines) if line.startswith(RESEARCH_NOTE_MARK)), None)
    if first is None:
        return False
    last = first + 1
    while last < len(lines) and lines[last].startswith("  ") and lines[last].strip():
        last += 1
    del lines[first:last]
    agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def cmd_research_extend(args, path: Path) -> int:
    config = load_config()
    rs = research_settings(config, args.name)
    if rs is None:
        raise AutoError(f"{args.name} is not in research mode")
    busy = running_tick()
    if busy:
        raise AutoError(f"{busy}; run ./hub auto pause --wait first (auto/config.toml changes under a research "
                        "agent are put back)")
    end = parse_day(args.end)
    if end is None or args.end != f"{end:%Y-%m-%d}":
        raise AutoError(f"--end {args.end!r} is not a date (YYYY-MM-DD)")
    if end + timedelta(days=1) <= now():
        raise AutoError(f"--end {args.end} is already over")
    values: dict = {"end": args.end}
    for key, given in (("term_core_h", args.term), ("week_core_h", args.week)):
        if given is not None:
            if given <= 0:
                raise AutoError(f"{key} must be above 0")
            values[key] = int(given) if float(given).is_integer() else given
    before = (AUTO / "config.toml").read_text(encoding="utf-8")
    set_research_values(args.name, values)
    try:
        new = research_settings(load_config(), args.name)
    except AutoError:
        (AUTO / "config.toml").write_text(before, encoding="utf-8")
        raise
    state = research_state(args.name)
    was = research_phase(rs, state)
    for key in ("final_at", "finish_at", "finish_why", "finish_by", "paper_final_at"):
        state.pop(key, None)
    save_research_state(args.name, state)
    moved = ""
    report = path / "research" / "REPORT.md"
    if was == "ended" and report.is_file():
        target = path / "research" / "reports" / f"{rs['end']}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            report.rename(target)
            moved = str(target.relative_to(path))
    ledger_add(event="extend", project=args.name, old_end=rs["end"], **values, phase=was)
    print(f"{args.name}: the term now ends on {new['end']} (it was {rs['end']}, {was}); term {new['term_core_h']:,.0f}, "
          f"week {new['week_core_h']:,.0f} core-h"
          + (f"; the report moved to {moved} (commit it in the project)" if moved else ""))
    print("  if the charter states the term or the limits, edit it now (still paused), then ./hub auto resume")
    return 0


def cmd_research_close(args, path: Path) -> int:
    config = load_config()
    rs = research_settings(config, args.name)
    if rs is None:
        raise AutoError(f"{args.name} is not in research mode")
    busy = running_tick()
    if busy:
        raise AutoError(f"{busy}; run ./hub auto pause --wait first")
    state = research_state(args.name)
    phase = research_phase(rs, state)
    if phase != "ended" and not args.force:
        raise AutoError(f"the research of {args.name} has no final report yet ({phase}); ./hub auto research finish "
                        f"{args.name} --why ... and wait for the report, or close --force")
    table = {k: v for k, v in (config["projects"].get(args.name) or {}).items() if k != "mode"}
    set_project_table(args.name, table)
    cfg = AUTO / "config.toml"
    text = cfg.read_text(encoding="utf-8")
    found = research_block(text, args.name)
    if found is not None:
        note = (f"# closed {now():%Y-%m-%d} (./hub auto research close): {args.name} is back in the safety net; "
                "this table is kept as the record of the term\n")
        cfg.write_text(text[:found.start()] + note + text[found.start():], encoding="utf-8")
        tomllib.loads(cfg.read_text(encoding="utf-8"))
    removed = remove_research_note(path)
    ledger_add(event="close", project=args.name, phase=phase, end=rs["end"])
    print(f"{args.name}: research mode is off; hub auto works there as the safety net again"
          + ("; took the research-mode note out of its AGENTS.md" if removed else ""))
    if rs["paper"]:
        print(f"  its paper: {rs['paper']} (the writer no longer updates it)")
    return 0


def cmd_research(args) -> int:
    path = member(args.name)
    if args.action == "finish":
        declare_finish(load_config(), args.name, args.why, f"{getpass.getuser()}@{HOST}")
        return 0
    if args.action == "extend":
        if not args.end:
            raise AutoError("research extend NAME --end YYYY-MM-DD [--term CORE_H] [--week CORE_H]")
        return cmd_research_extend(args, path)
    if args.action == "close":
        return cmd_research_close(args, path)
    if args.action == "init":
        config = load_config()
        rs, _ = research_or_note(config, args.name)
        charter = path / (rs["charter"] if rs else RESEARCH_DEFAULTS["charter"])
        made = []
        for target, body in ((charter, CHARTER_SKELETON), (path / "research" / "PLAN.md", PLAN_SKELETON),
                             (path / "research" / "INBOX.md", INBOX_SKELETON)):
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body.format(name=args.name), encoding="utf-8")
            made.append(str(target.relative_to(path)))
        weekly = path / "research" / "weekly"
        if not weekly.exists():
            weekly.mkdir(parents=True)
            (weekly / ".gitkeep").write_text("", encoding="utf-8")
            made.append("research/weekly/")
        print(f"{args.name}: made {', '.join(made)}" if made else f"{args.name}: research/ is already there; nothing overwritten")
        if add_research_note(path, args.name):
            print(f"added or updated the research-mode note in {path / 'AGENTS.md'} (## runops hub)")
        if rs is None:
            print(f"next: set [projects.{args.name}] mode = \"research\" and a [research.{args.name}] table in "
                  f"{AUTO / 'config.toml'}")
        return 0
    config = load_config()
    line = research_line(config, args.name)
    print(line or f"{args.name} is not in research mode")
    state = research_state(args.name)
    if state:
        print("  state: " + ", ".join(f"{k} {hm(state[k])}" for k in ("plan_at", "weekly_at", "review_at",
                                                                     "directions_at", "paper_at", "finish_at",
                                                                     "final_at")
                                      if state.get(k))
              + f"; agent minutes today {float((state.get('minutes') or {}).get(now().date().isoformat(), 0)):g}")
    return 0


def reader_roles(config: dict) -> dict[str, list[str]]:
    """Which research roles name each reader: ``{"claude": ["small_body: review", …]}``."""
    roles: dict[str, list[str]] = defaultdict(list)
    for name in sorted(config["projects"]):
        rs, _ = research_or_note(config, name)
        if rs is None:
            continue
        for key, role, on in (("review_readers", "review", rs["review_hours"]),
                              ("directions_readers", "directions", rs["directions_hours"])):
            for reader in dict.fromkeys(rs[key] or ["codex"]) if on else []:
                roles[reader].append(f"{name} {role}")
    return roles


def reader_lines(config: dict, brief: bool = False) -> list[str]:
    """The readers for ./hub auto readers; with BRIEF one line for ./hub auto status (nothing without research)."""
    try:
        table = reader_table(config)
    except AutoError as exc:
        return [f"readers: !! {exc}"]
    roles = reader_roles(config)
    blocks = reader_blocks()
    if brief:
        named = [r for r in table if roles.get(r)]
        if not named or (named == ["codex"] and not reader_unusable(table["codex"], blocks.get("codex"))):
            return []
        return ["readers: " + ", ".join(
            f"{r} ({reader_unusable(table[r], blocks.get(r)) or 'ok'})" for r in named)]
    lines = []
    for reader, spec in table.items():
        state = reader_unusable(spec, blocks.get(reader)) or "ok"
        lines.append(f"{reader} [{spec['kind']}] {' '.join(spec['command'] + spec['args'])}: {state}"
                     f"; used by: {', '.join(roles.get(reader, [])) or 'no role'}")
    return lines


def cmd_readers(args) -> int:
    config = load_config()
    table = reader_table(config)
    unknown = [n for n in args.names if n not in table]
    if unknown:
        raise AutoError(f"no reader {', '.join(unknown)} (the readers are {', '.join(table)})")
    if args.check:
        import tempfile
        for reader in args.names or list(table):
            spec = table[reader]
            if shutil.which(spec["command"][0]) is None:
                continue  # the line below says it is not installed
            with tempfile.TemporaryDirectory(prefix="hub-auto-reader-") as tmp:
                work = Path(tmp)
                print(f"asking {reader} ...", flush=True)
                result = run_reader(config, reader, {**spec, "timeout_min": min(float(spec["timeout_min"]), 5)},
                                    "readers-check", work, "check", work,
                                    "Reply with the two letters OK and nothing else.\n",
                                    lambda: "", lambda **_: None, label=f"check.{reader}")
            if result["exit"] == 0 and "OK" in result["last"]:
                reader_clear(reader)
            else:
                why = ("no answer in 5 min" if result["reason"] == "timeout" else
                       f"exit {result['exit']}: {' '.join((result['error'] or result['last']).split())[-200:]}")
                reader_block(config, reader, why)
    for line in reader_lines(config):
        print(line)
    return 0


def cmd_tell(args) -> int:
    path = member(args.name)
    inbox = path / "research" / "INBOX.md"
    if not inbox.exists():
        inbox.parent.mkdir(parents=True, exist_ok=True)
        inbox.write_text(INBOX_SKELETON.format(name=args.name), encoding="utf-8")
    text = " ".join(args.text.split())
    with open(inbox, "a", encoding="utf-8") as handle:
        handle.write(f"- {now():%Y-%m-%d %H:%M} {text}\n")
    ledger_add(event="tell", project=args.name, text=text[:500])
    print(f"wrote to {inbox}; the next tick in {args.name} reads it")
    return 0


def cmd_cancel_own(args) -> int:
    name, path = here(args.project)
    no_runs_for_obsops(name, path, "obso has no cancel, and an analysis job ends within the analysis-job limits")
    config = load_config()
    rs = research_settings(config, name)
    if rs is None:
        raise AutoError(f"cancel-own is for research-mode projects; {name} is not one")
    if not args.why.strip():
        raise AutoError("--why is required")
    tick = os.environ.get("HUB_AUTO_TICK", "")
    by_id = {r["id"]: r for r in list_runs(path)}
    problems = []
    for rid in args.runs:
        run = by_id.get(rid)
        if run is None:
            problems.append(f"{rid}: no such run in {name}")
            continue
        if manifest(path, run.get("run_dir", "")).get("origin", {}).get("created_by") != CREATOR:
            problems.append(f"{rid} was not created by hub auto; cancel-own stops only auto's own runs")
        if run.get("status") not in ACTIVE:
            problems.append(f"{rid} is {run.get('status')}; only waiting or running runs are cancelled")
        other = claimed_by_other(name, rid, tick)
        if other:
            problems.append(f"{rid} is {other}")
    if problems:
        print("refused, nothing cancelled:\n  - " + "\n  - ".join(problems))
        return 3
    failed = 0
    for rid in args.runs:
        why = f"hub auto (research): {args.why}"
        res = runo(path, "cancel", rid, "--why", why, "-y", env=clean_env())
        ledger_add(event="cancel", own=True, tick=tick, project=name, run=rid, why=args.why, ok=res.returncode == 0)
        failed += res.returncode != 0
        print(f"  {'cancelled' if res.returncode == 0 else '!! runo cancel failed for'} {rid}"
              + ("" if res.returncode == 0 else f": {res.stderr.strip()[-200:]}"))
    return 1 if failed else 0


def research_usage_lines(config: dict, since: datetime, events: list[dict]) -> list[str]:
    """The research section of ./hub auto usage: what each research project spent and did."""
    lines = []
    for name in sorted(config["projects"]):
        try:
            rs = research_settings(config, name)
        except AutoError as exc:
            lines.append(f"  {name}: !! {exc}")
            continue
        if rs is None:
            continue
        spent = research_usage(config, rs)
        mine = [e for e in events if e.get("project") == name]
        cancels = sum(1 for e in mine if e.get("event") == "cancel" and e.get("own"))
        tells = sum(1 for e in mine if e.get("event") == "tell")
        asked = sum(1 for e in mine if e.get("event") == "defer")
        guarded = sum(1 for e in mine if e.get("event") == "protected")
        agents = [e for e in mine if e.get("event") == "agent"]
        heads = 0
        failed_runs = 0
        if name in members():
            path = member(name)
            try:
                heads = len(re.findall(r"(?m)^## .*\[research\]", (path / "LOG.md").read_text(encoding="utf-8")))
            except OSError:
                heads = 0
            try:
                failed_runs = sum(1 for r in list_runs(path) if r.get("status") == "failed"
                                  and (parse_time(r.get("created_at", "")) or since) >= rs["start_at"])
            except AutoError:
                failed_runs = 0
        kinds = ", ".join(f"{k} {n} ({spent['kind_core_h'][k]:,.0f})" for k, n in sorted(spent["kinds"].items())) or "none"
        lines += [
            f"  {name} (autonomy {rs['autonomy']:g}, {rs['start']} – {rs['end']}): term {spent['term_all']:,.0f}/"
            f"{rs['term_core_h']:,.0f} core-h, autonomous {spent['term_auto']:,.0f}/"
            f"{rs['autonomy'] * rs['term_core_h']:,.0f}; submitted in the term: {kinds}",
            f"    agents {len(agents)} ({sum(float(e.get('minutes') or 0) for e in agents):.0f} min) in these days; "
            f"own cancels {cancels}, failed runs in the term {failed_runs}, [research] LOG headings {heads}, "
            f"questions {asked}, lines from the person {tells}, protected-file changes {guarded}",
        ]
    return lines

# ---------------------------------------------------------------- main

def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="./hub auto", add_help=False)
    sub = top.add_subparsers(dest="command")
    sub.add_parser("status")
    sub.add_parser("help")
    p = sub.add_parser("start")
    p.add_argument("--foreground", action="store_true")
    sub.add_parser("loop")
    p = sub.add_parser("pause")
    p.add_argument("--now", action="store_true")
    p.add_argument("--wait", action="store_true")
    sub.add_parser("resume")
    p = sub.add_parser("stop")
    p.add_argument("--now", action="store_true")
    p.add_argument("--force", action="store_true")
    sub.add_parser("kick")
    p = sub.add_parser("tick")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--project", default="")
    p.add_argument("--no-agent", action="store_true")
    p.add_argument("--no-sync", action="store_true")
    p = sub.add_parser("enable")
    p.add_argument("name")
    p.add_argument("--no-analyze", action="store_true")
    p.add_argument("--no-continue", action="store_true")
    p.add_argument("--no-derive", action="store_true")
    p.add_argument("--no-branch", action="store_true")
    p.add_argument("--total", type=float, default=0)
    p = sub.add_parser("disable")
    p.add_argument("name")
    for name in ("hold", "unhold"):
        p = sub.add_parser(name)
        p.add_argument("target")
        p.add_argument("--why", default="")
        if name == "hold":
            p.add_argument("--submits-only", action="store_true")
    p = sub.add_parser("claim")
    p.add_argument("target")
    p.add_argument("--hours", type=float, default=None)
    p.add_argument("--why", default="")
    p.add_argument("--session", default="")
    p = sub.add_parser("usage")
    p.add_argument("--days", type=float, default=7)
    p.add_argument("--no-runs", action="store_true")
    p = sub.add_parser("release")
    p.add_argument("target", nargs="?", default="")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("proposals")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("approve")
    p.add_argument("number", type=int)
    p.add_argument("--yes", "-y", action="store_true")
    p = sub.add_parser("reject")
    p.add_argument("number", type=int)
    p.add_argument("--keep-runs", action="store_true")
    p = sub.add_parser("cancel")
    p.add_argument("--yes", "-y", action="store_true")
    p = sub.add_parser("digest")
    p.add_argument("--no-send", action="store_true")
    p.add_argument("--to", default="")
    p = sub.add_parser("report")
    p.add_argument("-n", type=int, default=1)
    p = sub.add_parser("log")
    p.add_argument("-f", "--follow", action="store_true")
    p.add_argument("-n", type=int, default=40)
    p = sub.add_parser("research")
    p.add_argument("action", choices=["init", "status", "finish", "extend", "close"])
    p.add_argument("name")
    p.add_argument("--why", default="")
    p.add_argument("--end", default="")
    p.add_argument("--term", type=float, default=None)
    p.add_argument("--week", type=float, default=None)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("finish")
    p.add_argument("--why", required=True)
    p.add_argument("--project", default="")
    p = sub.add_parser("tell")
    p.add_argument("name")
    p.add_argument("text")
    p = sub.add_parser("readers")
    p.add_argument("--check", action="store_true")
    p.add_argument("names", nargs="*")
    p = sub.add_parser("cancel-own")
    p.add_argument("runs", nargs="+")
    p.add_argument("--why", required=True)
    p.add_argument("--project", default="")
    p = sub.add_parser("submit")
    p.add_argument("runs", nargs="+")
    p.add_argument("--kind", required=True, choices=list(SUBMIT_KINDS))
    p.add_argument("--smoke", default="")
    p.add_argument("--basis", default="")
    p.add_argument("--proposal", type=int)
    p.add_argument("--branch-of", default="")
    p.add_argument("--project", default="")
    p.add_argument("--check", action="store_true")
    p.add_argument("--supersedes", type=int, action="append", default=[])
    p = sub.add_parser("propose")
    p.add_argument("--kind", required=True, choices=["continue", "derive", "other"])
    p.add_argument("--title", required=True)
    p.add_argument("--why", required=True)
    p.add_argument("--run", action="append", default=[])
    p.add_argument("--core-h", type=float, default=0)
    p.add_argument("--project", default="")
    p.add_argument("--supersedes", type=int, action="append", default=[])
    p = sub.add_parser("defer")
    p.add_argument("runs", nargs="+")
    p.add_argument("--why", required=True)
    p.add_argument("--project", default="")
    return top


def main(argv: list[str]) -> int:
    if argv[:1] == ["shim"]:
        return shim(argv[1], argv[2:])
    if not argv:
        argv = ["status"]
    if argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    try:
        args = parser().parse_args(argv)
    except SystemExit as exc:
        print(USAGE, file=sys.stderr)
        return int(exc.code or 2)
    commands = {
        "status": cmd_status, "start": cmd_start, "loop": lambda _: loop(), "pause": cmd_pause,
        "resume": cmd_resume, "stop": cmd_stop, "kick": cmd_kick, "tick": cmd_tick, "enable": cmd_enable,
        "disable": cmd_disable, "hold": lambda a: cmd_hold(a, True), "unhold": lambda a: cmd_hold(a, False),
        "claim": cmd_claim, "release": cmd_release, "proposals": cmd_proposals, "approve": cmd_approve,
        "reject": cmd_reject, "cancel": cmd_cancel, "report": cmd_report, "log": cmd_log,
        "submit": cmd_submit, "propose": cmd_propose, "defer": cmd_defer, "usage": cmd_usage,
        "research": cmd_research, "tell": cmd_tell, "cancel-own": cmd_cancel_own, "readers": cmd_readers,
        "finish": cmd_finish, "digest": cmd_digest,
    }
    try:
        return commands[args.command](args)
    except AutoError as exc:
        print(f"hub auto: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
