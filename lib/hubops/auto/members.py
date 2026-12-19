"""The member projects as hub auto sees them: their tool (runo or obso), their runs and manifests."""
from __future__ import annotations

import json
import os
import subprocess
import tomllib
from pathlib import Path

from ..hubdir import hub_root
from ..projects import RUNOPS, member_paths, member_type
from .base import AutoError, CREATOR, OBSOPS_OWN, auto_dir


# ---------------------------------------------------------------- members and runs

def members() -> dict[str, Path]:
    """Every member, with those set aside: what auto submitted there still counts and can be cancelled."""
    return {path.name: path.resolve() for path in member_paths(hub_root(), shelved=True)}


def member(name: str) -> Path:
    found = members().get(name)
    if found is None:
        raise AutoError(f"{name} is not a member project of {hub_root()}")
    return found


def here(name: str = "") -> tuple[str, Path]:
    """The project an agent command acts in: --project, the tick's project, or the cwd."""
    found = members()
    name = name or os.environ.get("HUB_AUTO_PROJECT", "")
    if name:
        if name not in found:
            raise AutoError(f"{name} is not a member project of {hub_root()}")
        return name, found[name]
    cwd = Path.cwd().resolve()
    for each, path in found.items():
        if cwd == path or path in cwd.parents:
            return each, path
    raise AutoError("run this inside a member project, or give --project NAME")


def split_target(text: str) -> tuple[str, str]:
    """``PROJECT/RUN``, ``PROJECT``, or ``RUN`` in the current project."""
    if "/" in text:
        project, run = text.split("/", 1)
        return project, run
    if text in members():
        return text, ""
    return here()[0], text


def runo(project: Path, *args: str, timeout: float = 600, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["runo", *args], cwd=project, capture_output=True, text=True, timeout=timeout,
        env={**(env if env is not None else os.environ), "COLUMNS": "200"},
    )


def tool_of(project: Path) -> str:
    """The member's command line tool: ``runo`` (runops) or ``obso`` (obsops, analysis only)."""
    return (member_type(project) or RUNOPS).tool


def member_cmd(project: Path, *args: str, timeout: float = 600) -> subprocess.CompletedProcess:
    """``runo`` or ``obso`` ARGS in the project, whichever it is worked with."""
    return subprocess.run(
        [tool_of(project), *args], cwd=project, capture_output=True, text=True, timeout=timeout,
        env={**os.environ, "COLUMNS": "200"},
    )


def list_runs(project: Path) -> list[dict]:
    """Every run in view (not archived, not scratch): ``runo list --all --brief --json``, ``obso list --brief --json``."""
    kind = member_type(project) or RUNOPS
    tool = kind.tool
    args = ["list", *(["--all"] if "--all" in kind.list_flags else []), "--brief", "--json"]
    try:
        res = member_cmd(project, *args)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AutoError(f"{tool} list in {project}: {exc}") from None
    if res.returncode != 0:
        raise AutoError(f"{tool} list in {project} failed: {(res.stderr or res.stdout).strip()[-300:]}")
    try:
        data = json.loads(res.stdout)
    except ValueError:
        raise AutoError(f"{tool} list in {project} printed no JSON") from None
    return data if isinstance(data, list) else []


def manifest(project: Path, run_dir: str) -> dict:
    """A run's manifest.toml. An obsops manifest gets the ``origin.created_by`` it lacks (see OBSOPS_OWN)."""
    if not run_dir:
        return {}
    try:
        data = tomllib.loads((project / run_dir / "manifest.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    if "origin" not in data and not (member_type(project) or RUNOPS).has_origin:
        why = str(data.get("run", {}).get("why", "") or "").lstrip()
        data["origin"] = {"created_by": CREATOR if why.startswith(OBSOPS_OWN) else ""}
    return data


def clean_env() -> dict:
    """The environment without auto's wrappers: for runo submit and the real submit tools (sbatch, qsub)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("HUB_AUTO_")}
    env.pop("PBS_DPREFIX", None)   # another prefix of the #PBS lines than the one hub auto read
    shims = (auto_dir() / "bin").resolve()
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if p and Path(p).resolve() != shims
    )
    return env
