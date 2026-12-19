"""Shared pieces of hub auto: the hub's auto/ directory, time stamps, JSON files, locks, the loop's log, and the
constants the other modules share.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import socket
from datetime import datetime
from pathlib import Path

from ..hubdir import hub_root


def auto_dir() -> Path:
    """The hub's auto/: hub auto's configuration, state and records (on the shared file system)."""
    return hub_root() / "auto"


def tmux_session() -> str:
    """One tmux session per hub directory, so two hubs on one node do not replace each other's loop."""
    hub = hub_root()
    return "hub-auto-" + re.sub(r"[^A-Za-z0-9_-]", "-", hub.name) + "-" + hashlib.sha1(str(hub).encode()).hexdigest()[:4]


POLL = float(os.environ.get("HUB_AUTO_POLL", "10"))  # seconds between looks at control.json
STALE = max(12 * POLL, 120.0)  # a heartbeat older than this (seconds) means the loop is gone or hung
CREATOR = "hub-auto"  # runo new --created-by of the runs auto may submit
# obso run has no --created-by: an obsops run is auto's own when its why starts like this (the research
# template has the agent write "[research T…] ..."); every other obsops run is a person's.
OBSOPS_OWN = "[research"
ACTIVE = {"submitted", "running"}
LAYOUT_KEYS = ("processes", "threads", "cores", "nodes", "ntasks", "cpus_per_task",
               "sockets", "mpiprocs", "ompthreads", "gpus")   # the last four: PBS (select=N:nsockets=...)
HOST = socket.gethostname()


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
    auto_dir().mkdir(parents=True, exist_ok=True)
    handle = open(auto_dir() / name, "a+")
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
MISSING = object()


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def same_value(a: object, b: object) -> bool:
    if is_number(a) and is_number(b):
        return a == b or abs(float(a) - float(b)) <= 1e-9 * max(abs(float(a)), abs(float(b)))
    return a == b
