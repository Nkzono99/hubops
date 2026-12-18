"""The computing site: its job scheduler, how a job asks for cores, the tools an agent submits with,
the group's allocation and the mail command (``[site]`` in ``auto/config.toml``).

    [site]
    scheduler = "slurm"                   slurm | none (a hub that submits no jobs); pbs is not there yet
    resource_style = "standard"           standard (-n, -c) | rsc (--rsc p=:t=:c=:m=, as at KUDPC)
    submit_tools = ["sbatch"]             the commands an agent's PATH wraps (KUDPC adds tssrun)
    allocation = []                       a command that prints "Allocated time : N" and "Remaining time : N"
                                          (KUDPC: show_my_time); [] for none
    mailer = ["/usr/sbin/sendmail", "-t", "-i"]

A config without ``[site]`` reads as hub auto did before the table: Slurm with ``--rsc``, sbatch and
tssrun, show_my_time (``LEGACY``). A profile, ``templates/sites/NAME.toml``, is a ``[site]`` table that
``hubops init --site NAME`` writes into a new ``auto/config.toml`` (``apply_profile``).
"""
from __future__ import annotations

import getpass
import re
import shlex
import subprocess
import tomllib
from pathlib import Path

from .hubdir import TEMPLATES, hub_root

SCHEDULERS = ("slurm", "none")
RESOURCE_STYLES = ("standard", "rsc")
# a config without [site]: what hub auto did before there was one (Kyoto University's supercomputers)
LEGACY = {"scheduler": "slurm", "resource_style": "rsc", "submit_tools": ["sbatch", "tssrun"],
          "allocation": ["show_my_time"], "mailer": []}
KEYS = set(LEGACY)
PROFILES = TEMPLATES / "sites"


class SiteError(ValueError):
    """[site] cannot be used as written."""


def settings(table: dict | None) -> dict:
    """``[site]`` over LEGACY, checked. ``mailer = []`` means: the ``[digest] sendmail`` command."""
    table = {} if table is None else table
    if not isinstance(table, dict):
        raise SiteError("[site] must be a table")
    problems = [f"[site]: unknown key {k}" for k in sorted(set(table) - KEYS)]
    merged = {**LEGACY, **table}
    if merged["scheduler"] == "pbs":
        problems.append("[site] scheduler = \"pbs\" is not supported yet (slurm or none)")
    elif merged["scheduler"] not in SCHEDULERS:
        problems.append(f"[site] scheduler = {merged['scheduler']!r}: write one of {', '.join(SCHEDULERS)}")
    if merged["resource_style"] not in RESOURCE_STYLES:
        problems.append(f"[site] resource_style = {merged['resource_style']!r}: write one of "
                        f"{', '.join(RESOURCE_STYLES)}")
    for key in ("submit_tools", "allocation", "mailer"):
        value = merged[key]
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            problems.append(f"[site] {key} must be a list of strings")
    if problems:
        raise SiteError("; ".join(problems))
    if merged["scheduler"] == "none":
        merged["submit_tools"] = []
    return merged


def hub_settings() -> dict:
    """[site] of the hub's auto/config.toml (LEGACY when there is none), for commands outside hub auto."""
    path = hub_root() / "auto" / "config.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, tomllib.TOMLDecodeError):
        data = {}
    return settings(data.get("site"))


# ---------------------------------------------------------------- Slurm: what a command line asks for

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
FINISHED = {"BOOT_FAIL", "CANCELLED", "COMPLETED", "DEADLINE", "FAILED", "NODE_FAIL", "OUT_OF_MEMORY", "TIMEOUT"}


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


def job_request(tool: str, args: list[str], resource_style: str = "rsc") -> dict:
    """Partition, cores, hours, script and ``--wrap`` of an sbatch or tssrun (KUDPC) command line.

    Cores are processes × cores per process: ``--rsc p=:c=`` (or ``t=``) where the site uses it,
    else ``-n`` × ``-c``. ``hours`` is None when the line gives no time limit.
    """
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
    if request.get("rsc") and resource_style == "rsc":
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


def submitted_id(stdout: str) -> str:
    """The job id sbatch printed ("Submitted batch job N", or N[;cluster] with --parsable); "" for none."""
    match = re.search(r"Submitted batch job (\d+)", stdout) or re.match(r"\s*(\d+)\s*(?:;|$)", stdout)
    return match.group(1) if match else ""


