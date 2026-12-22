#!/usr/bin/env python3
"""What the projects have found, one record per answer, for agents to query instead of reading LOG.md.

A record is written when the answer to a question appears, changes, is confirmed by later runs or is
withdrawn: one file of one JSON line, ``<project>/findings/YYYY-MM/ID.json`` (a paper's own results go to
``papers/NAME``). Records are never rewritten. A new one names those it ``supersedes``, so the answers in
force are the ones nothing supersedes or withdraws, and progress since a date is the questions whose answers
differ. ``LOG.md`` keeps why something was decided, what was not adopted and what failed.

    findings.py [list] [TARGET...] [--question Q] [--paper P] [--find WORD...] [--since DATE] [--all] [--json]
                [--max-bytes N]
                         the answers in force, one line each; --since: the questions that moved, before and after
    findings.py show ID...            the whole record, what replaced it, and why it may be out of date
    findings.py questions [TARGET...] the questions, how many answers each has, and those without one
    findings.py add [TARGET] [--file F]       a finding (or a question: no claim) as JSON on stdin
    findings.py confirm ID [--runs R...] --note TEXT    later runs or a changed source leave the answer as it is
    findings.py withdraw ID --note TEXT       the answer no longer holds and nothing replaces it
    findings.py check [TARGET...]     broken records, lost paths, answers to look at again, runs in no record
    findings.py schema                what add takes

TARGET is a project's NAME or papers/NAME; without it, the project of the current directory (add) or all.
What the list prints is bounded (``--max-bytes``) and says what it left out. An answer is marked

    newer-run:N      N runs beside its own (the same run group and script) completed after it and are in no later record
    source-changed   a source file differs from what it was when the record was written (a note that only grew does not)
    source-missing   a source file is gone
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import secrets
import sys
import tomllib
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cached_property, lru_cache
from pathlib import Path

from . import texts
from .hubdir import hub_root
from .projects import member_paths, paper_paths
from .status import run_ids_in

STORE = "findings"
MAX_BYTES = 6000          # what one list prints unless told otherwise (about 30 answers)
CLAIM_CHARS = 300
CLOCK_SLACK = 5.0           # seconds a file server's clock may be behind; a source older than the record is not hashed again
KINDS = ("question", "finding", "confirm", "withdraw")
REPLACES = {"finding": "supersedes", "withdraw": "of"}   # where a kind names the findings it takes out of force
RUN_TOPS = ("runs", "results")     # where runops and obsops projects keep their runs
RUN_DIR_RE = re.compile(r"^(R\d{8}-\d{4})(?:--.*)?$")
RUN_ID_RE = re.compile(r"^R\d{8}-\d{4}$")
ID_RE = re.compile(r"^F\d{8}-[a-z2-7]{4}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,59}$")
ID_LETTERS = "abcdefghijklmnopqrstuvwxyz234567"
# Words that point outside the record: it is read alone, so the condition itself has to be there.
OUTSIDE_RE = re.compile(r"前回|前の版|今回|上記|(?<![一-龥])上の(?:条件|表|図|結果|値)|同上|この条件|その条件|同じ条件|先ほど|前述|下記")
GIVEN = ("question", "text", "claim", "limits", "numbers", "runs", "sources", "figures", "papers", "supersedes", "keeps")
NUMBER_KEYS = ("name", "value", "unit", "at", "err", "ci")
REWRITTEN = ("research/RESULTS.md", "research/PLAN.md")     # hub auto's agents write these anew every tick


class FindingError(Exception):
    """A problem to report to the agent that called, with what to do about it."""


# ---------------------------------------------------------------- the stores

@dataclass
class Store:
    """The records of one project or paper."""
    name: str                       # NAME, or papers/NAME
    top: Path                       # its real directory
    records: list[dict] = field(default_factory=list)     # oldest first
    broken: list[str] = field(default_factory=list)       # files that are not records

    @cached_property
    def by_id(self) -> dict[str, dict]:
        return {r["id"]: r for r in self.records}

    @cached_property
    def run_dirs(self) -> dict[str, Path]:
        """Every run directory below runs/ or results/ by run id (archived ones too)."""
        found: dict[str, Path] = {}
        stack = [self.top / top for top in RUN_TOPS]
        while stack:
            try:
                entries = list(os.scandir(stack.pop()))
            except OSError:
                continue
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                run = RUN_DIR_RE.match(entry.name)
                if run:
                    found.setdefault(run.group(1), Path(entry.path))
                elif entry.name not in ("_analysis", "__pycache__") and not entry.name.startswith("."):
                    stack.append(Path(entry.path))
        return found

    @cached_property
    def groups(self) -> dict[Path, list[str]]:
        found: dict[Path, list[str]] = defaultdict(list)
        for run, path in self.run_dirs.items():
            found[path.parent].append(run)
        return found

    def replaced(self, before: str = "") -> dict[str, dict]:
        """The records superseded or withdrawn (by records older than BEFORE), each with the one that did it."""
        gone: dict[str, dict] = {}
        for r in self.records:
            if before and r["at"] >= before:
                continue
            for old in r.get(REPLACES.get(r["kind"], ""), []):
                gone.setdefault(old, r)
        return gone

    def in_force(self, before: str = "") -> list[dict]:
        """The findings nothing had superseded or withdrawn (before BEFORE), newest first."""
        gone = self.replaced(before)
        return [r for r in reversed(self.records)
                if r["kind"] == "finding" and r["id"] not in gone and not (before and r["at"] >= before)]

    def question_texts(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for r in self.records:
            if r["kind"] == "question":
                found[r["question"]] = r["text"]
            else:
                found.setdefault(r["question"], "")
        return found


def targets(shelved: bool = False) -> dict[str, Path]:
    """NAME or papers/NAME of every project and paper, with its real directory."""
    hub = hub_root()
    found = {path.name: path.resolve() for path in member_paths(hub, shelved)}
    found.update({f"papers/{path.name}": path.resolve() for path in paper_paths(hub, shelved)})
    return found


def record_problem(data: object, stem: str) -> str:
    """Why DATA is not a record, or an empty string."""
    if not isinstance(data, dict):
        return "not a JSON object"
    if data.get("id") != stem:
        return f"id {data.get('id')!r} is not the file's name"
    if data.get("kind") not in KINDS:
        return f"unknown kind {data.get('kind')!r}"
    needs = {"question": ("text",), "finding": ("claim",), "confirm": ("of",), "withdraw": ("of",)}[data["kind"]]
    lacking = [k for k in ("at", "question", *needs) if not data.get(k)]
    return f"no {', '.join(lacking)}" if lacking else ""


def load(name: str, top: Path) -> Store:
    store = Store(name, top)
    for path in (top / STORE).glob("*/F*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            store.broken.append(f"{path}: {exc}")
            continue
        problem = record_problem(data, path.stem)
        if problem:
            store.broken.append(f"{path}: {problem}")
        else:
            store.records.append(data)
    store.records.sort(key=lambda r: (r["at"], r["kind"] != "question", r["id"]))
    return store


def stores(names: list[str]) -> list[Store]:
    """The stores of NAMES (set aside ones too when named), or of everything in use."""
    if not names:
        return [load(name, top) for name, top in targets().items() if (top / STORE).is_dir()]
    known = targets(shelved=True)
    unknown = [n for n in names if n not in known]
    if unknown:
        raise FindingError(f"no project or paper {', '.join(unknown)}; there are: {', '.join(known)}")
    return [load(name, known[name]) for name in dict.fromkeys(names)]


def here() -> str:
    """The target of the agent that calls: hub auto's project, else the one the current directory is in."""
    given = os.environ.get("HUB_AUTO_PROJECT", "")
    if given:
        return given
    cwd = Path(os.environ.get("HUB_CALLER_DIR") or Path.cwd()).resolve()
    for name, top in targets(shelved=True).items():
        if cwd == top or top in cwd.parents:
            return name
    raise FindingError("name the project: ./hub findings add NAME (or papers/NAME)")


