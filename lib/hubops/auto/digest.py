"""The daily mail ([digest]): an agent writes it, hub auto builds it and hands it to sendmail."""
from __future__ import annotations

import html
import os
import re
import subprocess
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from string import Template

from ..hubdir import TEMPLATES, hub_root
from ..texts import word
from ..projects import member_paths
from .base import AutoError, auto_dir, hm, now, parse_time, read_json, stamp, write_json
from .config import enabled, site_settings
from .ledger import ledger_add
from .research import research_settings
from .agents import run_role
from .records import commit_hub_records


# ---------------------------------------------------------------- the daily mail

IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif"}
MAIL_IMAGE = re.compile(r"^!\[([^\]]*)\]\(([^)\s]+)\)\s*$")


def digest_clock(config: dict) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(config["digest"].get("at", "")))
    if not match or int(match.group(1)) > 23 or int(match.group(2)) > 59:
        raise AutoError(f"[digest] at = {config['digest'].get('at')!r}: write the time of day as \"HH:MM\"")
    return int(match.group(1)), int(match.group(2))


def digest_boundary(config: dict, at: datetime) -> datetime:
    """The last time the clock passed ``[digest] at``: a mail sent after it is today's."""
    hour, minute = digest_clock(config)
    edge = at.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return edge if at >= edge else edge - timedelta(days=1)


def digest_state() -> dict:
    state = read_json(auto_dir() / "digest" / "state.json", {})
    return state if isinstance(state, dict) else {}


def digest_due(config: dict, at: datetime | None = None) -> bool:
    """True once a day, from ``[digest] at`` on, until the mail is sent (a failed try waits ``retry_hours``)."""
    settings = config["digest"]
    if not settings.get("to"):
        return False
    at = at or now()
    edge = digest_boundary(config, at)
    state = digest_state()
    sent, tried = parse_time(state.get("sent_at", "")), parse_time(state.get("tried_at", ""))
    if sent and sent >= edge:
        return False
    return not (tried and tried >= edge and at - tried < timedelta(hours=float(settings["retry_hours"])))


def command_text(command: list[str], timeout: int = 300) -> str:
    try:
        res = subprocess.run(command, cwd=hub_root(), capture_output=True, text=True, timeout=timeout,
                             env={**os.environ, "RUNOPS_HUB_DIR": str(hub_root())})
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"({' '.join(command)} did not answer: {exc})\n"
    return res.stdout + (f"\n(stderr)\n{res.stderr}" if res.returncode != 0 and res.stderr else "")


def digest_inputs(folder: Path, since: datetime) -> None:
    """What every mail starts from, written for the agent: the status of the hub and the tick reports since the last mail."""
    inputs = folder / "input"
    inputs.mkdir(parents=True, exist_ok=True)
    (inputs / "status.txt").write_text(command_text([str(hub_root() / "hub"), "status", "--peek"]), encoding="utf-8")
    (inputs / "auto-status.txt").write_text(command_text([str(hub_root() / "hub"), "auto", "status"]), encoding="utf-8")
    reports = []
    for path in sorted((auto_dir() / "ticks").glob("*/report.md")):
        try:
            when = datetime.strptime(path.parent.name[:16], "T%Y%m%d-%H%M%S").astimezone()
        except ValueError:
            continue
        if when >= since:
            reports.append(path.read_text(encoding="utf-8", errors="replace").rstrip())
    (inputs / "ticks.md").write_text("\n\n---\n\n".join(reports) + "\n" if reports else word("digest.no_reports") + "\n",
                                     encoding="utf-8")


