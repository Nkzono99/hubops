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
    proposals/N.json    follow-ups beyond the automatic limits
    reports/YYYY-MM.md  what each tick did
    ticks/ID/           worklist, prompt, agent events and final message of one tick
    loop.log            the loop's own output
    bin/                sbatch and tssrun wrappers put first on the agent's PATH

Run ``./hub auto help`` for the commands.
"""
from __future__ import annotations

import argparse
import fcntl
import fnmatch
import hashlib
import json
import os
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
from string import Template

LIB = Path(__file__).resolve().parent
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

import status as hubstatus  # noqa: E402  (finished runs nothing records, as ./hub status finds them)
from projects import member_paths, member_tool, shelved_projects  # noqa: E402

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
ACTIVE = {"submitted", "running"}
LAYOUT_KEYS = ("processes", "threads", "cores", "nodes", "ntasks", "cpus_per_task")
HOST = socket.gethostname()

DEFAULTS: dict = {
    "auto": {
        "interval_min": 120, "quiet_hours": 6, "claim_hours": 3, "agent_timeout_min": 90,
        "claim_after_end_hours": 12, "claim_max_days": 7,
        "max_runs_per_project": 8, "max_auto_chain": 3, "give_up_after": 2,
        "pause_after_failures": 3, "runner": ["codex", "exec"], "runner_args": [],
        "sandbox": "workspace-write", "keep_tick_days": 30,
    },
    "budget": {
        "window_days": 7, "total": 50000, "derived_total": 10000, "derived_per_run": 500,
        "continue_per_run": 12000, "continue_parent_factor": 1.0, "max_cores": 560,
        "floor_fraction": 0.10, "floor_partitions": ["gr20001a"],
        "partition": {"gr20001a": 20000, "hpa": 30000, "gr10451a": 30000},
    },
    "analysis": {"partitions": ["gr10451a"], "max_cores": 32, "max_hours": 1.0},
    "continue": {
        "job_keys": ["walltime", "partition", "pre_commands", "memory", "job_name"],
        "keys": {
            "beach": ["run.batch_count"],
            "emses": ["jobcon.nstep", "jobcon.jobnum", "jobcon.resume", "jobcon.checkpoint_*"],
            "emses_checkpoint": ["jobcon.nstep", "jobcon.jobnum", "jobcon.resume", "jobcon.checkpoint_*"],
            "grain": ["run.steps", "checkpoint.*", "output.*"],
        },
    },
    "projects": {},
}

MEMBER_NOTE_MARK = "- hub auto may visit this project"
MEMBER_NOTE = (
    "- hub auto may visit this project on a schedule: it analyses finished runs that nothing\n"
    "  records yet, appends `[auto]` entries to `LOG.md`, and submits the continuations, small\n"
    "  follow-ups and approved branches it may (`--created-by hub-auto`, tag `auto`). Inside a\n"
    "  tick, `hub auto submit` stands in for the confirmation before a submit. Leave the runs it\n"
    "  has claimed alone (see `{hub}/hub auto status`), or free one with\n"
    "  `./hub auto release PROJECT/RUN` in the hub. Do not claim runs when you create them: if\n"
    "  auto could misread a run's output, write the analysis steps (script, README, columns to\n"
    "  watch) in its `why` or a `runo note` instead. Claim (`--why` required) only runs you will\n"
    "  write up in this session; the claim ends some hours after the run finishes. Write an\n"
    "  approved branch as `runo note RUN \"branch (approved YYYY-MM-DD, cap N core-h): ...\"` so\n"
    "  auto can carry it out if your session ends first. Stop auto's submissions with\n"
    "  `./hub auto hold TARGET --submits-only --why ...` (it still analyses), or keep it away\n"
    "  entirely with `./hub auto hold TARGET --why ...`."
)

USAGE = """usage: ./hub auto COMMAND [args]

