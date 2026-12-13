from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import REPO, load, member


class HubTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        res = self.run_hub(REPO / "hub", "init", str(self.hub))
        self.assertEqual(res.returncode, 0, res.stderr)

    def run_hub(self, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=env)

    def test_init_links_the_script_and_writes_the_skeleton(self) -> None:
        self.assertEqual((self.hub / "hub").resolve(), REPO / "hub")
        self.assertIn("| dir | simulator | 内容 |", (self.hub / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn(str(self.hub), (self.hub / ".hub" / "member_section.md").read_text(encoding="utf-8"))

    def test_the_repository_itself_is_not_a_hub(self) -> None:
        res = self.run_hub(REPO / "hub", "status")
        self.assertEqual(res.returncode, 2)
        self.assertIn("init DIR", res.stderr)

    def test_attach_and_detach_keep_link_table_and_member_notes_in_step(self) -> None:
        project = self.hub.parent / "old_project"
        project.mkdir()
        (project / "runops.toml").write_text("[project]\n", encoding="utf-8")
        (project / "AGENTS.md").write_text("# old\n", encoding="utf-8")
        res = self.run_hub(self.hub / "hub", "attach", "old", str(project), "emses", "--desc", "goal")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual(os.readlink(self.hub / "projects/old"), "../../old_project")
        self.assertIn("| `projects/old/` | emses | goal |", (self.hub / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("## runops hub", (project / "AGENTS.md").read_text(encoding="utf-8"))
        res = self.run_hub(self.hub / "hub", "detach", "old")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertFalse((self.hub / "projects/old").is_symlink())
        self.assertNotIn("`projects/old/`", (self.hub / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertTrue(project.is_dir())

    def test_members_in_mixed_layout_are_listed_once(self) -> None:
        project = member(self.hub, "nested")
        (self.hub / "nested").symlink_to(project)
        legacy = self.hub.parent / "legacy"
        legacy.mkdir()
        (legacy / "runops.toml").touch()
        (self.hub / "old").symlink_to(legacy)
        projects = load("projects", self.hub)
        self.assertEqual(projects.member_paths(self.hub),
                         [self.hub / "projects/nested", self.hub / "old"])
        result = self.run_hub(self.hub / "hub", "detach", "../legacy")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(legacy.is_dir())

        result = self.run_hub(self.hub / "hub", "detach", "projects/nested/")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(projects.member_paths(self.hub), [self.hub / "old"])
        self.assertTrue(project.is_dir())

    def test_new_generic_project_lives_beside_hub_and_is_linked_under_projects(self) -> None:
        commands = self.hub.parent / "bin"
        commands.mkdir()
        (commands / "python").symlink_to(sys.executable)
        runo = commands / "runo"
        runo.write_text("#!/bin/sh\n[ \"$1\" = init ] && touch runops.toml AGENTS.md\n")
        runo.chmod(0o755)
        with patch.dict(os.environ, PATH=str(commands) + os.pathsep + os.environ["PATH"]):
            res = self.run_hub(self.hub / "hub", "new", "demo", "generic", "--desc", "goal")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertEqual((self.hub / "projects/demo").resolve(), self.hub.parent / "project_demo")
        self.assertFalse((self.hub / "demo").exists())

    def test_relink_links_the_hub_skills_only_and_reports_older_member_copies(self) -> None:
        for name, version in (("a", "2.7.0"), ("b", "2.8.0")):
            project = member(self.hub, name)
            (project / ".runops").mkdir()
            (project / ".runops" / "skills.lock").write_text(
                f'[[skills]]\nname = "runops-x"\nversion = "{version}"\nsource = "runops"\nhash = "{name}"\n',
                encoding="utf-8",
            )
            (project / ".claude" / "skills" / "runops-x").mkdir(parents=True)
        relink = load("relink", self.hub)
        chosen, notes = relink.choose(relink.members())
        self.assertEqual(chosen["runops-x"]["member"], "b")
        self.assertEqual(len(notes), 1)
        # a link an older relink made to a member's skill goes away; the hub's own skills are linked
        for kind in (".claude", ".agents"):
            (self.hub / kind / "skills").mkdir(parents=True, exist_ok=True)
            (self.hub / kind / "skills" / "runops-x").symlink_to("../../projects/a/.claude/skills/runops-x")
        relink.apply(relink.plan()[0])
        for kind in (".claude", ".agents"):
            self.assertEqual(sorted(p.name for p in (self.hub / kind / "skills").iterdir()),
                             sorted(p.name for p in relink.own_skills()))
        self.assertTrue((self.hub / ".claude" / "skills" / "hub-slides" / "SKILL.md").is_file())
        self.assertEqual(relink.plan()[0], [])

    def test_relink_does_not_report_skew_for_the_same_content_under_a_local_label(self) -> None:
        for name, version in (("a", "local"), ("b", "4.22.1")):
            project = member(self.hub, name)
            (project / ".runops").mkdir()
            (project / ".runops" / "skills.lock").write_text(
                f'[[skills]]\nname = "sim-x"\nversion = "{version}"\nsource = "sim"\nhash = "same"\n',
                encoding="utf-8",
            )
        relink = load("relink", self.hub)
        chosen, notes = relink.choose(relink.members())
        self.assertEqual(chosen["sim-x"]["member"], "b")
        self.assertEqual(notes, [])

    def test_relink_keeps_the_real_paths_of_members_and_papers_as_working_directories(self) -> None:
        project = member(self.hub, "a")
        paper = self.hub.parent / "paper-x"
        paper.mkdir()
        (self.hub / "papers").mkdir(exist_ok=True)
        (self.hub / "papers" / "x").symlink_to("../../paper-x")
        settings = self.hub / ".claude" / "settings.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps({"model": "opus", "permissions": {
            "allow": ["Bash(cd *)"], "additionalDirectories": ["/by/hand"]}}), encoding="utf-8")
        relink = load("relink", self.hub)
        self.assertEqual(relink.main([]), 0)
        data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["permissions"]["allow"], ["Bash(cd *)"])
        self.assertEqual(data["permissions"]["additionalDirectories"],
                         ["/by/hand", str(project.resolve()), str(paper.resolve()), str(REPO)])
        self.assertEqual(relink.main(["--check"]), 0)  # nothing left to change
        (self.hub / "projects/a").unlink()
        member(self.hub, "b")
        self.assertEqual(relink.main(["--check"]), 1)
        self.assertEqual(relink.main([]), 0)
        dirs = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["additionalDirectories"]
        self.assertNotIn(str(project.resolve()), dirs)
        self.assertIn("/by/hand", dirs)
        self.assertIn(str((self.hub.parent / "project_b").resolve()), dirs)

    def test_relink_keeps_the_directories_linked_under_codes_as_working_directories(self) -> None:
        outside = self.hub.parent
        for name in ("sim", "sim-worktrees", "model"):
            (outside / name).mkdir()
        codes = self.hub / "codes"
        (codes / "sim" / "working").mkdir(parents=True)        # a directory of the hub: its own files need no entry
        (codes / "sim" / "LOG.md").write_text("", encoding="utf-8")
        (codes / "sim" / "main").symlink_to(outside / "sim")
        (codes / "sim" / "worktrees").symlink_to(outside / "sim-worktrees")
        (codes / "sim" / "gone").symlink_to(outside / "nowhere")  # a dangling link is left out
        (codes / "model").symlink_to(outside / "model")          # a bare link to a checkout counts too
        (outside / "tool").mkdir()
        (codes / "ops" / "tool").mkdir(parents=True)             # a group: codes/GROUP/NAME
        (codes / "ops" / "tool" / "main").symlink_to(outside / "tool")
        (outside / "scratch").mkdir()
        (codes / "sim" / "working" / "out").symlink_to(outside / "scratch")  # scratch under working/ is not searched
        (codes / "README.md").write_text("", encoding="utf-8")
        relink = load("relink", self.hub)
        self.assertEqual(relink.main([]), 0)
        settings = self.hub / ".claude" / "settings.json"
        dirs = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["additionalDirectories"]
        self.assertEqual(dirs, [str((outside / n).resolve()) for n in ("model", "tool", "sim", "sim-worktrees")] + [str(REPO)])
        self.assertEqual(relink.main(["--check"]), 0)
        (codes / "sim" / "worktrees").unlink()
        self.assertEqual(relink.main([]), 0)
        dirs = json.loads(settings.read_text(encoding="utf-8"))["permissions"]["additionalDirectories"]
        self.assertNotIn(str((outside / "sim-worktrees").resolve()), dirs)

    def test_relink_leaves_unreadable_settings_alone(self) -> None:
        member(self.hub, "a")
        settings = self.hub / ".claude" / "settings.json"
        settings.parent.mkdir(exist_ok=True)
        settings.write_text("{not json", encoding="utf-8")
        relink = load("relink", self.hub)
        self.assertEqual(relink.main([]), 0)
        self.assertEqual(settings.read_text(encoding="utf-8"), "{not json")


if __name__ == "__main__":
    unittest.main()
