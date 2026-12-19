"""The prompts of the agents (tick, research, review, directions, writer) from templates/auto_*.md."""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from string import Template

from ..hubdir import TEMPLATES, hub_root
from .base import AutoError, CREATOR, hm, now, parse_time
from .config import project_settings, site_settings
from .members import list_runs, manifest, tool_of
from .ledger import budget_text
from .research import brief_message, research_budget_text, research_phase, research_settings, research_state
from .triggers import DONE, latest_directions, latest_review


def submit_words(config: dict) -> dict:
    """The prompts' words for the site's submit tools: the one an agent must not send a simulation with
    (``submit_tool``), all of them (``submit_tools``), and how it sends an analysis job (``analysis_submit``)."""
    site = site_settings(config)
    tools = site["submit_tools"] or ["sbatch"]
    words = {"submit_tool": tools[0], "submit_tools": "・".join(tools), "analysis_submit": f"`{tools[0]}`"}
    if site["scheduler"] == "pbs":
        groups = " か ".join(site["groups"]) or "（[site] groups に無いので投入できない）"
        words["analysis_submit"] = (
            "`qsub SCRIPT`（script の `#PBS` の行に `-q QUEUE`、`-l select=N:nsockets=S[:mpiprocs=M][:ompthreads=T]`、"
            f"`-l walltime=H:MM:SS`、`-W group_list={groups}` を 1 行に 1 つずつ書き、qsub には option を付けない。"
            "`-N`・`-j`・`-o`・`-e` も書ける。ほかの `#PBS` の行と GPU は拒否される"
            + ("。投入は hub auto が sandbox の外で行うので、答えまで数秒待つ）" if site["relay_submits"] else "）"))
    return words


def analysis_limit(config: dict) -> str:
    limits = config["analysis"]
    site = site_settings(config)
    per_socket = (f"（PBS は nodes × nsockets × {site['cores_per_socket']} コアで数える）"
                  if site["scheduler"] == "pbs" else "")
    return f"{'/'.join(limits['partitions'])}、{limits['max_cores']} コア以内{per_socket}、{limits['max_hours']:g} 時間以内"


def build_prompt(config: dict, work: dict, tick: str) -> str:
    settings = project_settings(config, work["project"]) or {}
    accepted = "\n".join(
        f"- #{p['id']}（{p.get('kind')}、見積もり {float(p.get('core_h') or 0):,.0f} core-h）{p.get('title')}: {p.get('why')}"
        for p in work["proposals"]
    ) or "なし"
    off = "この project では無効。必要なら提案に回す"
    hold = work.get("submit_hold", "")
    if hold:
        off = f"投入は hold 中（{hold}）。解析と記録は進め、継続・派生・分岐は作らない。hold の理由に反しない提案と質問はよい"
    mapping = {
        "project": work["project"], "project_dir": work["dir"], "tick": tick,
        "today": now().strftime("%Y-%m-%d"), "hub_auto": f"{hub_root()}/hub auto",
        "analysis_limit": analysis_limit(config), **submit_words(config),
        "continue_state": "この project では有効" if settings.get("continue") and not hold else off,
        "derive_state": "この project では有効" if settings.get("derive") and not hold else off,
        "branch_state": "この project では有効" if settings.get("branch") and not hold else off,
        "hold_state": hold or "なし",
        "derived_per_run": f"{config['budget']['derived_per_run']:,}",
        "window_days": f"{config['budget']['window_days']:g}", "budget": budget_text(config, work["project"]),
        "accepted": accepted, "quiet_hours": f"{config['auto']['quiet_hours']:g}",
        "worklist": json.dumps(work["runs"], ensure_ascii=False, indent=1),
    }
    if work.get("research") is not None:
        rs = research_settings(config, work["project"])
        mapping.update(research_mapping(config, rs, work, tick))
        tool = tool_of(Path(work["dir"]))
        mapping.update({k: v.replace("$tick", tick) for k, v in TOOL_WORDS[tool].items()})
        text = tool_blocks((TEMPLATES / "auto_research.md").read_text(encoding="utf-8"), tool)
        return Template(text).safe_substitute(mapping)
    return Template((TEMPLATES / "auto_tick.md").read_text(encoding="utf-8")).safe_substitute(mapping)


