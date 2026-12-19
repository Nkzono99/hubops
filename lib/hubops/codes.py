#!/usr/bin/env python3
"""The repositories developed from the hub, under codes/.

    codes.py [list]                                         each code: its checkout, branch and worktrees
    codes.py add NAME [PATH] [--group G] [--worktrees DIR] [--clone URL] [--fork [URL] [--follow R]] --desc TEXT
                                                            add a checkout (or clone URL into PATH first)
    codes.py worktree NAME TOPIC [--branch B] [--base REF]  cut a worktree for one change
    codes.py fork NAME [--owner O] [--url URL] [--follow R] [--apply]
                                                            make the checkout a fork: push to your copy, follow the original
    codes.py follow NAME origin|upstream                    what a fork follows: the copy, or the original (the default)
    codes.py remove NAME                                    drop its links; the checkout, worktrees and records stay
    codes.py tidy [NAME [TOPIC]] [--apply [--elsewhere]] [--days N] [--no-fetch]   the worktrees that can go, and remove them;
                                                            the checkouts that can follow origin, and fast-forward them
    codes.py hold NAME --why TEXT | unhold NAME             keep tidy from advancing main, or let it again
    (./hub codes ...; add and remove relink afterwards)

A code is a directory of the hub, ``codes/NAME`` (``codes/GROUP/NAME`` in a group), that holds

    main        link to the checkout: it follows origin, upstream in a fork unless set to follow origin (tidy --apply
                fast-forwards it); nobody works in it and no project points at it
    worktrees   link to the place where its worktrees are made (outside the checkout, beside the others)
    working/    scratch output of checks and builds, one directory per topic (relink does not look inside)
    AGENTS.md   rules of this code for an agent working from the hub (a skeleton the agent fills in)
    LOG.md      requests, changes and adoptions (add, worktree and remove append a line)

``add`` makes all of these, so a code never misses one; run again on a code already added, it makes only
what is missing. Without ``--worktrees`` the place is ``PARENT/NAME``, where PARENT holds the worktrees
of the codes already added (``worktrees/`` beside the checkout for the first code). ``--clone URL``
clones into PATH first (by default beside the hub, like the projects of ``./hub new``).

``worktree`` fetches origin and makes ``worktrees/TOPIC`` on a new branch (TOPIC unless ``--branch``)
from ``--base`` (origin's default branch unless given), without setting an upstream branch.
If the branch already exists, it is checked out instead. The command also makes ``working/TOPIC/``.

``tidy`` sorts every worktree of a code (after fetching origin in every checkout at once, 60 s at most): **remove** when its commits are in
origin's default branch, it has no uncommitted change, nothing uses it and nothing touched it for ``--days``
(14); **decide** when its branch is on origin but not merged (an open or dropped pull request, a pin of
an unreleased commit); **keep** otherwise (used, inside a project, uncommitted changes, commits only here,
recent, locked). A worktree is used when a member's config names it (``runops.toml``, ``obsops.toml`` and
the case files, values and comments alike), a script of a member, a paper or the hub writes it out, or a
Python environment in use holds an editable install of it (see ``main_users`` and ``read_uses``). With TOPIC, only ``worktrees/TOPIC`` (and the checkout) is judged, and its age does not
count unless ``--days`` is given (the agent that merged it removes it at once, and ``main`` follows the merge). ``--apply`` removes the worktrees marked remove in the code's
``worktrees`` place (``--elsewhere``: also those left elsewhere by older work) with ``git worktree remove``,
deletes their branches, drops an empty ``working/TOPIC/`` and writes the list in LOG.md. It never forces:
a worktree that is not clean stays.

``tidy`` also judges each checkout (``main``): **advance** when it is on origin's default branch, behind it
and not ahead, has no change to a tracked file, no ``main.hold`` (``hold NAME --why`` writes the reason
there) and nothing runs its code (``main_users``: a config value or a script naming a path in it, an
environment in use holding it editable); **current** when it is up to date; **hold** otherwise. ``--apply`` fast-forwards the checkouts marked advance (``git merge
--ff-only``; an untracked file in the way stops it) and writes it in LOG.md. Nothing builds from ``main``,
so following origin changes no run; it keeps what agents read in ``codes/NAME/main`` current.

A **fork** is a checkout with a remote named ``upstream``: ``origin`` is your copy, where every push goes
(``remote.pushDefault``), and ``upstream`` is the original the code follows (unless it follows the copy, below).
There ``worktree`` branches from upstream's default branch, ``tidy`` fetches both and counts a branch merged in
either default branch, and ``main`` follows upstream. ``fork NAME --apply`` makes a checkout one: it forks origin on GitHub
(``gh repo fork``, the default branch only; a fork of a private repository stays private) unless ``--url``
names a copy that exists, renames origin to upstream, adds the copy as origin, sets ``remote.pushDefault`` and
gh's default repository (so ``gh pr create`` opens on the copy; a pull request to the original says
``--repo``). Without ``--apply`` it prints what it would do. ``add --fork`` does the same after adding.

A fork can follow its copy instead, to develop there and feed changes back to the original now and then:
``follow NAME origin`` (or ``--follow origin`` on ``fork`` and ``add --fork``) sets ``hubops.follow = origin``
in the checkout's git config, and ``follow NAME upstream`` sets it back. Then ``worktree`` branches from
origin's default branch, work merges there, ``tidy`` advances ``main`` to it, and a pull request to upstream
is opened only when asked; a branch still counts as merged in either default branch. For a fork the list
shows how origin's default branch stands against upstream's (as last fetched) and, when it is only behind,
how to fast-forward it (``git push origin upstream/main:main`` or ``gh repo sync``); nothing syncs it here.

``remove`` drops only the links ``main`` and ``worktrees``. The directory of the code keeps its records,
and ``add NAME PATH`` brings it back. A bare link ``codes/NAME`` to a checkout (allowed by relink) is
listed and removed too, but ``add`` turns nothing into one.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import site
import subprocess
import sys
import time
import tomllib
from collections import Counter
from datetime import date
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlparse

from . import texts
from .projects import GROUP_RE, MARKERS, member_paths, paper_paths
from .hubdir import hub_root



def codes_dir() -> Path:
    return hub_root() / "codes"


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

    if codes_dir().is_dir():
        walk(codes_dir(), 1)
    return out


def find(name: str) -> Path | None:
    found = [p for p in entries() if p.name == name]
    if len(found) > 1:
        raise CodeError(f"{name} is in more than one place ({', '.join(rel(p) for p in found)}); keep one by hand")
    return found[0] if found else None


def rel(path: Path) -> str:
    return str(path.relative_to(hub_root()))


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


def behind_note(repo: Path) -> str:
    """', 12 behind origin/main' when the checkout's branch is behind origin's default branch (as fetched)."""
    try:
        base = default_base(repo)
    except CodeError:
        return ""
    count = out(repo, "rev-list", "--count", f"HEAD..{base}")
    return f", {count} behind {base}" if count and count != "0" else ""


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


def remotes(repo: Path) -> list[str]:
    return out(repo, "remote").split()


FOLLOW = "hubops.follow"   # git config of a fork's checkout: the remote it follows, origin or upstream (the default)
FOLLOWED = ("origin", "upstream")


def is_fork(repo: Path) -> bool:
    return "upstream" in remotes(repo)


def base_remote(repo: Path) -> str:
    """The remote a code follows: in a fork (``./hub codes fork``) ``upstream``, or ``origin`` when the checkout's
    ``hubops.follow`` says so (``./hub codes follow``); ``origin`` otherwise."""
    return "upstream" if is_fork(repo) and out(repo, "config", "--get", FOLLOW) != "origin" else "origin"


def fetched_remotes(repo: Path) -> list[str]:
    """The remotes worktree and tidy fetch: origin, and upstream in a fork."""
    return [r for r in ("origin", "upstream") if r in remotes(repo)]


def remote_default(repo: Path, remote: str) -> str:
    """'upstream/main': REMOTE's default branch as fetched, or '' when there is none."""
    head = out(repo, "symbolic-ref", "--quiet", "--short", f"refs/remotes/{remote}/HEAD")
    if head:
        return head
    for ref in (f"{remote}/main", f"{remote}/master"):
        if git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0:
            return ref
    return ""


