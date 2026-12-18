"""The sbatch and tssrun wrappers on an agent's PATH, which hold its jobs to the analysis-job limits."""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from ..hubdir import command as hub_command
from ..projects import member_tool
from .base import auto_dir
from .config import load_config
from .members import clean_env, members
from .ledger import ledger_add
from .claims import held
from .research import autonomous_left, research_or_note, research_phase, research_state, research_usage


# ---------------------------------------------------------------- sbatch / tssrun wrapper

SBATCH_FLAGS = {
    "--parsable", "--test-only", "-W", "--wait", "-H", "--hold", "-Q", "--quiet", "--requeue",
    "--no-requeue", "--exclusive", "-v", "--verbose", "-h", "--help", "-V", "--version", "--usage",
    "--ignore-pbs", "--spread-job", "--use-min-nodes", "-O", "--overcommit", "--contiguous",
    "--get-user-env", "--no-kill", "-k",
}
INFO_FLAGS = {"-h", "--help", "-V", "--version", "--usage", "--test-only"}
SBATCH_NAMES = {
    "-p": "partition", "--partition": "partition", "-t": "time", "--time": "time", "--rsc": "rsc",
    "-n": "ntasks", "--ntasks": "ntasks", "-c": "cpus", "--cpus-per-task": "cpus", "--wrap": "wrap",
}


def parse_options(args: list[str], flags: set[str]) -> tuple[dict[str, str], list[str]]:
    """Leading options of a command line as {option: value}, and the rest from the first operand."""
    found: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return found, args[i + 1:]
        if not arg.startswith("-") or arg == "-":
            return found, args[i:]
        if arg in flags:
            found[arg] = ""
            i += 1
        elif arg.startswith("--") and "=" in arg:
            key, _, value = arg.partition("=")
            found[key] = value
            i += 1
        elif not arg.startswith("--") and len(arg) > 2:
            found[arg[:2]] = arg[2:]
            i += 1
        else:
            found[arg] = args[i + 1] if i + 1 < len(args) else ""
            i += 2
    return found, []


def directives(script: Path) -> list[str]:
    """The ``#SBATCH`` options of a job script (Slurm reads them up to the first command)."""
    words: list[str] = []
    try:
        lines = script.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return words
    for line in lines[1:] if lines and lines[0].startswith("#!") else lines:
        text = line.strip()
        if not text:
            continue
        if not text.startswith("#"):
            break
        if text.startswith("#SBATCH"):
            try:
                words += shlex.split(text[len("#SBATCH"):], comments=True)
            except ValueError:
                continue
    return words


def slurm_hours(text: str, tssrun: bool = False) -> float:
    """Hours of a Slurm time limit (minutes, M:S, H:M:S, D-H[:M[:S]]); tssrun -t is H:M."""
    text = text.strip()
    if not text or text.upper() in ("UNLIMITED", "INFINITE", "-1"):
        return float("inf")
    try:
        if tssrun:
            parts = [int(x) for x in text.split(":")]
            return parts[0] + (parts[1] / 60 if len(parts) > 1 else 0)
        days = 0
        if "-" in text:
            head, text = text.split("-", 1)
            days = int(head)
            parts = [int(x) for x in text.split(":")] + [0, 0]
            return days * 24 + parts[0] + parts[1] / 60 + parts[2] / 3600
        parts = [int(x) for x in text.split(":")]
    except ValueError:
        return float("inf")
    if len(parts) == 1:
        return parts[0] / 60
    if len(parts) == 2:
        return parts[0] / 60 + parts[1] / 3600
    return parts[0] + parts[1] / 60 + parts[2] / 3600


def job_request(tool: str, args: list[str]) -> dict:
    """Partition, cores, hours and script of an sbatch or tssrun command line."""
    if tool == "tssrun":
        found: dict[str, str] = {}
        i = 0
        while i < len(args):
            arg = args[i]
            if arg in ("-p", "--rsc", "-t", "-stdin"):
                found[arg] = args[i + 1] if i + 1 < len(args) else ""
                i += 2
            elif arg.startswith("--rsc="):
                found["--rsc"] = arg.split("=", 1)[1]
                i += 1
            elif arg.startswith("-") and arg not in ("-sopt",):
                i += 1
            else:
                break
        request = {"partition": found.get("-p", ""), "rsc": found.get("--rsc", ""), "script": ""}
        hours = slurm_hours(found["-t"], tssrun=True) if found.get("-t") else None
    else:
        options, rest = parse_options(args, SBATCH_FLAGS)
        named = {SBATCH_NAMES[k]: v for k, v in options.items() if k in SBATCH_NAMES}
        script = rest[0] if rest and "wrap" not in named else ""
        request = {}
        if script:
            inner, _ = parse_options(directives(Path(script)), SBATCH_FLAGS)
            request.update({SBATCH_NAMES[k]: v for k, v in inner.items() if k in SBATCH_NAMES})
        request.update(named)
        request["script"] = script
        hours = slurm_hours(request["time"]) if request.get("time") else None
    if request.get("rsc"):
        fields = dict(part.split("=", 1) for part in request["rsc"].split(":") if "=" in part)
        try:
            cores = int(fields.get("p", 1)) * int(fields.get("c", fields.get("t", 1)))
        except ValueError:
            cores = 10**6
    else:
        try:
            cores = int(request.get("ntasks") or 1) * int(request.get("cpus") or 1)
        except ValueError:
            cores = 10**6
    return {"partition": request.get("partition", ""), "cores": cores, "hours": hours,
            "script": request.get("script", ""), "wrap": request.get("wrap", "")}


