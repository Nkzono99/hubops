"""The research-mode commands: research init/status/extend/close, finish, readers, tell, cancel-own."""
from __future__ import annotations

import getpass
import os
import re
import shutil
import tomllib
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

from ..hubdir import hub_root
from ..projects import member_tool
from ..sections import RESEARCH_NOTE_MARK, note_insert_at, research_note, block as section_block
from .base import ACTIVE, AutoError, CREATOR, HOST, auto_dir, hm, now, parse_time, stamp
from .config import load_config, set_project_table, toml_value
from .members import clean_env, here, list_runs, manifest, member, members, runo
from .ledger import ledger_add
from .claims import claimed_by_other
from .control import running_tick
from .roster import (
    WRITE_ROLES, reader_block, reader_blocks, reader_clear, reader_table, reader_unusable, role_agents)
from .research import (
    RESEARCH_DEFAULTS, parse_day, research_or_note, research_phase, research_settings, research_state,
    research_usage, save_research_state)
from .triggers import research_line
from .agents import run_reader
from .cmd_agent import no_runs_for_obsops


# ---------------------------------------------------------------- research mode: commands

CHARTER_SKELETON = """# charter: {name}

人が書き、hub auto の研究モードの agent は読むだけにする（変えると tick の後に戻され、hub auto が pause する）。
数値で照らす部分（固定値、予算、期間）は hub の `auto/config.toml` の `[research.{name}]` に置く。
「必須」と書いた節は gate か人が守る。それ以外は目安で、agent は理由を LOG に書けば外れてよい。
project の中で、決めた計算資源の枠の中なら、必須でない規則は強くしない。

## 目的

## 問い（目安）

- Q1: …（答えが出たとする判定: 指標、閾値、比べる対照）
- Q2: …

## 固定する条件（必須）

問いを決める物理パラメータの値と単位、simulator、基準 run（人が smoke を通したもの）。
入力の値で照合する固定値（`[research.{name}.fixed]`）は、問いそのものを決める値だけにする。条件を変えた比較が研究の中身なら
置かなくてよく、そのときは「何を対象にし、結論をどの値に直して書くか」をここに書く。

## 動かしてよいもの

固定する条件のほかは agent が決める（格子、箱、境界、時間、粒子数、数値解法、診断、project 内のパッチ）。

## 対照として成り立つ条件（目安）

smoke の合否にする物理条件の初めの案。agent は物理の根拠（独立解、見積もり）があれば直してよく、直した基準と根拠を
LOG に書いてから使う。

## 成果物

LOG、notes、解析 README、いまの答えの表（`research/RESULTS.md`）、週報（`research/weekly/`）、
最終報告（`research/REPORT.md`）。論文は agent が書かない。論文を結び付けたとき（`[research.{name}]` の `paper`）は、
別の agent（書く役）が論文の `BRIEF.md` を結果から書き、研究の agent はそれを読んで計画に反映する。

## agent が決めないこと（必須）

charter と `auto/config.toml` の変更、固定する条件を変えた計算、枠を超える投入、共有の simulator や他の project・論文への変更。

## 終わり方

- 目的に答える絵が描けたら、終わりを申告して（`hub auto finish`）REPORT を書く。絵とは、(a) 閾値の内か外かではなく曲線とその幅で示し、
  (b) なぜそうなるかの機構を基準になる解や見積もりと照らして説明し、(c) 幾何・箱・時刻などの近似に頼る結論を区別したもの。
- 問いの判定を満たしただけでは終えない。判定は進み具合の目安で、満たした後も、PLAN の「面白くなりそうな線」から採った問いが
  残り、枠と期間があれば続ける。残す問いは、残す理由を REPORT に書く。
- 期間が終わった、総額を使った（総額を使い切ったら終わりを申告する）。
- 2 週続けてどの問いにも進展が無い。そのときは自分の投入を hold して人に方針を聞く。
- 最終報告の後、延長するか終えるかは人が決める（`./hub auto research extend`・`close`）。
"""

PLAN_SKELETON = """# 計画（最終更新: まだ無い）

hub auto の研究モードの agent が毎回書き直す（200 行以内）。

## 問いの状態

## 今の仮説

## 点検

## 面白くなりそうな線

## 次の実験

## 今週の配分

## 人の答え待ちの線
"""

INBOX_SKELETON = """# INBOX

人から研究モードの agent への書き込み。1 件を `- ` で始まる 1 行で書く（`./hub auto tell {name} "..."` でも足せる）。
agent は次の tick で読み、対応した行の末尾に「→ 済 T…（対応）」を足す。
"""