def default_base(repo: Path) -> str:
    remote = base_remote(repo)
    base = remote_default(repo, remote)
    if not base:
        raise CodeError(f"{repo} has no {remote} default branch; say --base REF")
    return base


def merged_bases(repo: Path, base: str) -> list[str]:
    """Where a branch counts as merged: the default branch the code follows and, in a fork, the other one too."""
    bases = [base] if base else []
    if is_fork(repo):
        for remote in FOLLOWED:
            other = remote_default(repo, remote)
            if other and other not in bases:
                bases.append(other)
    return bases


def fork_roles(repo: Path) -> str:
    """For a fork: where pushes go, what it follows and where its work goes back ('' for a checkout that is not one)."""
    if not is_fork(repo):
        return ""
    mine, up = out(repo, "remote", "get-url", "origin"), out(repo, "remote", "get-url", "upstream")
    if base_remote(repo) == "origin":
        return (f"push goes to origin {mine}; follows origin ({FOLLOW}), where work merges; "
                f"upstream {up} gets changes back by pull request when asked")
    return f"push goes to origin {mine}; follows upstream {up}"


def fork_note(repo: Path) -> str:
    roles = fork_roles(repo)
    return f"fork: {roles}" if roles else ""


def fork_standing(repo: Path) -> str:
    """For a fork: how origin's default branch stands against upstream's as last fetched, and what to do about
    it ('' when either is unknown). Nothing is synced here."""
    if not is_fork(repo):
        return ""
    mine, up = remote_default(repo, "origin"), remote_default(repo, "upstream")
    counts = out(repo, "rev-list", "--left-right", "--count", f"{mine}...{up}").split() if mine and up else []
    if len(counts) != 2:
        return ""
    ahead, behind = map(int, counts)
    if not ahead and not behind:
        return f"{mine} is even with {up} (last fetch)"
    if not ahead:
        slug = github_slug(out(repo, "remote", "get-url", "origin"))
        gh_sync = f", or gh repo sync {slug[0]}/{slug[1]}" if slug else ""
        return (f"{mine} is {behind} behind {up} (last fetch); sync it (not done here): "
                f"git -C {repo} push origin {up}:{mine.split('/', 1)[1]}{gh_sync}")
    if not behind:
        return f"{mine} is {ahead} ahead of {up} (last fetch): changes not fed back to upstream yet"
    return (f"{mine} is {ahead} ahead of and {behind} behind {up} (last fetch): changes not fed back to upstream, "
            f"and upstream's new work comes in by a merge (a worktree that merges {up}), not a fast-forward")


# --- records ------------------------------------------------------------------------------------------

def agents_skeleton(name: str, desc: str, checkout: Path) -> str:
    """templates/codes/AGENTS.md: what the code is (--desc) and whether its repository has rules of its own."""
    intro = ([desc.rstrip("。") + "。"] if desc else []) + (
        [texts.word("codes.repo_rules")] if (checkout / "AGENTS.md").is_file() else [])
    return texts.file("codes/AGENTS.md", name=name, checkout=checkout, intro="".join(f"{line}\n" for line in intro))