for people (any login node; the state lives in auto/ on the shared file system)
  status                       loop, budget used, claims, holds, questions, proposals (default)
  start [--foreground]         start the loop in a detached tmux session on this node (hub-auto-<hub>-xxxx)
  pause [--now]                let the running agent finish, then wait (--now: stop it too)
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
  proposals [--all]            proposals waiting for you
  approve N [--yes]            submit the runs of proposal N (or let the next tick make them)
  reject N [--keep-runs]       drop proposal N (and delete its created runs)
  cancel [--yes]               runo cancel every simulation auto submitted that waits or runs
  report [-n N]                the last N tick reports
  log [-f] [-n N]              the loop's own log

for the agent inside a tick (run in its project)
  submit RUN... --kind continue|derive|approved|branch --basis TEXT [--proposal N] [--branch-of RUN] [--check]
  propose --kind continue|derive|other --title TEXT --why TEXT [--run RUN]... [--core-h N]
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

    flock on /LARGE0 and /LARGE1 (Lustre) holds across login nodes, and the kernel drops it
    when the process dies, so a crashed loop or tick leaves nothing to clean up.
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


def list_runs(project: Path) -> list[dict]:
    """``runo list --all --brief --json``: every run in view (not archived, not scratch)."""
    try:
        res = runo(project, "list", "--all", "--brief", "--json")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AutoError(f"runo list in {project}: {exc}") from None
    if res.returncode != 0:
        raise AutoError(f"runo list in {project} failed: {(res.stderr or res.stdout).strip()[-300:]}")
    try:
        data = json.loads(res.stdout)
    except ValueError:
        raise AutoError(f"runo list in {project} printed no JSON") from None
    return data if isinstance(data, list) else []


