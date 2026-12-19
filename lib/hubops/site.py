"""The computing site: its job scheduler, how a job asks for cores, the tools an agent submits with,
the group's allocation and the mail command (``[site]`` in ``auto/config.toml``).

    [site]
    scheduler = "slurm"                   slurm | pbs (PBS Professional, as at GRAND) | none (a hub that submits no jobs)
    resource_style = "standard"           standard (-n, -c) | rsc (--rsc p=:t=:c=:m=, as at KUDPC); Slurm only
    submit_tools = ["sbatch"]             the commands an agent's PATH wraps (KUDPC adds tssrun; PBS: qsub)
    allocation = []                       a command that prints "Allocated time : N" and "Remaining time : N"
                                          (KUDPC: show_my_time); [] for none
    mailer = ["/usr/sbin/sendmail", "-t", "-i"]
    cores_per_socket = 32                 PBS: the physical cores of one CPU socket (a CPU job reserves
                                          nodes × nsockets × this many cores); needed with pbs
    groups = ["gr12345"]                  PBS: the groups a job may name in -W group_list; [] submits nothing
    relay_submits = true                  the loop, not the agent, makes the agent's submissions (PBS: qsub
                                          and qdel cannot authenticate inside the agent's OS sandbox)

A config without ``[site]`` reads as hub auto did before the table: Slurm with ``--rsc``, sbatch and
tssrun, show_my_time (``LEGACY``). A profile, ``templates/sites/NAME.toml``, is a ``[site]`` table that
``hubops init --site NAME`` writes into a new ``auto/config.toml`` (``apply_profile``).

With PBS a job's ``#PBS`` lines are read as qsub reads them, but only the forms hub auto can count:
``-q QUEUE``, ``-W group_list=GROUP``, one CPU chunk ``-l select=N:nsockets=S[:mpiprocs=M][:ompthreads=T]``,
``-l walltime=H:MM:SS``, and ``-N``, ``-j``, ``-o``, ``-e`` (``pbs_request``). An agent's ``qsub SCRIPT`` is
sent with those options on the command line and the script's own lines switched off (``qsub -C ""``), so
what is counted is what runs.
"""
from __future__ import annotations

import getpass
import re
import shlex
import subprocess
import tomllib
from pathlib import Path

from .hubdir import TEMPLATES, hub_root

SCHEDULERS = ("slurm", "pbs", "none")
RESOURCE_STYLES = ("standard", "rsc")
# a config without [site]: what hub auto did before there was one (Kyoto University's supercomputers)
LEGACY = {"scheduler": "slurm", "resource_style": "rsc", "submit_tools": ["sbatch", "tssrun"],
          "allocation": ["show_my_time"], "mailer": []}
# keys a site needs only for some schedulers, and their values when the table leaves them out
OPTIONAL = {"cores_per_socket": 0, "groups": [], "relay_submits": False}
KEYS = set(LEGACY) | set(OPTIONAL)
PROFILES = TEMPLATES / "sites"


class SiteError(ValueError):
    """[site] cannot be used as written."""


def settings(table: dict | None) -> dict:
    """``[site]`` over LEGACY, checked. ``mailer = []`` means: the ``[digest] sendmail`` command."""
    table = {} if table is None else table
    if not isinstance(table, dict):
        raise SiteError("[site] must be a table")
    problems = [f"[site]: unknown key {k}" for k in sorted(set(table) - KEYS)]
    merged = {**LEGACY, **OPTIONAL, **table}
    if merged["scheduler"] not in SCHEDULERS:
        problems.append(f"[site] scheduler = {merged['scheduler']!r}: write one of {', '.join(SCHEDULERS)}")
    cores = merged["cores_per_socket"]
    if not isinstance(cores, int) or isinstance(cores, bool) or cores < 0:
        problems.append("[site] cores_per_socket must be a whole number of cores (0: not given)")
    elif merged["scheduler"] == "pbs" and cores < 1:
        problems.append("[site] scheduler = \"pbs\" needs cores_per_socket (the physical cores of one CPU socket)")
    if not isinstance(merged["relay_submits"], bool):
        problems.append("[site] relay_submits must be true or false")
    if merged["resource_style"] not in RESOURCE_STYLES:
        problems.append(f"[site] resource_style = {merged['resource_style']!r}: write one of "
                        f"{', '.join(RESOURCE_STYLES)}")
    for key in ("submit_tools", "allocation", "mailer", "groups"):
        value = merged[key]
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            problems.append(f"[site] {key} must be a list of strings")
    if problems:
        raise SiteError("; ".join(problems))
    if merged["scheduler"] == "none":
        merged["submit_tools"], merged["relay_submits"] = [], False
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