def log_entry(code: Path, title: str, body: list[str]) -> None:
    log = code / "LOG.md"
    text = log.read_text(encoding="utf-8") if log.is_file() else texts.file("codes/LOG.md", name=code.name)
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
    if args.follow and args.fork is None:
        raise CodeError("--follow goes with --fork (on a fork already added: ./hub codes follow NAME REMOTE)")
    existing = find(name)
    if existing is not None and existing.is_symlink():
        raise CodeError(f"{rel(existing)} is a bare link to a checkout; remove it first (./hub codes remove {name})")
    code = existing or codes_dir().joinpath(*(group.split("/") if group else []), name)
    if existing is not None and group and existing.parent != codes_dir().joinpath(*group.split("/")):
        raise CodeError(f"{name} is already {rel(existing)}, not in group {group}")
    if existing is None and (code.exists() or code.is_symlink()):
        raise CodeError(f"{rel(code)} exists and is not a code (a group or a file)")
    at = codes_dir()
    for part in code.relative_to(codes_dir()).parts[:-1]:
        at = at / part
        if at.is_symlink() or (at.is_dir() and is_code_dir(at)) or (at.exists() and not at.is_dir()):
            raise CodeError(f"{rel(at)} is a code or a file, not a group")

    linked = link_target(code / "main")
    path = Path(args.path).expanduser() if args.path else None
    if args.clone:
        if linked is not None:
            raise CodeError(f"{rel(code)} already has its checkout ({linked}); leave out --clone")
        path = path or hub_root().parent / name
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
    if args.fork is not None:
        return make_fork(code, checkout, url=args.fork, apply=True, follow=args.follow)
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
    names = fetched_remotes(checkout)
    if names:
        res = git(checkout, "fetch", "--quiet", "--multiple", *names, check=False)
        if res.returncode != 0:
            print(f"!! git fetch {' '.join(names)} failed; using what is already fetched ({res.stderr.strip()})",
                  file=sys.stderr)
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
    if fork_note(checkout):
        up = github_slug(out(checkout, "remote", "get-url", "upstream"))
        mine = github_slug(out(checkout, "remote", "get-url", "origin"))
        pr = (f": gh pr create --repo {up[0]}/{up[1]} --head {mine[0]}:{branch}" if up and mine else "")
        if base_remote(checkout) == "upstream":
            print(f"{fork_note(checkout)}. A pull request to upstream only when asked{pr}")
        else:
            own, theirs = remote_default(checkout, "origin"), remote_default(checkout, "upstream")
            if pr and own:
                pr += f", or --head {mine[0]}:{own.split('/', 1)[1]} to offer all of {own}"
            lacks = int(out(target, "rev-list", "--count", f"{theirs}..HEAD") or 0) if theirs else 0
            if lacks:   # cut from the copy's main where it is ahead of upstream's
                pr += (f" ({branch} holds {lacks} commit(s) that {theirs} lacks, and a pull request of it carries "
                       f"them too; for this change alone, cut a branch with --base {theirs})")
            print(f"{fork_note(checkout)}. A pull request for {branch} opens on origin (gh pr create); "
                  f"one to upstream only when asked{pr}")
    try:
        base = default_base(checkout)
    except CodeError:
        base = ""
    uses = read_uses()
    verdict, why, behind = judge_main(checkout, base, uses, code)
    if verdict == "advance":
        print(f"main is {behind} commit(s) behind {base} and can follow it: ./hub codes tidy {args.name} --apply")
    elif verdict == "hold" and behind:
        print(f"main stays {behind} commit(s) behind {base}: {why.split(', ', 1)[-1]}")
    spare = removable_here(checkout, wt, uses, skip=target)
    if spare:
        print(f"{len(spare)} other worktree(s) in {wt} can go ({', '.join(spare)}): ./hub codes tidy {args.name} --apply")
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


def cmd_hold(args: argparse.Namespace) -> int:
    code, checkout, _ = in_use(args.name)
    why = " ".join(args.why.split())
    if not why:
        raise CodeError("--why says what must not change under it (who runs main, and until when)")
    again = (code / HOLD).is_file()
    (code / HOLD).write_text(why + "\n", encoding="utf-8")
    log_entry(code, "main を止めた（./hub codes hold）", [f"- tidy は main を進めない（{describe(checkout)}）: {why}"])
    print(f"{'still held, reason replaced' if again else 'held'}: tidy leaves {rel(code)}/main at {describe(checkout)} "
          f"({rel(code / HOLD)}); ./hub codes unhold {args.name} lets it follow origin again")
    return 0


def cmd_unhold(args: argparse.Namespace) -> int:
    code = find(args.name)
    if code is None or code.is_symlink():
        raise CodeError(f"no code directory {args.name} under codes/")
    held = hold_reason(code)
    if not held:
        raise CodeError(f"{rel(code)}/main is not held")
    (code / HOLD).unlink()
    log_entry(code, "main の止めを外した（./hub codes unhold）", [f"- 外した理由: {held}"])
    print(f"{rel(code)}/main follows origin again at the next ./hub codes tidy --apply")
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
        print(f"{rel(code)} -> {checkout}  [{describe(checkout)}{behind_note(checkout)}]")
        for line in (fork_note(checkout), fork_standing(checkout)):
            if line:
                print(f"    {line}")
        held = "" if code.is_symlink() else hold_reason(code)
        if held:
            print(f"    main held ({HOLD}): {held}")
        wt = None if code.is_symlink() else link_target(code / "worktrees")
        if wt is None:
            print("    no worktrees place" + ("" if code.is_symlink() else f" (./hub codes add {code.name} fills it in)"))
        else:
            print(f"    worktrees -> {wt}")
        for path, what in worktrees_of(checkout):
            where = path.name if wt is not None and path.parent.resolve() == wt else f"elsewhere: {path}"
            print(f"    - {where}  [{what}]")
    return 0


# --- fork ---------------------------------------------------------------------------------------------

GITHUB_RE = re.compile(r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+)/([^/]+?)(?:\.git)?/?$")
FORK_WAIT = 60


def github_slug(url: str) -> tuple[str, str] | None:
    """(owner, repository) of a GitHub remote URL, or None."""
    m = GITHUB_RE.match(url.strip())
    return (m.group(1), m.group(2)) if m else None


def github_url(like: str, owner: str, repo: str) -> str:
    """The URL of OWNER/REPO on GitHub, in the form of LIKE (https or ssh)."""
    if like.startswith("git@github.com:"):
        return f"git@github.com:{owner}/{repo}.git"
    if like.startswith("ssh://"):
        return f"ssh://git@github.com/{owner}/{repo}.git"
    return f"https://github.com/{owner}/{repo}.git"


