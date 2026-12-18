"""Who can be asked: the agents (``[agents.NAME]``), which of them each role uses (``[roles]``), and who is
left out for now (auto/readers.json).

hub auto's roles are the experiment (the agent of a tick: analysis, plans, submissions), the writer
(a research project's paper), the daily mail, and in research mode the review and the directions.
The first three write; the last two only read (``review_readers`` and ``directions_readers`` of
``[research.NAME]``). Each agent is a CLI and how to call it (backends.py):

    [agents.claude]
    kind = "claude"            codex, claude or agy (backends.KINDS)
    command = ["claude"]       optional; the kind's usual command (codex: [auto] runner)
    args = ["--model", "opus"]
    timeout_min = 45           optional; a reading role's time limit ([auto] reader_timeout_min)
    allow_unconfined_write = true   needed before a kind without an OS sandbox (claude) takes a writing role

    [roles]
    experiment = ["codex", "claude"]   the first that can be used now; the next when one fails at once
    writer = ["codex"]
    digest = ["codex"]

``[readers.NAME]`` is the older name of ``[agents.NAME]`` and reads the same. The agent ``codex``
(``[auto] runner`` and ``runner_args``) is always there. An agent whose command is missing is skipped;
one that failed (not signed in, a usage limit, a timeout, an answer not in the asked form) is left out
for ``reader_retry_hours`` and the role goes on with the others.
"""
from __future__ import annotations

import os
import random
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from .backends import CAN_WRITE, CONFINED, DEFAULT_COMMAND, KINDS
from .base import AutoError, Locked, auto_dir, hm, is_number, now, parse_time, read_json, stamp, write_json

AGENT_KEYS = {"kind", "command", "args", "timeout_min", "allow_unconfined_write"}
AGENT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]*")
WRITE_ROLES = ("experiment", "writer", "digest")
PICK = random.Random()
# what an agent without a read-only mode gets to read (a copy; simulation output stays out)
READER_COPY_DIRS = ("research", "analysis", "notes")
READER_COPY_SKIP_DIRS = {"logs", "__pycache__", ".git", "node_modules"}
READER_COPY_SKIP_SUFFIXES = {".h5", ".hdf5", ".nc", ".npy", ".npz", ".bin", ".pyc", ".pkl", ".out", ".err", ".mp4"}
READER_COPY_FILE_MAX = 3 * 1024 * 1024
READER_COPY_TOTAL_MAX = 400 * 1024 * 1024


def agent_table(config: dict) -> dict[str, dict]:
    """The agents by name: ``codex`` (the runner) and those of ``[agents.NAME]`` and ``[readers.NAME]``."""
    settings = config["auto"]
    timeout = settings["reader_timeout_min"]
    table = {"codex": {"kind": "codex", "command": list(settings["runner"]), "args": list(settings["runner_args"]),
                       "timeout_min": timeout, "unconfined": False}}
    problems = []
    given: dict[str, str] = {}
    for section in ("readers", "agents"):
        for name, spec in (config.get(section) or {}).items():
            where = f"[{section}.{name}]"
            if not isinstance(spec, dict):
                problems.append(f"{where} must be a table")
                continue
            if not AGENT_NAME.fullmatch(name):
                problems.append(f"{where}: an agent's name is letters, digits, _ and .")
                continue
            if name in given:
                problems.append(f"{where}: {name} is also [{given[name]}.{name}]; keep one")
                continue
            given[name] = section
            problems += [f"{where}: unknown key {k}" for k in sorted(set(spec) - AGENT_KEYS)]
            kind = spec.get("kind", name if name in KINDS else "")
            if kind not in KINDS:
                problems.append(f"{where} kind = {kind!r}: write one of {', '.join(KINDS)}")
                continue
            own = kind == "codex" and "command" not in spec  # the runner with other arguments, e.g. another model
            command = spec.get("command", settings["runner"] if kind == "codex" else DEFAULT_COMMAND[kind])
            args = spec.get("args", settings["runner_args"] if own else [])
            limit = spec.get("timeout_min", timeout)
            unconfined = spec.get("allow_unconfined_write", False)
            if (not isinstance(command, list) or not command or not all(isinstance(c, str) for c in command)
                    or not isinstance(args, list) or not all(isinstance(a, str) for a in args)):
                problems.append(f"{where}: command and args are lists of strings")
                continue
            if not is_number(limit) or limit <= 0:
                problems.append(f"{where}: timeout_min must be a number > 0")
                continue
            if not isinstance(unconfined, bool):
                problems.append(f"{where}: allow_unconfined_write is true or false")
                continue
            table[name] = {"kind": kind, "command": list(command), "args": list(args), "timeout_min": limit,
                           "unconfined": unconfined}
    if problems:
        raise AutoError("auto/config.toml: " + "; ".join(problems))
    return table