# ---------------------------------------------------------------- PBS: what a job script asks for

PBS_INFO_FLAGS = {"--version"}   # qsub's -h holds a job and -V passes on the environment: neither only asks
PBS_OPTIONS = ("-N", "-W", "-e", "-j", "-o", "-q")   # the #PBS options read besides -l select= and -l walltime=
PBS_FINISHED = {"F", "X"}        # F: finished; X: a subjob of an array that finished
PBS_JOB = re.compile(r"\d+(?:\[\d*\])?(?:\.[A-Za-z0-9_.-]+)?")   # 774290.sjms, 774290, 774300[].sjms
PBS_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def info_only(site: dict, args: list[str]) -> bool:
    """Whether ARGS of a submit tool only ask it something (help, version): such a line runs as it is."""
    return bool((PBS_INFO_FLAGS if site["scheduler"] == "pbs" else INFO_FLAGS) & set(args))


def pbs_hours(text: str) -> float:
    """Hours of a PBS walltime written H:MM:SS; 0 for any other form."""
    match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)", str(text).strip())
    if not match:
        return 0.0
    hours, minutes, seconds = map(int, match.groups())
    return hours + minutes / 60 + seconds / 3600


def pbs_directives(script: Path) -> list[list[str]]:
    """The ``#PBS`` lines of a job script as words (qsub reads them up to the first command)."""
    lines = script.read_text(encoding="utf-8", errors="replace").splitlines()
    found = []
    for line in lines[1:] if lines and lines[0].startswith("#!") else lines:
        text = line.strip()
        if not text:
            continue
        if not text.startswith("#"):
            break
        if text.startswith("#PBS"):
            found.append(shlex.split(text[len("#PBS"):], comments=True))
    return found


def pbs_layout(select: str) -> tuple[int, int, int, int]:
    """Nodes, sockets per node, MPI ranks per node and threads per rank of one CPU chunk
    ``N:nsockets=S[:mpiprocs=M][:ompthreads=T]``."""
    count, *parts = select.split(":")
    fields = dict(part.partition("=")[::2] for part in parts)
    if "+" in select or len(fields) != len(parts) or set(fields) - {"nsockets", "mpiprocs", "ompthreads"} \
            or "nsockets" not in fields:
        raise SiteError(f"select={select}: hub auto counts one CPU chunk, N:nsockets=S[:mpiprocs=M][:ompthreads=T] "
                        "(no ngpus, ncpus or mem, no second chunk)")
    numbers = [count, fields["nsockets"], fields.get("mpiprocs", "1"), fields.get("ompthreads", "1")]
    if not all(re.fullmatch(r"[1-9][0-9]*", n) for n in numbers):
        raise SiteError(f"select={select}: the node, socket, rank and thread counts are whole numbers from 1")
    nodes, sockets, ranks, threads = map(int, numbers)
    return nodes, sockets, ranks, threads


