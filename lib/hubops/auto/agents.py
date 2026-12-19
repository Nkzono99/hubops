"""Running an agent (backends.py) to its end, a stop request or its time limit, in a writing or a reading role."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from ..hubdir import hub_root
from .base import POLL, auto_dir
from .config import site_settings
from .members import members
from .ledger import ledger_add
from . import backends, relay
from .roster import agent_table, pick_agents, reader_block, reader_copy, reader_table, role_agents
from .jobs import write_shims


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
                name: str, tick: str, should_stop, beat, env: dict | None = None, serve=None) -> dict:
    """Run one agent's command line to its end, a stop request or the time limit; stdout and stderr go to files.
    SERVE, when given, is called every 2 s meanwhile (the requests of an agent whose submissions the loop makes)."""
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
                if serve is not None:
                    serve(lambda: beat(state="agent", project=name, tick=tick, agent_pid=proc.pid))
                try:
                    proc.wait(timeout=min(POLL, 2) if serve is not None else POLL)
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            stop_group(proc)
            raise
        code = proc.wait()
    return {"exit": code, "reason": reason, "minutes": round((time.monotonic() - start) / 60, 1), "error": ""}


def run_spec(config: dict, spec: dict, name: str, cwd: Path, tick: str, tick_dir: Path, prompt: str,
             should_stop, beat, *, write: bool, label: str, timeout_min: float, add_dirs: list[Path],
             extra_env: dict | None = None) -> dict:
    """Run the agent SPEC (a row of roster.agent_table) on PROMPT in CWD, writing or only reading.

    Its output goes to ``tick_dir/LABEL.events.jsonl`` and ``LABEL.stderr.txt``, its final message to
    ``LABEL.last.md``. A writing agent, and codex in either mode, has the wrappers of the submit tools
    (sbatch, tssrun, qsub) first on PATH. Where the loop makes the agents' submissions ([site] relay_submits),
    a writing agent in its member project sends them to ``tick_dir/LABEL.relay`` (relay.py).
    Returns exit, reason (a stop request or "timeout"), minutes, last and error.
    """
    kind = spec["kind"]
    out, err = tick_dir / f"{label}.events.jsonl", tick_dir / f"{label}.stderr.txt"
    task = backends.Task(cwd=cwd, prompt=prompt, write=write, add_dirs=list(add_dirs),
                         last=tick_dir / f"{label}.last.md", copy=tick_dir / f"{label}.copy",
                         sandbox=config["auto"]["sandbox"])
    env = {**os.environ, "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, "RUNOPS_HUB_DIR": str(hub_root()),
           **(extra_env or {})}
    if write or kind == "codex":
        env["PATH"] = f"{write_shims(config)}{os.pathsep}{os.environ.get('PATH', '')}"
    serve = None
    home = members().get(name)
    if write and site_settings(config)["relay_submits"] and home is not None and home.resolve() == cwd.resolve():
        requests = tick_dir / f"{label}.relay"
        requests.mkdir(exist_ok=True)
        env[relay.ENV] = str(requests)

        def serve(alive, requests=requests) -> None:
            relay.serve(requests, name, cwd, tick, extra_env, alive)
    call = backends.call(spec, task)
    try:
        if call.copy is not None:
            shutil.rmtree(call.copy, ignore_errors=True)
            reader_copy(cwd, call.copy)
        result = run_process(call.argv, call.cwd, call.stdin, out, err, timeout_min, name, tick, should_stop, beat, env,
                             serve)
        raw = out.read_text(encoding="utf-8", errors="replace") if out.is_file() else ""
        text, bad = backends.answer(spec, raw, task)
        if call.copy is not None:
            text = text.replace(f"file://{call.copy}/", f"file://{cwd}/").replace(str(call.copy), str(cwd))
    finally:
        if call.copy is not None:
            shutil.rmtree(call.copy, ignore_errors=True)
    if kind != "codex":
        task.last.write_text(text, encoding="utf-8")
    return {"exit": result["exit"] or (1 if bad else 0), "reason": result["reason"], "minutes": result["minutes"],
            "last": text, "error": result["error"] or bad}


def run_agent(config: dict, name: str, project: Path, tick: str, tick_dir: Path, prompt: str,
              should_stop, beat, extra_env: dict | None = None, label: str = "", timeout_min: float | None = None,
              add_dirs: list[Path] | None = None, agent: str = "codex") -> dict:
    """Run AGENT in a writing role in PROJECT: it may write there and in ADD_DIRS (``auto/`` unless given)."""
    spec = agent_table(config)[agent]
    result = run_spec(config, spec, name, project, tick, tick_dir, prompt, should_stop, beat, write=True,
                      label=label or name, timeout_min=timeout_min or config["auto"]["agent_timeout_min"],
                      add_dirs=[auto_dir()] if add_dirs is None else add_dirs, extra_env=extra_env)
    if result["exit"] == 127 and result["error"]:
        return {"exit": 127, "reason": result["error"], "minutes": 0.0, "last": "", "agent": agent}
    return {"exit": result["exit"], "reason": result["reason"], "minutes": result["minutes"], "last": result["last"],
            "error": result["error"], "agent": agent}


def run_role(config: dict, role: str, name: str, cwd: Path, tick: str, tick_dir: Path, prompt: str,
             should_stop, beat, say=print, *, effect, label: str = "", extra_env: dict | None = None,
             timeout_min: float | None = None, add_dirs: list[Path] | None = None) -> dict:
    """Run a writing ROLE ([roles] ROLE): the first of its agents that can be used now.

    When that agent fails at once (an exit that is not 0, without a stop request or a timeout) and
    left nothing behind (EFFECT() names what changed, "" for nothing), and another agent is named after
    it, it is left out for reader_retry_hours and the next one runs on the same prompt. With one
    agent, a failure is a failure, as before (the loop pauses after pause_after_failures of them).
    """
    names = role_agents(config, role)
    usable, _ = pick_agents(config, names, shuffle=False, word="agent")
    candidates = usable or names[:1]   # all left out: the first tries anyway, as a role with one agent does
    label = label or name
    result: dict = {}
    for i, agent in enumerate(candidates):
        here = label if i == 0 else f"{label}.{agent}"
        result = run_agent(config, name, cwd, tick, tick_dir, prompt, should_stop, beat, extra_env=extra_env,
                           label=here, timeout_min=timeout_min, add_dirs=add_dirs, agent=agent)
        result.setdefault("agent", agent)
        failed = result.get("exit") not in (0, None) and not (result.get("reason") and result["exit"] != 127)
        if not failed or i == len(candidates) - 1:
            break
        left = effect()
        if left:
            say(f"{role} in {name}: {agent} failed but changed {left}; no other agent this time")
            break
        detail = result.get("error") or ""
        if not detail:
            try:
                detail = (tick_dir / f"{here}.stderr.txt").read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                detail = ""
        why = f"exit {result['exit']}: {' '.join(detail.split())[-200:]}".rstrip(": ")
        reader_block(config, agent, why)
        ledger_add(event="reader", tick=tick, project=name, reader=agent, role=role, why=why,
                   minutes=result.get("minutes", 0))
        say(f"{role} in {name}: {agent} left out ({why}); {candidates[i + 1]} takes it")
    return result


def run_reader(config: dict, reader: str, spec: dict, name: str, project: Path, tick: str, tick_dir: Path,
               prompt: str, should_stop, beat, label: str) -> dict:
    """Ask one reader, read-only. Returns exit, reason (a stop request or "timeout"), minutes, last, error."""
    result = run_spec(config, spec, name, project, tick, tick_dir, prompt, should_stop, beat, write=False,
                      label=label, timeout_min=spec["timeout_min"], add_dirs=[auto_dir()])
    if result["exit"] != 0 and not result["error"]:
        try:
            result["error"] = (tick_dir / f"{label}.stderr.txt").read_text(encoding="utf-8",
                                                                          errors="replace").strip()[-300:]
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
