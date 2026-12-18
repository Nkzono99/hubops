"""Claims (runs a tick or a person holds), holds (what auto leaves alone) and deferrals."""
from __future__ import annotations

import os
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from .backends import PROGRAMS
from .base import HOST, auto_dir, hm, now, parse_time, read_json, stamp, write_json
from .ledger import ledger_add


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
    """The agent session (a claude, codex or agy process) this command runs under, if any."""
    pid = os.getppid()
    for _ in range(16):
        fields = proc_stat(pid) if pid > 1 else None
        if fields is None:
            break
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
        except OSError:
            break
        if comm in PROGRAMS:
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
    return auto_dir() / "claims" / project / f"{run}.json"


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
    for path in sorted((auto_dir() / "claims").glob("*/*.json")):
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
    for path in (auto_dir() / "claims").glob(f"{project or '*'}/{run or '*'}.json"):
        data = read_json(path, {})
        if holder and data.get("holder") != holder:
            continue
        path.unlink(missing_ok=True)
        count += 1
    return count


def holds() -> dict:
    data = read_json(auto_dir() / "holds.json", {})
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


def tick_time(tick: object) -> datetime | None:
    try:
        return datetime.strptime(str(tick), "T%Y%m%d-%H%M%S").astimezone()
    except ValueError:
        return None