# ---------------------------------------------------------------- is an answer still good

def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


@lru_cache(maxsize=None)
def earlier_digests(path: Path, _mtime: int, _size: int) -> frozenset[str]:
    """The hash of the file as it was after each of its lines, with and without the line's end."""
    running, found = hashlib.sha256(), set()
    for part in path.read_bytes().splitlines(keepends=True):
        text = part.rstrip(b"\r\n")
        for piece in (text, part[len(text):]):
            running.update(piece)
            found.add(running.copy().hexdigest()[:12])
    return frozenset(found)


def same_source(path: Path, sha: str) -> bool:
    """The file is as it was at SHA. Notes (.md) grow at the end; one that only grew still says what was cited."""
    if path.suffix != ".md":
        return digest(path) == sha
    now = path.stat()
    return sha in earlier_digests(path, now.st_mtime_ns, now.st_size)


def locate(store: Store, text: str) -> Path:
    path = Path(text)
    return path if path.is_absolute() else store.top / path


def last_look(store: Store, finding: dict) -> tuple[str, dict[str, dict]]:
    """When FINDING was written or last confirmed, and its sources (path, sha) as they were then."""
    at = finding["at"]
    known = {s["path"]: s for s in finding.get("sources", [])}
    for r in store.records:
        if r["kind"] == "confirm" and finding["id"] in r["of"]:
            at = max(at, r["at"])
            known.update({s["path"]: s for s in r.get("sources", [])})
    return at, known


