"""auto/config.toml: the defaults, reading it, and the per-project tables that enable and disable edit."""
from __future__ import annotations

import json
import re
import shutil
import tomllib
from pathlib import Path

from .. import site
from ..hubdir import TEMPLATES, hub_root
from ..projects import shelved_projects
from .base import AutoError, auto_dir


DEFAULTS: dict = {
    "auto": {
        "interval_min": 120, "quiet_hours": 6, "claim_hours": 3, "agent_timeout_min": 90,
        "claim_after_end_hours": 12, "claim_max_days": 7,
        "max_runs_per_project": 8, "max_auto_chain": 3, "give_up_after": 2,
        "pause_after_failures": 3, "runner": ["codex", "exec"], "runner_args": [],
        "sandbox": "workspace-write", "keep_tick_days": 30, "push_after_commit": False,
        "reader_timeout_min": 45, "reader_retry_hours": 6,
    },
    # [agents.NAME] (and the older [readers.NAME]): the agents the roles may use; [roles]: which, in order (roster.py)
    "agents": {},
    "readers": {},
    "roles": {"experiment": ["codex"], "writer": ["codex"], "digest": ["codex"]},
    "budget": {
        "window_days": 7, "total": 50000, "derived_total": 10000, "derived_per_run": 500,
        "continue_per_run": 12000, "continue_parent_factor": 1.0, "max_cores": 560,
        "floor_fraction": 0.10, "floor_partitions": [],
        "partition": {},   # the partitions auto may use and their totals: none until the hub names them
    },
    "analysis": {"partitions": [], "max_cores": 32, "max_hours": 1.0},
    # [site]: the scheduler, how a job asks for cores, the submit tools, the allocation, the mail (hubops.site)
    "site": {},
    "research": {},  # [research.NAME]: the limits of a project with mode = "research" (see research_settings)
    # The input keys a continuation may change come from each adapter (runops >= 2.13 records
    # origin.continued and origin.continue_extra); the hub says only which job keys may change.
    "continue": {
        "job_keys": ["walltime", "partition", "pre_commands", "memory", "job_name"],
    },
    "projects": {},
    # [digest]: one mail a day, written by an agent (see run_digest); off while "to" is empty
    "digest": {
        "to": "", "from": "", "at": "06:00", "subject_prefix": "[hub]", "max_images": 6, "max_image_mb": 3,
        "retry_hours": 2, "timeout_min": 40, "sendmail": ["/usr/sbin/sendmail", "-t", "-i"],
    },
}


# ---------------------------------------------------------------- configuration

def ensure_config() -> Path:
    path = auto_dir() / "config.toml"
    if not path.exists():
        auto_dir().mkdir(parents=True, exist_ok=True)
        shutil.copyfile(TEMPLATES / "auto_config.toml", path)
    return path


def load_config() -> dict:
    """auto/config.toml over the defaults; a table given in the file replaces the default one."""
    path = auto_dir() / "config.toml"
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    config = {}
    for section, default in DEFAULTS.items():
        given = data.get(section, {})
        config[section] = {**default, **given} if isinstance(given, dict) else default
    return config


def site_settings(config: dict) -> dict:
    """[site] of CONFIG, checked (hubops.site.settings): scheduler, resource_style, submit_tools, allocation, mailer."""
    try:
        return site.settings(config.get("site") or None)
    except site.SiteError as exc:
        raise AutoError(f"auto/config.toml: {exc}") from None


def project_settings(config: dict, name: str) -> dict | None:
    """What auto does in project NAME, or None when it is not enabled.

    Keys left out of a hand-written table mean: analyse, but submit nothing. ``branch`` (carry out
    a branch the person approved in a run's note) follows ``continue`` or ``derive`` unless given.
    A project set aside in the hub (./hub defer / archive) counts as not enabled until ./hub
    restore; its table stays.
    """
    table = config["projects"].get(name)
    if not isinstance(table, dict) or not table.get("enabled", True) or name in shelved_projects(hub_root()):
        return None
    settings = {
        "analyze": bool(table.get("analyze", True)),
        "continue": bool(table.get("continue", False)),
        "derive": bool(table.get("derive", False)),
        "total": table.get("total"),
    }
    settings["branch"] = bool(table.get("branch", settings["continue"] or settings["derive"]))
    return settings


def enabled(config: dict) -> list[str]:
    return [name for name in sorted(config["projects"]) if project_settings(config, name)]


def toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value), ensure_ascii=False)


def set_project_table(name: str, table: dict | None) -> None:
    """Write (or with None remove) ``[projects.NAME]`` in auto/config.toml, keeping the rest."""
    path = ensure_config()
    text = path.read_text(encoding="utf-8")
    block = re.compile(rf"^\[projects\.{re.escape(name)}\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|$))*", re.M)
    new = ""
    if table is not None:
        new = f"[projects.{name}]\n" + "".join(f"{k} = {toml_value(v)}\n" for k, v in table.items()) + "\n"
    if block.search(text):
        text = block.sub(lambda _: new, text, count=1)
    elif table is not None:
        text = text.rstrip("\n") + "\n\n" + new
    path.write_text(text.rstrip("\n") + "\n", encoding="utf-8")
    tomllib.loads(path.read_text(encoding="utf-8"))  # fail loudly rather than leave a broken file
