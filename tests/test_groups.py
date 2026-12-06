"""Member projects in groups: projects/GROUP/NAME (./hub new|attach --group, ./hub move)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

from helpers import REPO, load, member


class GroupTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.hub = root / "hub"
        self.bin = root / "bin"
        self.bin.mkdir()
        (self.bin / "python").symlink_to(sys.executable)  # ./hub takes the Python beside runo
        runo = self.bin / "runo"
        runo.write_text('#!/bin/sh\n[ "$1" = list ] && echo "[]"\n[ "$1" = init ] && touch runops.toml AGENTS.md\nexit 0\n')
        runo.chmod(0o755)
        self.assertEqual(self.hub_cmd("init", str(self.hub), script=REPO / "hub").returncode, 0)
        self.a = member(self.hub, "a")
        self.b = member(self.hub, "b")
        projects = load("projects", self.hub)
        projects.main(["add", "a", "emses", "goal a"])
        projects.main(["add", "b", "beach", "goal b"])

    def hub_cmd(self, *args: str, script: Path | None = None) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        env["PATH"] = f"{self.bin}{os.pathsep}{os.environ['PATH']}"
        return subprocess.run(["bash", str(script or self.hub / "hub"), *args], capture_output=True, text=True, env=env)

    def ok(self, *args: str) -> str:
        res = self.hub_cmd(*args)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        return res.stdout

    def agents(self) -> list[str]:
        return [line for line in (self.hub / "AGENTS.md").read_text(encoding="utf-8").splitlines() if line.startswith("| `projects/")]

    def project(self, name: str, marker: str = "runops.toml") -> Path:
        real = self.hub.parent / f"real_{name}"
        real.mkdir()
        (real / marker).write_text("[project]\n", encoding="utf-8")
        return real

    def test_move_puts_the_link_in_a_group_and_keeps_the_name(self) -> None:
        card = self.hub / "slides/20261205/cards/x/card.toml"
        card.parent.mkdir(parents=True)
        card.write_text('from = "projects/a/analysis/f.png"\n', encoding="utf-8")
        out = self.ok("move", "a", "dust")
        self.assertIn("moved a: projects/a -> projects/dust/a", out)
        link = self.hub / "projects/dust/a"
        self.assertEqual(os.readlink(link), "../../../project_a")  # still relative, one level deeper
        self.assertEqual(link.resolve(), self.a)
        self.assertFalse((self.hub / "projects/a").is_symlink())
        projects = load("projects", self.hub)
        self.assertEqual(projects.member_paths(self.hub), [link, self.hub / "projects/b"])
        self.assertEqual(projects.member_group(self.hub, link), "dust")
        self.assertEqual(projects.groups(self.hub), ["dust"])
        self.assertEqual(projects.find(self.hub, "a"), link)
        self.assertEqual(self.agents(), ["| `projects/dust/a/` | emses | goal a |", "| `projects/b/` | beach | goal b |"])
        self.assertEqual(card.read_text(encoding="utf-8"), f'from = "{self.a}/analysis/f.png"\n')  # no path through the old link
        listing = self.ok("list")
        self.assertIn("===== dust/a (", listing)
        self.assertIn("===== b (", listing)

        self.ok("move", "b", "dust")  # a group's rows stay together, in table order
        self.assertEqual(self.agents(), ["| `projects/dust/a/` | emses | goal a |", "| `projects/dust/b/` | beach | goal b |"])
        self.ok("move", "projects/dust/a", ".")
        self.assertEqual(os.readlink(self.hub / "projects/a"), "../../project_a")
        self.ok("move", "b", ".")
        self.assertFalse((self.hub / "projects/dust").exists())  # an empty group leaves no directory behind
        self.assertEqual(sorted(self.agents()), ["| `projects/a/` | emses | goal a |", "| `projects/b/` | beach | goal b |"])

    def test_groups_nest_and_a_member_is_not_a_group(self) -> None:
        self.ok("move", "a", "obs/moon")
        self.assertEqual((self.hub / "projects/obs/moon/a").resolve(), self.a)
        self.assertEqual(load("projects", self.hub).groups(self.hub), ["obs", "obs/moon"])
        res = self.hub_cmd("move", "b", "obs/moon/a")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not a group", res.stderr)
        res = self.hub_cmd("move", "b", "Dust")
        self.assertEqual(res.returncode, 2)

    def test_new_and_attach_take_a_group(self) -> None:
        real = self.project("orbit", "obsops.toml")
        self.ok("attach", "orbit", str(real), "--group", "obs", "--desc", "観測")
        link = self.hub / "projects/obs/orbit"
        self.assertEqual(os.readlink(link), "../../../real_orbit")
        self.assertEqual(link.resolve(), real)
        self.ok("move", "a", "dust")
        self.ok("new", "crater", "generic", "--group", "dust", "--desc", "地形")
        self.assertEqual((self.hub / "projects/dust/crater").resolve(), self.hub.parent / "project_crater")
        self.assertEqual(self.agents(), ["| `projects/dust/a/` | emses | goal a |", "| `projects/dust/crater/` | generic | 地形 |",
                                         "| `projects/b/` | beach | goal b |", "| `projects/obs/orbit/` | obsops | 観測 |"])
        other = self.project("a2")
        res = self.hub_cmd("attach", "a", str(other), "emses", "--group", "obs", "--desc", "x")
        self.assertEqual(res.returncode, 2)  # a name is unique across groups
        self.assertIn("already exists", res.stderr)
        res = self.hub_cmd("attach", "x", str(other), "emses", "--group", "obs/orbit", "--desc", "x")
        self.assertEqual(res.returncode, 2)  # a member is not a group
        dirs = json.loads((self.hub / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertIn(str(real), dirs["permissions"]["additionalDirectories"])

        self.ok("detach", "projects/obs/orbit/")
        self.assertFalse((self.hub / "projects/obs").exists())
        self.assertNotIn("orbit", "".join(self.agents()))

    def test_defer_and_restore_keep_the_group(self) -> None:
        self.ok("move", "a", "dust")
        self.ok("defer", "projects/dust/a", "--why", "後回し")
        self.assertEqual((self.hub / "deferred/projects/a").resolve(), self.a)
        self.assertFalse((self.hub / "projects/dust").exists())
        shelf = tomllib.loads((self.hub / ".hub/shelf.toml").read_text(encoding="utf-8"))
        self.assertEqual(shelf["projects/a"]["group"], "dust")
        self.assertEqual(shelf["projects/a"]["row"], "| `projects/dust/a/` | emses | goal a |")
        self.assertIn("(group dust)", self.ok("shelf"))
        self.ok("move", "a", "terrain")  # set aside: only where restore puts it changes
        self.ok("restore", "a")
        self.assertEqual((self.hub / "projects/terrain/a").resolve(), self.a)
        self.assertEqual(list((self.hub / "deferred" / "projects").iterdir()), [])  # the place stays, empty
        self.assertEqual(self.agents(), ["| `projects/b/` | beach | goal b |", "| `projects/terrain/a/` | emses | goal a |"])

    def test_a_name_held_twice_is_reported_and_refused(self) -> None:
        (self.hub / "projects/dust").mkdir()
        (self.hub / "projects/dust/a").symlink_to("../../../project_b")
        projects = load("projects", self.hub)
        self.assertEqual(list(projects.duplicates(self.hub)), ["a"])
        self.assertEqual([p.name for p in projects.member_paths(self.hub)], ["a", "b"])
        res = self.hub_cmd("relink")
        self.assertIn("a is held by 2 links", res.stdout)
        res = self.hub_cmd("defer", "a")
        self.assertEqual(res.returncode, 2)
        self.assertIn("more than one group", res.stderr)

    def test_the_board_reads_a_grouped_row_and_keeps_a_group_together(self) -> None:
        self.ok("move", "a", "dust")
        c = member(self.hub, "c")
        load("projects", self.hub).main(["add", "c", "emses", "goal c"])
        self.ok("move", "c", "dust")
        board = load("board", self.hub)
        goal = board.descriptions(self.hub)
        self.assertEqual(goal, {"a": "goal a", "c": "goal c", "b": "goal b"})
        members = [self.hub / "projects/b", self.hub / "projects/dust/c", self.hub / "projects/dust/a"]
        self.assertEqual([m.name for m in board.order(members, {"a": "", "b": "", "c": ""}, self.hub)], ["a", "c", "b"])
        self.assertTrue(c.is_dir())


if __name__ == "__main__":
    unittest.main()