def newer_runs(store: Store, finding: dict) -> list[str]:
    """Runs in the run groups of FINDING's runs that completed after it and that no later record names.

    Trials (scratch, obsops's quick scope) do not count, nor do runs of another script (an obsops topic
    keeps the runs of all its scripts in one directory).
    """
    at, _ = last_look(store, finding)
    since = datetime.fromisoformat(at).astimezone()
    named = {run for r in store.records if r["at"] >= finding["at"] for run in r.get("runs", [])}
    cited = [store.run_dirs[run] for run in finding.get("runs", []) if run in store.run_dirs]
    groups = {path.parent for path in cited}
    scripts: set[str] = set()
    found = []
    for group in groups:
        for run in store.groups[group]:
            if run in named:
                continue
            manifest = store.run_dirs[run] / "manifest.toml"
            try:
                if manifest.stat().st_mtime < since.timestamp():
                    continue      # not touched since, so it did not finish since
            except OSError:
                continue
            scripts = scripts or {run_facts(path)[1] for path in cited}
            ended, script = run_facts(store.run_dirs[run])
            if ended and datetime.fromisoformat(ended).astimezone() > since and script in scripts:
                found.append(run)
    return sorted(found)


def run_facts(run: Path) -> tuple[str, str]:
    """When the run completed (empty for a trial, or one that did not), and the script an obsops run ran."""
    try:
        data = tomllib.loads((run / "manifest.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return "", ""
    facts = data.get("run", {})
    script = str(data.get("command", {}).get("script", ""))
    if facts.get("status") != "completed" or facts.get("scratch") or facts.get("scope") == "quick":
        return "", script
    attempts = data.get("job", {}).get("attempts") or [{}]
    return attempts[-1].get("finished_at", ""), script


def doubts(store: Store, finding: dict) -> dict[str, list[str]]:
    """Why FINDING may be out of date: newer-run, source-changed, source-missing, each with the runs or paths."""
    found: dict[str, list[str]] = {}
    runs = newer_runs(store, finding)
    if runs:
        found["newer-run"] = runs
    at, known = last_look(store, finding)
    looked = datetime.fromisoformat(at).timestamp() - CLOCK_SLACK
    for text, source in known.items():
        path = locate(store, text)
        try:
            untouched = path.stat().st_mtime < looked
        except OSError:
            found.setdefault("source-missing", []).append(text)
            continue
        if source.get("sha") and not untouched and path.is_file() and not same_source(path, source["sha"]):
            found.setdefault("source-changed", []).append(text)
    return found


def mark(found: dict[str, list[str]]) -> str:
    return "".join(f" !{k}:{len(v)}" if k == "newer-run" else f" !{k}" for k, v in found.items())


# ---------------------------------------------------------------- reading

def folded(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def matches(record: dict, args) -> bool:
    if args.question and record["question"] != args.question:
        return False
    if args.paper and args.paper.removeprefix("papers/") not in record.get("papers", []):
        return False
    if args.find:
        text = folded(json.dumps(record, ensure_ascii=False))
        return all(folded(word) in text for word in args.find)
    return True


def line(store: Store, r: dict, note: str = "") -> str:
    return f"  {r['id']} {r['question']} | {r['claim']}{note}{mark(doubts(store, r))}"


def moved(store: Store, since: str, args) -> list[tuple[str, str]]:
    """``(newest record's time, lines)`` of each question whose answers changed since SINCE: before and after."""
    before, now = defaultdict(list), defaultdict(list)
    for r in store.in_force(since):
        before[r["question"]].append(r)
    for r in store.in_force():
        now[r["question"]].append(r)
    changed: dict[str, list[dict]] = defaultdict(list)
    for r in store.records:
        if r["at"] >= since and r["kind"] in ("finding", "withdraw"):
            changed[r["question"]].append(r)
    asked = store.question_texts()
    items = []
    for question, records in changed.items():
        if not any(matches(r, args) for r in (*records, *now[question])):
            continue
        ids_before = {r["id"] for r in before[question]}
        lines = [f"  {question}: {asked.get(question) or '(no question text)'}"]
        still = {r["id"] for r in now[question]}
        lines += [f"    was {r['id']} {r['claim']}" for r in before[question] if r["id"] not in still]
        lines += [f"    now {r['id']} {r['claim']}{mark(doubts(store, r))}" for r in now[question] if r["id"] not in ids_before]
        lines += [f"    withdrawn {', '.join(r['of'])}: {r['note']}" for r in records if r["kind"] == "withdraw"]
        items.append((records[-1]["at"], "\n".join(lines)))
    return sorted(items, reverse=True)


def bounded(found: list[tuple[str, int, object]], limit: int, narrower: str) -> str:
    """Each store's items (made by calling its third part with an index) up to LIMIT bytes in all, by store.

    The stores take turns, so that a project with many answers does not push out the others.
    """
    shown: dict[str, list[str]] = {name: [] for name, _, _ in found}
    left = {name: count for name, count, _ in found}
    used, open_ = 0, [f for f in found if f[1]]
    while open_ and used < limit:
        for entry in list(open_):
            name, count, make = entry
            text = make(len(shown[name]))
            size = len(text.encode()) + 1
            if used and used + size > limit:
                open_.remove(entry)      # full for this one; a shorter item of another may still fit
                continue
            shown[name].append(text)
            used += size
            left[name] -= 1
            if not left[name]:
                open_.remove(entry)
    text = [part for name, lines in shown.items() if lines for part in (name, *lines)]
    rest = {name: n for name, n in left.items() if n}
    if rest:
        text.append(f"left out {sum(rest.values())}: {', '.join(f'{k} {v}' for k, v in rest.items())} ({narrower})")
    return "\n".join(text)


def together(rows: list[dict]) -> list[dict]:
    """ROWS (newest first) with one question's answers side by side, the question answered last first."""
    order = {q: i for i, q in enumerate(dict.fromkeys(r["question"] for r in rows))}
    return sorted(rows, key=lambda r: order[r["question"]])


def answers(name: str, top: Path, limit: int, narrower: str) -> str:
    """The answers of the project NAME at TOP that are in force, as the list prints them, for an agent's prompt."""
    store = load(name, top)
    rows = together(store.in_force())
    return bounded([(name, len(rows), lambda i: line(store, rows[i]))], limit, narrower)


def cmd_list(args) -> int:
    found = stores(args.target)
    for store in found:
        if store.broken:
            print(f"!! {store.name}: {len(store.broken)} broken records (./hub findings check {store.name})", file=sys.stderr)
    if args.json:
        for store in found:
            keep = store.records if args.all else store.in_force()
            for r in keep:
                if matches(r, args) and not (args.since and r["at"] < args.since):
                    print(json.dumps({"target": store.name, **r}, ensure_ascii=False, separators=(",", ":")))
        return 0
    narrower = "narrow with a TARGET, --question, --paper or --find, or raise --max-bytes"
    if args.since:
        print(f"questions whose answers changed since {args.since}")
        parts = [(store.name, items) for store in found if (items := moved(store, args.since, args))]
        print(bounded([(name, len(items), lambda i, items=items: items[i][1]) for name, items in parts],
                      args.max_bytes, narrower) or "  none")
        return 0
    parts = []
    for store in found:
        gone = store.replaced() if args.all else {}
        rows = [r for r in (reversed(store.records) if args.all else store.in_force()) if r["kind"] == "finding" and matches(r, args)]
        rows = together(rows)
        if rows:
            parts.append((store.name, len(rows), lambda i, store=store, rows=rows, gone=gone:
                          line(store, rows[i], f" [replaced by {gone[rows[i]['id']]['id']}]" if rows[i]["id"] in gone else "")))
    if parts:
        print(bounded(parts, args.max_bytes, narrower))
        print("conditions, numbers and sources: ./hub findings show ID")
    else:
        print("no findings" + (" that match" if args.question or args.paper or args.find else ""))
    return 0


def owner(rid: str) -> tuple[Store, dict]:
    """The record RID and the store that holds it."""
    if not ID_RE.match(rid):
        raise FindingError(f"{rid} is not a finding id (F20261222-ab2c)")
    for name, top in targets(shelved=True).items():
        if any((top / STORE).glob(f"*/{rid}.json")):
            store = load(name, top)
            if rid in store.by_id:
                return store, store.by_id[rid]
    raise FindingError(f"no record {rid}")


def cmd_show(args) -> int:
    for rid in args.id:
        store, r = owner(rid)
        print(json.dumps({"target": store.name, **r}, ensure_ascii=False, separators=(",", ":")))
        if r["kind"] != "finding":
            continue
        print(f"  question: {store.question_texts().get(r['question']) or r['question']}")
        for other in store.in_force():
            if other["question"] == r["question"] and other["id"] != rid:
                print(f"  also in force: {other['id']} {other['claim']}")
        by = store.replaced().get(rid)
        if by:
            print(f"  not in force: {'withdrawn' if by['kind'] == 'withdraw' else 'replaced'} by {by['id']} "
                  f"{by.get('claim') or by.get('note', '')}")
            continue
        for c in store.records:
            if c["kind"] == "confirm" and rid in c["of"]:
                print(f"  confirmed {c['at'][:10]} {c['id']}: {c['note']}")
        for why, what in doubts(store, r).items():
            print(f"  {why}: {', '.join(what)}")
    return 0


def cmd_questions(args) -> int:
    parts = []
    for store in stores(args.target):
        count = Counter(r["question"] for r in store.in_force())
        rows = sorted(store.question_texts().items(), key=lambda q: (count[q[0]] > 0, q[0]))
        parts.append((store.name, len(rows), lambda i, rows=rows, count=count:
                      f"  {rows[i][0]} ({count[rows[i][0]] or 'open'}) {rows[i][1]}"))
    print(bounded(parts, args.max_bytes, "name a TARGET, or raise --max-bytes") or "no questions")
    return 0


# ---------------------------------------------------------------- writing

def strings(data: dict, key: str) -> list[str]:
    value = data.get(key, [])
    value = [value] if isinstance(value, str) else value
    if key == "sources" and isinstance(value, list):    # as a record keeps them, for one written again
        value = [v.get("path") if isinstance(v, dict) else v for v in value]
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise FindingError(f"{key} is a list of strings")
    return [v.strip() for v in value]


def checked_paths(store: Store, paths: list[str], key: str) -> list[str]:
    """PATHS as the record keeps them: relative to the project inside it, absolute outside; all must exist."""
    kept, lost = [], []
    for text in paths:
        path = locate(store, text)
        if not path.exists():
            lost.append(text)
            continue
        real = path.resolve()
        kept.append(str(real.relative_to(store.top)) if store.top in real.parents else str(real))
    if lost:
        raise FindingError(f"{key}: no such file: {', '.join(lost)} (paths are relative to {store.top}, or absolute)")
    return list(dict.fromkeys(kept))


def checked_runs(store: Store, given: list[str]) -> list[str]:
    runs = sorted(set().union(*(run_ids_in(text) for text in given))) if given else []
    odd = [text for text in given if not run_ids_in(text)]
    if odd:
        raise FindingError(f"runs: not run ids: {', '.join(odd)}")
    lost = [run for run in runs if run not in store.run_dirs]
    if lost:
        raise FindingError(f"runs: not in {store.name}: {', '.join(lost)} (cite another project's result by its finding or source path)")
    return runs


def checked_numbers(data: dict) -> list[dict]:
    numbers = data.get("numbers", [])
    if not isinstance(numbers, list):
        raise FindingError("numbers is a list of objects")
    for n in numbers:
        value = n.get("value") if isinstance(n, dict) else None
        values = value if isinstance(value, list) else [value]
        between = n.get("ci", [0, 0]) if isinstance(n, dict) else None
        if (not isinstance(n, dict) or not n.get("name") or not values or set(n) - set(NUMBER_KEYS)
                or not isinstance(between, list) or len(between) != 2
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (*values, *between))):
            raise FindingError(f"numbers: {json.dumps(n, ensure_ascii=False)}: give name and value (a number, or a list for a series), "
                               "with unit, at (the condition), err (one number) or ci ([low, high]) when they apply")
    return numbers


def plain(data: dict, key: str) -> str:
    value = data.get(key, "")
    if not isinstance(value, str) or not value.strip():
        raise FindingError(f"{key} is missing (./hub findings schema)")
    return re.sub(r"\s+", " ", value).strip()


def stands_alone(text: str, key: str) -> str:
    found = OUTSIDE_RE.search(text)
    if found:
        raise FindingError(f"{key}: 「{found.group(0)}」 points outside the record; write the condition, version or value itself")
    return text


def known_question(store: Store, slug: str, text: str) -> list[dict]:
    """The question record to write before the finding, if SLUG is new; an error when it is new without a text."""
    if not SLUG_RE.match(slug):
        raise FindingError(f"question: {slug!r}: a slug of lower case letters, digits and - (3 to 60)")
    asked = store.question_texts()
    if slug in asked:
        return []
    if not text:
        listing = "\n".join(f"  {k}: {v}" for k, v in sorted(asked.items()))
        raise FindingError(f"no question {slug} in {store.name}. Use one of these, or give text (the question in one sentence) "
                           f"to open a new one:\n{listing or '  (none yet)'}")
    near = [k for k, v in asked.items()
            if max(difflib.SequenceMatcher(None, slug, k).ratio(), difflib.SequenceMatcher(None, text, v).ratio()) > 0.8]
    if near:
        print(f"note: new question {slug}; close to {', '.join(near)}. If it is the same question, "
              "withdraw this record and add it there")
    return [{"kind": "question", "question": slug, "text": stands_alone(text, "text")}]


def write(store: Store, record: dict) -> Path:
    """Write RECORD as one JSON line under a new id; a reader sees the whole file or none."""
    now = datetime.now().astimezone()
    tick = os.environ.get("HUB_AUTO_TICK", "")
    directory = store.top / STORE / now.strftime("%Y-%m")
    directory.mkdir(parents=True, exist_ok=True)
    while True:
        rid = f"F{now:%Y%m%d}-" + "".join(secrets.choice(ID_LETTERS) for _ in range(4))
        full = {"id": rid, "at": now.isoformat(timespec="milliseconds"), "by": f"auto {tick}" if tick else "session", **record}
        path, temporary = directory / f"{rid}.json", directory / f".{rid}.{os.getpid()}.tmp"
        temporary.write_text(json.dumps(full, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        try:
            os.link(temporary, path)
        except FileExistsError:
            continue
        finally:
            temporary.unlink()
        store.records.append(full)
        store.__dict__.pop("by_id", None)
        return path


def with_hashes(store: Store, paths: list[str]) -> list[dict]:
    found = []
    for text in paths:
        path, source = locate(store, text), {"path": text}
        if path.is_file():
            source["sha"] = digest(path)
        found.append(source)
    return found


def cmd_add(args) -> int:
    name = args.target or here()
    known = targets(shelved=True)
    if name not in known:
        raise FindingError(f"no project or paper {name}; there are: {', '.join(known)}")
    try:
        data = json.loads(Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read())
    except (OSError, ValueError) as exc:
        raise FindingError(f"not JSON: {exc} (./hub findings schema)") from exc
    if not isinstance(data, dict) or set(data) - set(GIVEN):
        extra = ", ".join(sorted(set(data) - set(GIVEN))) if isinstance(data, dict) else "not an object"
        raise FindingError(f"unknown: {extra}; add takes {', '.join(GIVEN)}")
    store = load(name, known[name])
    slug = plain(data, "question")
    text = plain(data, "text") if data.get("text") else ""
    first = known_question(store, slug, text)
    if not data.get("claim"):
        if not first:
            raise FindingError(f"{slug} is asked already; give claim to answer it")
        print(f"wrote {write(store, first[0])}")
        return 0
    claim = stands_alone(plain(data, "claim"), "claim")
    if len(claim) > CLAIM_CHARS:
        raise FindingError(f"claim: {len(claim)} characters, over {CLAIM_CHARS}; one answer in one record, values in numbers, conditions in limits")
    record = {"kind": "finding", "question": slug, "claim": claim, "limits": stands_alone(plain(data, "limits"), "limits"),
              "numbers": checked_numbers(data), "runs": checked_runs(store, strings(data, "runs"))}
    sources = checked_paths(store, strings(data, "sources"), "sources")
    if not sources:
        raise FindingError("sources is missing: the analysis README, table or LOG.md the claim can be checked in")
    anew = [s for s in sources if s.endswith(REWRITTEN)]
    if anew:
        raise FindingError(f"sources: {', '.join(anew)} is written anew every tick; cite the README, table or LOG.md it points to")
    record["sources"] = with_hashes(store, sources)
    record["figures"] = checked_paths(store, strings(data, "figures"), "figures")
    record["papers"] = [p.removeprefix("papers/") for p in strings(data, "papers")]
    lost = [p for p in record["papers"] if f"papers/{p}" not in known]
    if lost:
        raise FindingError(f"papers: no papers/{', papers/'.join(lost)}")
    record["supersedes"], keeps = strings(data, "supersedes"), strings(data, "keeps")
    current = {r["id"]: r for r in store.in_force()}
    dead = [i for i in (*record["supersedes"], *keeps) if i not in current]
    if dead:
        raise FindingError(f"supersedes, keeps: not in force in {store.name}: {', '.join(dead)}")
    undecided = [r for r in current.values() if r["question"] == slug and r["id"] not in (*record["supersedes"], *keeps)]
    if undecided:
        raise FindingError(f"{slug} has answers in force; put each in supersedes (this one replaces it) or keeps (both hold):\n"
                           + "\n".join(f"  {r['id']} {r['claim']}" for r in undecided))
    for q in first:
        write(store, q)
    path = write(store, {k: v for k, v in record.items() if v})
    print(f"wrote {path}" + (f" (and the question {slug})" if first else ""))
    return 0


def cmd_after(args) -> int:
    """confirm and withdraw: a record about a finding in force."""
    store, r = owner(args.id)
    if r["kind"] != "finding" or r["id"] in store.replaced():
        raise FindingError(f"{args.id} is not a finding in force")
    record = {"kind": args.cmd, "question": r["question"], "of": [r["id"]], "note": stands_alone(args.note.strip(), "note")}
    if args.cmd == "confirm":
        record["runs"] = checked_runs(store, args.runs) if args.runs else newer_runs(store, r)
        record["sources"] = with_hashes(store, [s["path"] for s in r.get("sources", []) if locate(store, s["path"]).exists()])
    print(f"wrote {write(store, {k: v for k, v in record.items() if v})}")
    return 0


# ---------------------------------------------------------------- check

def unnamed_runs(store: Store) -> list[str]:
    """Runs completed since the project's first finding that no record names."""
    findings = [r for r in store.records if r["kind"] == "finding"]
    if not findings:
        return []
    first = datetime.fromisoformat(findings[0]["at"]).astimezone()
    named = {run for r in store.records for run in r.get("runs", [])}
    found = []
    for run, path in store.run_dirs.items():
        manifest = path / "manifest.toml"
        try:
            if run in named or manifest.stat().st_mtime < first.timestamp():
                continue
        except OSError:
            continue
        ended, _script = run_facts(path)
        if ended and datetime.fromisoformat(ended).astimezone() > first:
            found.append(run)
    return sorted(found)


def some(items: list[str], n: int = 5) -> str:
    return ", ".join(items[:n]) + (f", +{len(items) - n}" if len(items) > n else "")


def cmd_check(args) -> int:
    status = 0
    for store in stores(args.target):
        current = store.in_force()
        print(f"{store.name}: {len(current)} findings in force on {len({r['question'] for r in current})} questions "
              f"({len(store.records)} records with the questions, confirmations and replaced ones)")
        for text in store.broken:
            status = 1
            print(f"  !! {text}")
        for r in store.records:
            lost = [i for i in (*r.get("supersedes", []), *r.get("of", [])) if i not in store.by_id]
            if lost:
                status = 1
                print(f"  !! {r['id']} names records that are not there: {', '.join(lost)}")
        for r in current:
            for why, what in doubts(store, r).items():
                print(f"  {r['id']} {r['question']}: {why}: {some(what)}")
        runs = unnamed_runs(store)
        if runs:
            print(f"  completed since the first finding, in no record: {len(runs)} ({some(runs)})")
    return status


def since_date(text: str) -> str:
    """DATE (2026-12-16 or 20261216) as the start of an ISO time."""
    digits = text.replace("-", "")
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:])).isoformat()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date (2026-12-16)") from exc


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub findings", description="what the projects have found, one record per answer")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("list", help="the answers in force, one line each")
    p.add_argument("target", nargs="*", metavar="TARGET", help="a project's NAME or papers/NAME (default: all)")
    p.add_argument("--question", default="", help="only this question")
    p.add_argument("--paper", default="", help="only what this paper uses")
    p.add_argument("--find", nargs="+", default=[], metavar="WORD", help="only records with all these words (or run ids)")
    p.add_argument("--since", type=since_date, default=None, metavar="DATE", help="the questions that moved since DATE, before and after")
    p.add_argument("--all", action="store_true", help="replaced and withdrawn ones too")
    p.add_argument("--json", action="store_true", help="whole records, one per line, unbounded")
    p.add_argument("--max-bytes", type=int, default=MAX_BYTES, help=f"print at most this much (default {MAX_BYTES})")
    p = sub.add_parser("show", help="whole records, and why they may be out of date")
    p.add_argument("id", nargs="+")
    p = sub.add_parser("questions", help="the questions and how many answers each has")
    p.add_argument("target", nargs="*", metavar="TARGET")
    p.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    p = sub.add_parser("add", help="write a finding (JSON on stdin; ./hub findings schema)")
    p.add_argument("target", nargs="?", default="", metavar="TARGET")
    p.add_argument("--file", default="", help="read the JSON from this file")
    p = sub.add_parser("confirm", help="later runs or a changed source leave the answer as it is")
    p.add_argument("id")
    p.add_argument("--runs", nargs="*", default=[], help="the runs looked at (default: those newer-run names)")
    p.add_argument("--note", required=True, help="what was looked at and why the answer stands")
    p = sub.add_parser("withdraw", help="the answer no longer holds and nothing replaces it")
    p.add_argument("id")
    p.add_argument("--note", required=True, help="why")
    p = sub.add_parser("check", help="broken records, lost paths, answers to look at again, runs in no record")
    p.add_argument("target", nargs="*", metavar="TARGET")
    sub.add_parser("schema", help="what add takes")
    names = set(sub.choices)
    if not argv or (argv[0] not in names and argv[0] not in ("-h", "--help")):
        argv = ["list", *argv]      # ./hub findings [TARGET] [--since DATE]
    args = ap.parse_args(argv)
    try:
        if args.cmd == "schema":
            print(texts.raw("findings.md"), end="")
            return 0
        return {"list": cmd_list, "show": cmd_show, "questions": cmd_questions, "add": cmd_add,
                "confirm": cmd_after, "withdraw": cmd_after, "check": cmd_check}[args.cmd](args)
    except FindingError as exc:
        print(f"!! {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
