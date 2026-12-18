"""The models of the read-only roles (review, directions): [readers.NAME] and who is left out for now."""
from __future__ import annotations

import os
import random
import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from .base import AutoError, Locked, auto_dir, hm, is_number, now, parse_time, read_json, stamp, write_json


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