def add_research_note(path: Path, name: str) -> bool:
    """Put the research-mode note into the member's ``## runops hub`` section, or bring an older one up to date."""
    agents = path / "AGENTS.md"
    text = agents.read_text(encoding="utf-8") if agents.is_file() else ""
    note = research_note(member_tool(path), hub_root(), name)
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.startswith(RESEARCH_NOTE_MARK)), None)
    if first is not None:
        last = first + 1
        while last < len(lines) and lines[last].startswith("  ") and lines[last].strip():
            last += 1
        if lines[first:last] == note.splitlines():
            return False
        lines[first:last] = note.splitlines()
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True
    at = note_insert_at(lines)  # inside the hub:begin/end marks, or at the end of an older section
    if at is not None:
        lines[at:at] = note.splitlines()
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    else:  # no hub section yet: the whole of it, marks and the hub's copy included
        lines = (lines + [""] if text.strip() else []) + section_block(hub_root(), path, ["research"], name)
        agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def declare_finish(config: dict, name: str, why: str, by: str) -> None:
    rs = research_settings(config, name)
    if rs is None:
        raise AutoError(f"{name} is not in research mode")
    if not why.strip():
        raise AutoError("--why is required")
    state = research_state(name)
    phase = research_phase(rs, state)
    if phase in ("ending", "ended"):
        raise AutoError(f"the research of {name} is already over ({phase}); ./hub auto research status {name}")
    state.update(finish_at=stamp(), finish_why=" ".join(why.split())[:500], finish_by=by)
    save_research_state(name, state)
    ledger_add(event="finish", tick=os.environ.get("HUB_AUTO_TICK", ""), project=name, by=by, why=state["finish_why"])
    print(f"{name}: finish declared; nothing more is submitted, and the final report is written once auto's own "
          f"runs are done (at most {rs['final_wait_days']:g} days). To take it back: "
          f"./hub auto research extend {name} --end {rs['end']}")


def cmd_finish(args) -> int:
    name, _ = here(args.project)
    if not os.environ.get("HUB_AUTO_TICK"):
        raise AutoError(f"hub auto finish is for the research agent inside a tick; people use "
                        f"./hub auto research finish {name} --why ...")
    declare_finish(load_config(), name, args.why, CREATOR)
    return 0


def research_block(text: str, name: str) -> re.Match | None:
    """The ``[research.NAME]`` table of auto/config.toml as text, up to the next table."""
    return re.search(rf"(?m)^\[research\.{re.escape(name)}\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|$))*", text)


def set_research_values(name: str, values: dict) -> None:
    """Rewrite ``key = value`` lines of ``[research.NAME]`` in auto/config.toml, keeping comments and the rest."""
    path = auto_dir() / "config.toml"
    text = path.read_text(encoding="utf-8")
    found = research_block(text, name)
    if found is None:
        raise AutoError(f"auto/config.toml has no [research.{name}] table")
    block = found.group(0)
    for key, value in values.items():
        line = re.compile(rf"(?m)^({re.escape(key)}\s*=\s*)(\"[^\"\n]*\"|[^\s#]+)")
        if line.search(block):
            block = line.sub(lambda m: m.group(1) + toml_value(value), block, count=1)
        else:
            head, rest = block.split("\n", 1)
            block = f"{head}\n{key} = {toml_value(value)}\n{rest}"
    new = text[:found.start()] + block + text[found.end():]
    tomllib.loads(new)  # fail loudly rather than leave a broken file
    path.write_text(new, encoding="utf-8")


