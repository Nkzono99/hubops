"""Running an agent's command line (the runner, or a reader) to its end, a stop request or its time limit."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from ..hubdir import hub_root
from .base import POLL, auto_dir
from .ledger import ledger_add
from .readers import reader_block, reader_copy, reader_table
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
                name: str, tick: str, should_stop, beat, env: dict | None = None) -> dict:
    """Run one agent's command line to its end, a stop request or the time limit; stdout and stderr go to files."""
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
                try:
                    proc.wait(timeout=POLL)
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            stop_group(proc)
            raise
        code = proc.wait()
    return {"exit": code, "reason": reason, "minutes": round((time.monotonic() - start) / 60, 1), "error": ""}


def run_agent(config: dict, name: str, project: Path, tick: str, tick_dir: Path, prompt: str,
              should_stop, beat, extra_env: dict | None = None, label: str = "", sandbox: str = "",
              runner: list[str] | None = None, runner_args: list[str] | None = None,
              timeout_min: float | None = None, add_dirs: list[Path] | None = None) -> dict:
    settings = config["auto"]
    label = label or name
    last = tick_dir / f"{label}.last.md"
    more = [arg for folder in ([auto_dir()] if add_dirs is None else add_dirs) for arg in ("--add-dir", str(folder))]
    command = [
        *(runner or settings["runner"]), "--skip-git-repo-check", "--cd", str(project),
        "--sandbox", sandbox or settings["sandbox"], *more, "--output-last-message", str(last),
        "--json", *(settings["runner_args"] if runner_args is None else runner_args), "-",
    ]
    env = {
        **os.environ, "PATH": f"{write_shims()}{os.pathsep}{os.environ.get('PATH', '')}",
        "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, "RUNOPS_HUB_DIR": str(hub_root()), **(extra_env or {}),
    }
    result = run_process(command, project, prompt, tick_dir / f"{label}.events.jsonl", tick_dir / f"{label}.stderr.txt",
                         timeout_min or settings["agent_timeout_min"], name, tick, should_stop, beat, env)
    if result["exit"] == 127 and result["error"]:
        return {"exit": 127, "reason": result["error"], "minutes": 0.0, "last": ""}
    message = last.read_text(encoding="utf-8", errors="replace") if last.is_file() else ""
    return {"exit": result["exit"], "reason": result["reason"], "minutes": result["minutes"], "last": message}


def reader_answer(kind: str, raw: str) -> tuple[str, str]:
    """The answer in a reader's JSON output (claude: ``result``, agy: ``response``) and, if it reports one, its error."""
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
        return text, (text or "the reader reports an error") if data.get("is_error") else ""
    text = str(data.get("response") or "")
    status = str(data.get("status") or "SUCCESS")
    return text, "" if status == "SUCCESS" else f"status {status}: {text or data.get('error', '')}"


def run_reader(config: dict, reader: str, spec: dict, name: str, project: Path, tick: str, tick_dir: Path,
               prompt: str, should_stop, beat, label: str) -> dict:
    """Ask one reader, read-only. Returns exit, reason (a stop request or "timeout"), minutes, last, error."""
    kind = spec["kind"]
    err = tick_dir / f"{label}.stderr.txt"
    if kind == "codex":
        result = run_agent(config, name, project, tick, tick_dir, prompt, should_stop, beat, label=label,
                           sandbox="read-only", runner=spec["command"], runner_args=spec["args"],
                           timeout_min=spec["timeout_min"])
        if result["exit"] == 127 and result["reason"].startswith("could not start"):
            result.update(error=result["reason"], reason="")
        result.setdefault("error", "")
    else:
        out = tick_dir / f"{label}.events.jsonl"
        copy = None
        if kind == "claude":  # only the reading tools are allowed; anything else is refused in print mode
            command = [*spec["command"], "-p", *spec["args"], "--output-format", "json",
                       "--allowedTools", "Read,Grep,Glob"]
            cwd, stdin = project, prompt
        else:  # agy has no read-only mode: it works in a copy of the records
            copy = tick_dir / f"{label}.copy"
            shutil.rmtree(copy, ignore_errors=True)
            reader_copy(project, copy)
            command = [*spec["command"], "-p", prompt.replace(str(project), str(copy)), *spec["args"],
                       "--disable-slash-commands", "--output-format", "json"]
            cwd, stdin = copy, ""
        env = {**os.environ, "HUB_AUTO_TICK": tick, "HUB_AUTO_PROJECT": name, "RUNOPS_HUB_DIR": str(hub_root())}
        try:
            result = run_process(command, cwd, stdin, out, err, spec["timeout_min"], name, tick, should_stop, beat, env)
            raw = out.read_text(encoding="utf-8", errors="replace") if out.is_file() else ""
            text, bad = reader_answer(kind, raw)
            if copy is not None:
                text = text.replace(f"file://{copy}/", f"file://{project}/").replace(str(copy), str(project))
        finally:
            if copy is not None:
                shutil.rmtree(copy, ignore_errors=True)
        (tick_dir / f"{label}.last.md").write_text(text, encoding="utf-8")
        result = {"exit": result["exit"] or (1 if bad else 0), "reason": result["reason"], "minutes": result["minutes"],
                  "last": text, "error": result["error"] or bad}
    if result["exit"] != 0 and not result["error"]:
        try:
            result["error"] = err.read_text(encoding="utf-8", errors="replace").strip()[-300:]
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