reader_table = agent_table   # the older name


def role_agents(config: dict, role: str) -> list[str]:
    """The agents ``[roles] ROLE`` names, in order (``["codex"]`` when it names none).

    A writing role refuses an agent that cannot write (agy), and one without an OS sandbox unless its
    table says ``allow_unconfined_write = true``: such an agent can write outside the project.
    """
    table = agent_table(config)
    roles = config.get("roles") or {}
    unknown = sorted(set(roles) - set(WRITE_ROLES))
    if unknown:
        raise AutoError(f"auto/config.toml: [roles] has no role {', '.join(unknown)} "
                        f"(the roles are {', '.join(WRITE_ROLES)}; review and directions are set in [research.NAME])")
    names = roles.get(role) or ["codex"]
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise AutoError(f"auto/config.toml: [roles] {role} must be a list of agent names")
    problems = []
    for name in names:
        spec = table.get(name)
        if spec is None:
            problems.append(f"no agent {name!r} (the agents are {', '.join(table)}; add [agents.{name}])")
        elif role in WRITE_ROLES and spec["kind"] not in CAN_WRITE:
            problems.append(f"{name} ({spec['kind']}) cannot take a writing role")
        elif role in WRITE_ROLES and spec["kind"] not in CONFINED and not spec["unconfined"]:
            problems.append(f"{name} ({spec['kind']}) has no OS sandbox and could write outside the project; "
                            f"set allow_unconfined_write = true in [agents.{name}] to let it")
    if problems:
        raise AutoError(f"auto/config.toml: [roles] {role}: " + "; ".join(problems))
    return list(dict.fromkeys(names))


def reader_blocks() -> dict:
    data = read_json(auto_dir() / "readers.json", {})
    return data if isinstance(data, dict) else {}


def reader_block(config: dict, reader: str, why: str) -> None:
    """Leave READER out for reader_retry_hours (it failed: no sign-in, a usage limit, a timeout, …)."""
    with Locked("readers.lock"):
        data = reader_blocks()
        data[reader] = {"until": stamp(now() + timedelta(hours=float(config["auto"]["reader_retry_hours"]))),
                        "why": " ".join(why.split())[:300], "at": stamp()}
        write_json(auto_dir() / "readers.json", data)


def reader_clear(reader: str) -> None:
    with Locked("readers.lock"):
        data = reader_blocks()
        if data.pop(reader, None) is not None:
            write_json(auto_dir() / "readers.json", data)


def reader_unusable(spec: dict, block: dict | None, at: datetime | None = None) -> str:
    """Why a reader is left out now, or "" when it can be asked."""
    program = spec["command"][0]
    if shutil.which(program) is None:
        return f"{program} is not installed (not on PATH)"
    until = parse_time((block or {}).get("until", ""))
    if until and until > (at or now()):
        return f"left out until {hm(block['until'])} ({block.get('why', '')})"
    return ""


def pick_agents(config: dict, names: list[str], shuffle: bool, word: str = "reader") -> tuple[list[str], list[str]]:
    """The agents of NAMES that can be asked now (in a random order with SHUFFLE), and notes on the rest."""
    table = agent_table(config)
    blocks = reader_blocks()
    usable, notes = [], []
    for reader in dict.fromkeys(names or ["codex"]):
        why = reader_unusable(table[reader], blocks.get(reader))
        if why:
            notes.append(f"{word} {reader}: {why}")
        else:
            usable.append(reader)
    if shuffle:
        PICK.shuffle(usable)
    return usable, notes


pick_readers = pick_agents   # the older name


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
