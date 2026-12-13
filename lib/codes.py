#!/usr/bin/env python3
"""The repositories developed from the hub, under codes/.

    codes.py [list]                                         each code: its checkout, branch and worktrees
    codes.py add NAME [PATH] [--group G] [--worktrees DIR] [--clone URL] --desc TEXT
                                                            add a checkout (or clone URL into PATH first)
    codes.py worktree NAME TOPIC [--branch B] [--base REF]  cut a worktree for one change
    codes.py remove NAME                                    drop its links; the checkout, worktrees and records stay
    (./hub codes ...; add and remove relink afterwards)

A code is a directory of the hub, ``codes/NAME`` (``codes/GROUP/NAME`` in a group), that holds

    main        link to the checkout (left on its branch; nobody works in it)
    worktrees   link to the place where its worktrees are made (outside the checkout, beside the others)
    working/    scratch output of checks and builds, one directory per topic (relink does not look inside)
    AGENTS.md   rules of this code for an agent working from the hub (a skeleton the agent fills in)
    LOG.md      requests, changes and adoptions (add, worktree and remove append a line)

``add`` makes all of these, so a code never misses one; run again on a code already added, it makes only
what is missing. Without ``--worktrees`` the place is ``PARENT/NAME``, where PARENT holds the worktrees
of the codes already added (``worktrees/`` beside the checkout for the first code). ``--clone URL``
clones into PATH first (by default beside the hub, like the projects of ``./hub new``).

``worktree`` fetches origin and makes ``worktrees/TOPIC`` on a new branch (TOPIC unless ``--branch``)
from ``--base`` (origin's default branch unless given), without tracking the base, so that a push
goes to a branch of its own name. A branch that already exists is checked out instead. It also makes
``working/TOPIC/``.

``remove`` drops only the links ``main`` and ``worktrees``. The directory of the code keeps its records,
and ``add NAME PATH`` brings it back. A bare link ``codes/NAME`` to a checkout (allowed by relink) is
listed and removed too, but ``add`` turns nothing into one.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from projects import GROUP_RE  # noqa: E402

# The hub directory. ./hub exports it; run by hand, it is the cwd.
HUB = Path(os.environ.get("RUNOPS_HUB_DIR") or Path.cwd()).resolve()
CODES = HUB / "codes"
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
RESERVED = {"main", "worktrees", "working"}   # the places inside a code; relink skips working/
RECORDS = ("AGENTS.md", "LOG.md")
MAX_DEPTH = 3   # codes/NAME and codes/GROUP/NAME, nested groups up to codes/A/B/NAME (as relink searches)


class CodeError(Exception):
    pass


# --- where the codes are ----------------------------------------------------------------------------

def is_code_dir(path: Path) -> bool:
    """A directory of the hub that is a code (its links, or its records once the links are gone)."""
    return (path / "main").is_symlink() or any((path / f).is_file() for f in RECORDS)


def entries() -> list[Path]:
    """Every code under codes/: its directory, or a bare link to a checkout."""
    out: list[Path] = []

    def walk(parent: Path, depth: int) -> None:
        for path in sorted(parent.iterdir()):
            if path.name.startswith(".") or path.name in RESERVED:
                continue
            if path.is_symlink():
                if path.is_dir():
                    out.append(path)
            elif path.is_dir():
                if is_code_dir(path):
                    out.append(path)
                elif depth < MAX_DEPTH:
                    walk(path, depth + 1)

    if CODES.is_dir():
        walk(CODES, 1)
    return out


def find(name: str) -> Path | None:
    found = [p for p in entries() if p.name == name]
    if len(found) > 1:
        raise CodeError(f"{name} is in more than one place ({', '.join(rel(p) for p in found)}); keep one by hand")
    return found[0] if found else None


def rel(path: Path) -> str:
    return str(path.relative_to(HUB))


def link_target(link: Path) -> Path | None:
    return link.resolve() if link.is_symlink() and link.exists() else None


# --- git ----------------------------------------------------------------------------------------------

def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        raise CodeError(f"git {' '.join(args)} in {repo} failed: {(res.stderr or res.stdout).strip()}")
    return res


def out(repo: Path, *args: str) -> str:
    res = git(repo, *args, check=False)
    return res.stdout.strip() if res.returncode == 0 else ""


def describe(repo: Path) -> str:
    """'branch abc1234' (or 'detached abc1234') of a checkout."""
    branch = out(repo, "symbolic-ref", "--quiet", "--short", "HEAD") or "detached"
    return f"{branch} {out(repo, 'rev-parse', '--short', 'HEAD')}".strip()


def worktrees_of(repo: Path) -> list[tuple[Path, str]]:
    """(path, 'branch sha') of every linked worktree of REPO (the main one left out)."""
    found: list[tuple[Path, str]] = []
    path: Path | None = None
    head = branch = ""
    lines = out(repo, "worktree", "list", "--porcelain").splitlines() + [""]
    for line in lines:
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):])
        elif line.startswith("HEAD "):
            head = line[5:12]
        elif line.startswith("branch "):
            branch = line[len("branch refs/heads/"):]
        elif not line and path is not None:
            found.append((path, f"{branch or 'detached'} {head}".strip()))
            path, head, branch = None, "", ""
    return found[1:]   # the first is the main working tree


def checkout_top(path: Path) -> Path:
    if not path.is_dir():
        raise CodeError(f"{path} is not a directory")
    top = out(path, "rev-parse", "--show-toplevel")
    if not top or Path(top).resolve() != path.resolve():
        raise CodeError(f"{path} is not the top of a git checkout")
    return path.resolve()


def default_base(repo: Path) -> str:
    head = out(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head
    for ref in ("origin/main", "origin/master"):
        if git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0:
            return ref
    raise CodeError(f"{repo} has no origin default branch; say --base REF")


# --- records ------------------------------------------------------------------------------------------

def agents_skeleton(name: str, desc: str, checkout: Path) -> str:
    lines = [f"# {name}（codes）", ""]
    if desc:
        lines.append(desc.rstrip("。") + "。")
    if (checkout / "AGENTS.md").is_file():
        lines.append("repository 自身の規則は worktree の `AGENTS.md` にあり、そちらにも従う。")
    lines += [
        "",
        f"- `main` の checkout（`{checkout}`）では作業しない。変更ごとに `./hub codes worktree {name} TOPIC` で"
        " `worktrees/TOPIC` に worktree を切る。",
        "- build・テストの job script と出力は `working/TOPIC/` に置く。",
        "",
    ]
    return "\n".join(lines)


def log_entry(code: Path, title: str, body: list[str]) -> None:
    log = code / "LOG.md"
    text = log.read_text(encoding="utf-8") if log.is_file() else f"# {code.name} — 依頼・変更・採用の記録\n"
    text = text.rstrip("\n") + f"\n\n## {date.today().isoformat()} — {title}\n\n" + "\n".join(body) + "\n"
    log.write_text(text, encoding="utf-8")


# --- commands -----------------------------------------------------------------------------------------

def default_worktrees(name: str, checkout: Path) -> Path:
    """PARENT/NAME, PARENT being where the worktrees of the codes already added sit."""
    parents = Counter()
    for entry in entries():
        target = link_target(entry / "worktrees") if not entry.is_symlink() else None
        if target is not None and target.name == entry.name:
            parents[target.parent] += 1
    parent = parents.most_common(1)[0][0] if parents else checkout.parent / "worktrees"
    return parent / name


def cmd_add(args: argparse.Namespace) -> int:
    name, group = args.name, (args.group or "").strip("/")
    if not NAME_RE.fullmatch(name) or name in RESERVED:
        raise CodeError(f"NAME {name!r}: letters, digits, '.', '_' and '-' (not {', '.join(sorted(RESERVED))})")
    if group and not GROUP_RE.fullmatch(group):
        raise CodeError(f"--group {group}: lower_snake_case, nested as a/b")
    existing = find(name)
    if existing is not None and existing.is_symlink():
        raise CodeError(f"{rel(existing)} is a bare link to a checkout; remove it first (./hub codes remove {name})")
    code = existing or CODES.joinpath(*(group.split("/") if group else []), name)
    if existing is not None and group and existing.parent != CODES.joinpath(*group.split("/")):
        raise CodeError(f"{name} is already {rel(existing)}, not in group {group}")
    if existing is None and (code.exists() or code.is_symlink()):
        raise CodeError(f"{rel(code)} exists and is not a code (a group or a file)")
    at = CODES
    for part in code.relative_to(CODES).parts[:-1]:
        at = at / part
        if at.is_symlink() or (at.is_dir() and is_code_dir(at)) or (at.exists() and not at.is_dir()):
            raise CodeError(f"{rel(at)} is a code or a file, not a group")

    linked = link_target(code / "main")
    path = Path(args.path).expanduser() if args.path else None
    if args.clone:
        if linked is not None:
            raise CodeError(f"{rel(code)} already has its checkout ({linked}); leave out --clone")
        path = path or HUB.parent / name
        if path.exists():
            raise CodeError(f"{path} exists; add it without --clone, or say another PATH")
        res = subprocess.run(["git", "clone", "--quiet", args.clone, str(path)], capture_output=True, text=True)
        if res.returncode != 0:
            raise CodeError(f"git clone {args.clone} failed: {res.stderr.strip()}")
        print(f"cloned {args.clone} -> {path.resolve()}")
    if path is None and linked is None:
        raise CodeError("say PATH (the checkout), or --clone URL")
    checkout = checkout_top(path) if path is not None else linked
    if linked is not None and linked != checkout:
        raise CodeError(f"{rel(code)}/main already leads to {linked}, not {checkout}")
    if existing is None and not args.desc:
        raise CodeError('say what it is for with --desc "one line"')

    made: list[str] = []
    wt_now = link_target(code / "worktrees")
    wt = Path(args.worktrees).expanduser().resolve() if args.worktrees else (wt_now or default_worktrees(name, checkout))
    if wt_now is not None and wt_now != wt:
        raise CodeError(f"{rel(code)}/worktrees already leads to {wt_now}, not {wt}")
    if wt == checkout or checkout in wt.parents:
        raise CodeError(f"the worktrees place {wt} is inside the checkout; put it beside it (--worktrees DIR)")
    code.mkdir(parents=True, exist_ok=True)
    if linked is None:
        (code / "main").symlink_to(checkout)
        made.append(f"main -> {checkout}")
    if not wt.is_dir():
        wt.mkdir(parents=True)
    if wt_now is None:
        (code / "worktrees").symlink_to(wt)
        made.append(f"worktrees -> {wt}")
    if not (code / "working").is_dir():
        (code / "working").mkdir()
        made.append("working/")
    if not (code / "AGENTS.md").is_file():
        (code / "AGENTS.md").write_text(agents_skeleton(name, args.desc, checkout), encoding="utf-8")
        made.append("AGENTS.md")
    if linked is None:
        remote = out(checkout, "remote", "get-url", "origin")
        how = f"{args.clone} から clone、" if args.clone else ""
        title = "codes/ に加え直した" if existing is not None else "codes/ に加えた"
        body = [f"- `main` → `{checkout}`（{how}{describe(checkout)}{'、remote ' + remote if remote and not args.clone else ''}）、"
                f"`worktrees` → `{wt}`。"]
        if args.desc:
            body.append(f"- {args.desc.rstrip('。')}。")
        if not (code / "LOG.md").is_file():
            made.append("LOG.md")
        log_entry(code, title, body)
    elif not (code / "LOG.md").is_file():
        log_entry(code, "codes/ の記録を始めた", [f"- `main` → `{checkout}`、`worktrees` → `{wt}`。"])
        made.append("LOG.md")
    if made:
        print(f"{rel(code)}: made {', '.join(made)}")
        if "AGENTS.md" in made:
            print(f"  write the rules of this code in {rel(code)}/AGENTS.md (who uses it, what not to touch, how to adopt)")
    else:
        print(f"{rel(code)}: already complete")
    return 0


def in_use(name: str) -> tuple[Path, Path, Path]:
    """(code directory, checkout, worktrees place) of a code in use with both links."""
    code = find(name)
    if code is None:
        raise CodeError(f"no code {name} under codes/ (./hub codes add {name} PATH --desc ...)")
    if code.is_symlink():
        raise CodeError(f"{rel(code)} is a bare link to a checkout; add it as a directory "
                        f"(./hub codes remove {name}, then ./hub codes add {name} PATH --desc ...)")
    checkout, wt = link_target(code / "main"), link_target(code / "worktrees")
    if checkout is None or wt is None:
        raise CodeError(f"{rel(code)} lacks its main or worktrees link (./hub codes add {name} [PATH] fills it in)")
    return code, checkout, wt


def cmd_worktree(args: argparse.Namespace) -> int:
    code, checkout, wt = in_use(args.name)
    topic = args.topic
    if not NAME_RE.fullmatch(topic):
        raise CodeError(f"TOPIC {topic!r}: letters, digits, '.', '_' and '-' (one directory name)")
    target = wt / topic
    if target.exists() or target.is_symlink():
        raise CodeError(f"{target} exists")
    branch = args.branch or topic
    if git(checkout, "check-ref-format", "--branch", branch, check=False).returncode != 0:
        raise CodeError(f"{branch!r} is not a valid branch name")
    if out(checkout, "remote"):
        res = git(checkout, "fetch", "--quiet", "origin", check=False)
        if res.returncode != 0:
            print(f"!! git fetch origin failed; using what is already fetched ({res.stderr.strip()})", file=sys.stderr)
    exists = git(checkout, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0
    if exists:
        if args.base:
            raise CodeError(f"branch {branch} exists; --base is for a new branch (say another --branch)")
        git(checkout, "worktree", "add", "--quiet", str(target), branch)
        line = f"- 既にある branch `{branch}` を checkout した（{out(target, 'rev-parse', '--short', 'HEAD')}）: `{target}`。"
    else:
        base = args.base or default_base(checkout)
        git(checkout, "worktree", "add", "--quiet", "--no-track", "-b", branch, str(target), base)
        line = f"- branch `{branch}` を `{base}`（{out(target, 'rev-parse', '--short', 'HEAD')}）から切った: `{target}`。"
    (code / "working" / topic).mkdir(parents=True, exist_ok=True)
    log_entry(code, f"worktree {topic}", [line])
    print(f"worktree {target} ({describe(target)})")
    print(f"working  {code / 'working' / topic}")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    code = find(args.name)
    if code is None:
        raise CodeError(f"no code {args.name} under codes/")
    if code.is_symlink():
        target = code.resolve()
        code.unlink()
        print(f"removed the link {rel(code)} (the checkout {target} stays)")
        return 0
    checkout, wt = link_target(code / "main"), link_target(code / "worktrees")
    dropped = [n for n in ("main", "worktrees") if (code / n).is_symlink()]
    if not dropped:
        raise CodeError(f"{rel(code)} has no links left; nothing to remove")
    left = [p for p, _ in worktrees_of(checkout)] if checkout is not None else []
    for n in dropped:
        (code / n).unlink()
    body = [f"- link `{'`・`'.join(dropped)}` を消した（checkout `{checkout}`、worktree の置き場 `{wt}` は残した）。"]
    if left:
        body.append(f"- 残っている worktree: {', '.join(f'`{p}`' for p in left)}。")
    log_entry(code, "codes/ から外した", body)
    print(f"removed the links of {rel(code)}; its records stay (./hub codes add {args.name} PATH brings it back)")
    for p in left:
        print(f"  worktree left as it is: {p}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    found = entries()
    if not found:
        print("no codes (./hub codes add NAME PATH --desc ...)")
        return 0
    for code in found:
        checkout = link_target(code) if code.is_symlink() else link_target(code / "main")
        if checkout is None:
            main = code if code.is_symlink() else code / "main"
            print(f"{rel(code)}  " + (f"(main leads nowhere: {os.readlink(main)})" if main.is_symlink()
                                      else "(removed; records kept)"))
            continue
        print(f"{rel(code)} -> {checkout}  [{describe(checkout)}]")
        wt = None if code.is_symlink() else link_target(code / "worktrees")
        if wt is None:
            print("    no worktrees place" + ("" if code.is_symlink() else f" (./hub codes add {code.name} fills it in)"))
        else:
            print(f"    worktrees -> {wt}")
        for path, what in worktrees_of(checkout):
            where = path.name if wt is not None and path.parent.resolve() == wt else f"elsewhere: {path}"
            print(f"    - {where}  [{what}]")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="./hub codes", description="repositories developed from the hub, under codes/")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="each code: its checkout, branch and worktrees")
    p = sub.add_parser("add", help="add a checkout (links, worktrees place, working/, AGENTS.md, LOG.md); "
                                   "on a code already added, make what is missing")
    p.add_argument("name", help="NAME (codes/NAME, or codes/GROUP/NAME with --group)")
    p.add_argument("path", nargs="?", help="the checkout (with --clone: where to clone, default beside the hub)")
    p.add_argument("--group", default="", help="GROUP under codes/ (lower_snake_case, nested as a/b)")
    p.add_argument("--worktrees", default="", help="where its worktrees are made (default: beside the other codes' ones)")
    p.add_argument("--clone", default="", help="clone this URL into PATH first")
    p.add_argument("--desc", default="", help="one line: what it is and who uses it (required for a new code)")
    p = sub.add_parser("worktree", help="cut worktrees/TOPIC on a new branch (and working/TOPIC/)")
    p.add_argument("name", help="NAME of the code")
    p.add_argument("topic", help="TOPIC: the directory under worktrees/ and working/")
    p.add_argument("--branch", default="", help="branch name (default TOPIC; an existing branch is checked out)")
    p.add_argument("--base", default="", help="where the new branch starts (default origin's default branch)")
    p = sub.add_parser("remove", help="drop the links main and worktrees; the checkout, worktrees and records stay")
    p.add_argument("name", help="NAME of the code")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            return cmd_add(args)
        if args.cmd == "worktree":
            return cmd_worktree(args)
        if args.cmd == "remove":
            return cmd_remove(args)
        return cmd_list(args)
    except CodeError as exc:
        print(f"!! {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