TOOL_BLOCK = re.compile(r"(?ms)^<!-- tool:(\w+) -->\n(.*?)^<!-- /tool -->\n")

# The research template's words that differ between a runops project and an obsops one (analysis jobs only).
TOOL_WORDS = {
    "runo": {
        "tool_name": "runops", "context_cmd": "runo context",
        "run_writes": "`runo new` で作る run、自分の run と仕事の一覧の run への `runo note RUN \"...\" --by hub-auto`",
        "stop_own": "`cancel-own` で止めるか、",
    },
    "obso": {
        "tool_name": "obsops", "context_cmd": "obso context",
        "run_writes": "`obso run`・`obso rerun` で作る run（`--why` は `[research $tick]` で始める。hub auto はこの頭で自分の run と"
                      "人の run を見分ける）、自分の run と仕事の一覧の run への `obso note RUN \"...\" --by hub-auto`",
        "stop_own": "",
    },
}


def tool_blocks(text: str, tool: str) -> str:
    """Keep the ``<!-- tool:TOOL -->`` … ``<!-- /tool -->`` blocks of TOOL (without the markers), drop the others."""
    return TOOL_BLOCK.sub(lambda m: m.group(2) if m.group(1) == tool else "", text)


TRIGGER_WORDS = {
    "completed": "completed（記録の無い run の完了・失敗。自分の run も人の run も解析する）",
    "early": "early（起動後に進捗が動かない run。2 節）",
    "plan": "plan（次の実験を計画して投入する。3 節）",
    "weekly": "weekly（週の振り返り。7 節）",
    "inbox": "inbox（人の書き込み。5 節）",
    "people": "people（人が run か LOG の記録を足した。下の「人が足した run と記録」と 5 節）",
    "answer": "answer（別の agent の点検・見どころに答える。6 節）",
    "final": "final（期間が終わった、または終わりを申告した。8 節の最終報告だけを書く）",
    "brief": "brief（結び付いた論文の BRIEF が変わった。9 節）",
}


def people_text(work: dict) -> str:
    """People's runs and LOG entries for the research prompt: what is new, then their runs that still wait or run."""
    people = work["research"].get("people") or {}
    woke = any(t["kind"] == "people" for t in work["research"]["triggers"])
    lines, shown = [], set()
    for run in (people.get("new_runs") or [])[:15] if woke else []:
        shown.add(run["id"])
        lines.append(f"- 新しい run {run['id']}（{run['status']}、{run['label']}、作成 {hm(run['created_at'])}、"
                     f"{run['created_by'] or '?'}）: {run['why'][:200] or 'why なし'}")
    for heading in (people.get("headings") or [])[:15] if woke else []:
        lines.append(f"- 新しい記録 LOG.md {heading['line']} 行目: {heading['text']}")
    waiting = [r for r in people.get("runs") or [] if r["id"] not in shown and r["status"] not in DONE]
    for run in waiting[:15]:
        lines.append(f"- 人の run {run['id']}（{run['status']}、{run['label']}）: {run['why'][:200] or 'why なし'}")
    return "\n".join(lines) or "- なし"


