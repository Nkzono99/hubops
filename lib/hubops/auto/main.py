"""The command line of ``./hub auto``."""
from __future__ import annotations

import argparse
import os
import sys

from .base import AutoError, SUBMIT_KINDS
from .jobs import shim
from . import relay
from .loop import loop
from .cmd_people import (
    cmd_approve, cmd_cancel, cmd_claim, cmd_digest, cmd_disable, cmd_enable, cmd_hold, cmd_kick, cmd_log, cmd_pause,
    cmd_proposals, cmd_reject, cmd_release, cmd_report, cmd_resume, cmd_start, cmd_status, cmd_stop, cmd_tick,
    cmd_usage)
from .cmd_agent import cmd_defer, cmd_propose, cmd_submit
from .cmd_research import cmd_cancel_own, cmd_finish, cmd_readers, cmd_research, cmd_tell


USAGE = """usage: ./hub auto COMMAND [args]

for people (any login node; the state lives in auto/ on the shared file system)
  status                       loop, budget used, claims, holds, questions, proposals (default)
  start [--foreground]         start the loop in a detached tmux session on this node (hub-auto-<hub>-xxxx)
  pause [--now] [--wait]       let the running agent finish, then wait (--now: stop it too; --wait: return
                               only when no tick or agent runs, e.g. before editing a charter or config.toml)
  resume                       go on; starts the loop on this node when none is running
  stop [--now] [--force]       end the loop (--force: also kill it when it runs on this node)
  kick                         run the next tick now instead of at the next interval
  tick [--dry-run] [--project P] [--no-agent] [--no-sync]
                               one tick in this terminal (--dry-run: only show the worklist)
  usage [--days N] [--no-runs] what auto did: ticks, agents, submissions, questions, claims, and who
                               wrote up the runs that finished (auto, people, nobody)
  enable NAME [--no-analyze] [--no-continue] [--no-derive] [--no-branch] [--total CORE_H]
  disable NAME                 choose the projects auto works on (auto/config.toml)
  hold TARGET --why TEXT [--submits-only]
                               keep auto away from PROJECT or PROJECT/RUN (--submits-only: it still
                               analyses and writes up, but submits nothing there);  unhold TARGET
  claim PROJECT/RUN --why TEXT [--hours H] [--session TEXT]
                               hold one run for yourself until H hours (default 12) after it finishes
  release PROJECT/RUN | --all  drop claims; also lets auto try a deferred or given-up run again
  proposals [--all]            proposals waiting for you, with the state of their runs now (--all: closed ones too)
  approve N [--yes]            submit the runs of proposal N (or let the next tick make them)
  reject N [--keep-runs]       drop proposal N (and delete its created runs)
                               (a tick closes an open proposal whose runs were all submitted or deleted without it)
  cancel [--yes]               runo cancel every simulation auto submitted that waits or runs
  report [-n N]                the last N tick reports
  digest [--no-send] [--to ADDRESS]
                               write and send the daily mail now ([digest] in auto/config.toml; the loop sends
                               it once a day at "at"); --no-send only writes auto/digest/DATE/mail.md
  log [-f] [-n N]              the loop's own log

research mode (a project with mode = "research" and a [research.NAME] table in auto/config.toml)
  research init NAME           make research/CHARTER.md (skeleton), PLAN.md, INBOX.md, weekly/ (never overwrites)
  research status NAME         the project's research budget and state
  research finish NAME --why TEXT
                               end the research before the term does: nothing more is submitted, the final
                               report follows when the agent's own runs are done
  research extend NAME --end DATE [--term CORE_H] [--week CORE_H]
                               after the final report (or to take back a finish): a new end and limits; the
                               report moves to research/reports/ (not while a tick runs)
  research close NAME          after the final report: back to the safety net
  tell NAME TEXT               add a dated line to NAME's research/INBOX.md; the next tick reads it
  readers [--check [NAME...]]  the agents ([agents.NAME]), the roles that use them ([roles], review, directions)
                               and which are left out; --check asks each for one word and lifts or sets the leave-out

for the agent inside a tick (run in its project)
  submit RUN... --kind continue|derive|approved|branch|research|smoke --basis TEXT [--proposal N]
                [--branch-of RUN] [--smoke RUN] [--check] [--supersedes N]...
  cancel-own RUN... --why TEXT  stop auto's own waiting or running runs (research-mode projects)
  finish --why TEXT            research mode: the charter's way to end is met (the picture is drawn, the term's
                               core-hours are spent); nothing more is submitted and the final report follows
  propose --kind continue|derive|other --title TEXT --why TEXT [--run RUN]... [--core-h N] [--supersedes N]...
                               (--supersedes N: this proposal or submission takes the place of open proposal N,
                               which is closed)
  defer RUN... --why TEXT      leave runs to the person (a question); release lifts it
"""

# ---------------------------------------------------------------- main