def remove_research_note(path: Path) -> bool:
    """Take the research-mode note out of the member's AGENTS.md (the bullet and its continuation lines)."""
    agents = path / "AGENTS.md"
    lines = agents.read_text(encoding="utf-8").splitlines() if agents.is_file() else []
    first = next((i for i, line in enumerate(lines) if line.startswith(RESEARCH_NOTE_MARK)), None)
    if first is None:
        return False
    last = first + 1
    while last < len(lines) and lines[last].startswith("  ") and lines[last].strip():
        last += 1
    del lines[first:last]
    agents.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def cmd_research_extend(args, path: Path) -> int:
    config = load_config()
    rs = research_settings(config, args.name)
    if rs is None:
        raise AutoError(f"{args.name} is not in research mode")
    busy = running_tick()
    if busy:
        raise AutoError(f"{busy}; run ./hub auto pause --wait first (auto/config.toml changes under a research "
                        "agent are put back)")
    end = parse_day(args.end)
    if end is None or args.end != f"{end:%Y-%m-%d}":
        raise AutoError(f"--end {args.end!r} is not a date (YYYY-MM-DD)")
    if end + timedelta(days=1) <= now():
        raise AutoError(f"--end {args.end} is already over")
    values: dict = {"end": args.end}
    for key, given in (("term_core_h", args.term), ("week_core_h", args.week)):
        if given is not None:
            if given <= 0:
                raise AutoError(f"{key} must be above 0")
            values[key] = int(given) if float(given).is_integer() else given
    before = (auto_dir() / "config.toml").read_text(encoding="utf-8")
    set_research_values(args.name, values)
    try:
        new = research_settings(load_config(), args.name)
    except AutoError:
        (auto_dir() / "config.toml").write_text(before, encoding="utf-8")
        raise
    state = research_state(args.name)
    was = research_phase(rs, state)
    for key in ("final_at", "finish_at", "finish_why", "finish_by", "paper_final_at"):
        state.pop(key, None)
    save_research_state(args.name, state)
    moved = ""
    report = path / "research" / "REPORT.md"
    if was == "ended" and report.is_file():
        target = path / "research" / "reports" / f"{rs['end']}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            report.rename(target)
            moved = str(target.relative_to(path))
    ledger_add(event="extend", project=args.name, old_end=rs["end"], **values, phase=was)
    print(f"{args.name}: the term now ends on {new['end']} (it was {rs['end']}, {was}); term {new['term_core_h']:,.0f}, "
          f"week {new['week_core_h']:,.0f} core-h"
          + (f"; the report moved to {moved} (commit it in the project)" if moved else ""))
    print("  if the charter states the term or the limits, edit it now (still paused), then ./hub auto resume")
    return 0


def cmd_research_close(args, path: Path) -> int:
    config = load_config()
    rs = research_settings(config, args.name)
    if rs is None:
        raise AutoError(f"{args.name} is not in research mode")
    busy = running_tick()
    if busy:
        raise AutoError(f"{busy}; run ./hub auto pause --wait first")
    state = research_state(args.name)
    phase = research_phase(rs, state)
    if phase != "ended" and not args.force:
        raise AutoError(f"the research of {args.name} has no final report yet ({phase}); ./hub auto research finish "
                        f"{args.name} --why ... and wait for the report, or close --force")
    table = {k: v for k, v in (config["projects"].get(args.name) or {}).items() if k != "mode"}
    set_project_table(args.name, table)
    cfg = auto_dir() / "config.toml"
    text = cfg.read_text(encoding="utf-8")
    found = research_block(text, args.name)
    if found is not None:
        note = (f"# closed {now():%Y-%m-%d} (./hub auto research close): {args.name} is back in the safety net; "
                "this table is kept as the record of the term\n")
        cfg.write_text(text[:found.start()] + note + text[found.start():], encoding="utf-8")
        tomllib.loads(cfg.read_text(encoding="utf-8"))
    removed = remove_research_note(path)
    ledger_add(event="close", project=args.name, phase=phase, end=rs["end"])
    print(f"{args.name}: research mode is off; hub auto works there as the safety net again"
          + ("; took the research-mode note out of its AGENTS.md" if removed else ""))
    if rs["paper"]:
        print(f"  its paper: {rs['paper']} (the writer no longer updates it)")
    return 0


def cmd_research(args) -> int:
    path = member(args.name)
    if args.action == "finish":
        declare_finish(load_config(), args.name, args.why, f"{getpass.getuser()}@{HOST}")
        return 0
    if args.action == "extend":
        if not args.end:
            raise AutoError("research extend NAME --end YYYY-MM-DD [--term CORE_H] [--week CORE_H]")
        return cmd_research_extend(args, path)
    if args.action == "close":
        return cmd_research_close(args, path)
    if args.action == "init":
        config = load_config()
        rs, _ = research_or_note(config, args.name)
        charter = path / (rs["charter"] if rs else RESEARCH_DEFAULTS["charter"])
        made = []
        for target, body in ((charter, CHARTER_SKELETON), (path / "research" / "PLAN.md", PLAN_SKELETON),
                             (path / "research" / "INBOX.md", INBOX_SKELETON)):
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body.format(name=args.name), encoding="utf-8")
            made.append(str(target.relative_to(path)))
        weekly = path / "research" / "weekly"
        if not weekly.exists():
            weekly.mkdir(parents=True)
            (weekly / ".gitkeep").write_text("", encoding="utf-8")
            made.append("research/weekly/")
        print(f"{args.name}: made {', '.join(made)}" if made else f"{args.name}: research/ is already there; nothing overwritten")
        if add_research_note(path, args.name):
            print(f"added or updated the research-mode note in {path / 'AGENTS.md'} (## runops hub)")
        if rs is None:
            print(f"next: set [projects.{args.name}] mode = \"research\" and a [research.{args.name}] table in "
                  f"{auto_dir() / 'config.toml'}")
        return 0
    config = load_config()
    line = research_line(config, args.name)
    print(line or f"{args.name} is not in research mode")
    state = research_state(args.name)
    if state:
        print("  state: " + ", ".join(f"{k} {hm(state[k])}" for k in ("plan_at", "weekly_at", "review_at",
                                                                     "directions_at", "paper_at", "finish_at",
                                                                     "final_at")
                                      if state.get(k))
              + f"; agent minutes today {float((state.get('minutes') or {}).get(now().date().isoformat(), 0)):g}")
    return 0


