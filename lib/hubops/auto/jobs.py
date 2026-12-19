"""The wrappers of the site's submit tools (sbatch, tssrun, qsub) on an agent's PATH: its jobs within the analysis-job limits."""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from ..hubdir import command as hub_command
from ..projects import MEMBER_TYPES, member_type
from ..site import SiteError, info_only, job_request, pbs_request, submitted_id
from .base import AutoError, auto_dir
from .config import load_config, site_settings
from .members import clean_env, members
from .relay import ask, relaying
from .ledger import ledger_add
from .claims import held
from .research import autonomous_left, research_or_note, research_phase, research_state, research_usage


# ---------------------------------------------------------------- sbatch / tssrun / qsub wrapper

def is_run_job(script: str) -> bool:
    """A simulation run's own job script (runops: ``<run>/submit/job.sh``)."""
    if not script:
        return False
    path = Path(script).resolve()
    return any(kind.simulation_runs and path.parent.name == Path(kind.run_job).parent.name
               and (path.parent.parent / "manifest.toml").is_file() for kind in MEMBER_TYPES)


def analysis_problems(config: dict, request: dict) -> list[str]:
    limits = config["analysis"]
    problems = []
    if is_run_job(request["script"]):
        problems.append("this is a run's job script; simulation runs go through `hub auto submit`")
    if not limits["partitions"]:
        problems.append("no partition is open to analysis jobs ([analysis] partitions in auto/config.toml is empty)")
    elif request["partition"] not in limits["partitions"]:
        problems.append(f"partition {request['partition'] or '(not given)'} is not one of "
                        f"{', '.join(limits['partitions'])} ({'#PBS -q' if 'group' in request else 'give -p'})")
    if request["cores"] > int(limits["max_cores"]):
        problems.append(f"{request['cores']} cores is over {limits['max_cores']}")
    hours = 1.0 if request["hours"] is None else request["hours"]  # the partitions' DefTime is 1 h
    if hours > float(limits["max_hours"]):
        problems.append(f"{hours:g} h is over {limits['max_hours']:g} h")
    return problems


def obsops_run_dir(name: str, script: str) -> str:
    """The run directory (relative to the project) of a run's job script in a member whose runs are analysis
    jobs (obsops: ``<run>/log/job.sh``); "" otherwise."""
    path = members().get(name) if name and script else None
    kind = member_type(path) if path is not None else None
    if kind is None or kind.simulation_runs:
        return ""
    job = Path(script) if Path(script).is_absolute() else Path.cwd() / script
    run = job.resolve().parent.parent
    if job.parent.name != Path(kind.run_job).parent.name or not (run / "manifest.toml").is_file():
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
    kind = member_type(path) if path is not None else None
    if kind is None or kind.simulation_runs:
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
    """The real TOOL on PATH, past the wrappers; "" for none (and for anything but a plain command name)."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", tool):
        return ""
    shims = (auto_dir() / "bin").resolve()
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or Path(entry).resolve() == shims:
            continue
        candidate = Path(entry) / tool
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return ""


def write_shims(config: dict | None = None) -> Path:
    """auto/bin/TOOL for each of [site] submit_tools (sbatch, at KUDPC also tssrun): wrappers that send an
    agent's jobs through the analysis check. A wrapper of a tool the site no longer names is removed."""
    directory = auto_dir() / "bin"
    directory.mkdir(parents=True, exist_ok=True)
    tools = site_settings(config or load_config())["submit_tools"]
    for old in directory.iterdir():
        if old.name not in tools and old.is_file() and "# hub auto:" in old.read_text(encoding="utf-8", errors="replace"):
            old.unlink()
    for tool in tools:
        path = directory / tool
        text = (f"#!/bin/sh\n# hub auto: {tool} inside a tick goes through the analysis-job check\n"
                f"exec {shlex.join(hub_command('auto', 'shim', tool))} \"$@\"\n")
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
    return directory


def pbs_problems(site: dict, request: dict, name: str) -> list[str]:
    """A PBS analysis job's group, and where its script and output are: in the agent's project (the loop may
    submit it outside the agent's sandbox, which kept the agent there)."""
    problems = []
    if request["group"] not in site["groups"]:
        problems.append(f"PBS group {request['group']} is not one of [site] groups "
                        f"({', '.join(site['groups']) or 'none named'})")
    path = members().get(name) if name else None
    if path is None:
        return problems + ["a PBS job is submitted from a member project's tick"]
    root = path.resolve()
    if not Path(request["script"]).resolve().is_relative_to(root):
        problems.append(f"the job script is outside {name}")
    for output in request["outputs"]:
        if ":" in output or not (Path.cwd() / output).resolve().is_relative_to(root):
            problems.append(f"-o/-e {output}: write the job's output in {name} (a path, without HOST:)")
    return problems


def shim(tool: str, args: list[str]) -> int:
    real = find_real(tool)
    if not real:
        print(f"hub auto: no {tool} on PATH", file=sys.stderr)
        return 127
    env = clean_env()
    if not os.environ.get("HUB_AUTO_TICK"):
        os.execve(real, [real, *args], env)
    try:
        config = load_config()
        site = site_settings(config)
    except (AutoError, OSError, ValueError) as exc:
        print(f"hub auto refused this {tool}: {exc}", file=sys.stderr)
        return 1
    if tool not in site["submit_tools"]:
        print(f"hub auto: {tool} is not one of [site] submit_tools", file=sys.stderr)
        return 1
    if info_only(site, args):
        os.execve(real, [real, *args], env)
    if relaying():   # the loop checks and submits it outside the agent's sandbox, through this function
        try:
            return ask(["shim", tool, *args])
        except AutoError as exc:
            print(f"hub auto: {exc}", file=sys.stderr)
            return 1
    project = os.environ.get("HUB_AUTO_PROJECT", "")
    problems: list[str] = []
    if site["scheduler"] == "pbs":
        try:
            request = pbs_request(args, site)
            problems += pbs_problems(site, request, project)
        except SiteError as exc:
            request, problems = {}, [str(exc)]
    else:
        request = job_request(tool, args, site["resource_style"])
    hours = 1.0 if request.get("hours") is None else request["hours"]
    if request:
        problems += analysis_problems(config, request)
        problems += research_analysis_problems(config, project, request["cores"] * hours)
    if problems:
        limits = config["analysis"]
        print(f"hub auto refused this {tool}:\n  - " + "\n  - ".join(problems) +
              f"\n  Inside a tick, agents may submit analysis jobs only ({', '.join(limits['partitions']) or 'no partition'}, "
              f"<= {limits['max_cores']} cores, <= {limits['max_hours']:g} h). Simulation runs go through "
              "`hub auto submit`; anything else, `hub auto propose`.", file=sys.stderr)
        return 1
    event = {
        "tick": os.environ.get("HUB_AUTO_TICK", ""), "project": project,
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
    res = subprocess.run([real, *request.get("argv", args)], env=env, capture_output=True, text=True)
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    job_id = submitted_id(res.stdout, site["scheduler"])
    if res.returncode == 0 and job_id:
        ledger_add(event="submit", job_id=job_id, **event)
    return res.returncode