def research_mapping(config: dict, rs: dict, work: dict, tick: str) -> dict:
    """The research template's fields: why the agent woke, the research budget and the charter's numbers."""
    lines = []
    for trigger in work["research"]["triggers"]:
        lines.append(f"- {TRIGGER_WORDS.get(trigger['kind'], trigger['kind'])}: {trigger.get('why', '')}")
        if trigger["kind"] == "early":
            lines += [f"  - {r['id']}（{r['label']}、job {r['job_id']}、開始 {hm(r['started_at'])}、進捗 "
                      f"{json.dumps(r['progress'], ensure_ascii=False) if r['progress'] else 'なし'}）" for r in trigger["runs"]]
        if trigger["kind"] == "inbox":
            lines += [f"  - {line[2:]}" for line in trigger.get("lines", [])]
        if trigger["kind"] == "answer":
            what = "見どころ" if "/directions/" in trigger["path"] else "点検"
            lines.append(f"  - {what}の file: `{trigger['path']}`。答えていない項目の書き出し:")
            lines += [f"    - {line[2:][:160]}" for line in trigger.get("lines", [])]
        if trigger["kind"] == "final" and trigger.get("active"):
            lines.append(f"  - まだ待機・実行中の自分の run: {', '.join(trigger['active'])}")
    state = research_state(rs["name"])
    phase = research_phase(rs, state)
    days_left = max((rs["end_at"] - now()).total_seconds() / 86400, 0.0)
    phase_note = {
        "wrapup": f"収束（期間の終わりまで {days_left:.1f} 日）。新しい問いと新しい線は開かない。結論の幅を確かめる計算と、保存済みの出力の"
                  "解析を先にする。walltime が期間の終わりを越える run は gate が通さない。`research/RESULTS.md` を最終の形に近づける",
        "ending": "終わり（期間が終わった、または終わりを申告した）。投入はできない。残った自分の run の解析と記録だけをし、"
                  "final が来たら最終報告を書く",
        "ended": "最終報告の後。人が延長するか終えるかを決めるまで、遅れて終わった run の解析と INBOX への応答だけをする",
    }.get(phase, f"進行中（期間の終わりまで {days_left:.1f} 日。最後の {rs['wrapup_days']:g} 日は収束にあて、新しい線を開かない）")
    brief = Path(rs["paper"]) / "BRIEF.md" if rs["paper"] else None
    claim = brief_message(brief) if brief else ""
    paper_note = "なし（この研究に論文は結び付いていない）"
    if brief:
        paper_note = (f"`{rs['paper']}`（読むだけ。書くのは別の agent「書く役」）。"
                      + (f"いまの主張: 「{claim[:300]}」。`{brief}` の「主要な発見」「載せないもの」「これから要る計算」を、"
                         "次の一手を決める前に読む（9 節）" if claim else "BRIEF はまだ書かれていない"))
    fixed = "\n".join(f"  - `{k}` = {v!r}" for k, v in rs["fixed"].items()) or "  - なし"
    numbers = "\n".join([
        f"- 基準 run: {rs['base_run'] or '未設定（smoke だけ投入できる）'}",
        "- 固定する値:", fixed,
        "- 固定する値のほかの key は、どれも変えてよい",
    ])
    week = now()
    return {
        "charter": rs["charter"], "base_run": rs["base_run"] or "（未設定）", "triggers": "\n".join(lines) or "- なし",
        "research_budget": research_budget_text(config, rs, tick), "charter_numbers": numbers,
        "smoke_core_h": f"{rs['smoke_core_h']:g}", "weekly_path": f"research/weekly/{week:%G-W%V}.md",
        "phase_note": phase_note, "paper_note": paper_note, "people": people_text(work),
    }


REVIEW_HEAD = """# 点検 {tick}（{at:%Y-%m-%d %H:%M}、{reader}）

hub auto が研究の agent とは別に起こした点検者（{reader}。読み取りだけ、前の経緯を持たない）が、charter・PLAN・LOG・run の一覧を
外から読んで挙げた点。合否ではない。研究の agent は各項目の末尾に「→ 済 T…（採る: … / 採らない: …）」を足して答える。

"""

DIRECTIONS_HEAD = """# 見どころ {tick}（{at:%Y-%m-%d %H:%M}、{reader}）

hub auto が研究の agent とは別に起こした聞き役（{reader}。読み取りだけ、前の経緯を持たない）が、ここまでの結果を外から読み、
この先どこへ進むと面白い成果になるかを挙げたもの。指示ではない。研究の agent は各項目の末尾に
「→ 済 T…（採る: … / 採らない: …）」を足して答える。同じ回のほかの聞き役の file は同じ directory にある。

"""