def manifest(project: Path, run_dir: str) -> dict:
    if not run_dir:
        return {}
    try:
        return tomllib.loads((project / run_dir / "manifest.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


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


def used(data: dict) -> float:
    """Core-hours a run has used: cores × (finish − start) over its attempts (a running one up to now)."""
    job = data.get("job", {})
    cores = job_cores(job)
    total = 0.0
    for attempt in job.get("attempts", []) or []:
        start = parse_time(attempt.get("started_at", ""))
        if start is None:
            continue
        end = parse_time(attempt.get("finished_at", "")) or now()
        total += max((end - start).total_seconds(), 0.0) / 3600 * cores
    return total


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
    counts cores × walltime.
    """
    cost = float(event.get("reserved_core_h", 0) or 0)
    if event.get("kind") == "analysis" or not event.get("run_dir"):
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
            start, end = parse_time(attempt.get("started_at", "")), parse_time(attempt["finished_at"])
            hours = (end - start).total_seconds() / 3600 if start and end else 0.0
            return max(hours, 0.0) * int(event.get("cores") or 1), False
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
        if running and event.get("kind") in ("continue", "derive", "branch"):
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


def changed_params(parent: dict, child: dict) -> list[str]:
    a, b = flat_params(parent.get("params", {})), flat_params(child.get("params", {}))
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def continuation_problems(config: dict, parent: dict, child: dict) -> list[str]:
    """Why CHILD is not a continuation of PARENT; empty when it is one.

    A continuation changes only the end time and checkpoint keys of its adapter
    (``[continue.keys]``) and the job keys in ``[continue].job_keys``, and keeps the layout.
    """
    adapter = child.get("simulator", {}).get("adapter", "")
    keys = config["continue"]["keys"]
    patterns = keys.get(adapter, keys.get("*", []))
    other = [k for k in changed_params(parent, child) if not any(fnmatch.fnmatchcase(k, p) for p in patterns)]
    problems = []
    if other:
        shown = ", ".join(other[:8]) + (f" and {len(other) - 8} more" if len(other) > 8 else "")
        problems.append(
            f"inputs other than the continuation keys ({', '.join(patterns) or 'none for ' + adapter}) "
            f"differ from the parent: {shown}"
        )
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


def gate(config: dict, name: str, project: Path, run_ids: list[str], kind: str,
         number: int | None = None, holder: str = "", branch_of: str = "") -> tuple[list[dict], list[str]]:
    """The submissions RUN_IDS would make, and every reason they may not. Submits nothing."""
    problems: list[str] = []
    settings = project_settings(config, name)
    if settings is None and name in shelved_projects(HUB):
        problems.append(f"{name} is set aside in the hub (./hub shelf); ./hub restore {name} first")
    elif settings is None:
        problems.append(f"{name} is not enabled in auto/config.toml")
    elif kind in ("continue", "derive", "branch") and not settings[kind]:
        problems.append(f"{kind} is off for {name} in auto/config.toml; propose it instead")
    if kind not in ("continue", "derive", "approved", "branch"):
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
        twins = [o["id"] for o in runs if o["id"] != rid and run.get("input_hash")
                 and o.get("input_hash") == run.get("input_hash") and o.get("status") in ACTIVE | {"completed"}]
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
                if depth > int(config["auto"]["max_auto_chain"]):
                    problems.append(f"{rid} would be auto's continuation number {depth} in a row "
                                    f"(max_auto_chain {config['auto']['max_auto_chain']}); propose it")
        elif kind == "derive" and cost > float(budget["derived_per_run"]):
            problems.append(f"{rid}: {cost:,.0f} core-h is over derived_per_run {budget['derived_per_run']:,}")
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
    if kind in ("continue", "derive", "branch") and plans:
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
    problems = analysis_problems(load_config(), request)
    if problems:
        limits = load_config()["analysis"]
        print(f"hub auto refused this {tool}:\n  - " + "\n  - ".join(problems) +
              f"\n  Inside a tick, agents may submit analysis jobs only ({', '.join(limits['partitions'])}, "
              f"<= {limits['max_cores']} cores, <= {limits['max_hours']:g} h). Simulation runs go through "
              "`hub auto submit`; anything else, `hub auto propose`.", file=sys.stderr)
        return 1
    hours = 1.0 if request["hours"] is None else request["hours"]
    event = {
        "tick": os.environ.get("HUB_AUTO_TICK", ""), "project": os.environ.get("HUB_AUTO_PROJECT", ""),
        "kind": "analysis", "tool": tool, "partition": request["partition"], "cores": request["cores"],
        "walltime_h": hours, "reserved_core_h": round(request["cores"] * hours, 1),
        "script": request["script"] or request["wrap"][:200], "cwd": os.getcwd(),
    }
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


def worklist(config: dict, name: str, project: Path, runs: list[dict], events: list[dict], holder: str) -> dict:
    """What a tick hands to the agent of one project."""
    settings = project_settings(config, name) or {"analyze": False}
    limits = config["auto"]
    quiet = timedelta(hours=float(limits["quiet_hours"]))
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

    Same work: the same input, or another continuation of the same parent. Auto yields to a
    person's run; of two auto runs the later one goes.
    """
    mine = {e["run"]: e for e in events if e.get("event") == "submit" and e.get("project") == name
            and e.get("kind") in ("continue", "derive")}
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
            same_input = bool(run.get("input_hash")) and run.get("input_hash") == other.get("input_hash")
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
        f"auto の継続が続くのは {config['auto']['max_auto_chain']} 回まで",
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
    keys = "; ".join(f"{adapter}: {', '.join(k)}" for adapter, k in config["continue"]["keys"].items())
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
        "derived_per_run": f"{config['budget']['derived_per_run']:,}", "continue_keys": keys,
        "window_days": f"{config['budget']['window_days']:g}", "budget": budget_text(config, work["project"]),
        "accepted": accepted, "quiet_hours": f"{config['auto']['quiet_hours']:g}",
        "worklist": json.dumps(work["runs"], ensure_ascii=False, indent=1),
    }
    return Template((TEMPLATES / "auto_tick.md").read_text(encoding="utf-8")).safe_substitute(mapping)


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


def run_agent(config: dict, name: str, project: Path, tick: str, tick_dir: Path, prompt: str,
              should_stop, beat) -> dict:
    settings = config["auto"]
    last = tick_dir / f"{name}.last.md"
    command = [
        *settings["runner"], "--skip-git-repo-check", "--cd", str(project), "--sandbox", settings["sandbox"],
        "--add-dir", str(AUTO), "--output-last-message", str(last), "--json", *settings["runner_args"], "-",
    ]
    env = {
        **os.environ, "PATH": f"{write_shims()}{os.pathsep}{os.environ.get('PATH', '')}",
        "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, "RUNOPS_HUB_DIR": str(HUB),
    }
    start = time.monotonic()
    reason = ""
    with open(tick_dir / f"{name}.events.jsonl", "w", encoding="utf-8") as out, \
            open(tick_dir / f"{name}.stderr.txt", "w", encoding="utf-8") as err:
        try:
            proc = subprocess.Popen(command, cwd=project, stdin=subprocess.PIPE, stdout=out, stderr=err,
                                    text=True, env=env, start_new_session=True)
        except OSError as exc:
            return {"exit": 127, "reason": f"could not start {command[0]}: {exc}", "minutes": 0.0, "last": ""}
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        deadline = start + float(settings["agent_timeout_min"]) * 60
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
    message = last.read_text(encoding="utf-8", errors="replace") if last.is_file() else ""
    return {"exit": code, "reason": reason, "minutes": round((time.monotonic() - start) / 60, 1), "last": message}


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
    if kind == "propose":
        return f"proposal #{event.get('proposal')}: {event.get('title', '')}"
    if kind == "defer":
        return f"deferred {event.get('run')}: {event.get('why', '')}"
    return json.dumps(event, ensure_ascii=False)


def git_changes(project: Path) -> dict[str, float] | None:
    """Changed and untracked paths of a git project with their mtimes; None outside a repository."""
    res = subprocess.run(["git", "--literal-pathspecs", "-C", str(project), "status", "--porcelain=v1", "-z",
                          "--untracked-files=all"], capture_output=True, check=False)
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


def commit_agent_changes(project: Path, tick: str, before: dict[str, float] | None) -> str:
    """Commit the paths the tick's agent changed (new or changed since ``before``).

    Paths that were already changed and are untouched are left for the people working there.
    Returns one line for the report, or "" when there is nothing to do.
    """
    if before is None:
        return ""
    after = git_changes(project) or {}
    paths = sorted(p for p, mtime in after.items() if before.get(p) != mtime)
    if not paths:
        return ""
    spec = b"".join(os.fsencode(p) + b"\0" for p in paths)
    base = ["git", "--literal-pathspecs", "-C", str(project)]
    added = subprocess.run([*base, "add", "-A", "--pathspec-from-file=-", "--pathspec-file-nul"],
                           input=spec, capture_output=True, check=False)
    message = f"[auto] {tick} の記録\n\nhub auto の agent が書いた LOG・note・解析の file と run の状態。\n"
    done = added.returncode == 0 and subprocess.run(
        [*base, "commit", "-q", "-m", message, "--pathspec-from-file=-", "--pathspec-file-nul"],
        input=spec, capture_output=True, check=False)
    if not done or done.returncode != 0:
        why = (added if added.returncode != 0 else done).stderr.decode(errors="replace").strip().splitlines()
        return f"git commit failed ({len(paths)} files left uncommitted): {why[-1] if why else 'unknown error'}"
    head = subprocess.run([*base, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
    return f"git commit {head.stdout.strip()} ({len(paths)} files)"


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
        if parts:
            lines.append(f"- {work['project']}: " + "; ".join(parts))
    for result in results:
        status = f"agent exit {result.get('exit')}" + (f" ({result['reason']})" if result.get("reason") else "")
        lines += ["", f"### {result['project']} — {status}, {result.get('minutes', 0):g} min", ""]
        lines += [f"- {describe_event(e)}" for e in result.get("events", [])]
        if result.get("commit"):
            lines.append(f"- {result['commit']}")
        if result.get("events"):
            lines.append("")
        lines.append(result.get("last", "").strip() or "(no final message)")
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
        start = "an agent would start" if work["runs"] or work["proposals"] else "no agent"
        print(f"===== {work['project']} ({flags}): {start}")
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
        if sync:
            try:
                res = runo(path, "sync", timeout=900)
                if res.returncode != 0:
                    sync_failed += 1
                    notes.append(f"{name}: runo sync failed (exit {res.returncode}): {res.stderr.strip()[-200:]}")
                else:
                    synced += 1
            except (OSError, subprocess.TimeoutExpired) as exc:
                sync_failed += 1
                notes.append(f"{name}: runo sync: {exc}")
        try:
            runs = list_runs(path)
        except AutoError as exc:
            notes.append(f"{name}: {exc}")
            continue
        if not dry_run:
            notes += reconcile(name, runs, events)
            notes += cancel_duplicates(config, name, path, runs, events)
        works.append(worklist(config, name, path, runs, ledger() if not dry_run else events, tick))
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
    busy = [w for w in works if w["runs"] or w["proposals"]]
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
            prompt = build_prompt(config, work, tick)
            (tick_dir / f"{name}.prompt.md").write_text(prompt, encoding="utf-8")
            result: dict = {"project": name, "runs": ids}
            if agents:
                say(f"agent in {name} for {len(ids)} runs")
                beat(state="agent", project=name, tick=tick)
                before = git_changes(path)
                result.update(run_agent(config, name, path, tick, tick_dir, prompt, should_stop, beat))
                say(f"agent in {name} ended: exit {result['exit']} {result['reason']} ({result['minutes']} min)")
                ledger_add(event="agent", tick=tick, project=name, runs=len(ids), exit=result["exit"],
                           reason=result["reason"], minutes=result["minutes"])
                result["commit"] = commit_agent_changes(path, tick, before)
                if result["commit"]:
                    say(f"{name}: {result['commit']}")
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
    return started + timedelta(minutes=float(config["auto"]["interval_min"]))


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
            due = max(next_due(config), idle_until)
            if not wanted.get("kick") and now() < due:
                beat(state="waiting", next_tick=stamp(due))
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
        f"{n} ({', '.join(k for k in ('analyze', 'continue', 'derive', 'branch') if project_settings(config, n)[k]) or 'sync only'})"
        for n in names) or "none (./hub auto enable NAME)"))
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
    for item in proposals():
        if item.get("status") in ("open", "accepted"):
            print(f"proposal #{item['id']} [{item['status']}] {item['project']} {item.get('kind')} "
                  f"~{float(item.get('core_h') or 0):,.0f} core-h: {item.get('title')}")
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
    for item in claims():
        lines.append(f"  claimed (leave alone): {describe_claim(item)}")
    events = ledger()
    questions = sum(len(deferred(events, n)) for n in {e.get("project", "") for e in events})
    waiting = [p for p in proposals() if p.get("status") == "open"]
    if questions or waiting:
        lines.append(f"  waiting for you: {questions} questions, {len(waiting)} proposals (./hub auto status)")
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