def queue_ids(site: dict) -> set[str] | None:
    """The ids of this user's jobs in the queue (waiting or running); None when the queue did not answer."""
    if site["scheduler"] == "none":
        return set()
    try:
        res = subprocess.run(["squeue", "-h", "-u", getpass.getuser(), "-o", "%A"], capture_output=True, text=True,
                             timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return set(res.stdout.split())


def finished_jobs(site: dict, job_ids: list[str]) -> set[str]:
    """Of JOB_IDS, those the scheduler reports ended (every step of an array, too)."""
    if site["scheduler"] == "none":
        return set()
    finished, unconfirmed = set(), set()
    for start in range(0, len(job_ids), 200):
        ids = ",".join(job_ids[start:start + 200])
        result = subprocess.run(["sacct", "-X", "-n", "-P", "-j", ids, "-o", "JobID%64,State%40"],
                                check=True, stdout=subprocess.PIPE, text=True)
        for line in result.stdout.splitlines():
            job_id, _, state = line.partition("|")
            if state.partition(" ")[0] in FINISHED:
                finished.add(job_id)
            else:
                unconfirmed.add(job_id)
    return finished - unconfirmed


def allocation(site: dict) -> tuple[float, float] | None:
    """The group's allocated and remaining time from the allocation command; None without one or an answer."""
    if not site["allocation"]:
        return None
    try:
        res = subprocess.run(site["allocation"], capture_output=True, text=True, timeout=60)
        text = res.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    given = re.search(r"Allocated time\s*:\s*([\d.]+)", text)
    left = re.search(r"Remaining time\s*:\s*(-?[\d.]+)", text)
    if given and left and float(given.group(1)) > 0:
        return float(given.group(1)), float(left.group(1))
    return None


# ---------------------------------------------------------------- profiles

def profiles(directory: Path = PROFILES) -> list[str]:
    return sorted(p.stem for p in directory.glob("*.toml"))


def profile_block(name: str, directory: Path = PROFILES) -> str:
    """The ``[site]`` table of profile NAME (``DIRECTORY/NAME.toml``), as text (its comments kept)."""
    path = directory / f"{name}.toml"
    if not path.is_file():
        raise SiteError(f"no site profile {name!r} (there are: {', '.join(profiles(directory)) or 'none'})")
    text = path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    if set(data) != {"site"}:
        raise SiteError(f"{path}: a profile holds the [site] table only")
    settings(data["site"])
    return text.strip("\n") + "\n"


# the [site] table to its first blank line, with the comment lines right above it
SITE_BLOCK = re.compile(r"^(?:#[^\n]*\n)*\[site\][^\n]*\n(?:(?!\[)[^\n]+(?:\n|$))*", re.M)


def apply_profile(text: str, name: str, directory: Path = PROFILES) -> str:
    """TEXT (an auto/config.toml) with its ``[site]`` table, and the comments right above it, replaced by
    profile NAME's; added at the end when there is none."""
    block = profile_block(name, directory)
    if SITE_BLOCK.search(text):
        text = SITE_BLOCK.sub(lambda _: block, text, count=1)
    else:
        text = text.rstrip("\n") + "\n\n" + block
    tomllib.loads(text)
    return text.rstrip("\n") + "\n"


def notes(config: dict) -> tuple[list[str], list[str]]:
    """For ./hub doctor, from the TOML of auto/config.toml: (problems, remarks). A problem keeps hub auto
    from working at this site as configured; the partitions count only where auto has projects."""
    problems, remarks = [], []
    try:
        site = settings(config.get("site"))
    except SiteError as exc:
        return [f"auto/config.toml: {exc}"], []
    if "site" not in config:
        remarks.append("auto/config.toml has no [site]: read as Slurm with --rsc, sbatch and tssrun, show_my_time "
                       f"(a profile's table: {PROFILES}/{{{','.join(profiles())}}}.toml)")
    if site["scheduler"] != "none" and config.get("projects"):
        if not (config.get("budget") or {}).get("partition"):
            problems.append("auto/config.toml: [budget.partition] names no partition; hub auto submits nothing")
        if not (config.get("analysis") or {}).get("partitions"):
            problems.append("auto/config.toml: [analysis] partitions is empty; agents' analysis jobs are refused")
    return problems, remarks


def main(argv: list[str] | None = None) -> int:
    """./hub doctor's lines on the site (nothing when the hub has no auto/config.toml)."""
    path = hub_root() / "auto" / "config.toml"
    if not path.is_file():
        return 0
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"!! auto/config.toml: {exc}")
        return 1
    problems, remarks = notes(data)
    for line in problems:
        print(f"!! site: {line}")
    for line in remarks:
        print(f"site: {line}")
    if not problems and not remarks:
        site = settings(data.get("site"))
        print(f"site: {site['scheduler']}, {site['resource_style']}, submit tools {', '.join(site['submit_tools']) or 'none'}"
              + (f", allocation {' '.join(site['allocation'])}" if site["allocation"] else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
