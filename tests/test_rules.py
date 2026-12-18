from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import REPO

sys.path.insert(0, str(REPO / "src"))
from hubops import cli  # noqa: E402

SECTION = "1 枚の作り方"


def front(text: str) -> str:
    """The frontmatter of a SKILL.md, with its two --- lines."""
    lines = text.splitlines()
    return "\n".join(lines[:lines.index("---", 1) + 1])


class RulesTest(unittest.TestCase):
    """A hub made as uvx makes one (a runtime copied into .hub/runtime/), so a test may change its skill."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        self.env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        self.init()
        self.official = self.hub / ".hub/runtime/skills/hub-slides/SKILL.md"
        self.rules = self.hub / ".hub/rules"

    def init(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            cli.initialize(self.hub)

    def hub_cmd(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(self.hub / "hub"), *args], capture_output=True, text=True, env=self.env)

    def add(self, slug: str = "full-limits", section: str = SECTION) -> subprocess.CompletedProcess:
        res = self.hub_cmd("rules", "add", slug, "--target", "skill:hub-slides", "--section", section,
                           "--title", "注意書きは図の中に書く", "--source", "FEEDBACK「limits」")
        self.assertEqual(res.returncode, 0, res.stderr)
        return res

    def write_body(self, slug: str, body: str) -> None:
        path = self.rules / f"{slug}.md"
        head, _, _ = path.read_text(encoding="utf-8").partition("\n---\n")
        path.write_text(f"{head}\n---\n# 注意書きは図の中に書く\n\n{body}\n", encoding="utf-8")

    def link(self, kind: str = ".claude") -> str:
        return os.readlink(self.hub / kind / "skills" / "hub-slides")

    def test_a_rule_reaches_the_skill_through_a_copy_with_the_official_description(self) -> None:
        self.assertIn("ローカルルール", (self.rules / "README.md").read_text(encoding="utf-8"))
        self.assertIn("no local rules", self.hub_cmd("rules").stdout)
        self.assertIn("rules: no local rules", self.hub_cmd("rules", "brief").stdout)
        self.assertEqual(self.link(), "../../.hub/runtime/skills/hub-slides")
        self.add()
        meta = (self.rules / "full-limits.md").read_text(encoding="utf-8")
        for line in ("target: skill:hub-slides", f"section: {SECTION}", "kind: workaround", "state: active",
                     "hubops: ", "base: ", "source: FEEDBACK「limits」"):
            self.assertIn(line, meta)
        for kind in (".claude", ".agents"):
            self.assertEqual(self.link(kind), "../../.hub/skills/hub-slides")
        official = self.official.read_text(encoding="utf-8")
        copy = (self.hub / ".hub/skills/hub-slides/SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(front(copy), front(official))          # the description every session lists is the same
        self.assertIn("ローカルルールが 1 件ある", copy.split("\n# ", 1)[0])
        self.assertIn(official.split("\n---\n", 1)[1].strip(), copy)
        self.assertTrue(copy.rstrip().endswith("`.hub/rules/full-limits.md`）"), copy[-300:])
        self.assertIn(f"公式の「{SECTION}」への上乗せ", copy)

        self.write_body("full-limits", "`limits` は文の行数に数える。理由: found を削った。")
        res = self.hub_cmd("relink", "--check")
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("would rebuild hub-slides", res.stdout)
        self.assertIn("rebuilt hub-slides", self.hub_cmd("relink").stdout)
        copy = (self.hub / ".hub/skills/hub-slides/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`limits` は文の行数に数える。", copy)
        self.assertEqual(self.hub_cmd("relink", "--check").returncode, 0)
        self.assertIn("rules: 1 active (skill:hub-slides 1)", self.hub_cmd("rules", "brief").stdout)
        self.assertIn("full-limits  workaround", self.hub_cmd("rules").stdout)

    def test_a_target_this_version_does_not_deliver_is_refused_or_reported(self) -> None:
        res = self.hub_cmd("rules", "add", "x", "--target", "command:auto status", "--title", "t")
        self.assertEqual(res.returncode, 2)
        self.assertIn("delivers rules to skills only", res.stderr)
        res = self.hub_cmd("rules", "add", "x", "--target", "skill:nope", "--title", "t")
        self.assertIn("hubops ships hub-slides", res.stderr)
        res = self.hub_cmd("rules", "add", "x", "--target", "skill:hub-slides", "--section", "nope", "--title", "t")
        self.assertIn("no heading 'nope'", res.stderr)
        self.assertEqual(sorted(p.name for p in self.rules.iterdir()), ["README.md"])
        (self.rules / "stale.md").write_text("---\ntarget: command:auto status\nkind: workaround\nstate: active\n---\n# x\n",
                                             encoding="utf-8")
        self.assertIn("!! not delivered: target command:auto status", self.hub_cmd("rules").stdout)
        self.assertIn("0 active", self.hub_cmd("rules", "brief").stdout)
        self.assertIn("1 not delivered", self.hub_cmd("rules", "brief").stdout)
        self.assertIn("!! .hub/rules/stale.md is not delivered", self.hub_cmd("relink").stdout)
        self.assertEqual(self.link(), "../../.hub/runtime/skills/hub-slides")

    def test_check_follows_the_official_section_and_retire_points_the_link_back(self) -> None:
        self.add()
        self.assertEqual(self.hub_cmd("rules", "check").returncode, 0)
        text = self.official.read_text(encoding="utf-8")
        self.official.write_text(text.replace(f"## {SECTION}\n", f"## {SECTION}\n\n新しい一文。\n", 1), encoding="utf-8")
        res = self.hub_cmd("rules", "check")
        self.assertEqual(res.returncode, 1)
        self.assertIn(f"full-limits (skill:hub-slides, {SECTION}): the section '{SECTION}' changed", res.stdout)
        self.assertIn("1 to look at", self.hub_cmd("rules", "brief").stdout)
        self.assertIn("reviewed against", self.hub_cmd("rules", "check", "--seen", "full-limits").stdout)
        self.assertEqual(self.hub_cmd("rules", "check").returncode, 0)

        (self.hub / ".hub/runtime/VERSION").write_text("99.0.0\n", encoding="utf-8")
        self.assertIn("-> 99.0.0", self.hub_cmd("rules", "check").stdout)
        self.hub_cmd("rules", "check", "--seen")
        self.assertIn("hubops: 99.0.0", (self.rules / "full-limits.md").read_text(encoding="utf-8"))

        self.official.write_text(text.replace(f"## {SECTION}\n", "## 改めた見出し\n", 1), encoding="utf-8")
        self.assertIn("is gone", self.hub_cmd("rules", "check").stdout)
        res = self.hub_cmd("rules", "check", "--seen", "full-limits")
        self.assertEqual(res.returncode, 1)
        self.assertIn("retire it", res.stdout)

        res = self.hub_cmd("rules", "retire", "full-limits", "--why", "公式に入った")
        self.assertEqual(res.returncode, 0, res.stderr)
        retired = (self.rules / "retired/full-limits.md").read_text(encoding="utf-8")
        self.assertIn("state: retired", retired)
        self.assertIn("retired_why: 公式に入った", retired)
        self.assertFalse((self.rules / "full-limits.md").exists())
        self.assertEqual(self.link(), "../../.hub/runtime/skills/hub-slides")
        self.assertFalse((self.hub / ".hub/skills").exists())
        self.assertIn("no local rules", self.hub_cmd("rules").stdout)
        self.assertIn("full-limits  ", self.hub_cmd("rules", "--all").stdout)
        self.assertEqual(self.hub_cmd("rules", "retire", "full-limits", "--why", "x").returncode, 2)

    def test_init_makes_the_copy_again_from_the_skill_it_installs(self) -> None:
        self.add()
        self.official.write_text(self.official.read_text(encoding="utf-8") + "\n手で足した行\n", encoding="utf-8")
        self.hub_cmd("relink")
        copy = self.hub / ".hub/skills/hub-slides/SKILL.md"
        self.assertIn("手で足した行", copy.read_text(encoding="utf-8"))
        self.init()                                                 # a new runtime, without that line
        self.assertNotIn("手で足した行", copy.read_text(encoding="utf-8"))
        self.assertEqual(self.link(), "../../.hub/skills/hub-slides")
        self.assertEqual(self.hub_cmd("relink", "--check").returncode, 0)
        self.assertTrue((self.rules / "full-limits.md").is_file())  # the rules stay
        self.assertIn("/.hub/skills/", (self.hub / ".gitignore").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