def review_runs_table(project: Path, runs: list[dict], base: str, limit: int = 60,
                      start: datetime | None = None) -> str:
    """hub-auto's runs, people's runs made since START and the base run, newest first as runo lists them."""
    rows = ["| run | 作成 | 状態 | run_dir | 資源（p×c、walltime） | 親 | why（先頭） |", "|---|---|---|---|---|---|---|"]
    for run in runs:
        data = manifest(project, run.get("run_dir", ""))
        own = data.get("origin", {}).get("created_by") == CREATOR
        made = parse_time(run.get("created_at") or data.get("run", {}).get("created_at", ""))
        people = start is not None and made is not None and made >= start
        if not own and run.get("id") != base and not people:
            continue
        who = "auto" if own else "基準" if run.get("id") == base else "人"
        res = run.get("resources") or {}
        size = (f"{res.get('processes', '?')}×{res.get('cores', '?')}、{res.get('walltime') or run.get('walltime', '')}"
                if "topic" not in run else f"解析 {run.get('scope', '')}")  # an obsops run: an analysis job
        why = " ".join(str(data.get("run", {}).get("why", "") or "").split()).replace("|", "/")
        rows.append(f"| {run.get('id')} | {who} | {run.get('status', '')} | {run.get('run_dir', '')} | {size} | "
                    f"{run.get('parent_run') or '-'} | {why[:200]}{'…' if len(why) > 200 else ''} |")
        if len(rows) - 2 >= limit:
            break
    return "\n".join(rows) if len(rows) > 2 else "（まだ無い）"


def review_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict) -> str:
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    last = latest_review(project)
    lines = int(state.get("review_log_lines") or 0)
    try:
        runs = list_runs(project)
    except AutoError:
        runs = []
    mapping = {
        "project": name, "project_dir": str(project), "tick": tick, "today": now().strftime("%Y-%m-%d"),
        "charter": rs["charter"],
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else "（まだ無い）",
        "last_review": f"`{last.relative_to(project)}`" if last else "（初回なので無い）",
        "log_since": (f"前回の点検（{hm(state.get('review_at'))}）の後に足されたのは {lines + 1} 行目から。そこを中心に、"
                      "結論が前の見出しに頼っていれば前も読む。" if last and lines else "初回なので全体の見出しを読む。"),
        "research_budget": research_budget_text(config, rs),
        "runs_table": review_runs_table(project, runs, rs["base_run"], start=rs["start_at"]),
    }
    return Template((TEMPLATES / "auto_review.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def directions_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict) -> str:
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    last = latest_directions(project)
    try:
        runs = list_runs(project)
    except AutoError:
        runs = []
    mapping = {
        "project": name, "project_dir": str(project), "tick": tick, "today": now().strftime("%Y-%m-%d"),
        "charter": rs["charter"],
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else "（まだ無い）",
        "last_directions": ("、".join(f"`{p.relative_to(project)}`" for p in last)
                            + f"（{hm(state.get('directions_at'))}）" if last else "（初回なので無い）"),
        "research_budget": research_budget_text(config, rs),
        "runs_table": review_runs_table(project, runs, rs["base_run"], start=rs["start_at"]),
    }
    return Template((TEMPLATES / "auto_directions.md").read_text(encoding="utf-8")).safe_substitute(mapping)


def paper_prompt(config: dict, rs: dict, name: str, project: Path, tick: str, state: dict, final: bool) -> str:
    paper = Path(rs["paper"])
    weekly = sorted((project / "research" / "weekly").glob("*.md"))
    claim = brief_message(paper / "BRIEF.md")
    if final:
        turn = ("最終。研究の期間が終わり、実験の agent が `research/REPORT.md` を書いた。それも読み、BRIEF を期間の終わりの状態にする"
                "（発見の状態、載せないもの、「これから要る計算」は投稿前に要る確認だけを残す）")
    elif claim:
        turn = (f"更新。前に書いたのは {hm(state.get('paper_at')) if state.get('paper_at') else '対話の session か人'}。"
                "それより後の結果で BRIEF を直す")
    else:
        turn = "初回。BRIEF はまだ雛形なので、いま手元にある結果から初めて書く"
    mapping = {
        "project": name, "project_dir": str(project), "paper_dir": str(paper), "tick": tick,
        "today": now().strftime("%Y-%m-%d"), "charter": rs["charter"], "turn": turn,
        "weekly_latest": f"`{weekly[-1].relative_to(project)}`" if weekly else "（まだ無い）",
        "research_budget": research_budget_text(config, rs),
        "phase": research_phase(rs, state),
    }
    return Template((TEMPLATES / "auto_paper.md").read_text(encoding="utf-8")).safe_substitute(mapping)