def reader_roles(config: dict) -> dict[str, list[str]]:
    """Which roles name each agent: ``{"codex": ["experiment", …], "claude": ["small_body review", …]}``.

    The writing roles come from [roles] (a role that cannot be used is left out here; role_problems says why).
    """
    roles: dict[str, list[str]] = defaultdict(list)
    for role in WRITE_ROLES:
        try:
            for agent in role_agents(config, role):
                roles[agent].append(role)
        except AutoError:
            continue
    for name in sorted(config["projects"]):
        rs, _ = research_or_note(config, name)
        if rs is None:
            continue
        for key, role, on in (("review_readers", "review", rs["review_hours"]),
                              ("directions_readers", "directions", rs["directions_hours"])):
            for reader in dict.fromkeys(rs[key] or ["codex"]) if on else []:
                roles[reader].append(f"{name} {role}")
    return roles


def reader_lines(config: dict, brief: bool = False) -> list[str]:
    """The readers for ./hub auto readers; with BRIEF one line for ./hub auto status (nothing without research)."""
    try:
        table = reader_table(config)
    except AutoError as exc:
        return [f"readers: !! {exc}"]
    roles = reader_roles(config)
    blocks = reader_blocks()
    problems = []
    for role in WRITE_ROLES:
        try:
            role_agents(config, role)
        except AutoError as exc:
            problems.append(f"roles: !! {exc}")
    if brief:
        if problems:
            return problems
        named = [r for r in table if roles.get(r)]
        if not named or (named == ["codex"] and not reader_unusable(table["codex"], blocks.get("codex"))):
            return []
        return ["readers: " + ", ".join(
            f"{r} ({reader_unusable(table[r], blocks.get(r)) or 'ok'})" for r in named)]
    lines = []
    for reader, spec in table.items():
        state = reader_unusable(spec, blocks.get(reader)) or "ok"
        lines.append(f"{reader} [{spec['kind']}] {' '.join(spec['command'] + spec['args'])}: {state}"
                     f"; used by: {', '.join(roles.get(reader, [])) or 'no role'}")
    return lines + problems


def cmd_readers(args) -> int:
    config = load_config()
    table = reader_table(config)
    unknown = [n for n in args.names if n not in table]
    if unknown:
        raise AutoError(f"no reader {', '.join(unknown)} (the readers are {', '.join(table)})")
    if args.check:
        import tempfile
        for reader in args.names or list(table):
            spec = table[reader]
            if shutil.which(spec["command"][0]) is None:
                continue  # the line below says it is not installed
            with tempfile.TemporaryDirectory(prefix="hub-auto-reader-") as tmp:
                work = Path(tmp)
                print(f"asking {reader} ...", flush=True)
                result = run_reader(config, reader, {**spec, "timeout_min": min(float(spec["timeout_min"]), 5)},
                                    "readers-check", work, "check", work,
                                    "Reply with the two letters OK and nothing else.\n",
                                    lambda: "", lambda **_: None, label=f"check.{reader}")
            if result["exit"] == 0 and "OK" in result["last"]:
                reader_clear(reader)
            else:
                why = ("no answer in 5 min" if result["reason"] == "timeout" else
                       f"exit {result['exit']}: {' '.join((result['error'] or result['last']).split())[-200:]}")
                reader_block(config, reader, why)
    for line in reader_lines(config):
        print(line)
    return 0