def add_member_note(path: Path) -> bool:
    """Put the hub auto note into the member's ``## runops hub`` section, or bring an older one up to date."""
    agents = path / "AGENTS.md"
    text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
    note = MEMBER_NOTE.format(hub=HUB)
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
    if "## runops hub" in lines:
        start = lines.index("## runops hub")
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        lines[end:end] = note.splitlines()
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:
        agents.write_text(text.rstrip("\n") + ("\n\n" if text else "") + "## runops hub\n\n" + note + "\n",
                          encoding="utf-8")
    return True


def cmd_enable(args) -> int:
    path = member(args.name)
    if member_tool(path) != "runo":
        raise AutoError(f"{args.name} is not a runops project; hub auto analyses and submits simulation runs only")
    table = {"analyze": not args.no_analyze, "continue": not args.no_continue, "derive": not args.no_derive}
    table["branch"] = not args.no_branch and (table["continue"] or table["derive"])
    if args.total:
        table["total"] = args.total
    set_project_table(args.name, table)
    print(f"enabled {args.name}: " + ", ".join(f"{k}={'on' if v else 'off'}" if isinstance(v, bool) else f"{k}={v}"
                                               for k, v in table.items()))
    if add_member_note(path):
        print(f"added the hub auto note to {path / 'AGENTS.md'} (## runops hub)")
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
    shown = 0
    for item in proposals():
        if not args.all and item.get("status") not in ("open", "accepted"):
            continue
        shown += 1
        print(f"#{item['id']} [{item.get('status')}] {item.get('project')} {item.get('kind')} "
              f"~{float(item.get('core_h') or 0):,.0f} core-h ({hm(item.get('at'))}, {item.get('tick', '-')})")
        print(f"   {item.get('title')}")
        print(f"   {item.get('why')}")
        if item.get("runs"):
            print(f"   runs: {', '.join(item['runs'])}")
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
    total = 0.0
    for rid in item["runs"]:
        run = by_id.get(rid)
        if run is None or run.get("status") != "created":
            raise AutoError(f"{rid} is {run.get('status') if run else 'gone'}; nothing submitted")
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
    """For each member project: the runs that finished between SINCE and CUT, by who wrote them up."""
    rows = []
    for name, path in sorted(members().items()):
        if name in shelved_projects(HUB):
            continue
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