def digest_prompt(config: dict, folder: Path, since: datetime, previous: str) -> str:
    settings = config["digest"]
    research = []
    for name in enabled(config):
        rs = research_settings(config, name)
        if rs:
            path = next((p.resolve() for p in member_paths(hub_root()) if p.name == name), name)
            research.append(word("digest.research", name=name, path=path,
                                 paper=word("digest.paper", paper=rs["paper"]) if rs.get("paper") else ""))
    mapping = {
        "hub": str(hub_root()), "folder": str(folder), "today": now().strftime("%Y-%m-%d %H:%M"),
        "since": since.strftime("%Y-%m-%d %H:%M"), "max_images": int(settings["max_images"]),
        "max_image_mb": settings["max_image_mb"], "previous": previous or word("digest.first_mail"),
        "research": "\n".join(research) or word("digest.no_research"),
    }
    return Template((TEMPLATES / "auto_digest.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def mail_html(line: str) -> str:
    text = html.escape(line)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    return re.sub(r"(https?://[^\s<）)]+)", r'<a href="\1">\1</a>', text)


def build_mail(config: dict, folder: Path, to: str) -> tuple[EmailMessage, list[str]]:
    """The mail of ``folder/mail.md``: plain text and an HTML part that shows the figures where the text names them.

    ``![caption](figures/NAME.png)`` on a line of its own places a figure. A figure the text does not
    name follows at the end; one over the size limit, or past ``max_images``, is left out and named
    in the returned notes.
    """
    settings = config["digest"]
    source = (folder / "mail.md").read_text(encoding="utf-8").strip().splitlines()
    subject = now().strftime("%m-%d") + " の進捗"
    if source and re.match(r"^(件名|Subject)\s*[:：]", source[0]):
        subject = re.split(r"[:：]", source[0], maxsplit=1)[1].strip() or subject
        source = source[1:]
    limit, room = float(settings["max_image_mb"]) * 1e6, int(settings["max_images"])
    notes, images, plain, rich = [], [], [], []

    def take(path: Path) -> str | None:
        if path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
            notes.append(f"{path.name}: not an image file here")
        elif path.stat().st_size > limit:
            notes.append(f"{path.name}: over {settings['max_image_mb']} MB, left out")
        elif len(images) >= room:
            notes.append(f"{path.name}: more than {room} figures, left out")
        else:
            images.append(path)
            return f"fig{len(images)}"
        return None

    placed = set()
    for line in source:
        match = MAIL_IMAGE.match(line.strip())
        if not match:
            plain.append(line)
            if line.startswith("#"):
                rich.append(f"<h3>{mail_html(line.lstrip('# '))}</h3>")
            else:
                rich.append(mail_html(line) + "<br>")
            continue
        caption, path = match.group(1), (folder / match.group(2)).resolve()
        cid = None if path in placed or folder.resolve() not in path.parents else take(path)
        placed.add(path)
        plain.append(f"［図 {path.name}］{caption}")
        if cid:
            rich.append(f'<p><img src="cid:{cid}" alt="{html.escape(path.name)}" style="max-width:100%"><br>'
                        f"<small>{mail_html(caption)}（{html.escape(path.name)}）</small></p>")
        else:
            rich.append(f"<p><small>［図 {html.escape(path.name)}］{mail_html(caption)}</small></p>")
    for path in sorted((folder / "figures").glob("*")):
        if path.resolve() not in placed and path.suffix.lower() in IMAGE_TYPES:
            cid = take(path.resolve())
            if cid:
                plain.append(f"［図 {path.name}］")
                rich.append(f'<p><img src="cid:{cid}" alt="{html.escape(path.name)}" style="max-width:100%"><br>'
                            f"<small>{html.escape(path.name)}</small></p>")
    message = EmailMessage()
    message["To"] = to
    if settings.get("from"):
        message["From"] = str(settings["from"])
    message["Subject"] = f"{settings['subject_prefix']} {subject}".strip()
    message.set_content("\n".join(plain) + "\n")
    message.add_alternative('<div style="font-family:sans-serif;line-height:1.6">' + "\n".join(rich) + "</div>",
                            subtype="html")
    page = message.get_payload()[1]
    for index, path in enumerate(images, 1):
        page.add_related(path.read_bytes(), "image", IMAGE_TYPES[path.suffix.lower()], cid=f"<fig{index}>",
                         filename=path.name, disposition="inline")
    return message, notes


def run_digest(config: dict, should_stop, beat, say, send: bool = True, to: str = "") -> dict:
    """Have an agent write the day's mail (progress of every project, what waits for the person, what to do next) and send it.

    The agent works in ``auto/digest/DATE/`` and writes only there (``mail.md`` and ``figures/``); it
    reads the hub, the projects and the papers. hub auto builds the mail and hands it to sendmail:
    the address comes from ``[digest] to`` and never from the agent.
    """
    settings = config["digest"]
    to = to or str(settings.get("to") or "")
    at = now()
    state = digest_state()
    since = parse_time(state.get("sent_at", "")) or at - timedelta(days=1)
    since = max(since, at - timedelta(days=7))
    folder = auto_dir() / "digest" / at.strftime("%Y-%m-%d")
    logs = folder / "log"
    for path in (logs, folder / "figures"):
        path.mkdir(parents=True, exist_ok=True)
    (folder / "mail.md").unlink(missing_ok=True)
    for old in (folder / "figures").iterdir():   # a second mail on one day starts clean
        if old.is_file():
            old.unlink()
    label = "D" + at.strftime("%Y%m%d-%H%M%S")
    say(f"digest {label}: collecting the status")
    beat(state="digest", tick=label)
    digest_inputs(folder, since)
    prompt = digest_prompt(config, folder, since, str(state.get("mail") or ""))
    (logs / "digest.prompt.md").write_text(prompt, encoding="utf-8")
    try:
        result = run_role(config, "digest", "digest", folder, label, logs, prompt, should_stop, beat, say,
                          label="digest", add_dirs=[], timeout_min=float(settings["timeout_min"]),
                          effect=lambda: "mail.md" if (folder / "mail.md").exists() else "")
    except AutoError as exc:   # [roles] digest cannot be used
        result = {"exit": 2, "reason": f"{exc}", "minutes": 0.0, "last": ""}
    problem = result["reason"] or ("" if result["exit"] == 0 else f"agent exit {result['exit']}")
    mail = folder / "mail.md"
    if not problem and not (mail.is_file() and mail.read_text(encoding="utf-8").strip()):
        problem = "the agent wrote no mail.md"
    notes: list[str] = []
    sent = False
    if not problem:
        message, notes = build_mail(config, folder, to or "nobody@localhost")
        (folder / "mail.eml").write_bytes(message.as_bytes())
        if send and to:
            try:   # [site] mailer, or else [digest] sendmail (the older place)
                mailer = site_settings(config)["mailer"] or settings["sendmail"]
                res = subprocess.run([str(x) for x in mailer], input=message.as_bytes(),
                                     capture_output=True, timeout=120)
                if res.returncode != 0:
                    problem = f"sendmail exit {res.returncode}: {res.stderr.decode(errors='replace').strip()[:200]}"
                sent = res.returncode == 0
            except (OSError, subprocess.TimeoutExpired, AutoError) as exc:
                problem = f"sendmail: {exc}"
    done = now()
    state = {**state, "tried_at": stamp(done)}
    if sent:
        state.update(sent_at=stamp(done), mail=str(mail))
    write_json(auto_dir() / "digest" / "state.json", state)
    ledger_add(event="digest", tick=label, exit=result["exit"], reason=problem, minutes=result["minutes"], sent=sent,
               path=str(folder), notes=notes)
    say(f"digest {label}: " + (f"sent ({result['minutes']} min)" if sent else
                               f"not sent: {problem}" if problem else f"written, not sent ({mail})")
        + ("; " + "; ".join(notes) if notes else ""))
    committed = commit_hub_records(config, label)
    if committed:
        say(f"hub: {committed}")
    return {"sent": sent, "problem": problem, "folder": str(folder), "notes": notes, "minutes": result["minutes"]}


def digest_line(config: dict) -> str:
    settings = config["digest"]
    if not settings.get("to"):
        return ""
    state = digest_state()
    return (f"digest: daily mail at {settings['at']}; last sent {hm(state.get('sent_at'))}"
            + (f" (last try {hm(state.get('tried_at'))})" if state.get("tried_at", "") > state.get("sent_at", "") else ""))
