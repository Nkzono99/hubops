from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import REPO, load

sys.path.insert(0, str(REPO / "src"))
from hubops import cli  # noqa: E402


class TemplateDiffTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.hub = self.base / "hub"

    def older_hubops(self) -> Path:
        """A copy of this hubops whose templates are an older version: one rule reads differently, one is missing."""
        old = self.base / "older"
        old.mkdir()
        for name in ("hub", "LICENSE"):
            shutil.copy2(REPO / name, old / name)
        for name in ("lib", "templates", "skills"):
            shutil.copytree(REPO / name, old / name, ignore=shutil.ignore_patterns("__pycache__"))
        agents = old / "templates/AGENTS.md"
        text = agents.read_text(encoding="utf-8")
        start = text.index("- **覚えておくことは file に書く。**")
        end = text.index("\n- **", start + 1)
        text = text[:start] + text[end + 1:]                       # the memory rule is newer
        text = text.replace("push は依頼されたときだけ（", "push は依頼されたときだけ。（")
        agents.write_text(text, encoding="utf-8")
        (old / "templates/hub-gitignore").write_text("/.hub/runtime/\n", encoding="utf-8")  # a shorter .gitignore
        return old

    def diff(self, *args: str) -> str:
        env = {**os.environ, "RUNOPS_HUB_DIR": str(self.hub)}
        res = subprocess.run([sys.executable, str(REPO / "lib/hubcmd.py"), "template_diff", *args], capture_output=True,
                             text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_units_follow_headings_and_bold_led_rules(self) -> None:
        mod = load("template_diff", self.hub)
        old = "# t\n\n## A\n\n- **one.** first\n  more\n- **two.** second\n\n## B\n\ntext\n"
        new = "# t\n\n## A\n\n- **one.** first\n  changed\n- **three.** third\n\n## B\n\ntext\n"
        self.assertEqual(mod.compare(old, new, True), "added: A / three. | changed: A / one. | removed: A / two.")
        self.assertEqual(mod.compare("a\nb\nz\n", "a\nc\nd\nb\nz\n", False), "2 line(s) added or removed")

    def test_a_paragraph_after_a_rule_is_the_headings(self) -> None:
        mod = load("template_diff", self.hub)
        old = ("## A\n\nintro\n\n- **one.** first\n  more\n\n  - sub\n\nafter one\n- plain\n\n"
               "```bash\n# not a heading\n```\n")
        self.assertEqual(mod.units(old), {
            "A": "## A\n\nintro\n\nafter one\n- plain\n\n```bash\n# not a heading\n```",
            "A / one.": "- **one.** first\n  more\n\n  - sub",
        })
        new = old.replace("after one", "after one, changed")
        self.assertEqual(mod.compare(old, new, True), "changed: A")

    def test_a_rule_moved_under_another_heading_is_a_move_not_a_removal(self) -> None:
        mod = load("template_diff", self.hub)
        old = "## A\n\n- **one.** first\n- **two.** second\n- **three.** third\n- **four.** fourth\n"
        new = ("## A\n\n### B\n\n- **one.** first\n- **two.** second, changed\n\n### C\n\n- **three.** third\n"
               "- **five.** fourth\n")
        # one and three moved as they were; two moved and changed, so it is read; four moved and was reworded,
        # which is too much to pair
        self.assertEqual(mod.compare(old, new, True),
                         "added: B; C; C / five. | changed: B / two. (moved from A) | removed: A / four. | "
                         "moved: one. (A → B); three. (A → C)")

    def test_a_reworded_lead_is_one_change(self) -> None:
        mod = load("template_diff", self.hub)
        old = "## A\n\n- **who picks the projects.** `enable NAME` / `disable NAME`.\n- **two.** other\n"
        new = ("## A\n\n- **people pick.** `enable NAME` / `disable NAME`. obsops needs research mode.\n"
               "- **three.** something else entirely\n")
        self.assertEqual(mod.compare(old, new, True),
                         "added: A / three. | changed: A / people pick. (was: who picks the projects.) | "
                         "removed: A / two.")

    def test_a_new_hub_records_its_templates_and_gets_a_gitignore(self) -> None:
        cli.initialize(self.hub)
        self.assertTrue((self.hub / ".hub/templates-seen/AGENTS.md").is_file())
        self.assertFalse((self.hub / ".hub/templates-seen/auto_tick.md").exists())   # read in place, not copied
        self.assertIn("/.hub/runtime/", (self.hub / ".gitignore").read_text(encoding="utf-8"))
        self.assertIn("reviewed against the installed templates", self.diff("--brief"))
        (self.hub / ".gitignore").write_text("mine\n", encoding="utf-8")
        cli.initialize(self.hub)
        self.assertEqual((self.hub / ".gitignore").read_text(encoding="utf-8"), "mine\n")

    def test_an_upgrade_shows_what_the_templates_changed_until_marked_seen(self) -> None:
        with patch.object(cli, "runtime_source", return_value=self.older_hubops()):
            cli.initialize(self.hub)
        shutil.rmtree(self.hub / ".hub/templates-seen")   # a hub from before hubops recorded them
        cli.initialize(self.hub)                          # the current hubops replaces the older one
        report = self.diff()
        self.assertIn("AGENTS.md (the hub's AGENTS.md): added: 場所と記録 / 覚えておくことは file に書く。", report)
        self.assertIn("changed: 場所と記録 / project と hub の記録は確認なしで commit する。", report)
        self.assertRegex(report, r"hub-gitignore \(the hub's \.gitignore\): \d+ line\(s\) added or removed")
        self.assertIn("2 changed", self.diff("--brief"))
        self.diff("--seen")
        self.assertIn("reviewed against the installed templates", self.diff("--brief"))
        res = subprocess.run(["bash", str(self.hub / "hub"), "templates"], capture_output=True, text=True,
                             env={k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"})
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("the installed templates are the ones", res.stdout)


if __name__ == "__main__":
    unittest.main()