def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="./hub auto", add_help=False)
    sub = top.add_subparsers(dest="command")
    sub.add_parser("status")
    sub.add_parser("help")
    p = sub.add_parser("start")
    p.add_argument("--foreground", action="store_true")
    sub.add_parser("loop")
    p = sub.add_parser("pause")
    p.add_argument("--now", action="store_true")
    p.add_argument("--wait", action="store_true")
    sub.add_parser("resume")
    p = sub.add_parser("stop")
    p.add_argument("--now", action="store_true")
    p.add_argument("--force", action="store_true")
    sub.add_parser("kick")
    p = sub.add_parser("tick")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--project", default="")
    p.add_argument("--no-agent", action="store_true")
    p.add_argument("--no-sync", action="store_true")
    p = sub.add_parser("enable")
    p.add_argument("name")
    p.add_argument("--no-analyze", action="store_true")
    p.add_argument("--no-continue", action="store_true")
    p.add_argument("--no-derive", action="store_true")
    p.add_argument("--no-branch", action="store_true")
    p.add_argument("--total", type=float, default=0)
    p = sub.add_parser("disable")
    p.add_argument("name")
    for name in ("hold", "unhold"):
        p = sub.add_parser(name)
        p.add_argument("target")
        p.add_argument("--why", default="")
        if name == "hold":
            p.add_argument("--submits-only", action="store_true")
    p = sub.add_parser("claim")
    p.add_argument("target")
    p.add_argument("--hours", type=float, default=None)
    p.add_argument("--why", default="")
    p.add_argument("--session", default="")
    p = sub.add_parser("usage")
    p.add_argument("--days", type=float, default=7)
    p.add_argument("--no-runs", action="store_true")
    p = sub.add_parser("release")
    p.add_argument("target", nargs="?", default="")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("proposals")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("approve")
    p.add_argument("number", type=int)
    p.add_argument("--yes", "-y", action="store_true")
    p = sub.add_parser("reject")
    p.add_argument("number", type=int)
    p.add_argument("--keep-runs", action="store_true")
    p = sub.add_parser("cancel")
    p.add_argument("--yes", "-y", action="store_true")
    p = sub.add_parser("digest")
    p.add_argument("--no-send", action="store_true")
    p.add_argument("--to", default="")
    p = sub.add_parser("report")
    p.add_argument("-n", type=int, default=1)
    p = sub.add_parser("log")
    p.add_argument("-f", "--follow", action="store_true")
    p.add_argument("-n", type=int, default=40)
    p = sub.add_parser("research")
    p.add_argument("action", choices=["init", "status", "finish", "extend", "close"])
    p.add_argument("name")
    p.add_argument("--why", default="")
    p.add_argument("--end", default="")
    p.add_argument("--term", type=float, default=None)
    p.add_argument("--week", type=float, default=None)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("finish")
    p.add_argument("--why", required=True)
    p.add_argument("--project", default="")
    p = sub.add_parser("tell")
    p.add_argument("name")
    p.add_argument("text")
    p = sub.add_parser("readers")
    p.add_argument("--check", action="store_true")
    p.add_argument("names", nargs="*")
    p = sub.add_parser("cancel-own")
    p.add_argument("runs", nargs="+")
    p.add_argument("--why", required=True)
    p.add_argument("--project", default="")
    p = sub.add_parser("submit")
    p.add_argument("runs", nargs="+")
    p.add_argument("--kind", required=True, choices=list(SUBMIT_KINDS))
    p.add_argument("--smoke", default="")
    p.add_argument("--basis", default="")
    p.add_argument("--proposal", type=int)
    p.add_argument("--branch-of", default="")
    p.add_argument("--project", default="")
    p.add_argument("--check", action="store_true")
    p.add_argument("--supersedes", type=int, action="append", default=[])
    p = sub.add_parser("propose")
    p.add_argument("--kind", required=True, choices=["continue", "derive", "other"])
    p.add_argument("--title", required=True)
    p.add_argument("--why", required=True)
    p.add_argument("--run", action="append", default=[])
    p.add_argument("--core-h", type=float, default=0)
    p.add_argument("--project", default="")
    p.add_argument("--supersedes", type=int, action="append", default=[])
    p = sub.add_parser("defer")
    p.add_argument("runs", nargs="+")
    p.add_argument("--why", required=True)
    p.add_argument("--project", default="")
    return top


def main(argv: list[str]) -> int:
    if argv[:1] == ["shim"]:
        return shim(argv[1], argv[2:])
    if not argv:
        argv = ["status"]
    if argv[0] in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if relay.relaying() and argv[0] in relay.COMMANDS:
        try:   # the loop runs it outside the agent's sandbox (relay.py)
            return relay.ask(argv)
        except AutoError as exc:
            print(f"hub auto: {exc}", file=sys.stderr)
            return 2
    try:
        args = parser().parse_args(argv)
    except SystemExit as exc:
        print(USAGE, file=sys.stderr)
        return int(exc.code or 2)
    if os.environ.get(relay.RELAYED):
        mine = os.environ.get("HUB_AUTO_PROJECT", "")
        if args.command not in relay.COMMANDS or (getattr(args, "project", "") or mine) != mine:
            print(f"hub auto: the loop runs {', '.join(relay.COMMANDS)} for an agent, in its project {mine} only",
                  file=sys.stderr)
            return 2
    commands = {
        "status": cmd_status, "start": cmd_start, "loop": lambda _: loop(), "pause": cmd_pause,
        "resume": cmd_resume, "stop": cmd_stop, "kick": cmd_kick, "tick": cmd_tick, "enable": cmd_enable,
        "disable": cmd_disable, "hold": lambda a: cmd_hold(a, True), "unhold": lambda a: cmd_hold(a, False),
        "claim": cmd_claim, "release": cmd_release, "proposals": cmd_proposals, "approve": cmd_approve,
        "reject": cmd_reject, "cancel": cmd_cancel, "report": cmd_report, "log": cmd_log,
        "submit": cmd_submit, "propose": cmd_propose, "defer": cmd_defer, "usage": cmd_usage,
        "research": cmd_research, "tell": cmd_tell, "cancel-own": cmd_cancel_own, "readers": cmd_readers,
        "finish": cmd_finish, "digest": cmd_digest,
    }
    try:
        return commands[args.command](args)
    except AutoError as exc:
        print(f"hub auto: {exc}", file=sys.stderr)
        return 2
