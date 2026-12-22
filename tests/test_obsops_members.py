"""obsops projects (satellite data analysis, ``obsops.toml``, ``obso``) as members of a hub."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from helpers import REPO, load, member

# A stand-in for runo and obso: prints its name and arguments, or with --json the arguments as JSON.
FAKE_TOOL = """#!/bin/sh
last=""
for arg in "$@"; do last=$arg; done
if [ "$last" = --json ]; then
  printf '[{"id": "R20261203-0001", "status": "completed", "run_dir": "results/t/R20261203-0001", "argv": "%s"}]\\n' "$*"
else
  echo "$(basename "$0") $*"
fi
"""


class MemberTypeTest(unittest.TestCase):
    """The table of member types: what differs between a runops and an obsops project is named once."""

    def test_the_marker_names_the_type_and_the_type_its_tool_and_ways(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hub = Path(tmp.name).resolve() / "hub"
        hub.mkdir()
        projects = load("projects", hub)
        runs, data = member(hub, "sim"), member(hub, "sat", marker="obsops.toml")
        self.assertEqual((projects.member_type(runs).name, projects.member_type(data).name), ("runops", "obsops"))
        self.assertEqual((projects.member_tool(runs), projects.member_tool(data)), ("runo", "obso"))
        self.assertIsNone(projects.member_type(hub))
        self.assertEqual(projects.MARKERS, {"runops.toml": "runo", "obsops.toml": "obso"})
        self.assertIs(projects.type_of_tool("obso"), projects.OBSOPS)
        self.assertIs(projects.type_of_tool(None), projects.RUNOPS)       # a member of unknown type: as runops
        runops, obsops = projects.RUNOPS, projects.OBSOPS
        self.assertTrue(runops.simulation_runs and runops.safety_net and runops.deploys_skills and runops.has_origin)
        self.assertFalse(obsops.simulation_runs or obsops.safety_net or obsops.deploys_skills or obsops.has_origin)
        self.assertEqual((runops.list_flags, obsops.list_flags), (("--all", "--scratch"), ()))
        self.assertEqual((runops.run_job, obsops.run_job), ("submit/job.sh", "log/job.sh"))
        for kind in projects.MEMBER_TYPES:
            self.assertTrue((REPO / "templates" / kind.section_file).is_file(), kind.section_file)


class ObsopsMemberTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        res = self.run_hub(REPO / "hub", "init", str(self.hub))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.bin = self.hub.parent / "bin"
        self.bin.mkdir()
        (self.bin / "python").symlink_to(sys.executable)
        for tool in ("runo", "obso"):
            (self.bin / tool).write_text(FAKE_TOOL, encoding="utf-8")
            (self.bin / tool).chmod(0o755)
        self.path = str(self.bin) + os.pathsep + os.environ["PATH"]

    def run_hub(self, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        if hasattr(self, "path"):
            env["PATH"] = self.path
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=env)

    def test_an_obsops_project_is_a_member_worked_with_obso(self) -> None:
        member(self.hub, "sim")
        member(self.hub, "obs", "obsops.toml")
        projects = load("projects", self.hub)
        self.assertEqual(projects.member_paths(self.hub), [self.hub / "projects/obs", self.hub / "projects/sim"])
        self.assertEqual(projects.member_tool(self.hub / "projects/obs"), "obso")
        self.assertEqual(projects.member_tool(self.hub / "projects/sim"), "runo")
        self.assertIsNone(projects.member_tool(self.hub.parent))

    def test_attach_without_sim_and_detach(self) -> None:
        project = self.hub.parent / "analysis_x"
        project.mkdir()
        (project / "obsops.toml").write_text("[project]\n", encoding="utf-8")
        (project / "AGENTS.md").write_text("# x\n", encoding="utf-8")
        res = self.run_hub(self.hub / "hub", "attach", "obs", str(project), "--desc", "goal")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("| `projects/obs/` | obsops | goal |", (self.hub / "AGENTS.md").read_text(encoding="utf-8"))
        agents = (project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("## runops hub", agents)
        self.assertIn("obsops project (satellite data analysis)", agents)
        self.assertNotIn("runo note", agents)
        res = self.run_hub(self.hub / "hub", "detach", "obs")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertFalse((self.hub / "projects/obs").is_symlink())
        self.assertTrue(project.is_dir())

    def test_new_obsops_project_runs_obso_init(self) -> None:
        obso = self.bin / "obso"
        obso.write_text('#!/bin/sh\n[ "$1" = init ] && touch "$2/obsops.toml" "$2/AGENTS.md" && echo "init $*"\n',
                        encoding="utf-8")
        res = self.run_hub(self.hub / "hub", "new", "demo", "obsops", "--desc", "goal")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("--name demo --description goal", res.stdout)
        project = self.hub.parent / "project_demo"
        self.assertEqual((self.hub / "projects/demo").resolve(), project)
        self.assertIn("obsops project (satellite data analysis)", (project / "AGENTS.md").read_text(encoding="utf-8"))

    def test_hub_commands_call_the_tool_of_each_member(self) -> None:
        member(self.hub, "sim")
        member(self.hub, "obs", "obsops.toml")
        res = self.run_hub(self.hub / "hub", "list")
        self.assertIn("runo list", res.stdout)
        self.assertIn("obso list", res.stdout)
        res = self.run_hub(self.hub / "hub", "update")
        self.assertIn("runo update", res.stdout)
        self.assertNotIn("obso update", res.stdout)
        self.assertIn("obsops project: nothing to update here", res.stdout)

    def test_status_leaves_the_runops_list_flags_out_for_obso(self) -> None:
        project = member(self.hub, "obs", "obsops.toml")
        status = load("status", self.hub)
        with patch.dict(os.environ, PATH=self.path):
            code, data = status.runo_json(project, ["list", "--all", "--scratch", "--brief"])
            self.assertEqual(code, 0)
            self.assertEqual(data[0]["argv"], "list --brief --json")
            sim = member(self.hub, "sim")
            code, data = status.runo_json(sim, ["list", "--all", "--brief"])
            self.assertEqual(data[0]["argv"], "list --all --brief --json")

    def test_relink_expects_no_skill_lock_from_obsops(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        relink = load("relink", self.hub)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            chosen, notes = relink.choose(relink.members())
        self.assertEqual((chosen, notes, out.getvalue()), ({}, [], ""))

    def enable_args(self, name: str = "obs") -> SimpleNamespace:
        return SimpleNamespace(name=name, no_analyze=False, no_continue=False, no_derive=False, no_branch=False,
                               total=None)

    def research_obs(self, auto, **changes) -> None:
        """obs in research mode: the project table and a [research.obs] table in auto/config.toml."""
        auto.set_project_table("obs", {"mode": "research", "analyze": True, "continue": False, "derive": False})
        today = auto.now().date()
        table = {"start": (today - timedelta(days=2)).isoformat(), "end": (today + timedelta(days=20)).isoformat(),
                 "partitions": ["gr10451a"], "autonomy": 1.0, "week_core_h": 10, "term_core_h": 40,
                 "per_run_core_h": 5, "review_hours": 0, "directions_hours": 0, **changes}
        body = "".join(f"{k} = {json.dumps(v)}\n" for k, v in table.items())
        config = auto.auto_dir() / "config.toml"
        config.write_text(config.read_text(encoding="utf-8").rstrip("\n") + "\n\n[research.obs]\n" + body,
                          encoding="utf-8")

    def obs_run(self, project: Path, rid: str, why: str, attempt: dict | None = None) -> str:
        run_dir = project / "results" / "t" / rid
        (run_dir / "log").mkdir(parents=True)
        text = f'[run]\nid = "{rid}"\ntopic = "t"\nwhy = {json.dumps(why)}\nstatus = "completed"\n'
        if attempt:
            text += "[job]\nbackend = \"slurm\"\n[[job.attempts]]\n" + "".join(
                f"{k} = {json.dumps(v)}\n" for k, v in attempt.items())
        (run_dir / "manifest.toml").write_text(text, encoding="utf-8")
        return f"results/t/{rid}"

    def test_hub_auto_enables_an_obsops_project_in_research_mode_only(self) -> None:
        project = member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        with self.assertRaisesRegex(auto.AutoError, "research mode only"):
            auto.cmd_enable(self.enable_args())
        self.assertNotIn("obs", auto.load_config()["projects"])
        self.research_obs(auto)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(auto.cmd_enable(self.enable_args()), 0)
        table = auto.load_config()["projects"]["obs"]
        self.assertEqual((table["mode"], table["continue"], table["derive"], table["branch"]),
                         ("research", False, False, False))
        agents = (project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("obso run ... --slurm", agents)          # the notes speak of obso, not runo
        self.assertNotIn("--created-by hub-auto", agents)
        self.assertIn("This project runs in hub auto's research mode", agents)

    def test_hub_auto_lists_obsops_runs_with_obso_and_owns_the_research_ones(self) -> None:
        project = member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        with patch.dict(os.environ, PATH=self.path):
            runs = auto.list_runs(project)
        self.assertEqual(runs[0]["argv"], "list --brief --json")  # obso list has no --all
        mine = self.obs_run(project, "R20261203-0001", "[research T20261203-010101] Q1。予想: 正。判定: …")
        theirs = self.obs_run(project, "R20261203-0002", "人が確かめたいこと")
        self.assertEqual(auto.manifest(project, mine)["origin"]["created_by"], auto.CREATOR)
        self.assertEqual(auto.manifest(project, theirs)["origin"]["created_by"], "")
        self.assertEqual(auto.early_runs({}, project, [{"id": "R20261203-0001", "status": "running",
                                                        "run_dir": mine}], {}, auto.now()), [])

    def test_runs_that_finished_before_the_term_are_not_handed_to_the_research_agent(self) -> None:
        project = member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        self.research_obs(auto)
        config = auto.load_config()
        rs = auto.research_settings(config, "obs")
        old = (rs["start_at"] - timedelta(days=1)).isoformat(timespec="seconds")
        new = (auto.now() - timedelta(hours=1)).isoformat(timespec="seconds")
        (project / "LOG.md").write_text("# Log\n\n## 2026-01-01 始め\n", encoding="utf-8")
        runs = [{"id": rid, "status": "completed", "run_dir": self.obs_run(project, rid, "人", {"finished_at": at})}
                for rid, at in (("R20261201-0001", old), ("R20261203-0009", new))]
        work = auto.worklist(config, "obs", project, runs, [], "T", research=rs)
        self.assertEqual([r["id"] for r in work["runs"]], ["R20261203-0009"])

    def test_the_research_prompt_keeps_the_blocks_of_the_project_tool(self) -> None:
        auto = load("auto", self.hub)
        text = (auto.TEMPLATES / "auto_research.md").read_text(encoding="utf-8")
        for tool, has, lacks in (("runo", "runo new", "obso run analysis/"), ("obso", "obso run analysis/", "runo new")):
            body = auto.tool_blocks(text, tool)
            self.assertIn(has, body)
            self.assertNotIn(lacks, body)
            self.assertNotIn("<!-- tool:", body)
            self.assertNotIn("<!-- /tool -->", body)
            words = set(re.findall(r"\$(\w+)", body))
            self.assertTrue(set(auto.table(f"tool.{tool}")) <= words | {"tick"})
        self.assertEqual(set(auto.table("tool.runo")), set(auto.table("tool.obso")))
        self.assertEqual(auto.tool_blocks("a\n<!-- tool:runo -->\nb\n<!-- /tool -->\n<!-- tool:obso -->\nc\n"
                                          "<!-- /tool -->\nd\n", "obso"), "a\nc\nd\n")

    def test_the_prompts_take_the_answers_from_where_the_project_keeps_them(self) -> None:
        project = member(self.hub, "obs", "obsops.toml")
        (project / "LOG.md").write_text("# Log\n", encoding="utf-8")
        auto = load("auto", self.hub)
        self.research_obs(auto, paper=str(project))
        config = auto.load_config()
        self.assertFalse(auto.research_settings(config, "obs")["findings"])
        self.assertRaisesRegex(auto.AutoError, "findings is true", auto.research_settings,
                               {**config, "research": {"obs": {**config["research"]["obs"], "findings": "yes"}}}, "obs")

        def prompts() -> dict[str, str]:
            rs = auto.research_settings(config, "obs")
            work = {"project": "obs", "dir": str(project), "runs": [], "proposals": [],
                    "research": {"triggers": [], "people": {}, "notes": []}}
            args = (config, rs, "obs", project, "T20261203-010101", {})
            with patch.dict(os.environ, PATH=self.path):
                return {"research": auto.build_prompt(config, work, "T20261203-010101"),
                        "review": auto.review_prompt(*args), "directions": auto.directions_prompt(*args),
                        "paper": auto.paper_prompt(*args, final=False)}

        for name, text in prompts().items():
            self.assertNotIn("answers:", text, name)
            self.assertNotIn("いまの答え\n\n", text, name)
            self.assertNotIn("findings add", text, name)
        config["research"]["obs"]["findings"] = True
        body = json.dumps({"question": "q-one", "text": "問い", "claim": "高さは 3 m である", "limits": "1 run だけ",
                           "sources": ["LOG.md"]}, ensure_ascii=False)
        done = subprocess.run([str(self.hub / "hub"), "findings", "add", "obs"], input=body, text=True,
                              capture_output=True, check=False, env={**os.environ, "PATH": self.path})
        self.assertEqual(done.returncode, 0, done.stderr)
        for name, text in prompts().items():
            self.assertNotIn("answers:", text, name)
            self.assertIn("q-one | 高さは 3 m である", text, name)
            self.assertNotIn("$answers", text, name)
            self.assertNotIn("$hub_findings", text, name)
        text = prompts()["research"]
        self.assertIn(f"{self.hub}/hub findings add", text)
        self.assertNotIn("いまの答えの表、150 行以内", text)

    def test_an_obsops_research_spends_its_analysis_jobs_and_the_shim_stops_at_the_budget(self) -> None:
        project = member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        self.research_obs(auto)
        config = auto.load_config()
        rs = auto.research_settings(config, "obs")
        start = (auto.now() - timedelta(hours=2)).isoformat(timespec="seconds")
        end = (auto.now() - timedelta(hours=1, minutes=30)).isoformat(timespec="seconds")
        run_dir = self.obs_run(project, "R20261203-0003", "[research T] Q1",
                               {"job_id": "11", "started_at": start, "finished_at": end})
        # the job script of an obsops run tells the shim which run it is
        with patch.object(auto.Path, "cwd", return_value=project):
            self.assertEqual(auto.obsops_run_dir("obs", f"{run_dir}/log/job.sh"), run_dir)
        self.assertEqual(auto.obsops_run_dir("obs", "elsewhere/job.sh"), "")
        auto.ledger_add(event="submit", project="obs", kind="analysis", cores=4, reserved_core_h=2.7,
                        job_id="11", run_dir=run_dir)                       # ran half an hour: 2 core-h
        auto.ledger_add(event="submit", project="obs", kind="analysis", cores=4, reserved_core_h=2.7)
        spent = auto.research_usage(config, rs)
        self.assertAlmostEqual(spent["week_auto"], 4.7, places=1)
        self.assertEqual(auto.research_analysis_problems(config, "obs", 2.7), [])
        refused = auto.research_analysis_problems(config, "obs", 5.4)
        self.assertTrue(refused and "left" in refused[0], refused)
        auto.write_json(auto.auto_dir() / "holds.json", {"obs": {"scope": "submits", "why": "見直し"}})
        self.assertTrue(any("submissions on hold" in p for p in auto.research_analysis_problems(config, "obs", 0.1)))
        self.assertEqual(auto.research_analysis_problems(config, "elsewhere", 100), [])

    def test_hub_auto_usage_counts_obsops_members_in_research_mode_only(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        with patch.object(auto, "list_runs", side_effect=AssertionError("listed an obsops project outside research")):
            rows = auto.who_wrote_up({"projects": {}}, auto.now(), auto.now(), set(), set())
        self.assertEqual(rows, [])
        self.research_obs(auto)
        with patch.object(auto, "list_runs", return_value=[]) as listed:
            rows = auto.who_wrote_up(auto.load_config(), auto.now(), auto.now(), set(), set())
        listed.assert_called_once()
        self.assertEqual([r["project"] for r in rows], ["obs"])

    def test_simulation_commands_refuse_an_obsops_project(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        with self.assertRaisesRegex(auto.AutoError, "obsops project"):
            auto.no_runs_for_obsops("obs", self.hub / "projects/obs", "there are no simulation runs to submit")
        auto.no_runs_for_obsops("sim", self.hub.parent, "nothing")  # not an obsops project: no error

    def test_shelf_finds_and_lists_active_runs_with_obso(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        shelf = load("shelf", self.hub)
        item = shelf.resolve("obs")
        self.assertEqual((item["kind"], item["state"]), ("projects", "active"))
        with patch.dict(os.environ, PATH=self.path):
            ids, problem = shelf.active_runs(self.hub / "projects/obs")
        self.assertEqual((ids, problem), (["R20261203-0001"], ""))


if __name__ == "__main__":
    unittest.main()
