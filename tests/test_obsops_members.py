"""obsops projects (satellite data analysis, ``obsops.toml``, ``obso``) as members of a hub."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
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

    def test_board_reads_results_paths_in_a_row(self) -> None:
        board = load("board", self.hub)
        prefixes, ids = board.selector("`results/rm-regimes/`, R20261203-0002")
        self.assertEqual(prefixes, ["results/rm-regimes/"])
        self.assertEqual(ids, {"R20261203-0002"})
        run = {"id": "R20261203-0009", "run_dir": "results/rm-regimes/R20261203-0009"}
        self.assertTrue(board.selected(run, prefixes, ids))

    def test_relink_expects_no_skill_lock_from_obsops(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        relink = load("relink", self.hub)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            chosen, notes = relink.choose(relink.members())
        self.assertEqual((chosen, notes, out.getvalue()), ({}, [], ""))

    def test_hub_auto_cannot_be_enabled_for_obsops(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        args = SimpleNamespace(name="obs", no_analyze=False, no_continue=False, no_derive=False, no_branch=False,
                               total=None)
        with self.assertRaises(auto.AutoError):
            auto.cmd_enable(args)
        self.assertFalse((self.hub / "auto" / "config.toml").exists()
                         and "obs" in (self.hub / "auto" / "config.toml").read_text(encoding="utf-8"))

    def test_hub_auto_usage_counts_runops_members_only(self) -> None:
        member(self.hub, "obs", "obsops.toml")
        auto = load("auto", self.hub)
        with patch.object(auto, "list_runs", side_effect=AssertionError("runo list in an obsops project")):
            rows = auto.who_wrote_up({}, auto.now(), auto.now(), set(), set())
        self.assertEqual(rows, [])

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