def pbs_request(args: list[str], site: dict, cwd: Path | None = None) -> dict:
    """What ``qsub SCRIPT`` asks for, read from the script's ``#PBS`` lines: queue (``partition``), group,
    cores (nodes × nsockets × cores_per_socket), hours, the layout and the ``-o``/``-e`` paths, and ``argv``,
    the qsub arguments that ask for exactly that (``-C ""``: qsub reads no line of the script itself).

    Raises SiteError for options on the command line, and for a request in a form hub auto does not count.
    """
    if len(args) != 1 or args[0].startswith("-"):
        raise SiteError("give qsub a job script and no options (qsub SCRIPT); write -q, -l select=..., "
                        "-l walltime=... and -W group_list=... in its #PBS lines")
    script = ((cwd or Path.cwd()) / args[0]).resolve()
    try:
        lines = pbs_directives(script)
    except OSError as exc:
        raise SiteError(f"{args[0]}: {exc.strerror or exc}") from None
    except ValueError as exc:
        raise SiteError(f"{args[0]}: a #PBS line cannot be read ({exc})") from None
    options: dict[str, str] = {}
    resources: dict[str, str] = {}
    for words in lines:
        if len(words) != 2:
            raise SiteError(f"{args[0]}: write one option and its value on each #PBS line, not #PBS {' '.join(words)}")
        option, value = words
        if option == "-l":
            resource, _, amount = value.partition("=")
            if resource not in ("select", "walltime") or resource in resources or not amount:
                raise SiteError(f"{args[0]}: #PBS -l {value}: hub auto reads -l select=... and -l walltime=..., "
                                "each once")
            resources[resource] = amount
        elif option not in PBS_OPTIONS or option in options:
            raise SiteError(f"{args[0]}: #PBS {option}: hub auto reads {', '.join(PBS_OPTIONS)}, "
                            "-l select and -l walltime, each once")
        else:
            options[option] = value
    missing = [want for want, have in (("-q QUEUE", "-q" in options), ("-W group_list=GROUP", "-W" in options),
                                       ("-l select=...", "select" in resources),
                                       ("-l walltime=H:MM:SS", "walltime" in resources)) if not have]
    if missing:
        raise SiteError(f"{args[0]}: its #PBS lines lack {', '.join(missing)}")
    queue, group = options["-q"], options["-W"].removeprefix("group_list=")
    if not PBS_NAME.fullmatch(queue):
        raise SiteError(f"{args[0]}: #PBS -q {queue}: name a queue of this server")
    if group == options["-W"] or not PBS_NAME.fullmatch(group):
        raise SiteError(f"{args[0]}: #PBS -W {options['-W']}: hub auto reads -W group_list=GROUP only")
    nodes, sockets, ranks, threads = pbs_layout(resources["select"])
    hours = pbs_hours(resources["walltime"])
    if hours <= 0:
        raise SiteError(f"{args[0]}: #PBS -l walltime={resources['walltime']}: write a positive H:MM:SS")
    per_node = sockets * int(site["cores_per_socket"])
    if ranks * threads > per_node:
        raise SiteError(f"{args[0]}: mpiprocs × ompthreads = {ranks * threads} is over the {per_node} cores "
                        f"that nsockets={sockets} holds on a node")
    argv = ["-C", ""]
    for option, value in options.items():
        argv += [option, value]
    argv += ["-l", f"select={resources['select']}", "-l", f"walltime={resources['walltime']}", str(script)]
    return {"partition": queue, "group": group, "cores": nodes * per_node, "hours": hours, "script": str(script),
            "wrap": "", "layout": (nodes, sockets, ranks, threads), "argv": argv,
            "outputs": [options[key] for key in ("-o", "-e") if key in options]}


def pbs_job_cores(job: dict, cores_per_socket: int) -> int:
    """Physical cores a PBS run holds, from its manifest's ``[job]``: the sockets it reserves (nodes × sockets ×
    CORES_PER_SOCKET), or its ranks × threads where that is more (or the job asks for GPUs, not sockets)."""
    nodes = int(job.get("nodes") or 1)
    per_node = int(job.get("mpiprocs") or 0)
    ranks = nodes * per_node if per_node else int(job.get("ntasks") or 1)
    used = ranks * int(job.get("ompthreads") or 1)
    if job.get("gpus"):
        return max(used, 1)
    return max(nodes * int(job.get("sockets") or 1) * int(cores_per_socket), used, 1)


