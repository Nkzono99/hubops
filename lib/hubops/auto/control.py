"""What the person wants (auto/control.json) and what the loop is doing (auto/heartbeat.json)."""
from __future__ import annotations

import os

from .base import (
    HOST, Locked, STALE, ago, auto_dir, hm, now, parse_time, read_json, stamp, try_lock, unlock, write_json)


# ---------------------------------------------------------------- control and heartbeat

def control() -> dict:
    data = read_json(auto_dir() / "control.json", {})
    return {"want": "run", "now": False, "kick": False, **(data if isinstance(data, dict) else {})}


def set_control(**changes) -> dict:
    with Locked("control.lock"):
        data = control()
        if "want" in changes:
            data.pop("reason", None)
        data.update(changes)
        data.update(at=stamp(), by=f"{os.environ.get('USER', '?')}@{HOST}")
        write_json(auto_dir() / "control.json", data)
    return data


def heartbeat() -> dict:
    data = read_json(auto_dir() / "heartbeat.json", {})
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
    data = read_json(auto_dir() / "current_tick.json", {})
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


def stopper(flag: dict):
    def check() -> str:
        if flag.get("signal"):
            return "signal"
        wanted = control()
        if wanted["want"] != "run" and wanted.get("now"):
            return "pause --now" if wanted["want"] == "paused" else "stop --now"
        return ""
    return check
