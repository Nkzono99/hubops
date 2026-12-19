"""How hub auto calls each kind of agent CLI and reads its final answer.

A role hands ``call`` a ``Task`` (the directory, the prompt, whether the agent may write, and where
else it may write) and gets the command line to run; ``answer`` reads the agent's final message from
what it printed. What each kind does:

    kind    writing role                                     reading role
    codex   ``codex exec --sandbox workspace-write``: an     ``--sandbox read-only``
            OS sandbox, writes only to the directory and
            ``--add-dir``
    claude  ``claude -p --permission-mode acceptEdits``      ``claude -p`` with only Read, Grep and Glob
            with Bash allowed: file edits stay in the
            directory and ``--add-dir``, but a shell
            command can write anywhere (no OS sandbox)
    agy     cannot write                                     ``agy -p`` in a copy of the project's records
                                                             (it has no read-only switch)

A kind without an OS sandbox (``CONFINED``) takes a writing role only where ``[agents.NAME]`` says
``allow_unconfined_write = true`` (roster.role_agents checks it). hub auto's own guards hold for
every kind: the wrappers of the submit tools on PATH, the gate of ``hub auto submit``, the protected
files put back after the agent, and the commit of what changed.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

KINDS = ("codex", "claude", "agy")
DEFAULT_COMMAND: dict[str, list[str]] = {"codex": ["codex", "exec"], "claude": ["claude"], "agy": ["agy"]}
CONFINED = {"codex"}             # a writing role runs in the CLI's OS sandbox
CAN_WRITE = {"codex", "claude"}  # kinds that can take a writing role at all
# the process names of these CLIs: a session of one of them in a member is a person's (or an agent's) session
PROGRAMS = frozenset(command[0] for command in DEFAULT_COMMAND.values())


@dataclass
class Task:
    cwd: Path                     # where the agent works
    prompt: str
    write: bool                   # False: it only reads
    add_dirs: list[Path]          # where else it may write (codex passes them in either mode, as before)
    last: Path                    # codex writes its final message here; the others' answer is written here
    copy: Path                    # agy works in a copy of the records here
    sandbox: str = "workspace-write"   # codex's sandbox for a writing role ([auto] sandbox)


@dataclass
class Call:
    argv: list[str]
    cwd: Path
    stdin: str
    copy: Path | None = None      # the copy to make before the call and remove after it (agy)


def call(spec: dict, task: Task) -> Call:
    """The command line of the agent SPEC (a row of roster.agent_table) for TASK."""
    kind, command, args = spec["kind"], list(spec["command"]), list(spec["args"])
    if kind == "codex":
        more = [arg for folder in task.add_dirs for arg in ("--add-dir", str(folder))]
        return Call([*command, "--skip-git-repo-check", "--cd", str(task.cwd),
                     "--sandbox", task.sandbox if task.write else "read-only", *more,
                     "--output-last-message", str(task.last), "--json", *args, "-"], task.cwd, task.prompt)
    if kind == "claude":
        if not task.write:   # only the reading tools are allowed; anything else is refused in print mode
            return Call([*command, "-p", *args, "--output-format", "json", "--allowedTools", "Read,Grep,Glob"],
                        task.cwd, task.prompt)
        more = [arg for folder in task.add_dirs for arg in ("--add-dir", str(folder))]
        return Call([*command, "-p", *args, "--output-format", "stream-json", "--verbose",
                     "--permission-mode", "acceptEdits", "--allowedTools", "Bash", *more], task.cwd, task.prompt)
    if kind == "agy":
        if task.write:
            raise ValueError("agy cannot take a writing role")
        return Call([*command, "-p", task.prompt.replace(str(task.cwd), str(task.copy)), *args,
                     "--disable-slash-commands", "--output-format", "json"], task.copy, "", copy=task.copy)
    raise ValueError(f"unknown kind {kind!r}")


def answer(spec: dict, raw: str, task: Task) -> tuple[str, str]:
    """The agent's final message and, if it reports one, its error (codex: the file it wrote; claude:
    ``result`` of its JSON or of the last line of its stream; agy: ``response``)."""
    kind = spec["kind"]
    if kind == "codex":
        try:
            return task.last.read_text(encoding="utf-8", errors="replace"), ""
        except OSError:
            return "", ""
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
        return text, (text or "the agent reports an error") if data.get("is_error") else ""
    text = str(data.get("response") or "")
    status = str(data.get("status") or "SUCCESS")
    return text, "" if status == "SUCCESS" else f"status {status}: {text or data.get('error', '')}"