def cmd_submit(args) -> int:
    name, path = here(args.project)
    tick = os.environ.get("HUB_AUTO_TICK", "")
    if not tick and not args.check:
        raise AutoError("hub auto submit is the door for the tick's agent; people submit with runo submit "
                        "or ./hub auto approve N (add --check to only check)")
    config = load_config()
    with Locked("budget.lock"):
        plans, problems = gate(config, name, path, args.runs, args.kind, args.proposal, holder=tick,
                               branch_of=args.branch_of)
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
    return 0 if all(e.get("event") == "submit" for e in events) else 1


def cmd_propose(args) -> int:
    name, path = here(args.project)
    cost = args.core_h
    if args.run:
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
    item = add_proposal(project=name, tick=os.environ.get("HUB_AUTO_TICK", ""), kind=args.kind,
                        title=args.title, why=args.why, runs=args.run or [], core_h=cost)
    ledger_add(event="propose", tick=item["tick"], project=name, proposal=item["id"], title=args.title,
               runs=item["runs"], core_h=cost)
    print(f"proposal #{item['id']} written ({cost:,.0f} core-h); the person approves it with ./hub auto approve {item['id']}")
    return 0


def cmd_defer(args) -> int:
    name, _ = here(args.project)
    for rid in args.runs:
        ledger_add(event="defer", tick=os.environ.get("HUB_AUTO_TICK", ""), project=name, run=rid, why=args.why)
    print(f"deferred {', '.join(args.runs)}; auto leaves them until ./hub auto release {name}/RUN")
    return 0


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
    p = sub.add_parser("report")
    p.add_argument("-n", type=int, default=1)
    p = sub.add_parser("log")
    p.add_argument("-f", "--follow", action="store_true")
    p.add_argument("-n", type=int, default=40)
    p = sub.add_parser("submit")
    p.add_argument("runs", nargs="+")
    p.add_argument("--kind", required=True, choices=["continue", "derive", "approved", "branch"])
    p.add_argument("--basis", default="")
    p.add_argument("--proposal", type=int)
    p.add_argument("--branch-of", default="")
    p.add_argument("--project", default="")
    p.add_argument("--check", action="store_true")
    p = sub.add_parser("propose")
    p.add_argument("--kind", required=True, choices=["continue", "derive", "other"])
    p.add_argument("--title", required=True)
    p.add_argument("--why", required=True)
    p.add_argument("--run", action="append", default=[])
    p.add_argument("--core-h", type=float, default=0)
    p.add_argument("--project", default="")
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
    }
    try:
        return commands[args.command](args)
    except AutoError as exc:
        print(f"hub auto: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