def cmd_tell(args) -> int:
    path = member(args.name)
    inbox = path / "research" / "INBOX.md"
    if not inbox.exists():
        inbox.parent.mkdir(parents=True, exist_ok=True)
        inbox.write_text(INBOX_SKELETON.format(name=args.name), encoding="utf-8")
    text = " ".join(args.text.split())
    with open(inbox, "a", encoding="utf-8") as handle:
        handle.write(f"- {now():%Y-%m-%d %H:%M} {text}\n")
    ledger_add(event="tell", project=args.name, text=text[:500])
    print(f"wrote to {inbox}; the next tick in {args.name} reads it")
    return 0


def cmd_cancel_own(args) -> int:
    name, path = here(args.project)
    no_runs_for_obsops(name, path, "obso has no cancel, and an analysis job ends within the analysis-job limits")
    config = load_config()
    rs = research_settings(config, name)
    if rs is None:
        raise AutoError(f"cancel-own is for research-mode projects; {name} is not one")
    if not args.why.strip():
        raise AutoError("--why is required")
    tick = os.environ.get("HUB_AUTO_TICK", "")
    by_id = {r["id"]: r for r in list_runs(path)}
    problems = []
    for rid in args.runs:
        run = by_id.get(rid)
        if run is None:
            problems.append(f"{rid}: no such run in {name}")
            continue
        if manifest(path, run.get("run_dir", "")).get("origin", {}).get("created_by") != CREATOR:
            problems.append(f"{rid} was not created by hub auto; cancel-own stops only auto's own runs")
        if run.get("status") not in ACTIVE:
            problems.append(f"{rid} is {run.get('status')}; only waiting or running runs are cancelled")
        other = claimed_by_other(name, rid, tick)
        if other:
            problems.append(f"{rid} is {other}")
    if problems:
        print("refused, nothing cancelled:\n  - " + "\n  - ".join(problems))
        return 3
    failed = 0
    for rid in args.runs:
        why = f"hub auto (research): {args.why}"
        res = runo(path, "cancel", rid, "--why", why, "-y", env=clean_env())
        ledger_add(event="cancel", own=True, tick=tick, project=name, run=rid, why=args.why, ok=res.returncode == 0)
        failed += res.returncode != 0
        print(f"  {'cancelled' if res.returncode == 0 else '!! runo cancel failed for'} {rid}"
              + ("" if res.returncode == 0 else f": {res.stderr.strip()[-200:]}"))
    return 1 if failed else 0


def research_usage_lines(config: dict, since: datetime, events: list[dict]) -> list[str]:
    """The research section of ./hub auto usage: what each research project spent and did."""
    lines = []
    for name in sorted(config["projects"]):
        try:
            rs = research_settings(config, name)
        except AutoError as exc:
            lines.append(f"  {name}: !! {exc}")
            continue
        if rs is None:
            continue
        spent = research_usage(config, rs)
        mine = [e for e in events if e.get("project") == name]
        cancels = sum(1 for e in mine if e.get("event") == "cancel" and e.get("own"))
        tells = sum(1 for e in mine if e.get("event") == "tell")
        asked = sum(1 for e in mine if e.get("event") == "defer")
        guarded = sum(1 for e in mine if e.get("event") == "protected")
        agents = [e for e in mine if e.get("event") == "agent"]
        heads = 0
        failed_runs = 0
        if name in members():
            path = member(name)
            try:
                heads = len(re.findall(r"(?m)^## .*\[research\]", (path / "LOG.md").read_text(encoding="utf-8")))
            except OSError:
                heads = 0
            try:
                failed_runs = sum(1 for r in list_runs(path) if r.get("status") == "failed"
                                  and (parse_time(r.get("created_at", "")) or since) >= rs["start_at"])
            except AutoError:
                failed_runs = 0
        kinds = ", ".join(f"{k} {n} ({spent['kind_core_h'][k]:,.0f})" for k, n in sorted(spent["kinds"].items())) or "none"
        lines += [
            f"  {name} (autonomy {rs['autonomy']:g}, {rs['start']} – {rs['end']}): term {spent['term_all']:,.0f}/"
            f"{rs['term_core_h']:,.0f} core-h, autonomous {spent['term_auto']:,.0f}/"
            f"{rs['autonomy'] * rs['term_core_h']:,.0f}; submitted in the term: {kinds}",
            f"    agents {len(agents)} ({sum(float(e.get('minutes') or 0) for e in agents):.0f} min) in these days; "
            f"own cancels {cancels}, failed runs in the term {failed_runs}, [research] LOG headings {heads}, "
            f"questions {asked}, lines from the person {tells}, protected-file changes {guarded}",
        ]
    return lines
