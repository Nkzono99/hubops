"""The loop: a tick every interval_min, wake ticks when a project's jobs end, the daily mail."""
from __future__ import annotations

import getpass
import os
import shlex
import shutil
import signal
import subprocess
import time
import tomllib
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from ..hubdir import command as hub_command, hub_root
from .base import (
    ACTIVE, AutoError, CREATOR, HOST, POLL, auto_dir, log, now, parse_time, read_json, stamp, tmux_session, try_lock,
    unlock, write_json)
from .config import enabled, load_config
from .members import list_runs, manifest, members
from .ledger import ledger_add
from .claims import held
from .control import control, heartbeat, loop_alive, set_control, stopper
from .research import research_or_note
from .tick import describe_summary, run_tick
from .digest import digest_due, digest_state, run_digest


# ---------------------------------------------------------------- the loop

def next_due(config: dict) -> datetime:
    last = read_json(auto_dir() / "last_tick.json", {})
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
        last = read_json(auto_dir() / "last_tick.json", {})
        if isinstance(last, dict) and last.get("tick") == result.get("tick"):
            write_json(auto_dir() / "last_tick.json", {**last, "due": stamp(due), "wake": name})
    return result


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
    session = tmux_session() if os.environ.get("TMUX") else "foreground"

    def beat(**fields) -> None:
        write_json(auto_dir() / "heartbeat.json", {"host": HOST, "pid": os.getpid(), "session": session,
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
                write_json(auto_dir() / "digest" / "state.json", {**digest_state(), "tried_at": stamp()})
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
                write_json(auto_dir() / "last_tick.json", {"tick": "-", "host": HOST, "started": stamp(),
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
    subprocess.run(["tmux", "kill-session", "-t", f"={tmux_session()}"], capture_output=True)
    command = " ".join(shlex.quote(x) for x in [
        "env", f"PATH={os.environ.get('PATH', '')}", f"RUNOPS_HUB_DIR={hub_root()}",
        *hub_command("auto", "loop"),
    ]) + f" >> {shlex.quote(str(auto_dir() / 'loop.log'))} 2>&1"
    res = subprocess.run(["tmux", "new-session", "-d", "-s", tmux_session(), "-c", str(hub_root()), command],
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise AutoError(f"tmux new-session failed: {res.stderr.strip()}")
    for _ in range(40):
        time.sleep(0.5)
        beat = heartbeat()
        if loop_alive() and beat.get("host") == HOST and beat.get("state") != "stopped":
            return f"started the loop in tmux session {tmux_session()} on {HOST} (pid {beat.get('pid')})"
    raise AutoError(f"the loop did not come up; see {auto_dir() / 'loop.log'}")
