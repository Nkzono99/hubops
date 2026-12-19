from __future__ import annotations

import json
import shutil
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
        # tidy reads the user site and uv's tools: keep the user's own out of the tests
        places = {"PYTHONUSERBASE": str(self.root / "userbase"), "UV_TOOL_DIR": str(self.root / "uvtools")}
        return subprocess.run(["bash", str(script), *args], capture_output=True, text=True,
                              env={**env, **GIT_ENV, **places})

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

    def test_tidy_removes_only_merged_clean_unnamed_idle_worktrees(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        place = self.root / "worktrees" / "sim"
        for topic in ("merged", "pushed", "local", "dirty", "pinned", "gone"):
            self.assertEqual(self.codes("worktree", "sim", topic).returncode, 0)
        (self.checkout / ".git" / "info" / "exclude").write_text("build/\n", encoding="utf-8")
        (place / "merged" / "build").mkdir()
        (place / "merged" / "build" / "x.o").write_text("object\n", encoding="utf-8")   # ignored: no obstacle
        for topic in ("pushed", "local"):
            (place / topic / f"{topic}.txt").write_text(topic, encoding="utf-8")
            git(place / topic, "add", ".")
            git(place / topic, "commit", "-q", "-m", topic)
        git(place / "pushed", "push", "-q", "origin", "pushed")
        (place / "dirty" / "notes.txt").write_text("wip\n", encoding="utf-8")
        project = self.root / "proj"
        project.mkdir()
        (project / "runops.toml").write_text(f'[simulators.sim]\nsource_repo = "{place / "pinned"}"\n',
                                             encoding="utf-8")
        (self.hub / "projects" / "proj").symlink_to(project)
        shutil.rmtree(place / "gone")
        git(self.checkout, "worktree", "add", "-q", "-b", "old", str(self.root / "elsewhere" / "old"), "origin/main")

        res = self.codes("tidy")                                         # the default --days keeps new ones
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertRegex(res.stdout, r"keep +merged .*touched 0 day")
        res = self.codes("tidy", "sim", "--days", "0")
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = {line.split()[1].split("/")[-1]: line.split()[0] for line in res.stdout.splitlines()
                 if line.startswith("  ") and "(main)" not in line}
        self.assertRegex(res.stdout, r"current +\(main\)")                # nothing new on origin
        self.assertEqual(lines, {"merged": "remove", "gone": "prune", "pushed": "decide", "local": "keep",
                                 "dirty": "keep", "pinned": "keep", "old": "remove"})
        self.assertIn("used by proj", res.stdout)
        self.assertIn("uncommitted change", res.stdout)
        self.assertIn("1 commit(s) only here", res.stdout)
        self.assertTrue((place / "merged").is_dir())                       # listing changes nothing

        res = self.codes("tidy", "sim", "--days", "0", "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((place / "merged").exists())
        self.assertNotIn("merged", git(self.checkout, "branch", "--list", "merged"))
        self.assertFalse((self.hub / "codes" / "sim" / "working" / "merged").exists())   # it was empty
        for topic in ("pushed", "local", "dirty", "pinned"):
            self.assertTrue((place / topic).is_dir(), topic)
        self.assertTrue((self.root / "elsewhere" / "old").is_dir())         # elsewhere waits for --elsewhere
        self.assertNotIn("gone", git(self.checkout, "worktree", "list"))
        log = (self.hub / "codes" / "sim" / "LOG.md").read_text(encoding="utf-8")
        self.assertIn("worktree の片付け", log)
        self.assertIn(str(place / "merged"), log)
        self.assertEqual(self.codes("tidy", "--elsewhere").returncode, 2)  # only with --apply
        res = self.codes("tidy", "sim", "--days", "0", "--apply", "--elsewhere")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse((self.root / "elsewhere" / "old").exists())

    def test_tidy_with_a_topic_removes_that_worktree_once_merged(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        self.assertEqual(self.codes("worktree", "sim", "done").returncode, 0)
        self.assertEqual(self.codes("worktree", "sim", "fresh").returncode, 0)
        done = self.root / "worktrees" / "sim" / "done"
        (done / "done.txt").write_text("done\n", encoding="utf-8")
        git(done, "add", ".")
        git(done, "commit", "-q", "-m", "done")
        git(done, "push", "-q", "origin", "done")
        res = self.codes("tidy", "sim", "done")
        self.assertRegex(res.stdout, r"decide +done ")                     # pushed, not merged yet
        git(self.upstream, "merge", "-q", "--no-edit", "done")
        (self.hub / "codes" / "sim" / "working" / "done" / "README.md").write_text("bench\n", encoding="utf-8")
        res = self.codes("tidy", "sim", "done", "--apply")                 # its age does not count
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(done.exists())
        self.assertTrue((self.hub / "codes" / "sim" / "working" / "done" / "README.md").is_file())   # the record stays
        self.assertTrue((self.root / "worktrees" / "sim" / "fresh").is_dir())   # another one, just cut, stays
        self.assertEqual(self.codes("tidy", "sim", "nothing").returncode, 2)

    def commit_upstream(self, name: str) -> None:
        (self.upstream / name).write_text(name + "\n", encoding="utf-8")
        git(self.upstream, "add", ".")
        git(self.upstream, "commit", "-q", "-m", name)

    def test_tidy_fast_forwards_main_only_when_it_is_clean_unnamed_and_behind(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        first = git(self.checkout, "rev-parse", "HEAD")
        self.commit_upstream("new.txt")
        res = self.codes("list")                                           # list does not fetch
        self.assertNotIn("behind", res.stdout)
        res = self.codes("tidy", "sim")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertRegex(res.stdout, r"advance +\(main\)  \[main [0-9a-f]+\] 1 commit\(s\) behind origin/main")
        self.assertIn("1 checkout(s) (main) behind origin", res.stdout)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), first)    # listing changes nothing
        self.assertIn("1 behind origin/main", self.codes("list").stdout)   # now fetched

        # a project that builds from the checkout holds it; a comment or a worktree inside it does not
        project = self.root / "proj"
        project.mkdir()
        (self.hub / "projects" / "proj").symlink_to(project)
        inner = self.checkout / ".worktrees" / "pin"
        git(self.checkout, "worktree", "add", "-q", "--detach", str(inner), first)
        (self.checkout / ".git" / "info" / "exclude").write_text("/.worktrees/\n", encoding="utf-8")
        (project / "runops.toml").write_text(f'# source_repo = "{self.checkout}"\n[simulators.sim]\n'
                                             f'source_repo = "{inner}"\n[simulators.old]\n'
                                             f'source_repo = "{self.checkout / ".worktrees" / "gone"}"\n',
                                             encoding="utf-8")
        self.assertRegex(self.codes("tidy", "sim").stdout, r"advance +\(main\)")
        (project / "runops.toml").write_text(f'[simulators.sim]\nsource_repo = "{self.checkout / "src"}"\n',
                                             encoding="utf-8")                # a path the branch carries
        res = self.codes("tidy", "sim", "--apply")
        self.assertRegex(res.stdout, r"hold +\(main\) .*named by proj")
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), first)
        (project / "runops.toml").write_text("", encoding="utf-8")

        # a change to a tracked file holds it; an untracked file does not
        (self.checkout / "README.md").write_text("edited\n", encoding="utf-8")
        self.assertRegex(self.codes("tidy", "sim").stdout, r"hold +\(main\) .*1 uncommitted change")
        git(self.checkout, "checkout", "--", "README.md")
        (self.checkout / "scratch.txt").write_text("mine\n", encoding="utf-8")

        res = self.codes("tidy", "sim", "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("advanced main", res.stdout)
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), git(self.upstream, "rev-parse", "HEAD"))
        self.assertTrue((self.checkout / "scratch.txt").is_file())
        log = (self.hub / "codes" / "sim" / "LOG.md").read_text(encoding="utf-8")
        self.assertIn("main を origin に進めた", log)
        self.assertRegex(self.codes("tidy", "sim").stdout, r"current +\(main\)")

        # a local commit or another branch holds it; worktree points out a main that can follow
        self.commit_upstream("later.txt")
        res = self.codes("worktree", "sim", "next")
        self.assertIn("main is 1 commit(s) behind origin/main and can follow it", res.stdout)
        git(self.checkout, "checkout", "-q", "-b", "side")
        self.assertRegex(self.codes("tidy", "sim").stdout, r"hold +\(main\) .*on side, not main")
        git(self.checkout, "checkout", "-q", "main")
        (self.checkout / "local.txt").write_text("local\n", encoding="utf-8")
        git(self.checkout, "add", "local.txt")
        git(self.checkout, "commit", "-q", "-m", "local")
        self.assertRegex(self.codes("tidy", "sim", "--apply").stdout, r"hold +\(main\) .*1 commit\(s\) on main")

    def repo(self, path: Path, files: dict[str, str]) -> Path:
        """A git repository at PATH holding FILES, committed."""
        path.mkdir(parents=True, exist_ok=True)
        if not (path / ".git").exists():
            git(path, "init", "-q", "-b", "main")
        for name, text in files.items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(text, encoding="utf-8")
        git(path, "add", "-A")
        git(path, "commit", "-q", "--allow-empty", "-m", "files")
        return path

    def test_tidy_holds_main_that_scripts_environments_or_a_hold_use(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        self.commit_upstream("new.txt")
        first = git(self.checkout, "rev-parse", "HEAD")
        (self.checkout / ".git" / "info" / "exclude").write_text("/.venv/\n/.cache/\n", encoding="utf-8")
        (self.checkout / "data").mkdir()
        (self.checkout / "data" / "table.csv").write_text("1\n", encoding="utf-8")
        (self.checkout / ".cache").mkdir()
        main = r"advance +\(main\)"

        # a paper's script that reads a file in the checkout holds it; a retired script, a document, the checkout
        # alone, a cache, a path that is not there and a script not committed do not
        paper = self.repo(self.root / "paper", {
            "figures/_retired/old.py": f'open("{self.checkout}/data/table.csv")\n',
            "notes.md": f"{self.checkout}/data/table.csv\n",
            "figures/list.py": f'SOURCES = ["{self.checkout}", "{self.checkout}/README.md", '
                               f'"{self.checkout}/.cache", "{self.checkout}/data/gone.csv", '
                               f'"{self.checkout}-worktrees/x"]\n'})
        (self.hub / "papers" / "paper").symlink_to(paper)
        (paper / "figures" / "plot.py").write_text(f'open("{self.checkout}/data/table.csv")\n', encoding="utf-8")
        self.assertRegex(self.codes("tidy", "sim").stdout, main)
        self.repo(paper, {})
        res = self.codes("tidy", "sim", "--apply")
        self.assertRegex(res.stdout, r"hold +\(main\) .*named by papers/paper \(a script names data/table.csv\)")
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), first)
        git(paper, "rm", "-q", "figures/plot.py")
        self.repo(paper, {})
        self.assertRegex(self.codes("tidy", "sim").stdout, main)

        # an environment in use that holds an editable install of the checkout holds it: a project's script
        # runs the checkout's own .venv (ignored by git, so naming it alone counts for nothing)
        venv = self.checkout / ".venv"
        meta = venv / "lib" / "python3.12" / "site-packages" / "sim-0.1.dist-info"
        meta.mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (meta / "direct_url.json").write_text(json.dumps({"url": f"file://{self.checkout}",
                                                          "dir_info": {"editable": True}}), encoding="utf-8")
        self.assertRegex(self.codes("tidy", "sim").stdout, main)              # nobody runs it yet
        project = self.repo(self.root / "proj", {"runops.toml": "",
                                                 "analysis/run.sh": f"{venv}/bin/python analysis/x.py\n"})
        (self.hub / "projects" / "proj").symlink_to(project)
        self.assertRegex(self.codes("tidy", "sim").stdout,
                         r"hold +\(main\) .*sim-0.1 installed editable in .*\.venv \(used by proj\)")
        (meta / "direct_url.json").write_text(json.dumps({"url": f"file://{self.root / 'elsewhere'}",
                                                          "dir_info": {"editable": True}}), encoding="utf-8")
        self.assertRegex(self.codes("tidy", "sim").stdout, main)

        # so does the user site (every python run sees it), with the older egg-link too
        site = self.root / "userbase" / "lib" / "python3.12" / "site-packages"
        site.mkdir(parents=True)
        (site / "sim.egg-link").write_text(f"{self.checkout}\n.\n", encoding="utf-8")
        self.assertRegex(self.codes("tidy", "sim").stdout,
                         r"hold +\(main\) .*sim installed editable in .*userbase \(used by the user site\)")
        (site / "sim.egg-link").unlink()

        # a worktree that a script names stays, even merged, clean and idle
        self.assertEqual(self.codes("worktree", "sim", "pinned").returncode, 0)
        pinned = self.root / "worktrees" / "sim" / "pinned"
        self.repo(project, {"analysis/pinned.sh": f"cd {pinned} && make\n"})
        self.assertRegex(self.codes("tidy", "sim", "--days", "0").stdout, r"keep +pinned .*used by proj")

        # a person's hold, with the reason, until unhold
        self.assertEqual(self.codes("hold", "sim").returncode, 2)               # --why is required
        res = self.codes("hold", "sim", "--why", "figures of the paper until it is submitted")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("figures of the paper", (self.hub / "codes" / "sim" / "main.hold").read_text(encoding="utf-8"))
        res = self.codes("tidy", "sim", "--apply")
        self.assertRegex(res.stdout, r"hold +\(main\) .*held \(codes/sim/main.hold\): figures of the paper")
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), first)
        self.assertIn("main held (main.hold): figures of the paper", self.codes("list").stdout)
        self.assertIn("main stays 1 commit(s) behind", self.codes("worktree", "sim", "next").stdout)
        self.assertEqual(self.codes("unhold", "sim").returncode, 0)
        self.assertEqual(self.codes("unhold", "sim").returncode, 2)             # not held any more
        res = self.codes("tidy", "sim", "--apply")
        self.assertIn("advanced main", res.stdout)
        log = (self.hub / "codes" / "sim" / "LOG.md").read_text(encoding="utf-8")
        self.assertIn("main を止めた", log)
        self.assertIn("main の止めを外した", log)

    def test_a_new_worktree_points_out_the_stale_ones(self) -> None:
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        old = "2020-01-01T00:00:00+0000"
        (self.upstream / "old.txt").write_text("old\n", encoding="utf-8")
        git(self.upstream, "add", ".")
        subprocess.run(["git", "-C", str(self.upstream), "commit", "-q", "-m", "old"], check=True,
                       env={**os.environ, **GIT_ENV, "GIT_AUTHOR_DATE": old, "GIT_COMMITTER_DATE": old})
        self.assertEqual(self.codes("worktree", "sim", "stale").returncode, 0)
        stale = self.root / "worktrees" / "sim" / "stale"
        index = Path(git(stale, "rev-parse", "--git-path", "index"))
        os.utime(index if index.is_absolute() else stale / index, (1577836800, 1577836800))
        res = self.codes("worktree", "sim", "next")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("1 other worktree(s)", res.stdout)
        self.assertIn("(stale): ./hub codes tidy sim --apply", res.stdout)
        self.assertTrue(stale.is_dir())                                    # only pointed out

    def test_a_fork_pushes_to_the_copy_and_follows_the_original(self) -> None:
        up = self.upstream
        git(up, "branch", "old")                                   # a branch the checkout tracked on origin
        git(self.checkout, "fetch", "-q", "origin")
        git(self.checkout, "branch", "-q", "--track", "old", "origin/old")
        copy = self.root / "copy.git"                              # the fork, as GitHub would make it
        git(self.root, "clone", "-q", "--bare", str(up), str(copy))
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        res = self.codes("fork", "sim")                            # origin is not on GitHub and no --url
        self.assertEqual(res.returncode, 2)
        self.assertIn("--url", res.stderr)
        res = self.codes("fork", "sim", "--url", str(copy))         # the plan only
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--apply would", res.stdout)
        self.assertEqual(git(self.checkout, "remote"), "origin")
        res = self.codes("fork", "sim", "--url", str(copy), "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(git(self.checkout, "remote", "get-url", "origin"), str(copy))
        self.assertEqual(git(self.checkout, "remote", "get-url", "upstream"), str(up))
        self.assertEqual(git(self.checkout, "config", "remote.pushDefault"), "origin")
        self.assertEqual(git(self.checkout, "config", "branch.old.remote"), "upstream")
        self.assertIn("fork にした", (self.hub / "codes/sim/LOG.md").read_text(encoding="utf-8"))
        self.assertIn(f"fork: push goes to origin {copy}; follows upstream {up}", self.codes("list").stdout)
        self.assertIn("a fork already", self.codes("fork", "sim").stdout)

        # a plain git push of a branch that tracked origin goes to the copy, not to the original
        old = self.root / "old-wt"
        git(self.checkout, "worktree", "add", "-q", str(old), "old")
        (old / "o.txt").write_text("o\n", encoding="utf-8")
        git(old, "add", ".")
        git(old, "commit", "-q", "-m", "on old")
        git(old, "push", "-q")
        self.assertEqual(git(copy, "rev-parse", "old"), git(old, "rev-parse", "HEAD"))
        self.assertNotEqual(git(up, "rev-parse", "old"), git(old, "rev-parse", "HEAD"))

        # the original moves on: a new worktree starts from it (the copy lacks the commit)
        (up / "lab.txt").write_text("lab\n", encoding="utf-8")
        git(up, "add", ".")
        git(up, "commit", "-q", "-m", "lab")
        res = self.codes("worktree", "sim", "t")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("A pull request to upstream only when asked", res.stdout)
        wt = self.root / "worktrees" / "sim" / "t"
        self.assertTrue((wt / "lab.txt").is_file())
        self.assertIn("`upstream/main`", (self.hub / "codes/sim/LOG.md").read_text(encoding="utf-8"))
        (wt / "t.txt").write_text("t\n", encoding="utf-8")
        git(wt, "add", ".")
        git(wt, "commit", "-q", "-m", "topic")
        git(wt, "push", "-q", "-u", "origin", "t")

        # merged on the copy only, the worktree can go; main follows the original, not the copy
        git(copy, "update-ref", "refs/heads/main", git(wt, "rev-parse", "HEAD"))
        res = self.codes("tidy", "sim", "t", "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("in origin/main", res.stdout)
        self.assertFalse(wt.exists())
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), git(up, "rev-parse", "main"))
        self.assertIn("main を upstream に進めた", (self.hub / "codes/sim/LOG.md").read_text(encoding="utf-8"))

    def test_add_can_make_the_code_a_fork_of_an_existing_copy(self) -> None:
        copy = self.root / "copy.git"
        git(self.root, "clone", "-q", "--bare", str(self.upstream), str(copy))
        res = self.codes("add", "simf", "--clone", str(self.upstream), "--fork", str(copy), "--desc", "forked")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        clone = self.root / "simf"
        self.assertEqual(git(clone, "remote", "get-url", "origin"), str(copy))
        self.assertEqual(git(clone, "remote", "get-url", "upstream"), str(self.upstream))

    def test_a_fork_that_follows_its_copy_develops_there_and_feeds_back_to_the_original(self) -> None:
        up, log = self.upstream, self.hub / "codes" / "sim" / "LOG.md"
        copy = self.root / "copy.git"
        git(self.root, "clone", "-q", "--bare", str(up), str(copy))
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        res = self.codes("follow", "sim", "origin")
        self.assertEqual(res.returncode, 2)                             # not a fork: it follows origin anyway
        self.assertIn("not a fork", res.stderr)
        self.assertEqual(self.codes("fork", "sim", "--url", str(copy), "--apply").returncode, 0)

        # the list tells how the copy stands against the original, and how to sync it (not done for you)
        self.commit_upstream("lab.txt")
        self.codes("tidy", "sim")                                       # fetches both
        listing = self.codes("list").stdout
        self.assertIn("origin/main is 1 behind upstream/main (last fetch)", listing)
        sync = listing.split("sync it (not done here): ")[1].splitlines()[0]
        self.assertEqual(sync, f"git -C {self.checkout} push origin upstream/main:main")
        self.assertEqual(subprocess.run(sync.split(), capture_output=True, env={**os.environ, **GIT_ENV}).returncode, 0)
        self.assertEqual(git(copy, "rev-parse", "main"), git(up, "rev-parse", "main"))
        self.assertIn("origin/main is even with upstream/main", self.codes("list").stdout)

        # work is merged into the copy; from now on the code follows it
        work = self.root / "work"
        git(self.root, "clone", "-q", str(copy), str(work))
        (work / "mine.txt").write_text("mine\n", encoding="utf-8")
        git(work, "add", ".")
        git(work, "commit", "-q", "-m", "mine")
        git(work, "push", "-q", "origin", "main")
        res = self.codes("follow", "sim", "origin")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(git(self.checkout, "config", "hubops.follow"), "origin")
        self.assertIn(f"follows origin (hubops.follow), where work merges; upstream {up} gets changes back", res.stdout)
        self.assertIn("追う先を origin にした", log.read_text(encoding="utf-8"))
        self.assertIn("follows origin already", self.codes("follow", "sim", "origin").stdout)

        # a new worktree starts from the copy's main, with the commit the original lacks
        res = self.codes("worktree", "sim", "t")
        self.assertEqual(res.returncode, 0, res.stderr)
        wt = self.root / "worktrees" / "sim" / "t"
        self.assertTrue((wt / "mine.txt").is_file())
        self.assertIn("を `origin/main`", log.read_text(encoding="utf-8"))
        self.assertIn("A pull request for t opens on origin (gh pr create); one to upstream only when asked", res.stdout)
        self.assertIn("t holds 1 commit(s) that upstream/main lacks", res.stdout)
        self.assertIn("origin/main is 1 ahead of upstream/main (last fetch): changes not fed back", self.codes("list").stdout)

        # merged into the copy's main, the worktree can go and main follows the copy, not the original
        (wt / "t.txt").write_text("t\n", encoding="utf-8")
        git(wt, "add", ".")
        git(wt, "commit", "-q", "-m", "topic")
        git(wt, "push", "-q", "origin", "t")
        git(copy, "update-ref", "refs/heads/main", git(wt, "rev-parse", "HEAD"))
        self.commit_upstream("lab2.txt")
        res = self.codes("tidy", "sim", "t", "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertRegex(res.stdout, r"advance +\(main\)  \[main [0-9a-f]+\] 3 commit\(s\) behind origin/main")
        self.assertIn("in origin/main", res.stdout)
        self.assertFalse(wt.exists())
        self.assertEqual(git(self.checkout, "rev-parse", "HEAD"), git(copy, "rev-parse", "main"))
        self.assertFalse((self.checkout / "lab2.txt").exists())
        self.assertIn("main を origin に進めた", log.read_text(encoding="utf-8"))
        self.assertIn("origin/main is 2 ahead of and 1 behind upstream/main", self.codes("list").stdout)

        # one change fed back from a branch cut from the original: merged there, its worktree can go too
        res = self.codes("worktree", "sim", "fb", "--base", "upstream/main")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("lacks", res.stdout)
        fb = self.root / "worktrees" / "sim" / "fb"
        (fb / "fb.txt").write_text("fb\n", encoding="utf-8")
        git(fb, "add", ".")
        git(fb, "commit", "-q", "-m", "feedback")
        git(fb, "push", "-q", "origin", "fb")
        git(up, "pull", "-q", "--ff-only", str(copy), "fb")
        res = self.codes("tidy", "sim", "fb", "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("in upstream/main", res.stdout)
        self.assertFalse(fb.exists())

        # back to following the original: today's behaviour
        res = self.codes("follow", "sim", "upstream")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"fork: push goes to origin {copy}; follows upstream {up}", res.stdout)
        self.assertIn("追う先を upstream にした", log.read_text(encoding="utf-8"))
        res = self.codes("worktree", "sim", "u")
        self.assertIn("A pull request to upstream only when asked", res.stdout)
        u = self.root / "worktrees" / "sim" / "u"
        self.assertTrue((u / "lab2.txt").is_file())
        self.assertFalse((u / "t.txt").exists())
        self.assertRegex(self.codes("tidy", "sim").stdout, r"hold +\(main\) .*2 commit\(s\) on main that upstream/main lacks")

    def test_fork_and_add_can_set_what_the_fork_follows(self) -> None:
        copy = self.root / "copy.git"
        git(self.root, "clone", "-q", "--bare", str(self.upstream), str(copy))
        res = self.codes("add", "simf", "--clone", str(self.upstream), "--follow", "origin", "--desc", "x")
        self.assertEqual(res.returncode, 2)                             # --follow goes with --fork
        self.assertIn("--follow goes with --fork", res.stderr)
        res = self.codes("add", "simf", "--clone", str(self.upstream), "--fork", str(copy), "--follow", "origin",
                         "--desc", "forked")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        clone = self.root / "simf"
        self.assertEqual(git(clone, "config", "hubops.follow"), "origin")
        self.assertIn("follows origin (hubops.follow)", res.stdout)
        self.assertIn("`hubops.follow = origin`", (self.hub / "codes/simf/LOG.md").read_text(encoding="utf-8"))

        # on a fork already: the plan, then --apply
        res = self.codes("fork", "simf", "--follow", "upstream")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--apply would", res.stdout)
        self.assertIn("follow upstream (hubops.follow = upstream)", res.stdout)
        self.assertEqual(git(clone, "config", "hubops.follow"), "origin")
        res = self.codes("fork", "simf", "--follow", "upstream", "--apply")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(git(clone, "config", "hubops.follow"), "upstream")
        self.assertIn("a fork already", self.codes("fork", "simf", "--follow", "upstream").stdout)

        # a fork to be: the plan says what it will follow
        self.assertEqual(self.codes("add", "sim", str(self.checkout), "--desc", "x").returncode, 0)
        res = self.codes("fork", "sim", "--url", str(copy), "--follow", "origin")
        self.assertIn("follow origin (hubops.follow = origin)", res.stdout)
        self.assertNotIn("main follows it", res.stdout)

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