def pbs_run_problems(site: dict, script: Path, job: dict) -> list[str]:
    """Why a run's PBS job script does not ask for what its manifest's ``[job]`` says (the gate counts the
    manifest), or names a group outside ``[site] groups``; empty when it asks for just that."""
    if job.get("gpus"):
        return ["a GPU job: hub auto counts CPU sockets only (a person submits it)"]
    try:
        request = pbs_request([str(script)], site)
    except SiteError as exc:
        return [str(exc)]
    problems = []
    if request["group"] not in site["groups"]:
        problems.append(f"PBS group {request['group']} is not one of [site] groups "
                        f"({', '.join(site['groups']) or 'none named'})")
    nodes = int(job.get("nodes") or 1)
    per_node = int(job.get("mpiprocs") or 0)
    if not per_node and job.get("ntasks"):
        per_node = int(job["ntasks"]) // nodes   # runops: mpiprocs = ntasks / nodes when not given
    want = (nodes, int(job.get("sockets") or 1), per_node or 1, int(job.get("ompthreads") or 1))
    differ = [what for what, script_has, manifest_has in (
        ("queue", request["partition"], job.get("queue") or job.get("partition", "")),
        ("walltime", round(request["hours"], 6), round(slurm_hours(str(job.get("walltime", ""))), 6)),
        ("nodes:nsockets:mpiprocs:ompthreads", request["layout"], want),
        ("group", request["group"], job.get("group") or request["group"])) if script_has != manifest_has]
    if differ:
        problems.append(f"its job script asks for another {', '.join(differ)} than its manifest; make the run again")
    return problems


# ---------------------------------------------------------------- the queue

def submitted_id(stdout: str, scheduler: str = "slurm") -> str:
    """The job id the submit tool printed: sbatch's "Submitted batch job N" (or N[;cluster] with --parsable),
    qsub's N.SERVER; "" for none."""
    if scheduler == "pbs":
        match = re.search(rf"^\s*({PBS_JOB.pattern})\s*$", stdout, re.M)
        return match.group(1) if match else ""
    match = re.search(r"Submitted batch job (\d+)", stdout) or re.match(r"\s*(\d+)\s*(?:;|$)", stdout)
    return match.group(1) if match else ""


def queue_ids(site: dict) -> set[str] | None:
    """The ids of this user's jobs in the queue (waiting or running); None when the queue did not answer.
    A PBS job is there both as N.SERVER and as N, as manifests and file names may have either."""
    if site["scheduler"] == "none":
        return set()
    user = getpass.getuser()
    command = ["qstat", "-w", "-u", user] if site["scheduler"] == "pbs" else ["squeue", "-h", "-u", user, "-o", "%A"]
    try:
        res = subprocess.run(command, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    if site["scheduler"] != "pbs":
        return set(res.stdout.split())
    ids = set()
    for line in res.stdout.splitlines():
        word = (line.split() or [""])[0]
        if PBS_JOB.fullmatch(word.rstrip("*")):    # qstat marks an id cut short with *
            ids.add(word.rstrip("*").split(".")[0])
            if not word.endswith("*"):
                ids.add(word)
    return ids


def finished_jobs(site: dict, job_ids: list[str]) -> set[str]:
    """Of JOB_IDS, those the scheduler reports ended (every step of an array, too)."""
    if site["scheduler"] == "none":
        return set()
    if site["scheduler"] == "pbs":
        return pbs_finished(job_ids)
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


def pbs_finished(job_ids: list[str]) -> set[str]:
    """Of JOB_IDS (N.SERVER or N), those ``qstat -x -f`` reports finished. A job qstat no longer knows (its
    history is kept for a while only) is not counted as finished."""
    finished = set()
    for start in range(0, len(job_ids), 100):
        ids = job_ids[start:start + 100]
        result = subprocess.run(["qstat", "-x", "-f", *ids], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
        if result.returncode != 0 and not result.stdout.strip() and "Unknown Job Id" not in result.stderr:
            raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
        job = ""
        for line in result.stdout.splitlines():
            if line.startswith("Job Id:"):
                job = line.split(":", 1)[1].strip()
            elif job and line.strip().startswith("job_state =") and line.split("=", 1)[1].strip() in PBS_FINISHED:
                finished.update(i for i in ids if i in (job, job.split(".")[0]))
    return finished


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
        if site["scheduler"] == "pbs" and not site["groups"]:
            problems.append("auto/config.toml: [site] groups names no PBS group; hub auto submits nothing and "
                            "refuses agents' qsub")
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
        style = (f"{site['cores_per_socket']} cores per socket, groups {', '.join(site['groups']) or 'none'}"
                 if site["scheduler"] == "pbs" else site["resource_style"])
        print(f"site: {site['scheduler']}, {style}, submit tools {', '.join(site['submit_tools']) or 'none'}"
              + (f", allocation {' '.join(site['allocation'])}" if site["allocation"] else "")
              + (", the loop makes the agents' submissions" if site["relay_submits"] else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
