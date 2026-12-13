from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import REPO

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                         env={**os.environ, **GIT_ENV})
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


class CodesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.hub = self.root / "hub"
        res = self.run_hub(REPO / "hub", "init", str(self.hub))
        self.assertEqual(res.returncode, 0, res.stderr)
        # an "upstream" repository and a checkout of it beside the hub, as a user would have
        self.upstream = self.root / "upstream" / "sim"
        self.upstream.mkdir(parents=True)
        git(self.upstream, "init", "-q", "-b", "main")
        (self.upstream / "README.md").write_text("sim\n", encoding="utf-8")
        (self.upstream / "AGENTS.md").write_text("# sim rules\n", encoding="utf-8")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", "first")
        self.checkout = self.root / "sim"
        git(self.root, "clone", "-q", str(self.upstream), str(self.checkout))

    def run_hub(self, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env={**env, **GIT_ENV})

    def codes(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self.run_hub(self.hub / "hub", "codes", *args)

    def work_dirs(self) -> list[str]:
        settings = self.hub / ".claude" / "settings.json"
        return json.loads(settings.read_text(encoding="utf-8"))["permissions"]["additionalDirectories"]

    def test_add_makes_every_place_of_a_code_and_relinks(self) -> None:
        res = self.codes("add", "sim", str(self.checkout), "--desc", "PIC simulator used by crater")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        code = self.hub / "codes" / "sim"
        wt = self.root / "worktrees" / "sim"
        self.assertEqual((code / "main").resolve(), self.checkout)
        self.assertEqual((code / "worktrees").resolve(), wt)
        self.assertTrue(wt.is_dir())
        self.assertTrue((code / "working").is_dir())
        agents = (code / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("PIC simulator used by crater。", agents)
        self.assertIn("worktree の `AGENTS.md`", agents)          # the checkout has rules of its own
        self.assertIn("./hub codes worktree sim TOPIC", agents)
        log = (code / "LOG.md").read_text(encoding="utf-8")
        self.assertIn("codes/ に加えた", log)
        self.assertIn(f"`{self.checkout}`", log)
        self.assertIn(str(self.checkout), self.work_dirs())
        self.assertIn(str(wt), self.work_dirs())

        # again: nothing to do; a missing piece is made back without touching the records
        res = self.codes("add", "sim", str(self.checkout))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("already complete", res.stdout)
        (code / "working").rmdir()
        res = self.codes("add", "sim")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("working/", res.stdout)
        self.assertTrue((code / "working").is_dir())
        self.assertEqual((code / "LOG.md").read_text(encoding="utf-8"), log)

    def test_the_next_code_puts_its_worktrees_beside_the_first_ones(self) -> None:
        place = self.root / "elsewhere"
        res = self.codes("add", "sim", str(self.checkout), "--worktrees", str(place / "sim"), "--desc", "x")
        self.assertEqual(res.returncode, 0, res.stderr)
        other = self.root / "tools" / "tool"
        git(self.root, "clone", "-q", str(self.upstream), str(other))
        res = self.codes("add", "tool", str(other), "--group", "ops", "--desc", "a tool")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.hub / "codes" / "ops" / "tool" / "worktrees").resolve(), place / "tool")
        listing = self.codes("list").stdout
        self.assertIn("codes/ops/tool -> ", listing)
        self.assertIn("codes/sim -> ", listing)

    def test_add_refuses_what_is_not_a_checkout_and_names_taken_elsewhere(self) -> None:
        plain = self.root / "plain"
        plain.mkdir()
        res = self.codes("add", "plain", str(plain), "--desc", "x")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not the top of a git checkout", res.stderr)
        self.assertFalse((self.hub / "codes" / "plain").exists())
        res = self.codes("add", "sim", str(self.checkout))
        self.assertEqual(res.returncode, 2)
        self.assertIn("--desc", res.stderr)
        res = self.codes("add", "sim", str(self.checkout), "--desc", "x")
        self.assertEqual(res.returncode, 0, res.stderr)
        res = self.codes("add", "sim", str(self.checkout), "--group", "ops", "--desc", "x")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not in group ops", res.stderr)
        res = self.codes("add", "working", str(self.checkout), "--desc", "x")
        self.assertEqual(res.returncode, 2)
        res = self.codes("add", "sim", str(self.checkout), "--worktrees", str(self.checkout / "wt"))
        self.assertEqual(res.returncode, 2)
        self.assertIn("already leads to", res.stderr)

    def test_clone_puts_the_checkout_beside_the_hub(self) -> None:
        res = self.codes("add", "simclone", "--clone", str(self.upstream), "--desc", "cloned")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        clone = self.root / "simclone"
        self.assertTrue((clone / ".git").exists())
        self.assertEqual((self.hub / "codes" / "simclone" / "main").resolve(), clone)
        self.assertIn(f"{self.upstream} から clone", (self.hub / "codes" / "simclone" / "LOG.md").read_text(encoding="utf-8"))
        res = self.codes("add", "again", str(clone), "--clone", str(self.upstream), "--desc", "x")
        self.assertEqual(res.returncode, 2)
        self.assertIn("exists", res.stderr)

    def test_worktree_branches_from_origin_without_tracking_it(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        (self.upstream / "new.txt").write_text("new\n", encoding="utf-8")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", "upstream moved on")
        res = self.codes("worktree", "sim", "thin-output")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        target = self.root / "worktrees" / "sim" / "thin-output"
        self.assertEqual(git(target, "branch", "--show-current"), "thin-output")
        self.assertTrue((target / "new.txt").is_file())                 # fetched first
        res = subprocess.run(["git", "-C", str(target), "rev-parse", "--abbrev-ref", "@{upstream}"],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)                           # no upstream: a push goes to its own name
        code = self.hub / "codes" / "sim"
        self.assertTrue((code / "working" / "thin-output").is_dir())
        self.assertIn("worktree thin-output", (code / "LOG.md").read_text(encoding="utf-8"))
        self.assertEqual(git(self.checkout, "branch", "--show-current"), "main")   # main untouched
        self.assertIn("- thin-output  [thin-output ", self.codes("list").stdout)

        # the same topic again is refused; an existing branch is checked out in a new place
        self.assertEqual(self.codes("worktree", "sim", "thin-output").returncode, 2)
        git(self.checkout, "branch", "feature/x", "origin/main")
        res = self.codes("worktree", "sim", "x2", "--branch", "feature/x")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(git(self.root / "worktrees" / "sim" / "x2", "branch", "--show-current"), "feature/x")
        res = self.codes("worktree", "sim", "x3", "--branch", "feature/x", "--base", "origin/main")
        self.assertEqual(res.returncode, 2)
        res = self.codes("worktree", "sim", "x4", "--base", "origin/main~1")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((self.root / "worktrees" / "sim" / "x4" / "new.txt").exists())

    def test_remove_drops_the_links_and_add_brings_the_code_back(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        self.assertEqual(self.codes("worktree", "sim", "t1").returncode, 0)
        res = self.codes("remove", "sim")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("worktree left as it is", res.stdout)
        code = self.hub / "codes" / "sim"
        self.assertFalse((code / "main").is_symlink())
        self.assertTrue((code / "AGENTS.md").is_file())
        self.assertTrue(self.checkout.is_dir())
        self.assertTrue((self.root / "worktrees" / "sim" / "t1").is_dir())
        self.assertNotIn(str(self.checkout), self.work_dirs())
        self.assertIn("(removed; records kept)", self.codes("list").stdout)
        self.assertEqual(self.codes("worktree", "sim", "t2").returncode, 2)
        res = self.codes("add", "sim", str(self.checkout))
        self.assertEqual(res.returncode, 0, res.stderr)
        log = (code / "LOG.md").read_text(encoding="utf-8")
        self.assertIn("codes/ から外した", log)
        self.assertIn("codes/ に加え直した", log)
        self.assertIn(str(self.checkout), self.work_dirs())

    def test_a_bare_link_is_listed_and_removed_but_not_extended(self) -> None:
        (self.hub / "codes" / "bare").symlink_to(self.checkout)
        self.assertIn("codes/bare -> ", self.codes("list").stdout)
        res = self.codes("worktree", "bare", "t")
        self.assertEqual(res.returncode, 2)
        self.assertIn("bare link", res.stderr)
        self.assertEqual(self.codes("remove", "bare").returncode, 0)
        self.assertFalse((self.hub / "codes" / "bare").is_symlink())
        self.assertTrue(self.checkout.is_dir())


if __name__ == "__main__":
    unittest.main()
