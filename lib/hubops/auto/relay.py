"""Submissions the loop makes for an agent ([site] relay_submits).

At some sites the scheduler's client cannot work inside an agent's OS sandbox: PBS's qsub and qdel
authenticate through a setuid helper, which does nothing under the no_new_privs of codex's sandbox. There a
writing agent in a member project gets ``HUB_AUTO_RELAY``, a directory in its tick's folder. Its ``hub auto
submit`` and ``hub auto cancel-own``, and the wrappers of the submit tools (``qsub``), write their command
line there as a request and wait. The loop, which waits for the agent anyway, runs each request as the same
``./hub auto`` command outside the sandbox: in the agent's project, with the agent's tick and project and
the values the tick gave the agent (the SHA of the config and the charter), and nothing else of the
agent's. It writes back what the command printed and its exit code. So the command's own checks (the gate,
the analysis-job limits) run as they would have, and the ledger has the submission under the agent's tick.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from ..hubdir import command as hub_command, hub_root
from .base import AutoError, read_json, write_json
from .members import clean_env

ENV = "HUB_AUTO_RELAY"          # the directory of an agent's requests (only an agent that relays has it)
RELAYED = "HUB_AUTO_RELAYED"    # set in the loop's run of a request: it acts in HUB_AUTO_PROJECT only
COMMANDS = ("submit", "cancel-own")   # the hub auto commands relayed; a wrapper asks for ["shim", TOOL, ...]
WAIT = 1000.0                   # seconds an agent waits for the answer (runo submit may take 900)
RUN_LIMIT = 950.0               # seconds the loop gives one request
REQUEST = re.compile(r"[0-9a-f]{32}")
TOOL = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")   # a command name, not a path (the shim checks [site] submit_tools)


def relaying() -> bool:
    """Whether this process is an agent whose submissions the loop makes."""
    return bool(os.environ.get(ENV))


def ask(argv: list[str]) -> int:
    """In the agent: have the loop run ``hub auto ARGV`` in the current directory; print what it printed and
    return its exit code."""
    directory = Path(os.environ.get(ENV, ""))
    if not directory.is_dir():
        raise AutoError(f"{ENV}={directory} is not a directory: the loop takes no request from here")
    name = uuid.uuid4().hex
    answer = directory / f"{name}.response"
    write_json(directory / f"{name}.request", {"argv": argv, "cwd": os.getcwd()})
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        result = read_json(answer, None)
        if isinstance(result, dict):
            sys.stdout.write(str(result.get("stdout", "")))
            sys.stderr.write(str(result.get("stderr", "")))
            return int(result.get("code", 1))
        time.sleep(0.5)
    raise AutoError(f"the loop did not answer request {name} ({' '.join(argv[:2])}) in {WAIT:g} s; "
                    "look at ./hub auto log before trying again")


def serve(directory: Path, name: str, project: Path, tick: str, extra_env: dict | None = None,
          beat=None) -> int:
    """In the loop: run the requests waiting in DIRECTORY, oldest first, and answer each; returns how many."""
    try:
        waiting = sorted(directory.glob("*.request"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return 0
    served = 0
    for request in waiting:
        if request.is_symlink() or not REQUEST.fullmatch(request.stem):
            continue
        taken = request.with_suffix(".taken")
        try:
            request.rename(taken)
        except OSError:
            continue
        result = run_request(read_json(taken, None), name, project, tick, extra_env, beat)
        write_json(request.with_suffix(".response"), result)
        served += 1
    return served


def run_request(payload, name: str, project: Path, tick: str, extra_env: dict | None, beat) -> dict:
    """``hub auto ARGV`` for one request, outside the sandbox: stdout, stderr and the exit code."""
    def refused(why: str) -> dict:
        return {"stdout": "", "stderr": f"hub auto: {why}\n", "code": 2}

    argv = payload.get("argv") if isinstance(payload, dict) else None
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        return refused("the request has no command line")
    if argv[0] not in COMMANDS and not (argv[0] == "shim" and len(argv) > 1 and TOOL.fullmatch(argv[1])):
        return refused(f"the loop runs {', '.join(COMMANDS)} and the submit tools for an agent, not {' '.join(argv[:2])}")
    root = project.resolve()
    try:
        where = Path(str(payload.get("cwd") or "")).resolve()
    except (OSError, RuntimeError):
        where = Path("/nonexistent")
    if not where.is_dir() or not where.is_relative_to(root):
        return refused(f"the loop runs an agent's request in its project ({root}) only")
    env = {**clean_env(), **(extra_env or {}), "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, RELAYED: "1",
           "RUNOPS_HUB_DIR": str(hub_root())}
    try:
        proc = subprocess.Popen(hub_command("auto", *argv), cwd=where, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return refused(f"could not run {argv[0]}: {exc}")
    deadline = time.monotonic() + RUN_LIMIT
    while True:
        try:
            out, err = proc.communicate(timeout=5)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() > deadline:
                proc.kill()
                out, err = proc.communicate()
                return {"stdout": out, "stderr": err + f"hub auto: {' '.join(argv[:2])} did not end in "
                        f"{RUN_LIMIT:g} s; look at ./hub auto log before trying again\n", "code": 124}
            if beat is not None:
                beat()
    return {"stdout": out, "stderr": err, "code": proc.returncode}
