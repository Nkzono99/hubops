"""The roles beside the research agent: the review, the directions and the writer."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .base import AutoError, now, stamp
from .ledger import ledger_add
from .roster import pick_readers
from .research import file_sha, research_settings, research_state, save_research_state
from .triggers import REVIEW_ITEM, answer_trigger, review_open
from .agents import ask_reader, run_role
from .prompts import DIRECTIONS_HEAD, REVIEW_HEAD, directions_prompt, paper_prompt, review_prompt
from .records import commit_agent_changes, git_changes


def add_reader_minutes(name: str, at: datetime, minutes: float, **changes) -> None:
    state = research_state(name)
    state.update(changes)
    day = at.date().isoformat()
    spent = dict(state.get("minutes") or {})
    spent[day] = round(float(spent.get(day, 0) or 0) + float(minutes or 0), 1)
    state["minutes"] = spent
    save_research_state(name, state)


def replace_answers(research: dict, project: Path, folder: str, kind: str, files: list[Path]) -> None:
    """Drop the KIND trigger and the answer triggers of research/FOLDER/, then ask for answers to FILES."""
    kept = [t for t in research["triggers"]
            if t["kind"] != kind and not (t["kind"] == "answer" and f"/{folder}/" in f"/{t.get('path', '')}")]
    research["triggers"] = kept + [answer_trigger(project, path, review_open(path)) for path in files if review_open(path)]


def run_review(config: dict, work: dict, tick: str, tick_dir: Path, should_stop, beat, say) -> dict:
    """A separate agent with no history and a read-only sandbox reads the research before the research agent does.

    One reader of ``review_readers`` is taken at random (the next one when it fails). Its last
    message becomes research/reviews/DATE-TICK.md; the items it lists ([R1] …, [I1] …) go to the
    research agent of the same tick as an ``answer`` trigger. The review is advice, never a gate.
    """
    name, project = work["project"], Path(work["dir"])
    rs = research_settings(config, name)
    state = research_state(name)
    prompt = review_prompt(config, rs, name, project, tick, state)
    (tick_dir / f"{name}.review.prompt.md").write_text(prompt, encoding="utf-8")
    log = project / "LOG.md"
    log_sha, log_lines = file_sha(log), len(log.read_text(encoding="utf-8", errors="replace").splitlines()) \
        if log.is_file() else 0
    readers, notes = pick_readers(config, rs["review_readers"], shuffle=True)
    for note in notes:
        say(f"review in {name}: {note}")
    result = {"exit": 1, "reason": "", "minutes": 0.0, "last": "", "reader": "", "stopped": False,
              "failed": "no reader can be asked now"}
    minutes = 0.0
    for reader in readers:
        result = ask_reader(config, reader, "review", "## 1.", name, project, tick, tick_dir, prompt,
                            should_stop, beat, say)
        minutes += float(result["minutes"] or 0)
        if result["stopped"] or not result["failed"]:
            break
    at = now()
    text = result["last"].strip()
    items = [line for line in text.splitlines() if REVIEW_ITEM.match(line)]
    path = ""
    if not result["stopped"] and not result["failed"]:
        out = project / "research" / "reviews" / f"{at:%Y-%m-%d}-{tick}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(REVIEW_HEAD.format(tick=tick, at=at, reader=result["reader"]) + text + "\n", encoding="utf-8")
        path = str(out.relative_to(project))
    add_reader_minutes(name, at, minutes, review_at=stamp(at), review_log_sha=log_sha, review_log_lines=log_lines)
    ledger_add(event="review", tick=tick, project=name, exit=result["exit"],
               reason=result["reason"] or result["failed"], minutes=round(minutes, 1), items=len(items), path=path,
               reader=result["reader"])
    say(f"review in {name} ended: exit {result['exit']} {result['reason'] or result['failed']} "
        f"({minutes:g} min, {len(items)} items)")
    if path:
        replace_answers(work["research"], project, "reviews", "review", [project / path])
    else:
        work["research"]["triggers"] = [t for t in work["research"]["triggers"] if t["kind"] != "review"]
    return {**result, "minutes": round(minutes, 1), "path": path, "items": len(items)}


def run_directions(config: dict, work: dict, tick: str, tick_dir: Path, should_stop, beat, say) -> dict:
    """Readers with no history say where the research could become interesting (聞き役), before the research agent.

    Every reader of ``directions_readers`` that can be asked is asked the same open question, one
    after the other. Each answer becomes research/directions/DATE-TICK-READER.md; its items
    ([D1] …) go to the research agent of the same tick as ``answer`` triggers. Directions are
    suggestions: the research agent takes them into PLAN.md or says why not.
    """
    name, project = work["project"], Path(work["dir"])
    rs = research_settings(config, name)
    prompt = directions_prompt(config, rs, name, project, tick, research_state(name))
    (tick_dir / f"{name}.directions.prompt.md").write_text(prompt, encoding="utf-8")
    log_sha = file_sha(project / "LOG.md")
    readers, notes = pick_readers(config, rs["directions_readers"], shuffle=False)
    for note in notes:
        say(f"directions in {name}: {note}")
    files: list[Path] = []
    minutes, reason = 0.0, ""
    for reader in readers:
        result = ask_reader(config, reader, "directions", "## 見どころ", name, project, tick, tick_dir, prompt,
                            should_stop, beat, say)
        minutes += float(result["minutes"] or 0)
        if result["stopped"]:
            reason = result["reason"]
            break
        if result["failed"]:
            continue
        at = now()
        text = result["last"].strip()
        out = project / "research" / "directions" / f"{at:%Y-%m-%d}-{tick}-{reader}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(DIRECTIONS_HEAD.format(tick=tick, at=at, reader=reader) + text + "\n", encoding="utf-8")
        files.append(out)
        ledger_add(event="directions", tick=tick, project=name, reader=reader, minutes=result["minutes"],
                   items=sum(1 for line in text.splitlines() if REVIEW_ITEM.match(line)),
                   path=str(out.relative_to(project)))
    at = now()
    if files:
        add_reader_minutes(name, at, minutes, directions_at=stamp(at), directions_log_sha=log_sha,
                           directions_tried_at="")
        replace_answers(work["research"], project, "directions", "directions", files)
    else:
        if not reason:
            ledger_add(event="directions", tick=tick, project=name, reader="", minutes=round(minutes, 1), items=0,
                       path="", reason="no reader answered")
        add_reader_minutes(name, at, minutes, directions_tried_at=stamp(at))
        work["research"]["triggers"] = [t for t in work["research"]["triggers"] if t["kind"] != "directions"]
    say(f"directions in {name} ended: {len(files)} of {len(readers)} readers answered ({minutes:g} min)")
    return {"reason": reason, "minutes": round(minutes, 1), "paths": [str(f.relative_to(project)) for f in files]}


def run_writer(config: dict, work: dict, tick: str, tick_dir: Path, trigger: dict, should_stop, beat, say) -> dict:
    """The writer (書く役): a separate agent in the paper's directory brings its BRIEF.md up to the results.

    It reads the research project and writes only the paper (the sandbox's workspace is the paper;
    hub auto commits what it changed). The research agent reads the new BRIEF.md at its next tick
    (the ``brief`` trigger): what the claim needs comes back to the experiments that way.
    """
    name, project = work["project"], Path(work["dir"])
    rs = research_settings(config, name)
    paper = Path(rs["paper"])
    state = research_state(name)
    at = now()
    if not (paper / "BRIEF.md").is_file():
        ledger_add(event="paper", tick=tick, project=name, exit=1, minutes=0, reason="no BRIEF.md", path=str(paper))
        add_reader_minutes(name, at, 0, paper_tried_at=stamp(at))
        say(f"paper of {name}: {paper} has no BRIEF.md (pops init); skipped")
        return {"exit": 1, "reason": "", "minutes": 0.0, "last": f"{paper} has no BRIEF.md", "commit": "", "stopped": False}
    final = bool(trigger.get("final"))
    prompt = paper_prompt(config, rs, name, project, tick, state, final)
    (tick_dir / f"{name}.paper.prompt.md").write_text(prompt, encoding="utf-8")
    log_sha = file_sha(project / "LOG.md")
    before = git_changes(paper)
    say(f"writer in the paper of {name} ({paper.name})")
    beat(state="agent", project=name, tick=tick)
    try:
        result = run_role(config, "writer", name, paper, tick, tick_dir, prompt, should_stop, beat, say,
                          label=f"{name}.paper", add_dirs=[],
                          effect=lambda: "files in the paper" if git_changes(paper) != before else "")
    except AutoError as exc:   # [roles] writer cannot be used
        say(f"writer in the paper of {name}: {exc}")
        result = {"exit": 2, "reason": "", "minutes": 0.0, "last": f"- {exc}"}
    stopped = result["reason"] in ("pause --now", "stop --now", "signal")
    ok = result["exit"] == 0 and not result["reason"]
    at = now()
    if ok:
        add_reader_minutes(name, at, result["minutes"], paper_at=stamp(at), paper_log_sha=log_sha, paper_tried_at="",
                           **({"paper_final_at": stamp(at)} if final else {}))
    else:
        add_reader_minutes(name, at, result["minutes"], paper_tried_at=stamp(at))
    commit = commit_agent_changes(
        paper, tick, before, push=bool(config["auto"].get("push_after_commit")),
        message=f"[auto] {tick} BRIEF の更新\n\nhub auto の書く役が {name} の結果から書いた。\n")
    ledger_add(event="paper", tick=tick, project=name, exit=result["exit"], reason=result["reason"],
               minutes=result["minutes"], final=final, path=str(paper), commit=commit)
    say(f"writer in the paper of {name} ended: exit {result['exit']} {result['reason']} ({result['minutes']} min)"
        + (f"; {commit}" if commit else ""))
    return {**result, "commit": commit, "stopped": stopped}
