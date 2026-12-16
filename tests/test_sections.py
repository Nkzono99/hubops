from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import REPO, load, member


class SectionsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        (self.hub / ".hub").mkdir(parents=True)
        self.sections = load("sections", self.hub)
        self.project = member(self.hub, "demo")
        self.link = self.hub / "projects" / "demo"
        self.agents = self.project / "AGENTS.md"

    def refresh(self, check: bool = False) -> str:
        return self.sections.refresh(self.hub, self.link, check)

    def test_a_member_without_a_section_gets_one_between_the_marks(self) -> None:
        self.agents.write_text("# demo\n\n- local rule\n", encoding="utf-8")
        self.assertEqual(self.refresh(check=True), "added")
        self.assertNotIn("## runops hub", self.agents.read_text(encoding="utf-8"))
        self.assertEqual(self.refresh(), "added")
        text = self.agents.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# demo\n\n- local rule\n\n<!-- hub:begin"))
        self.assertIn("## runops hub", text)
        self.assertIn(str(self.hub), text)                       # {hub} filled in from the template
        self.assertTrue(text.endswith("<!-- hub:end -->\n"))
        self.assertTrue((self.hub / ".hub/member_section.md").is_file())
        self.assertEqual(self.refresh(), "ok")

    def test_an_obsops_member_gets_the_obsops_copy(self) -> None:
        obs = member(self.hub, "sat", marker="obsops.toml")
        self.assertEqual(self.sections.refresh(self.hub, self.hub / "projects" / "sat"), "added")
        self.assertIn("This obsops project", (obs / "AGENTS.md").read_text(encoding="utf-8"))

    def test_editing_the_hubs_copy_reaches_the_member_and_keeps_notes_and_local_lines(self) -> None:
        self.agents.write_text("# demo\n", encoding="utf-8")
        self.refresh()
        auto = load("auto", self.hub)
        self.assertTrue(auto.add_research_note(self.link, "demo"))
        self.assertTrue(auto.add_member_note(self.link))
        text = self.agents.read_text(encoding="utf-8")
        # notes go inside the marks, in the order they were added
        self.assertLess(text.index(self.sections.RESEARCH_NOTE_MARK), text.index(self.sections.MEMBER_NOTE_MARK))
        self.assertLess(text.index(self.sections.MEMBER_NOTE_MARK), text.index("<!-- hub:end -->"))
        # a project rule after the end mark, an older note text, and a new line in the hub's copy
        old_note = self.sections.member_note("runo", self.hub).splitlines()[0]
        text = text.replace(old_note, "- hub auto may visit this project on a schedule: an older text")
        self.agents.write_text(text + "\n## local\n\n- keep this\n", encoding="utf-8")
        copy = self.hub / ".hub/member_section.md"
        copy.write_text(copy.read_text(encoding="utf-8") + "- a rule the hub added\n", encoding="utf-8")
        self.assertEqual(self.refresh(check=True), "rewritten")
        self.assertIn("an older text", self.agents.read_text(encoding="utf-8"))
        self.assertEqual(self.refresh(), "rewritten")
        text = self.agents.read_text(encoding="utf-8")
        self.assertIn("- a rule the hub added", text)
        self.assertNotIn("an older text", text)
        self.assertIn(old_note, text)
        self.assertLess(text.index(self.sections.RESEARCH_NOTE_MARK), text.index(self.sections.MEMBER_NOTE_MARK))
        self.assertIn("[research.demo]", text)
        self.assertTrue(text.endswith("<!-- hub:end -->\n\n## local\n\n- keep this\n"))
        self.assertEqual(self.refresh(), "ok")
        # research close takes the note out, and the block stays in step without it
        self.assertTrue(auto.remove_research_note(self.link))
        self.assertEqual(self.refresh(), "ok")

    def test_an_older_section_without_marks_is_left_alone(self) -> None:
        older = "# demo\n\n## runops hub\n\n- an older hub's rule\n- the project's own line\n"
        self.agents.write_text(older, encoding="utf-8")
        self.assertEqual(self.refresh(), "unmarked")
        self.assertEqual(self.agents.read_text(encoding="utf-8"), older)
        # auto still adds its note at the end of such a section
        auto = load("auto", self.hub)
        self.assertTrue(auto.add_member_note(self.link))
        self.assertIn("own line\n- hub auto may visit", self.agents.read_text(encoding="utf-8"))

    def test_a_begin_mark_without_an_end_mark_is_left_alone(self) -> None:
        broken = f"# demo\n\n{self.sections.BEGIN}\n## runops hub\n\n- rule\n"
        self.agents.write_text(broken, encoding="utf-8")
        self.assertEqual(self.refresh(), "broken")
        self.assertEqual(self.agents.read_text(encoding="utf-8"), broken)

    def test_auto_enable_on_a_member_without_a_section_writes_the_whole_section(self) -> None:
        self.agents.write_text("# demo\n", encoding="utf-8")
        auto = load("auto", self.hub)
        self.assertTrue(auto.add_member_note(self.link))
        self.assertEqual(self.refresh(), "ok")
        self.assertIn("## runops hub", self.agents.read_text(encoding="utf-8"))


class RelinkSectionsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        self.env = env
        res = subprocess.run(["bash", str(REPO / "hub"), "init", str(self.hub)], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)

    def run_hub(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(self.hub / "hub"), *args], capture_output=True, text=True, env=self.env)

    def test_attach_writes_the_section_and_relink_carries_an_edited_copy(self) -> None:
        project = self.hub.parent / "old_project"
        project.mkdir()
        (project / "runops.toml").write_text("[project]\n", encoding="utf-8")
        (project / "AGENTS.md").write_text("# old\n", encoding="utf-8")
        res = self.run_hub("attach", "old", str(project), "emses", "--desc", "goal")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        text = (project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("## runops hub"), 1)
        self.assertIn("<!-- hub:end -->", text)
        copy = self.hub / ".hub/member_section.md"
        copy.write_text(copy.read_text(encoding="utf-8") + "- push to the private origin without asking\n",
                        encoding="utf-8")
        res = self.run_hub("relink", "--check")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("would change 1 (old)", res.stdout)
        res = self.run_hub("relink")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("commit AGENTS.md there", res.stdout)
        self.assertIn("private origin", (project / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual(self.run_hub("relink", "--check").returncode, 0)

    def test_relink_reports_an_older_section_without_changing_it(self) -> None:
        project = self.hub.parent / "older"
        project.mkdir()
        (project / "runops.toml").write_text("[project]\n", encoding="utf-8")
        older = "# older\n\n## runops hub\n\n- the old text\n"
        (project / "AGENTS.md").write_text(older, encoding="utf-8")
        res = self.run_hub("attach", "older", str(project), "emses", "--desc", "goal")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("without the hub:begin/end marks, left alone: older", res.stdout)
        self.assertEqual((project / "AGENTS.md").read_text(encoding="utf-8"), older)


if __name__ == "__main__":
    unittest.main()