def gh(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    if not shutil.which("gh"):
        raise CodeError("gh (the GitHub CLI) is not on PATH; give the fork's URL with --url")
    return subprocess.run(["gh", *args], capture_output=True, text=True, cwd=cwd)


def make_fork(code: Path, checkout: Path, owner: str = "", url: str = "", apply: bool = False,
              follow: str = "") -> int:
    """Make CHECKOUT a fork (see the module's docstring): print the plan, or carry it out with APPLY.
    FOLLOW (origin or upstream) sets what it follows."""
    name = code.name
    names = remotes(checkout)
    if "upstream" in names:
        mine, up = out(checkout, "remote", "get-url", "origin"), out(checkout, "remote", "get-url", "upstream")
        if not mine:
            raise CodeError(f"{checkout} has an upstream but no origin; add your copy as origin (git remote add origin URL)")
        pushing = out(checkout, "config", "--get", "remote.pushDefault") == "origin"
        switch = bool(follow) and out(checkout, "config", "--get", FOLLOW) != follow
        if pushing and not switch:
            print(f"{rel(code)} is a fork already: {fork_roles(checkout)}")
            return 0
        if not apply:
            plan = ([] if pushing else [f"send git push to origin {mine} (remote.pushDefault)"])
            plan += [follow_plan(follow)] if switch else []
            print(f"{rel(code)} has upstream {up}; ./hub codes fork {name} --apply would")
            for line in plan:
                print(f"  - {line}")
            return 0
        if not pushing:
            git(checkout, "config", "remote.pushDefault", "origin")
            log_entry(code, "push の先を fork にした（./hub codes fork）", [f"- `remote.pushDefault = origin`（{mine}）。"])
        if switch:
            set_follow(code, checkout, follow, "./hub codes fork")
        print(f"{rel(code)} is a {fork_note(checkout)}")
        return 0
    if "origin" not in names:
        raise CodeError(f"{checkout} has no origin to fork")
    source = out(checkout, "remote", "get-url", "origin")
    slug = github_slug(source)
    create = fork_slug = ""
    me = ""
    if url:
        fork_url = url
        mine = github_slug(url)
        fork_slug = f"{mine[0]}/{mine[1]}" if mine else ""
    else:
        if slug is None:
            raise CodeError(f"origin {source} is not on GitHub; give the URL of your copy with --url")
        res = gh("api", "user", "--jq", ".login")
        me = res.stdout.strip()
        if res.returncode != 0 or not me:
            raise CodeError(f"gh api user failed ({res.stderr.strip()}); log in with gh auth login, or give --url")
        target = owner or me
        if target.lower() == slug[0].lower():
            raise CodeError(f"origin {source} is {target}'s already; there is nothing to fork")
        fork_slug = f"{target}/{slug[1]}"
        res = gh("api", f"repos/{fork_slug}")
        if res.returncode == 0:
            info = json.loads(res.stdout or "{}")
            parent = ((info.get("parent") or {}).get("full_name") or "").lower()
            if not info.get("fork") or parent != f"{slug[0]}/{slug[1]}".lower():
                raise CodeError(f"{fork_slug} exists and is not a fork of {slug[0]}/{slug[1]}; "
                                "say another --owner, or give its URL with --url")
        else:
            create = fork_slug
        fork_url = github_url(source, target, slug[1])
    plan = ([f"create the fork {create} on GitHub (gh repo fork, the default branch only; "
             "a fork of a private repository is private)"] if create else [])
    plan += [f"rename the remote origin ({source}) to upstream" + ("" if follow == "origin" else ": main follows it")
             + "; branches that tracked origin track it",
             f"add origin {fork_url}: git push goes there from every worktree (remote.pushDefault = origin)"]
    if follow:
        plan.append(follow_plan(follow))
    if fork_slug:
        plan.append(f"set gh's default repository to {fork_slug}: gh pr create opens on the fork; "
                    "a pull request to upstream says --repo")
    if not apply:
        print(f"{rel(code)}: ./hub codes fork {name} --apply would")
        for line in plan:
            print(f"  - {line}")
        return 0
    if create:
        cmd = ["repo", "fork", f"{slug[0]}/{slug[1]}", "--clone=false", "--default-branch-only"]
        if owner and owner.lower() != me.lower():
            cmd += ["--org", owner]
        res = gh(*cmd, cwd=hub_root())
        if res.returncode != 0:
            raise CodeError(f"gh repo fork failed: {(res.stderr or res.stdout).strip()}")
        deadline = time.time() + FORK_WAIT       # GitHub makes a fork in the background
        while gh("api", f"repos/{create}").returncode != 0:
            if time.time() > deadline:
                raise CodeError(f"{create} did not appear in {FORK_WAIT} s; run ./hub codes fork {name} --apply again")
            time.sleep(3)
        print(f"forked {slug[0]}/{slug[1]} -> {create}")
    git(checkout, "remote", "rename", "origin", "upstream")
    git(checkout, "remote", "add", "origin", fork_url)
    git(checkout, "config", "remote.pushDefault", "origin")
    for attempt in range(5):                     # a new fork may take a moment to answer a fetch
        res = git(checkout, "fetch", "--quiet", "origin", check=False)
        if res.returncode == 0:
            break
        time.sleep(3 if attempt < 4 else 0)
    else:
        print(f"!! git fetch origin failed: {res.stderr.strip()} (the next tidy fetches it again)", file=sys.stderr)
    if fork_slug and shutil.which("gh"):
        gh("repo", "set-default", fork_slug, cwd=checkout)
    if follow:
        git(checkout, "config", FOLLOW, follow)
    roles = ("push の先、main が追う", "元。変更は PR で返す") if follow == "origin" else ("push の先", "main が追う")
    body = [f"- origin → `{fork_url}`（{roles[0]}）、upstream → `{source}`（{roles[1]}）。"
            + (f"`{create}` を GitHub に作った（gh repo fork、既定の branch だけ）。" if create else ""),
            "- `remote.pushDefault = origin`" + (f"、`{FOLLOW} = {follow}`" if follow else "")
            + "。upstream への PR は依頼されたときだけ `gh pr create --repo ...` で出す。"]
    log_entry(code, "fork にした（./hub codes fork）", body)
    print(f"{rel(code)} is a {fork_note(checkout)}")
    print("  if the hub's AGENTS.md lists this code's origin, write the fork there")
    return 0


def cmd_fork(args: argparse.Namespace) -> int:
    code, checkout, _ = in_use(args.name)
    return make_fork(code, checkout, owner=args.owner, url=args.url, apply=args.apply, follow=args.follow)


def follow_plan(remote: str) -> str:
    """What following REMOTE means, for a plan line."""
    if remote == "origin":
        return (f"follow origin ({FOLLOW} = origin): worktree branches from origin's default branch, work merges "
                "there and tidy advances main to it; upstream gets changes back by pull request when asked")
    return (f"follow upstream ({FOLLOW} = upstream): worktree branches from upstream's default branch and tidy "
            "advances main to it")


def set_follow(code: Path, checkout: Path, remote: str, how: str) -> None:
    """Make the fork at CHECKOUT follow REMOTE (``hubops.follow``) and write it in LOG.md (HOW: the command)."""
    git(checkout, "config", FOLLOW, remote)
    base = remote_default(checkout, remote) or f"{remote} の既定 branch"
    back = ("upstream への PR（変更を返す）は依頼されたときだけ出す。" if remote == "origin" else "")
    log_entry(code, f"追う先を {remote} にした（{how}）",
              [f"- `{FOLLOW} = {remote}`。worktree は `{base}` から切り、tidy は main を `{base}` へ進める。{back}"])


def cmd_follow(args: argparse.Namespace) -> int:
    code, checkout, _ = in_use(args.name)
    if not is_fork(checkout):
        raise CodeError(f"{rel(code)} is not a fork (no upstream remote) and follows origin; "
                        f"./hub codes fork {args.name} --follow {args.remote} makes it one")
    if out(checkout, "config", "--get", FOLLOW) == args.remote:
        print(f"{rel(code)} follows {args.remote} already: {fork_roles(checkout)}")
    else:
        set_follow(code, checkout, args.remote, "./hub codes follow")
        print(f"{rel(code)} is a {fork_note(checkout)}")
    standing = fork_standing(checkout)
    if standing:
        print(f"    {standing}")
    return 0


# --- tidy ---------------------------------------------------------------------------------------------

SOURCE_KEYS = ("source_repo", "package", "executable")
IDLE_DAYS = 14


def worktree_entries(repo: Path) -> list[dict]:
    """Every linked worktree of REPO (the main one left out): path, head, branch, locked, prunable."""
    found: list[dict] = []
    entry: dict = {}
    for line in out(repo, "worktree", "list", "--porcelain").splitlines() + [""]:
        if line.startswith("worktree "):
            entry = {"path": Path(line[len("worktree "):]), "head": "", "branch": "", "locked": False, "prunable": False}
        elif line.startswith("HEAD "):
            entry["head"] = line[5:]
        elif line.startswith("branch "):
            entry["branch"] = line[len("branch refs/heads/"):]
        elif line.startswith("locked"):
            entry["locked"] = True
        elif line.startswith("prunable"):
            entry["prunable"] = True
        elif not line and entry:
            found.append(entry)
            entry = {}
    return found[1:]


def config_files(project: Path) -> list[Path]:
    """The files of a member that may name a simulator's source: its runops.toml / obsops.toml and case files."""
    files = [project / marker for marker in MARKERS if (project / marker).is_file()]
    cases = project / "cases"
    if cases.is_dir():
        files += sorted(cases.glob("*.toml")) + sorted(cases.glob("*/*.toml"))
    return files


def named_paths(project: Path, data: dict) -> list[Path]:
    """The paths that the simulators of a parsed config name (relative ones from the project)."""
    tables = [t for t in (data.get("simulators") or {}).values() if isinstance(t, dict)]
    if isinstance(data.get("simulator"), dict):
        tables.append(data["simulator"])
    paths = []
    for table in tables:
        for key in SOURCE_KEYS:
            value = table.get(key)
            if not isinstance(value, str) or not value or "://" in value or " @ " in value:
                continue
            path = Path(value).expanduser()
            paths.append(Path(os.path.normpath(path if path.is_absolute() else project / path)))
    return paths


class Ref(NamedTuple):
    """A member, a paper or the hub, as tidy reads them."""
    name: str           # the member's name, papers/NAME, or "the hub"
    root: Path          # its real directory
    text: str           # its config files (runops.toml / obsops.toml and the case files), comments included
    paths: list[Path]   # what its simulators' source_repo / package / executable name
    mentions: frozenset[str]   # the absolute paths its tracked scripts and settings write out


class Uses(NamedTuple):
    """What may use a checkout or a worktree: the members, papers and hub, and the Python environments
    in use with the editable installs in each."""
    refs: list[Ref]
    envs: dict[Path, list[str]]                  # environment -> who runs it
    installs: dict[Path, list[tuple[str, Path]]]  # environment -> (distribution, real source directory)


SCRIPT_SUFFIXES = frozenset({".py", ".sh", ".bash", ".zsh", ".mk", ".jl", ".r", ".R", ".m", ".ipynb",
                             ".slurm", ".pbs", ".job"})
SCRIPT_NAMES = frozenset({"Makefile", "makefile", "GNUmakefile", "Justfile", "justfile"})
SCRIPT_BYTES = 512 * 1024
RECORD_PARTS = frozenset({"runs", "results", "_archive", "_retired", ".hub"})   # run records, outputs, set aside
DOC_SUFFIXES = frozenset({".md", ".rst", ".txt", ".tex", ".pdf", ".html"})     # read by people, not run
PATH_CHARS = r"[^\s'\"`;,:()\[\]{}<>|&*?$\\=（）「」『』【】、。，．：；]"
MENTION_RE = re.compile(rf"(?<![A-Za-z0-9._~$}}-])/{PATH_CHARS}+")
ENV_RE = re.compile(r"(/.+?)/bin/(?:python[0-9.]*|activate|pip[0-9.]*)")


def mentions(text: str) -> set[str]:
    """The absolute paths written out in TEXT (a trailing dot or slash dropped)."""
    return {m.rstrip("./") for m in MENTION_RE.findall(text) if len(m.rstrip("./")) > 1}


def script_mentions(root: Path, skip: set[Path] = frozenset()) -> frozenset[str]:
    """The absolute paths written out in the scripts ROOT tracks in git (``git ls-files``: ``*.py``, ``*.sh``,
    Makefiles, notebooks, job scripts): where it may run a checkout's code. Settings and records are left out
    (a member's config files are read as such; a slide's ``card.toml`` or a paper's source list only records
    where things came from), as are run records, outputs and what was set aside (``runs/``, ``results/``,
    ``_archive/``, ``_retired/``, ``.hub/``), files over 512 KiB and the files in SKIP. A directory outside git
    gives nothing."""
    res = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return frozenset()
    found: set[str] = set()
    for name in res.stdout.split("\0"):
        path = Path(name)
        if (not name or RECORD_PARTS.intersection(path.parts[:-1]) or root / path in skip
                or not (path.suffix in SCRIPT_SUFFIXES or path.name in SCRIPT_NAMES)):
            continue
        try:
            if (root / path).stat().st_size <= SCRIPT_BYTES:
                found |= mentions((root / path).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return frozenset(found)


def member_refs() -> list[Ref]:
    """Every member (set-aside ones too) with its config files, the paths they name and its scripts; every
    paper and the hub with their scripts."""
    hub = hub_root()
    refs = []
    for link in member_paths(hub, shelved=True):
        root = link.resolve()
        files = config_files(root)
        texts_, paths = [], []
        for f in files:
            try:
                text = f.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            texts_.append(text)
            try:
                paths += named_paths(root, tomllib.loads(text))
            except tomllib.TOMLDecodeError:
                pass
        refs.append(Ref(link.name, root, "\n".join(texts_), paths, script_mentions(root, set(files))))
    for link in paper_paths(hub, shelved=True):
        if link.exists():
            refs.append(Ref(f"papers/{link.name}", link.resolve(), "", [], script_mentions(link.resolve())))
    refs.append(Ref("the hub", hub.resolve(), "", [], script_mentions(hub)))
    return refs


def uv_tools() -> Path:
    """Where uv keeps its tools' environments."""
    if os.environ.get("UV_TOOL_DIR"):
        return Path(os.environ["UV_TOOL_DIR"])
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "uv" / "tools"


def is_environment(path: Path) -> bool:
    return (path / "pyvenv.cfg").is_file() or (path / "conda-meta").is_dir()


def editable_installs(env: Path) -> list[tuple[str, Path]]:
    """(distribution, real source directory) of each editable install in the Python environment ENV:
    ``direct_url.json`` (pip, uv) and the older ``*.egg-link``."""
    found = []
    for site_dir in env.glob("lib/python*/site-packages"):
        for meta in site_dir.glob("*.dist-info/direct_url.json"):
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            url = data.get("url", "") if isinstance(data, dict) else ""
            if (data.get("dir_info") or {}).get("editable") and url.startswith("file://"):
                source = Path(os.path.realpath(unquote(urlparse(url).path)))
                found.append((meta.parent.name.removesuffix(".dist-info"), source))
        for link in site_dir.glob("*.egg-link"):
            try:
                first = link.read_text(encoding="utf-8").splitlines()[:1]
            except OSError:
                continue
            if first and first[0].strip():
                found.append((link.stem, Path(os.path.realpath(first[0].strip()))))
    return found


def read_uses() -> Uses:
    """The members, papers and hub, and the Python environments in use: the ``.venv`` of each member and
    paper (``uv run`` uses it), those whose ``bin/python`` (or ``activate``, ``pip``) a config or a script
    names, the user site (every python the user runs sees it) and uv's tools."""
    refs = member_refs()
    envs: dict[Path, list[str]] = {}

    def add(env: Path, who: str) -> None:
        env = Path(os.path.realpath(env))
        if who not in envs.setdefault(env, []):
            envs[env].append(who)

    for ref in refs:
        if is_environment(ref.root / ".venv"):   # what uv run uses there without naming it
            add(ref.root / ".venv", ref.name)
        for path in ref.paths:
            if path.parent.name == "bin" and is_environment(path.parent.parent):
                add(path.parent.parent, ref.name)
        for path in ref.mentions | mentions(ref.text):
            match = ENV_RE.fullmatch(path)
            if match and is_environment(Path(match.group(1))):
                add(Path(match.group(1)), ref.name)
    add(Path(site.getuserbase()), "the user site")
    if uv_tools().is_dir():
        for env in sorted(uv_tools().iterdir()):
            if env.is_dir():
                add(env, f"uv tool {env.name}")
    return Uses(refs, envs, {env: editable_installs(env) for env in envs})


def home_short(path: Path) -> str:
    home = str(Path.home())
    return "~" + str(path)[len(home):] if str(path) == home or str(path).startswith(home + "/") else str(path)


def installed(real: Path, uses: Uses) -> list[str]:
    """The environments in use that hold an editable install of the code at REAL (or of a directory in it)."""
    found = []
    for env, who in uses.envs.items():
        dists = [d for d, source in uses.installs.get(env, []) if source == real or real in source.parents]
        if dists:
            found.append(f"{', '.join(dists)} installed editable in {home_short(env)} (used by {', '.join(who)})")
    return found


def users(path: Path, uses: Uses) -> list[str]:
    """The members that hold, name or mention the worktree at PATH, the papers and scripts that mention it,
    and the environments in use that hold an editable install of it."""
    real = Path(os.path.realpath(path))
    forms = {str(path), str(real)}
    pattern = re.compile("|".join(re.escape(f) for f in forms) + r"(?![A-Za-z0-9._-])")
    names = []
    for ref in uses.refs:
        inside = real == ref.root or ref.root in real.parents
        named = any(p == real or real in p.parents or p == path or path in p.parents for p in ref.paths)
        written = any(m == f or m.startswith(f + "/") for m in ref.mentions for f in forms)
        if inside or named or written or pattern.search(ref.text):
            names.append(ref.name + (" (inside it)" if inside else ""))
    return names + installed(real, uses)


def idle_days(path: Path) -> float:
    """Days since the last commit of the worktree or the last change of its index, whichever is later."""
    stamp = int(out(path, "log", "-1", "--format=%ct") or 0)
    index = out(path, "rev-parse", "--git-path", "index")
    if index:
        file = Path(index) if Path(index).is_absolute() else path / index
        if file.exists():
            stamp = max(stamp, int(file.stat().st_mtime))
    return (time.time() - stamp) / 86400


def judge(checkout: Path, base: str, wt: dict, uses: Uses, days: float) -> tuple[str, str]:
    """('remove' | 'decide' | 'keep' | 'prune', why) for one worktree. The cheap checks go first, so
    ``git status`` (slow on a large tree) runs only for a worktree that could go."""
    path = wt["path"]
    if wt["prunable"] or not path.is_dir():
        return "prune", "its directory is gone (git worktree prune drops the entry)"
    if wt["locked"]:
        return "keep", "locked"
    used = users(path, uses)
    if used:
        return "keep", "used by " + ", ".join(used)
    head = wt["head"]
    into = next((b for b in merged_bases(checkout, base)
                 if git(checkout, "merge-base", "--is-ancestor", head, b, check=False).returncode == 0), "")
    merged = bool(into)
    if not merged:
        only = out(checkout, "rev-list", "--count", head, "--not", "--remotes") or "?"
        if only != "0":
            return "keep", f"{only} commit(s) only here"
    idle = idle_days(path)
    if merged and idle < days:
        return "keep", f"in {into} and clean, but touched {idle:.0f} day(s) ago (--days {days:g})"
    changes = git(path, "--no-optional-locks", "status", "--porcelain", check=False).stdout.splitlines()
    if changes:
        return "keep", f"{len(changes)} uncommitted change(s)"
    if merged:
        return "remove", f"in {into}, clean, nothing uses it, idle {idle:.0f} days"
    remote = (out(checkout, "branch", "-r", "--contains", head).splitlines() or ["origin"])[0].strip()
    return "decide", f"on {remote} but not in {base or 'the default branch'}; clean, unnamed, idle {idle:.0f} days"


FETCH_SECONDS = 60


def fetch_all(checkouts: list[Path]) -> dict[Path, str]:
    """Fetch origin (and upstream in a fork) in every checkout at once; {checkout: what went wrong} for those
    that failed."""
    from concurrent.futures import ThreadPoolExecutor

    def one(checkout: Path) -> tuple[Path, str]:
        names = fetched_remotes(checkout)
        if not names:
            return checkout, ""
        try:
            res = subprocess.run(["git", "-C", str(checkout), "fetch", "--quiet", "--multiple", *names],
                                 capture_output=True,
                                 text=True, timeout=FETCH_SECONDS, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        except subprocess.TimeoutExpired:
            return checkout, f"no answer in {FETCH_SECONDS} s"
        return checkout, "" if res.returncode == 0 else (res.stderr.strip().splitlines() or ["failed"])[-1]

    with ThreadPoolExecutor(max_workers=8) as pool:
        return {c: why for c, why in pool.map(one, checkouts) if why}


def removable_here(checkout: Path, place: Path, uses: Uses, skip: Path | None = None) -> list[str]:
    """Names of the worktrees in PLACE that tidy would remove now (origin as already fetched)."""
    try:
        base = default_base(checkout)
    except CodeError:
        return []
    names = []
    for wt in worktree_entries(checkout):
        if wt["path"] == skip or not wt["path"].parent.exists() or wt["path"].parent.resolve() != place:
            continue
        if judge(checkout, base, wt, uses, IDLE_DAYS)[0] == "remove":
            names.append(wt["path"].name)
    return names


HOLD = "main.hold"   # codes/NAME/main.hold: tidy leaves main where it is, for the reason written in it


def hold_reason(code: Path | None) -> str:
    if code is None:
        return ""
    try:
        return " ".join((code / HOLD).read_text(encoding="utf-8").split()) or "no reason written"
    except (FileNotFoundError, NotADirectoryError):
        return ""


def main_users(checkout: Path, uses: Uses, links: tuple[Path, ...] = ()) -> list[str]:
    """What runs the code of CHECKOUT, so that advancing it changes what they get:
    - a member whose config value names the checkout, or a path in it that the branch carries (not in one of
      its linked worktrees, which have a HEAD of their own, and not ignored by git: a worktree removed since,
      a build or a cache). A comment names no source, so it does not count here;
    - a member, paper or the hub whose scripts name such a path inside the checkout (as CHECKOUT, its real
      path or one of LINKS, such as ``codes/NAME/main``) that is there and is not a document. The checkout
      alone does not count: lists of directories name it without running it;
    - a Python environment in use that holds an editable install of the checkout (or of a directory in it).
    A build in the checkout does not count: it changes only when built again."""
    real = Path(os.path.realpath(checkout))
    inner = [Path(os.path.realpath(wt["path"])) for wt in worktree_entries(checkout)]
    seen: dict[Path, bool] = {}

    def carried(named: Path) -> bool:
        if named not in seen:
            if named == real:
                seen[named] = True
            elif real not in named.parents or any(named == w or w in named.parents for w in inner):
                seen[named] = False
            else:
                seen[named] = git(checkout, "check-ignore", "--quiet", str(named.relative_to(real)),
                                  check=False).returncode != 0
        return seen[named]

    forms = {str(checkout), str(real), *map(str, links)}
    names = []
    for ref in uses.refs:
        if any(carried(Path(os.path.realpath(path))) for path in ref.paths):
            names.append(ref.name)
            continue
        for mention in sorted(m for m in ref.mentions if any(m.startswith(f + "/") for f in forms)):
            named = Path(os.path.realpath(os.path.normpath(mention)))
            if named == real or named.suffix in DOC_SUFFIXES or not named.exists():
                continue   # the checkout itself (a list of directories), a document, or not a path after all
            if carried(named):
                names.append(f"{ref.name} (a script names {named.relative_to(real)})")
                break
    return (["named by " + ", ".join(names)] if names else []) + installed(real, uses)


def judge_main(checkout: Path, base: str, uses: Uses, code: Path | None = None) -> tuple[str, str, int]:
    """('advance' | 'current' | 'hold', why, commits behind) for the checkout itself (``main``) of CODE."""
    if not base:
        return "hold", "no default branch to follow", 0
    branch = out(checkout, "symbolic-ref", "--quiet", "--short", "HEAD")
    wanted = base.split("/", 1)[1] if "/" in base else base
    if branch != wanted:
        return "hold", f"on {branch or 'a detached HEAD'}, not {wanted}", 0
    behind = int(out(checkout, "rev-list", "--count", f"HEAD..{base}") or 0)
    ahead = int(out(checkout, "rev-list", "--count", f"{base}..HEAD") or 0)
    if ahead:
        return "hold", f"{ahead} commit(s) on {branch} that {base} lacks", behind
    if not behind:
        return "current", f"up to date with {base}", 0
    held = hold_reason(code)
    if held:
        return "hold", f"{behind} behind {base}, held ({rel(code / HOLD)}): {held}", behind
    used = main_users(checkout, uses, (code / "main",) if code is not None else ())
    if used:
        return "hold", f"{behind} behind {base}, but " + "; ".join(used), behind
    changes = git(checkout, "--no-optional-locks", "status", "--porcelain", "--untracked-files=no",
                  check=False).stdout.splitlines()
    if changes:
        return "hold", f"{behind} behind {base}, but {len(changes)} uncommitted change(s)", behind
    return "advance", f"{behind} commit(s) behind {base}, clean, nothing uses it", behind


def cmd_tidy(args: argparse.Namespace) -> int:
    if args.elsewhere and not args.apply:
        raise CodeError("--elsewhere goes with --apply")
    if args.topic and not args.name:
        raise CodeError("TOPIC goes after NAME")
    days = args.days if args.days is not None else (0.0 if args.topic else IDLE_DAYS)
    codes = [in_use(args.name)] if args.name else []
    if not args.name:
        for entry in entries():
            if not entry.is_symlink() and link_target(entry / "main") and link_target(entry / "worktrees"):
                codes.append(in_use(entry.name))
    sys.stdout.reconfigure(line_buffering=True)
    uses = read_uses()
    failed = {} if args.no_fetch else fetch_all([checkout for _, checkout, _ in codes])
    removable = advancing = 0
    for code, checkout, place in codes:
        if checkout in failed:
            print(f"!! {rel(code)}: git fetch {' '.join(fetched_remotes(checkout))}: {failed[checkout]}; "
                  "judging from what is already fetched",
                  file=sys.stderr, flush=True)
        try:
            base = default_base(checkout)
        except CodeError:
            base = ""
        head = judge_main(checkout, base, uses, code)
        rows = []
        for wt in worktree_entries(checkout):
            here = wt["path"].parent.resolve() == place if wt["path"].parent.exists() else False
            if args.topic and not (here and wt["path"].name == args.topic):
                continue
            verdict, why = judge(checkout, base, wt, uses, days)
            rows.append((verdict, wt, why, here))
        if not rows and args.topic:
            raise CodeError(f"{rel(code)} has no worktree {args.topic} in {place}")
        print(f"{rel(code)} -> {checkout}  ({len(rows)} worktree(s))")
        print(f"  {head[0]:<8}(main)  [{describe(checkout)}] {head[1]}")
        order = {"remove": 0, "prune": 1, "decide": 2, "keep": 3}
        for verdict, wt, why, here in sorted(rows, key=lambda r: (order[r[0]], not r[3], str(r[1]["path"]))):
            name = wt["path"].name if here else f"{wt['path']} (elsewhere)"
            what = f"{wt['branch'] or 'detached'} {wt['head'][:7]}"
            print(f"  {verdict:<7}{name}  [{what}] {why}")
        if not args.apply:
            removable += sum(1 for v, _, _, here in rows if v in ("remove", "prune") and here)
            advancing += head[0] == "advance"
            continue
        removed, body = [], []
        if head[0] == "advance":
            before = out(checkout, "rev-parse", "--short", "HEAD")
            res = git(checkout, "merge", "--ff-only", "--quiet", base, check=False)
            if res.returncode == 0:
                after = out(checkout, "rev-parse", "--short", "HEAD")
                print(f"  advanced main {before} -> {after}")
                log_entry(code, f"main を {base.split('/', 1)[0]} に進めた（./hub codes tidy --apply）",
                          [f"- `{checkout}` を `{base}` へ fast-forward した（{before} → {after}、{head[2]} commit）。"])
            else:
                print(f"  !! left main at {before}: {(res.stderr or res.stdout).strip()}", file=sys.stderr)
        if any(v == "prune" for v, *_ in rows):
            git(checkout, "worktree", "prune", check=False)
            body.append("- 消えていた worktree の記録を `git worktree prune` で外した。")
        for verdict, wt, why, here in rows:
            if verdict != "remove" or not (here or args.elsewhere):
                continue
            path, branch = wt["path"], wt["branch"]
            res = git(checkout, "worktree", "remove", str(path), check=False)
            if res.returncode != 0:
                print(f"  !! left {path}: {(res.stderr or res.stdout).strip()}", file=sys.stderr)
                continue
            gone = ""
            if branch and git(checkout, "branch", "-D", branch, check=False).returncode == 0:
                gone = f"、branch `{branch}` も消した"
            work = code / "working" / path.name
            if here and work.is_dir() and not any(work.iterdir()):
                work.rmdir()
            removed.append(path)
            body.append(f"- `{path}`（{branch or 'detached'} {wt['head'][:7]}）を消した{gone}: {why}。")
            print(f"  removed {path}")
        if body:
            log_entry(code, "worktree の片付け（./hub codes tidy --apply）", body)
    if not args.apply:
        target = " ".join(x for x in (args.name, args.topic) if x)
        print(f"{removable} to remove or prune in the worktrees places: ./hub codes tidy {target + ' ' if target else ''}--apply"
              if removable else "nothing to remove in the worktrees places")
        if advancing:
            print(f"{advancing} checkout(s) (main) behind origin to fast-forward with --apply")
        print("decide: on origin but not merged (ask whoever owns the branch); keep: used by a project, paper, script "
              "or Python environment, uncommitted, commits only here, recent or locked. Worktrees elsewhere go only "
              "with --apply --elsewhere. (main): advance follows origin with --apply; hold: used (as above), "
              f"held by {HOLD} (./hub codes hold), changed, ahead or on another branch.")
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
    p.add_argument("--fork", nargs="?", const="", default=None, metavar="URL",
                   help="then make it a fork (./hub codes fork NAME --apply); URL: a copy that exists")
    p.add_argument("--follow", choices=FOLLOWED, default="", help="with --fork: the remote it follows (default upstream)")
    p.add_argument("--desc", default="", help="one line: what it is and who uses it (required for a new code)")
    p = sub.add_parser("worktree", help="cut worktrees/TOPIC on a new branch (and working/TOPIC/)")
    p.add_argument("name", help="NAME of the code")
    p.add_argument("topic", help="TOPIC: the directory under worktrees/ and working/")
    p.add_argument("--branch", default="", help="branch name (default TOPIC; an existing branch is checked out)")
    p.add_argument("--base", default="", help="where the new branch starts (default the default branch of the "
                                             "remote it follows: origin, upstream in a fork unless it follows origin)")
    p = sub.add_parser("fork", help="make the checkout a fork: push to your copy (origin), follow the original "
                                    "(upstream) or the copy (--follow origin); prints the plan unless --apply")
    p.add_argument("name", help="NAME of the code")
    p.add_argument("--owner", default="", help="the account or organization to fork into (default: gh's user)")
    p.add_argument("--url", default="", help="the URL of a copy that exists (nothing is created on GitHub)")
    p.add_argument("--follow", choices=FOLLOWED, default="", help="the remote it follows (default upstream)")
    p.add_argument("--apply", action="store_true", help="carry it out")
    p = sub.add_parser("follow", help="what a fork follows: origin (work merges into the copy, fed back to upstream "
                                      "by pull request) or upstream (the default); sets hubops.follow at once")
    p.add_argument("name", help="NAME of the code")
    p.add_argument("remote", choices=FOLLOWED, help="origin or upstream")
    p = sub.add_parser("remove", help="drop the links main and worktrees; the checkout, worktrees and records stay")
    p.add_argument("name", help="NAME of the code")
    p = sub.add_parser("hold", help=f"keep main where it is: tidy will not advance it ({HOLD} holds the reason)")
    p.add_argument("name", help="NAME of the code")
    p.add_argument("--why", required=True, help="what must not change under it (who runs main, until when)")
    p = sub.add_parser("unhold", help="let tidy advance main again")
    p.add_argument("name", help="NAME of the code")
    p = sub.add_parser("tidy", help="which worktrees can go (merged, clean, used by nothing, idle); --apply removes them")
    p.add_argument("name", nargs="?", default="", help="NAME of one code (default: every code)")
    p.add_argument("topic", nargs="?", default="", help="TOPIC: only worktrees/TOPIC (its age does not count)")
    p.add_argument("--apply", action="store_true", help="remove the worktrees marked remove (and prune the gone ones)")
    p.add_argument("--elsewhere", action="store_true", help="with --apply: also those outside the code's worktrees place")
    p.add_argument("--no-fetch", action="store_true", help="judge from what is already fetched")
    p.add_argument("--days", type=float, default=None,
                   help=f"idle days before a merged worktree can go (default {IDLE_DAYS}; 0 with TOPIC)")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "add":
            return cmd_add(args)
        if args.cmd == "worktree":
            return cmd_worktree(args)
        if args.cmd == "fork":
            return cmd_fork(args)
        if args.cmd == "follow":
            return cmd_follow(args)
        if args.cmd == "remove":
            return cmd_remove(args)
        if args.cmd == "tidy":
            return cmd_tidy(args)
        if args.cmd == "hold":
            return cmd_hold(args)
        if args.cmd == "unhold":
            return cmd_unhold(args)
        return cmd_list(args)
    except CodeError as exc:
        print(f"!! {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
