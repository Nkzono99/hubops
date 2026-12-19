from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import REPO, load, member

SKILL = """---
name: {name}
description: >
  Use when {name} is asked for.
  Second line.
---

# body that no session loads until the skill is used
"""


class InstructionsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        res = subprocess.run(["bash", str(REPO / "hub"), "init", str(self.hub)], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.env = env
        self.project = member(self.hub, "sim")
        (self.project / "AGENTS.md").write_text(
            "# sim\n\nrules\n\n## runops hub\n\n- from the hub\n\n## local\n\n- keep\n", encoding="utf-8")
        for name in ("alpha", "beta"):
            skill = self.project / ".claude" / "skills" / name
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(SKILL.format(name=name), encoding="utf-8")
        self.paper = self.hub.parent / "paper_x"
        self.paper.mkdir()
        (self.paper / "paper.toml").write_text(
            '[paper]\ntitle = "A title"\ntrack = "progress"\n\n[[sources]]\nname = "sim"\npath = "/x"\n', encoding="utf-8")
        (self.paper / "AGENTS.md").write_text("# paper\n", encoding="utf-8")
        (self.paper / "CLAUDE.md").write_text("@AGENTS.md\nextra line\n", encoding="utf-8")
        (self.hub / "papers" / "x").symlink_to(self.paper)
        self.mod = load("instructions", self.hub)

    def test_each_place_is_measured_with_its_hub_section_and_skill_descriptions(self) -> None:
        rows = {r["place"]: r for r in self.mod.collect(self.hub)["rows"]}
        self.assertEqual(list(rows), ["hub", "projects/sim", "papers/x"])
        template = (REPO / "templates" / "AGENTS.md").read_bytes()
        self.assertEqual(rows["hub"]["instructions"], len(template))   # CLAUDE.md is "@AGENTS.md"
        sim = rows["projects/sim"]
        self.assertEqual(sim["instructions"], len((self.project / "AGENTS.md").read_bytes()))
        self.assertEqual(sim["hub_section"], len("## runops hub\n\n- from the hub\n\n".encode()))
        self.assertEqual(sim["skills"], 2)
        described = "alpha Use when alpha is asked for. Second line."
        self.assertEqual(sim["skill_descriptions"], len(described) + len(described.replace("alpha", "beta")))
        self.assertEqual(sim["every_session"], sim["instructions"] + sim["skill_descriptions"])
        self.assertEqual(rows["papers/x"]["instructions"], len("# paper\nextra line\n"))
        self.assertNotIn("hub_section", rows["papers/x"])

    def test_doctor_and_context_report_them(self) -> None:
        tool = self.hub.parent / "bin" / "runo"
        tool.parent.mkdir()
        tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        tool.chmod(0o755)
        # runo's interpreter beside it, as in a uv tool venv: ./hub finds Python >= 3.11 there when the
        # python3 on PATH is older (the system python3 on KUDPC login nodes is 3.6)
        (tool.parent / "python").symlink_to(sys.executable)
        env = {**self.env, "PATH": f"{tool.parent}{os.pathsep}{self.env['PATH']}"}
        res = subprocess.run(["bash", str(self.hub / "hub"), "doctor"], capture_output=True, text=True, env=env)
        self.assertIn("instructions every session carries", res.stdout, res.stderr)
        self.assertRegex(res.stdout, r"projects/sim +0\.1 +0\.0 +2 +0\.1")
        self.assertIn("hub AGENTS.md by section:", res.stdout)
        res = subprocess.run(["bash", str(self.hub / "hub"), "context"], capture_output=True, text=True, env=env)
        self.assertIn("papers/x  progress  A title  <- sim", res.stdout, res.stderr)

    def test_help_prints_the_command_list(self) -> None:
        res = subprocess.run(["bash", str(self.hub / "hub"), "help"], capture_output=True, text=True, env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("./hub attach NAME PATH SIM...", res.stdout)
        self.assertNotIn("set -u", res.stdout)
        self.assertFalse(any(line.startswith("#") for line in res.stdout.splitlines()))

    def test_the_templates_stay_within_their_budget(self) -> None:
        # What every hub session and every member session carries; raise a limit only with a reason
        # (docs/development.md, 指示に何を書くか).
        # AGENTS.md 12000 -> 12400: the rule on working while a job or CI runs (changes the default of only polling).
        # AGENTS.md 12400 -> 12500: where a hub's own facts and procedures go (docs/; the details are in docs/README.md).
        for name, limit in (("AGENTS.md", 12500), ("member_section.md", 1500), ("member_section_obsops.md", 2000)):
            self.assertLessEqual(len((REPO / "templates" / name).read_bytes()), limit, name)


if __name__ == "__main__":
    unittest.main()