def is_run_job(script: str) -> bool:
    """A runops run's own job script (``<run>/submit/job.sh``)."""
    if not script:
        return False
    path = Path(script).resolve()
    return path.parent.name == "submit" and (path.parent.parent / "manifest.toml").is_file()


def analysis_problems(config: dict, request: dict) -> list[str]:
    limits = config["analysis"]
    problems = []
    if is_run_job(request["script"]):
        problems.append("this is a run's job script; simulation runs go through `hub auto submit`")
    if request["partition"] not in limits["partitions"]:
        problems.append(f"partition {request['partition'] or '(not given)'} is not one of "
                        f"{', '.join(limits['partitions'])} (give -p)")
    if request["cores"] > int(limits["max_cores"]):
        problems.append(f"{request['cores']} cores is over {limits['max_cores']}")
    hours = 1.0 if request["hours"] is None else request["hours"]  # the partitions' DefTime is 1 h
    if hours > float(limits["max_hours"]):
        problems.append(f"{hours:g} h is over {limits['max_hours']:g} h")
    return problems


def obsops_run_dir(name: str, script: str) -> str:
    """The run directory (relative to the project) of an obsops run's job script ``<run>/log/job.sh``; "" otherwise."""
    path = members().get(name) if name and script else None
    if path is None or member_tool(path) != "obso":
        return ""
    job = Path(script) if Path(script).is_absolute() else Path.cwd() / script
    run = job.resolve().parent.parent
    if job.parent.name != "log" or not (run / "manifest.toml").is_file():
        return ""
    try:
        return str(run.relative_to(path.resolve()))
    except ValueError:
        return ""


def research_analysis_problems(config: dict, name: str, core_h: float) -> list[str]:
    """An obsops research project's analysis job against its research budget, term and hold.

    Its analysis jobs are all the research submits (research_usage counts them), so the autonomous
    week and term limits and a submits-only hold apply to them as the gate applies them to runs.
    """
    path = members().get(name) if name else None
    if path is None or member_tool(path) != "obso":
        return []
    rs, bad = research_or_note(config, name)
    if rs is None:
        return [bad] if bad else []
    problems = []
    if held(name, submits=True):
        problems.append(held(name, submits=True))
    phase = research_phase(rs, research_state(name))
    if phase in ("ending", "ended"):
        problems.append("the research term is over (or its end was declared): no more jobs")
    left = autonomous_left(rs, research_usage(config, rs))
    if core_h > left:
        problems.append(f"{core_h:.1f} core-h is over what the research has left ({max(left, 0):.1f} core-h: "
                        f"autonomy {rs['autonomy']:g} of week {rs['week_core_h']:g} and term {rs['term_core_h']:g})")
    return problems


def find_real(tool: str) -> str:
    shims = (auto_dir() / "bin").resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or Path(entry).resolve() == shims:
            continue
        candidate = Path(entry) / tool
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def write_shims() -> Path:
    """auto/bin/{sbatch,tssrun}: wrappers that send an agent's jobs through the analysis check."""
    directory = auto_dir() / "bin"
    directory.mkdir(parents=True, exist_ok=True)
    for tool in ("sbatch", "tssrun"):
        path = directory / tool
        text = (f"#!/bin/sh\n# hub auto: {tool} inside a tick goes through the analysis-job check\n"
                f"exec {shlex.join(hub_command('auto', 'shim', tool))} \"$@\"\n")
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    return directory


def shim(tool: str, args: list[str]) -> int:
    real = find_real(tool)
    if not real:
        print(f"hub auto: no {tool} on PATH", file=sys.stderr)
        return 127
    env = clean_env()
    if not os.environ.get("HUB_AUTO_TICK") or INFO_FLAGS & set(args):
        os.execve(real, [real, *args], env)
    request = job_request(tool, args)
    config = load_config()
    hours = 1.0 if request["hours"] is None else request["hours"]
    problems = analysis_problems(config, request)
    problems += research_analysis_problems(config, os.environ.get("HUB_AUTO_PROJECT", ""), request["cores"] * hours)
    if problems:
        limits = config["analysis"]
        print(f"hub auto refused this {tool}:\n  - " + "\n  - ".join(problems) +
              f"\n  Inside a tick, agents may submit analysis jobs only ({', '.join(limits['partitions'])}, "
              f"<= {limits['max_cores']} cores, <= {limits['max_hours']:g} h). Simulation runs go through "
              "`hub auto submit`; anything else, `hub auto propose`.", file=sys.stderr)
        return 1
    event = {
        "tick": os.environ.get("HUB_AUTO_TICK", ""), "project": os.environ.get("HUB_AUTO_PROJECT", ""),
        "kind": "analysis", "tool": tool, "partition": request["partition"], "cores": request["cores"],
        "walltime_h": hours, "reserved_core_h": round(request["cores"] * hours, 1),
        "script": request["script"] or request["wrap"][:200], "cwd": os.getcwd(),
    }
    run_dir = obsops_run_dir(event["project"], request["script"])
    if run_dir:
        event["run_dir"] = run_dir  # what the job used is read from this run's manifest (outcome)
    if tool == "tssrun":
        ledger_add(event="submit", **event)
        os.execve(real, [real, *args], env)
    res = subprocess.run([real, *args], env=env, capture_output=True, text=True)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    match = re.search(r"Submitted batch job (\d+)", res.stdout) or re.match(r"\s*(\d+)\s*(?:;|$)", res.stdout)
    if res.returncode == 0 and match:
        ledger_add(event="submit", job_id=match.group(1), **event)
    return res.returncode
