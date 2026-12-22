from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import unittest.mock
from datetime import timedelta
from pathlib import Path

from contextlib import redirect_stdout

from helpers import REPO, grand_site, kudpc_site, load, member


def inline(value) -> str:
    """A TOML inline value (enough for the manifests these tests write)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(inline(v) for v in value) + "]"
    return "{ " + ", ".join(f"{json.dumps(k)} = {inline(v)}" for k, v in value.items()) + " }"


FAKE_AGENT = textwrap.dedent("""\
    import os, sys, time
    args = sys.argv[1:]
    prompt = sys.stdin.read()
    last = args[args.index("--output-last-message") + 1]
    reading = args[args.index("--sandbox") + 1] == "read-only"
    review = reading and os.environ.get("FAKE_REVIEW") is not None
    if "研究モードの書く役" in prompt and os.environ.get("FAKE_BRIEF") is not None:
        with open(os.path.join(args[args.index("--cd") + 1], "BRIEF.md"), "w") as f:
            f.write(os.environ["FAKE_BRIEF"])
    asked = reading and "聞き役" in prompt and os.environ.get("FAKE_DIRECTIONS") is not None
    with open(last, "w") as f:
        f.write(os.environ["FAKE_DIRECTIONS"] if asked else os.environ["FAKE_REVIEW"] if review
                else "- 解析: fake agent was here\\n")
    time.sleep(float(os.environ.get("FAKE_AGENT_SLEEP", "0")))
    if os.environ.get("FAKE_AGENT_TOUCH"):
        with open(os.environ["FAKE_AGENT_TOUCH"], "a") as f:
            f.write("changed by the agent\\n")
""")


class AutoBase(unittest.TestCase):
    """A hub with one member project, demo, and runs written as manifests (no tests here)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name) / "hub"
        (self.hub / ".hub").mkdir(parents=True)
        self.auto = load("auto", self.hub)
        self.auto.POLL = 0.05
        self.project = member(self.hub, "demo")
        self.runs: list[dict] = []
        self.calls: list[tuple] = []
        self.auto.list_runs = lambda path: self.runs
        self.auto.allocation = lambda fresh=True: {"at": "x", "allocated": 100.0, "remaining": 50.0}
        self.auto.set_project_table("demo", {"analyze": True, "continue": True, "derive": True})
        kudpc_site(self.auto)
        self.config = self.auto.load_config()
        self.fake_cli("codex", """
            import sys
            sys.exit("a test ran codex without a stand-in of its own")
        """)    # no test may start the real one: it costs its owner tokens and minutes

    def add_run(self, rid: str, status: str = "created", parent: str = "", by: str = "hub-auto",
                params: dict | None = None, job: dict | None = None, attempts: list | None = None,
                input_hash: str = "", adapter: str = "beach", why: str = "", notes: list | None = None,
                tags: list | None = None, continued: bool = True, extra: list | None = None) -> dict:
        run_dir = f"runs/{rid}"
        job = {"partition": "gr20001a", "walltime": "1:00:00", "processes": 8, "threads": 14, "cores": 14,
               **(job or {})}
        if attempts:
            job["attempts"] = attempts
        origin = {"parent_run": parent, "created_by": by}
        if parent:  # what runops (>= 2.13) records for runo new --from PARENT [--continue]
            origin |= {"continued": continued, "continue_extra": extra or []} if continued else {"continued": False}
        data = {
            "run": {"id": rid, "status": status, "why": why or f"why {rid}"},
            "origin": origin,
            "simulator": {"adapter": adapter},
            "job": job,
            "params": params or {"run.batch_count": 100},
        }
        if notes:
            data["notes"] = notes
        (self.project / run_dir).mkdir(parents=True)
        (self.project / run_dir / "manifest.toml").write_text(
            "".join(f"{k} = {inline(v)}\n" for k, v in data.items()), encoding="utf-8")
        entry = {"id": rid, "status": status, "run_dir": run_dir, "parent_run": parent,
                 "input_hash": input_hash or f"sha256:{rid}", "label": rid, "tags": tags or []}
        self.runs.append(entry)
        return entry

    def finished(self, hours_ago: float, hours: float = 1.0, job_id: str = "1") -> list[dict]:
        end = self.auto.now() - timedelta(hours=hours_ago)
        start = end - timedelta(hours=hours)
        return [{"job_id": job_id, "started_at": self.auto.stamp(start), "finished_at": self.auto.stamp(end),
                 "slurm_state": "COMPLETED"}]

    def write_log(self) -> None:
        (self.project / "LOG.md").write_text("# Log\n\n## 2026-01-01 — start\n", encoding="utf-8")

    def configure_fake_agent(self, sleep: float) -> None:
        agent = Path(self.hub.parent) / "fake_agent.py"
        agent.write_text(FAKE_AGENT, encoding="utf-8")
        os.environ["FAKE_AGENT_SLEEP"] = str(sleep)
        self.addCleanup(os.environ.pop, "FAKE_AGENT_SLEEP", None)
        self.config["auto"]["runner"] = [sys.executable, str(agent)]

    def fake_cli(self, name: str, body: str) -> str:
        """A stand-in for an agent's command line (codex, claude, agy) on PATH for this test."""
        bin_dir = Path(self.hub.parent) / "readerbin"
        bin_dir.mkdir(exist_ok=True)
        path = bin_dir / name
        path.write_text(f"#!{sys.executable}\n" + textwrap.dedent(body), encoding="utf-8")
        path.chmod(0o755)
        if str(bin_dir) not in os.environ["PATH"].split(os.pathsep):
            old = os.environ["PATH"]
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{old}"
            self.addCleanup(os.environ.__setitem__, "PATH", old)
        return str(path)


class AutoTest(AutoBase):
    # ------------------------------------------------------------ core-hours and continuations

    def test_core_hours_follow_the_rsc_layout(self) -> None:
        job = {"processes": 8, "threads": 14, "cores": 14, "walltime": "120:00:00"}
        site = self.auto.site_settings(self.config)
        self.assertEqual(self.auto.job_cores(job, site), 112)
        self.assertEqual(self.auto.reserved(job, site), 13440)
        self.assertEqual(self.auto.walltime_hours("1-00:30:00"), 24.5)

    def test_a_continuation_is_what_runops_records_as_one_and_keeps_the_layout(self) -> None:
        # runops >= 2.13 records origin.continued, and in continue_extra the inputs changed beyond the
        # adapter's continuation keys; the hub no longer keeps its own table of keys per adapter
        parent = {"simulator": {"adapter": "beach"}, "params": {"run.batch_count": 100, "x": 1},
                  "job": {"processes": 8, "cores": 14, "walltime": "1:00:00"}}
        child = {"simulator": {"adapter": "beach"}, "params": {"run.batch_count": 200, "x": 1},
                 "origin": {"continued": True, "continue_extra": []},
                 "job": {"processes": 8, "cores": 14, "walltime": "9:00:00", "pre_commands": ["check"]}}
        self.assertEqual(self.auto.continuation_problems(self.config, parent, child), [])
        child["origin"]["continue_extra"] = ["x", "species.1.wp"]
        self.assertIn("x, species.1.wp", self.auto.continuation_problems(self.config, parent, child)[0])
        child["origin"] = {"continued": False}
        self.assertIn("--continue", self.auto.continuation_problems(self.config, parent, child)[0])
        child["origin"] = {}
        self.assertIn("runops before 2.13", self.auto.continuation_problems(self.config, parent, child)[0])
        child["origin"] = {"continued": True, "continue_extra": []}
        child["job"]["processes"] = 4
        self.assertIn("layout", self.auto.continuation_problems(self.config, parent, child)[0])
        child["job"]["processes"] = 8
        child["job"]["modules"] = ["hdf5"]
        self.assertIn("modules", self.auto.continuation_problems(self.config, parent, child)[0])
        self.assertEqual(self.auto.flat_params({"run.batch_count": 3, "a": {"b": [1, 2]}}),
                         {"run.batch_count": 3, "a.b": [1, 2]})

    # ------------------------------------------------------------ the gate

    def test_the_gate_submits_only_runs_auto_created(self) -> None:
        self.add_run("R1", by="agent")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertTrue(any("created by agent" in p for p in problems), problems)

    def test_a_follow_up_is_capped_at_derived_per_run(self) -> None:
        self.add_run("R1", job={"walltime": "4:00:00"})  # 112 cores x 4 h = 448
        self.add_run("R2", job={"walltime": "5:00:00"})  # 560
        plans, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertEqual(problems, [])
        self.assertEqual(plans[0]["reserved_core_h"], 448)
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R2"], "derive")
        self.assertTrue(any("derived_per_run" in p for p in problems), problems)

    def test_a_continuation_may_use_no_more_than_its_parent_used(self) -> None:
        self.add_run("P", status="completed", by="human", job={"processes": 1, "cores": 100, "threads": 100},
                     attempts=self.finished(48, hours=1.0))  # used 100 core-h
        self.add_run("C1", parent="P", params={"run.batch_count": 200},
                     job={"processes": 1, "cores": 100, "threads": 100, "walltime": "2:00:00"})
        _, problems = self.auto.gate(self.config, "demo", self.project, ["C1"], "continue")
        self.assertTrue(any("continuation limit 100" in p for p in problems), problems)
        self.runs.pop()
        self.add_run("C2", parent="P", params={"run.batch_count": 200},
                     job={"processes": 1, "cores": 100, "threads": 100, "walltime": "1:00:00"})
        _, problems = self.auto.gate(self.config, "demo", self.project, ["C2"], "continue")
        self.assertEqual(problems, [])

    def test_a_parent_with_a_running_child_gets_no_second_continuation(self) -> None:
        self.add_run("P", status="completed", by="human", attempts=self.finished(48, hours=10))
        self.add_run("H", status="running", parent="P", by="human", params={"run.batch_count": 300})
        self.add_run("C", parent="P", params={"run.batch_count": 200})
        _, problems = self.auto.gate(self.config, "demo", self.project, ["C"], "continue")
        self.assertTrue(any("already has a waiting or running child (H)" in p for p in problems), problems)

    def test_a_derived_input_cannot_pass_as_a_continuation(self) -> None:
        self.add_run("P", status="completed", by="human", attempts=self.finished(48, hours=10))
        self.add_run("C", parent="P", params={"run.batch_count": 100, "seed": 2}, extra=["seed"])
        _, problems = self.auto.gate(self.config, "demo", self.project, ["C"], "continue")
        self.assertTrue(any("seed" in p for p in problems), problems)
        self.add_run("D", parent="P", params={"run.batch_count": 200}, continued=False)
        _, problems = self.auto.gate(self.config, "demo", self.project, ["D"], "continue")
        self.assertTrue(any("not made with runo new --from PARENT --continue" in p for p in problems), problems)

    def test_the_chain_of_auto_continuations_is_limited(self) -> None:
        self.add_run("H", status="completed", by="human", attempts=self.finished(90, hours=50))
        parent = "H"
        for i in range(3):
            self.add_run(f"A{i}", status="completed", parent=parent, params={"run.batch_count": 100 + i},
                         attempts=self.finished(80 - 10 * i, hours=5))
            parent = f"A{i}"
        self.add_run("A3", parent=parent, params={"run.batch_count": 200})
        _, problems = self.auto.gate(self.config, "demo", self.project, ["A3"], "continue")
        self.assertTrue(any("max_auto_chain" in p for p in problems), problems)
        # a research project continues its own runs as a matter of course: its own limits bound it instead
        self.auto.set_project_table("demo", {"mode": "research", "analyze": True, "continue": True})
        table = ('\n[research.demo]\nstart = "2026-01-01"\nend = "2099-01-01"\npartitions = ["gr20001a"]\n'
                 'autonomy = 1.0\nweek_core_h = 100000\nterm_core_h = 100000\nper_run_core_h = 100000\n')
        with open(self.auto.auto_dir() / "config.toml", "a", encoding="utf-8") as handle:
            handle.write(table)
        _, problems = self.auto.gate(self.auto.load_config(), "demo", self.project, ["A3"], "continue")
        self.assertFalse(any("max_auto_chain" in p for p in problems), problems)

    def test_the_weekly_partition_and_core_limits_apply(self) -> None:
        self.config["budget"]["partition"] = {"gr20001a": 100}
        self.add_run("R1")  # 112 core-h
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertTrue(any("gr20001a would reach 112 of 100" in p for p in problems), problems)
        self.add_run("R2", job={"partition": "elsewhere"})
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R2"], "derive")
        self.assertTrue(any("has no budget" in p for p in problems), problems)
        self.config["budget"]["max_cores"] = 100
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertTrue(any("max_cores" in p for p in problems), problems)

    def test_nothing_goes_to_a_floor_partition_when_the_allocation_runs_low(self) -> None:
        self.auto.allocation = lambda fresh=True: {"at": "x", "allocated": 100.0, "remaining": 5.0}
        self.add_run("R1")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertTrue(any("floor_fraction" in p for p in problems), problems)

    def test_a_paused_auto_or_a_held_project_submits_nothing(self) -> None:
        self.add_run("R1")
        self.auto.set_control(want="paused")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertIn("hub auto is paused", problems)
        self.auto.set_control(want="run")
        self.auto.write_json(self.auto.auto_dir() / "holds.json", {"demo": {"why": "rethinking"}})
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertTrue(any("rethinking" in p for p in problems), problems)

    def test_a_submission_records_its_job_id_or_its_failure(self) -> None:
        answer = json.dumps([{"id": "R1", "job_id": "9", "result": "submitted"},
                             {"id": "R2", "job_id": "", "result": "not_submitted", "error": "boom"}])
        calls = []

        def fake_runo(project, *args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0 if args[0] != "submit" else 1, answer if args[0] == "submit" else "", "")

        self.auto.runo = fake_runo
        plans = [{"project": "demo", "run": rid, "run_dir": f"runs/{rid}", "kind": "derive", "partition": "gr20001a",
                  "cores": 8, "walltime_h": 1, "reserved_core_h": 8, "parent": ""} for rid in ("R1", "R2")]
        events = self.auto.submit_plans("demo", self.project, plans, "T1", "basis")
        self.assertEqual([(e["event"], e.get("job_id"), e.get("error")) for e in events],
                         [("submit", "9", None), ("submit-failed", None, "boom")])
        self.assertEqual(calls[0][:3], ("submit", "R1", "R2"))
        self.assertEqual(calls[1][:2], ("note", "R1"))
        self.assertEqual([e["event"] for e in self.auto.ledger()], ["planned", "planned", "submit", "submit-failed"])

    def test_proposals_questions_and_releases_from_the_command_line(self) -> None:
        os.environ.update(HUB_AUTO_PROJECT="demo", HUB_AUTO_TICK="T1")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("HUB_AUTO_PROJECT", "HUB_AUTO_TICK")])
        quiet = open(os.devnull, "w")
        self.addCleanup(quiet.close)
        with unittest.mock.patch("sys.stdout", quiet):
            self.assertEqual(self.auto.main(["propose", "--kind", "derive", "--title", "seed 2", "--why", "w",
                                             "--core-h", "300"]), 0)
            self.assertEqual(self.auto.main(["propose", "--kind", "other", "--title", "x", "--why", "w"]), 2)
            self.assertEqual(self.auto.main(["defer", "R1", "--why", "質問: 10 eV?"]), 0)
            self.assertIn("R1", self.auto.deferred(self.auto.ledger(), "demo"))
            self.assertEqual(self.auto.main(["release", "demo/R1"]), 0)
            self.assertNotIn("R1", self.auto.deferred(self.auto.ledger(), "demo"))
            self.assertEqual(self.auto.main(["approve", "1", "--yes"]), 0)
            self.assertEqual(self.auto.main(["status"]), 0)
        self.assertEqual(self.auto.proposal(1)["status"], "accepted")
        work = self.auto.worklist(self.config, "demo", self.project, [], [], "T2")
        self.assertEqual([p["id"] for p in work["proposals"]], [1])

    def propose(self, *args: str) -> int:
        with unittest.mock.patch("sys.stdout", io.StringIO()):
            return self.auto.main(["propose", "--kind", "derive", "--title", "t", "--why", "w", *args])

    def test_a_proposal_whose_runs_went_ahead_without_it_is_shown_so_and_closed_by_the_tick(self) -> None:
        os.environ.update(HUB_AUTO_PROJECT="demo", HUB_AUTO_TICK="T1")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("HUB_AUTO_PROJECT", "HUB_AUTO_TICK")])
        for rid in ("A", "B", "C", "D"):
            self.add_run(rid)
        self.assertEqual(self.propose("--run", "A", "--run", "B"), 0)   # 1: both go ahead below
        self.assertEqual(self.propose("--run", "C", "--run", "D"), 0)   # 2: one of two goes ahead
        self.assertEqual(self.propose("--core-h", "100"), 0)            # 3: no runs to look at
        os.environ.pop("HUB_AUTO_TICK")
        for run, state in zip(self.runs, ("running", "submitted", "running")):
            run["status"] = state                  # submitted by a research gate or a person, not by approve
        out = io.StringIO()
        with unittest.mock.patch("sys.stdout", out):
            self.assertEqual(self.auto.main(["status"]), 0)
            self.assertEqual(self.auto.main(["proposals"]), 0)
        self.assertIn("runs: A running, B submitted — none waits for approval", out.getvalue())
        self.assertIn("runs: C running, D created — 1 of 2 went ahead without the proposal", out.getvalue())
        summary = "\n".join(self.auto.summary_lines())
        self.assertIn("2 proposals (./hub auto status); 1 more whose runs went ahead", summary)
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            self.assertEqual(self.auto.main(["approve", "1", "--yes"]), 2)
            self.assertEqual(self.auto.main(["approve", "2", "--yes"]), 2)
        self.assertIn("A is running, B is submitted: submitted or deleted outside proposal #1", err.getvalue())
        self.assertIn("./hub auto reject 1 --keep-runs", err.getvalue())
        self.assertIn("then submit D with runo submit", err.getvalue())

        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        closed = self.auto.proposal(1)
        self.assertEqual((closed["status"], closed["run_states"]), ("superseded", {"A": "running", "B": "submitted"}))
        self.assertEqual([self.auto.proposal(n)["status"] for n in (2, 3)], ["open", "open"])
        self.assertIn("closed proposal #1", Path(result["report"]).read_text(encoding="utf-8"))
        event = [e for e in self.auto.ledger() if e["event"] == "supersede"]
        self.assertEqual((len(event), event[0]["proposal"], event[0]["tick"]), (1, 1, result["tick"]))
        self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(len([e for e in self.auto.ledger() if e["event"] == "supersede"]), 1)
        out = io.StringIO()
        with unittest.mock.patch("sys.stdout", out):
            self.auto.main(["proposals", "--all"])
        self.assertIn("#1 [superseded]", out.getvalue())
        self.assertIn("its runs went ahead without it: A running, B submitted", out.getvalue())

    def test_a_new_proposal_or_a_submission_supersedes_an_open_one(self) -> None:
        os.environ.update(HUB_AUTO_PROJECT="demo", HUB_AUTO_TICK="T20260101-000000")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("HUB_AUTO_PROJECT", "HUB_AUTO_TICK")])
        self.add_run("R1")
        self.assertEqual(self.propose("--core-h", "100"), 0)                       # 1
        self.assertEqual(self.propose("--core-h", "120", "--supersedes", "1"), 0)  # 2 takes its place
        self.assertEqual((self.auto.proposal(1)["status"], self.auto.proposal(1)["superseded_by"]), ("superseded", 2))
        self.assertEqual(self.auto.proposal(2)["supersedes"], [1])
        err = io.StringIO()
        with unittest.mock.patch("sys.stderr", err):
            self.assertEqual(self.propose("--core-h", "1", "--supersedes", "1"), 2)  # closed already
        self.assertIn("only another open proposal of demo", err.getvalue())
        self.assertEqual(len(self.auto.proposals()), 2)                            # nothing written
        self.assertEqual(self.propose("--run", "R1"), 0)                            # 3
        self.assertEqual(self.propose("--core-h", "50"), 0)                         # 4

        def fake_submit(name, project, plans, tick, basis, number=None):
            self.runs[0]["status"] = "submitted"
            return [{"event": "submit", "run": "R1", "job_id": "5", "kind": "derive", "basis": basis}]

        self.auto.gate = lambda *a, **k: ([{"run": "R1", "kind": "derive", "partition": "p", "cores": 1,
                                            "walltime_h": 1, "reserved_core_h": 1}], [])
        self.auto.submit_plans = fake_submit
        with unittest.mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(self.auto.main(["submit", "R1", "--kind", "derive", "--basis", "b", "--supersedes", "4"]), 0)
        self.assertEqual(self.auto.proposal(4)["status"], "superseded")
        self.assertEqual((self.auto.proposal(3)["status"], self.auto.proposal(3)["run_states"]),
                         ("superseded", {"R1": "submitted"}))      # its run went ahead in this submission
        self.assertEqual(self.auto.proposal(2)["status"], "open")
        events = [e for e in self.auto.ledger() if e["event"] == "supersede"]
        self.assertEqual(sorted(e["proposal"] for e in events), [1, 3, 4])
        self.assertTrue(all(e["tick"] == "T20260101-000000" for e in events))

    # ------------------------------------------------------------ the budget

    def test_the_week_counts_finished_jobs_by_use_and_the_rest_by_walltime(self) -> None:
        done = self.add_run("D", status="completed", job={"processes": 1, "cores": 10, "threads": 10},
                            attempts=self.finished(2, hours=1.0, job_id="11"))
        live = self.add_run("L", status="running", job={"processes": 1, "cores": 10, "threads": 10},
                            attempts=[{"job_id": "12", "started_at": self.auto.stamp(), "finished_at": ""}])
        base = {"event": "submit", "project": "demo", "partition": "gr20001a", "cores": 10}
        old = self.auto.stamp(self.auto.now() - timedelta(days=8))
        events = [
            {**base, "kind": "continue", "run": "D", "run_dir": done["run_dir"], "job_id": "11", "reserved_core_h": 100},
            {**base, "kind": "derive", "run": "L", "run_dir": live["run_dir"], "job_id": "12", "reserved_core_h": 50},
            {**base, "kind": "derive", "run": "X", "run_dir": "", "job_id": "13", "reserved_core_h": 70, "at": old},
            {**base, "kind": "approved", "run": "Y", "run_dir": "", "job_id": "14", "reserved_core_h": 1000},
        ]
        events = [{"at": self.auto.stamp(), **e} for e in events]
        spent = self.auto.usage(self.config, events)
        self.assertAlmostEqual(spent["total"], 60, places=3)
        self.assertAlmostEqual(spent["derived"], 50, places=3)
        self.assertEqual(spent["approved"], 1000)
        self.assertEqual(spent["active_cores"], 10)

    def test_a_job_noticed_late_counts_the_time_it_ran(self) -> None:
        # A TIMEOUT leaves no exit file, so runops sets finished_at to the time of the sync that
        # noticed it: the job ran 1 h and the manifest spans 1 h 53 min (R20261129-0002).
        end = self.auto.now() - timedelta(hours=1)
        start = end - timedelta(minutes=113)
        late = {"job_id": "21", "started_at": self.auto.stamp(start), "finished_at": self.auto.stamp(end),
                "slurm_state": "TIMEOUT"}
        job = {"processes": 20, "cores": 1, "threads": 1, "walltime": "1:00:00"}
        timed = self.add_run("T", status="failed", job=job, attempts=[{**late, "elapsed": "01:00:06"}])
        bare = self.add_run("B", status="failed", job=job, attempts=[{**late, "job_id": "22"}])
        site = self.auto.site_settings(self.config)
        self.assertAlmostEqual(self.auto.used(self.auto.manifest(self.project, timed["run_dir"]), site), 20 * 3606 / 3600,
                               places=3)
        self.assertAlmostEqual(self.auto.used(self.auto.manifest(self.project, bare["run_dir"]), site), 20.0, places=3)
        events = [{"at": self.auto.stamp(), "event": "submit", "project": "demo", "partition": "gr20001a", "cores": 20,
                   "kind": "smoke", "run": "T", "run_dir": timed["run_dir"], "job_id": "21", "reserved_core_h": 20}]
        self.assertAlmostEqual(self.auto.usage(self.config, events)["total"], 20 * 3606 / 3600, places=3)

    # ------------------------------------------------------------ the sbatch wrapper

    def test_job_requests_read_directives_and_command_line_options(self) -> None:
        script = self.project / "plot.sh"
        script.write_text("#!/bin/bash\n#SBATCH -p gr10451a\n#SBATCH --rsc p=1:t=8:c=8\n"
                          "#SBATCH -t 00:30:00\npython plot.py\n#SBATCH -p ignored\n", encoding="utf-8")
        request = self.auto.job_request("sbatch", [str(script)])
        self.assertEqual((request["partition"], request["cores"], request["hours"]), ("gr10451a", 8, 0.5))
        self.assertEqual(self.auto.analysis_problems(self.config, request), [])
        request = self.auto.job_request("sbatch", ["-p", "gr20001a", "--rsc=p=4:t=16:c=16", str(script)])
        problems = self.auto.analysis_problems(self.config, request)
        self.assertEqual(len(problems), 2, problems)
        request = self.auto.job_request("tssrun", ["-p", "gr10451a", "--rsc", "p=1:t=4:c=4", "-t", "2:00", "python", "x.py"])
        self.assertTrue(any("2 h" in p for p in self.auto.analysis_problems(self.config, request)))

    def test_a_runs_own_job_script_is_refused(self) -> None:
        run = self.add_run("R1")
        job = self.project / run["run_dir"] / "submit" / "job.sh"
        job.parent.mkdir()
        job.write_text("#!/bin/bash\n#SBATCH -p gr10451a\n#SBATCH -t 0:10:00\n", encoding="utf-8")
        problems = self.auto.analysis_problems(self.config, self.auto.job_request("sbatch", [str(job)]))
        self.assertTrue(any("hub auto submit" in p for p in problems), problems)

    def test_the_wrapper_records_an_analysis_job_and_refuses_a_large_one(self) -> None:
        bin_dir = Path(self.hub.parent) / "fakebin"
        bin_dir.mkdir()
        fake = bin_dir / "sbatch"
        fake.write_text("#!/bin/sh\necho \"Submitted batch job 4242\"\n", encoding="utf-8")
        fake.chmod(0o755)
        shims = self.auto.write_shims()
        env = {**os.environ, "PATH": f"{shims}:{bin_dir}:{os.environ['PATH']}", "RUNOPS_HUB_DIR": str(self.hub),
               "HUB_AUTO_TICK": "T1", "HUB_AUTO_PROJECT": "demo"}
        ok = subprocess.run(["sbatch", "-p", "gr10451a", "--rsc", "p=1:t=4:c=4", "-t", "0:20:00", "--wrap", "true"],
                            capture_output=True, text=True, env=env)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("4242", ok.stdout)
        big = subprocess.run(["sbatch", "-p", "gr20001a", "--rsc", "p=8:t=14:c=14", "--wrap", "true"],
                             capture_output=True, text=True, env=env)
        self.assertEqual(big.returncode, 1)
        self.assertIn("refused", big.stderr)
        events = [e for e in self.auto.ledger() if e.get("kind") == "analysis"]
        self.assertEqual([(e["job_id"], e["cores"]) for e in events], [("4242", 4)])

    # ------------------------------------------------------------ claims, control, config

    def test_claims_expire_and_belong_to_their_holder(self) -> None:
        self.auto.claim("demo", "R1", "T1", hours=1)
        self.assertEqual(self.auto.claimed_by_other("demo", "R1", "T1"), "")
        self.assertIn("claimed by T1", self.auto.claimed_by_other("demo", "R1", "T2"))
        self.auto.claim("demo", "R2", "T1", hours=-1)
        self.assertEqual([c["run"] for c in self.auto.claims()], ["R1"])
        self.assertEqual(self.auto.release("demo", holder="T1"), 1)

    def test_control_lives_in_a_file_and_the_loop_lock_shows_a_live_loop(self) -> None:
        self.assertFalse(self.auto.loop_alive())
        handle = self.auto.try_lock("loop.lock")
        self.assertTrue(self.auto.loop_alive())
        self.auto.unlock(handle)
        self.auto.set_control(want="paused", now=True)
        self.assertEqual((self.auto.control()["want"], self.auto.control()["now"]), ("paused", True))

    def test_pause_wait_returns_only_when_no_tick_runs_and_the_loop_says_paused(self) -> None:
        self.assertEqual(self.auto.pause_settled(), (True, ""))  # no loop, no tick
        tick = self.auto.try_lock("tick.lock")
        self.auto.write_json(self.auto.auto_dir() / "current_tick.json", {"tick": "T1", "project": "demo", "state": "agent"})
        settled, doing = self.auto.pause_settled()
        self.assertFalse(settled)
        self.assertIn("tick T1 running", doing)
        said = []
        timer = threading.Timer(0.3, lambda: self.auto.unlock(tick))
        timer.start()
        started = time.monotonic()
        self.auto.wait_for_pause(say=said.append, poll=0.05)
        timer.join()
        self.assertGreaterEqual(time.monotonic() - started, 0.25)
        self.assertEqual(len(said), 1)  # one line for one thing waited for
        loop = self.auto.try_lock("loop.lock")  # a live loop that has not answered the pause yet
        self.auto.write_json(self.auto.auto_dir() / "heartbeat.json", {"at": self.auto.stamp(), "host": "n1", "state": "waiting"})
        self.assertFalse(self.auto.pause_settled()[0])
        self.auto.write_json(self.auto.auto_dir() / "heartbeat.json", {"at": self.auto.stamp(), "host": "n1", "state": "paused"})
        self.assertEqual(self.auto.pause_settled(), (True, ""))
        self.auto.unlock(loop)

    def test_enable_and_disable_keep_the_rest_of_the_config(self) -> None:
        self.auto.set_project_table("other", {"analyze": True, "continue": False, "derive": False})
        self.auto.set_project_table("demo", {"analyze": True, "continue": True, "derive": False, "total": 5000})
        config = self.auto.load_config()
        self.assertEqual(self.auto.enabled(config), ["demo", "other"])
        self.assertEqual(self.auto.project_settings(config, "demo")["total"], 5000)
        self.assertFalse(self.auto.project_settings(config, "demo")["derive"])
        self.auto.set_project_table("demo", None)
        config = self.auto.load_config()
        self.assertEqual(self.auto.enabled(config), ["other"])
        self.assertEqual(config["budget"]["total"], 50000)
        self.assertIn("# 対象の project", (self.auto.auto_dir() / "config.toml").read_text(encoding="utf-8"))

    def test_the_member_note_goes_into_the_hub_section(self) -> None:
        agents = self.project / "AGENTS.md"
        agents.write_text("# p\n\n## runops hub\n\n- first rule; hub auto commits after each tick\n\n"
                          "## local rules\n\n- keep\n", encoding="utf-8")
        self.assertTrue(self.auto.add_member_note(self.project))
        self.assertFalse(self.auto.add_member_note(self.project))
        text = agents.read_text(encoding="utf-8")
        self.assertLess(text.index("hub auto may visit"), text.index("## local rules"))
        self.assertGreater(text.index("hub auto may visit"), text.index("- first rule"))

    # ------------------------------------------------------------ worklist and tick

    def test_the_worklist_waits_out_quiet_hours_and_skips_what_it_must_leave(self) -> None:
        self.write_log()
        self.add_run("fresh", status="completed", attempts=self.finished(1))
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_run("asked", status="completed", attempts=self.finished(30))
        self.add_run("tried", status="completed", attempts=self.finished(30))
        self.add_run("kept", status="completed", attempts=self.finished(30))
        self.add_run("busy", status="completed", attempts=self.finished(30))
        self.add_run("broken", status="failed", attempts=self.finished(30))
        self.add_run("retry", status="completed", parent="broken", attempts=self.finished(20))
        events = [
            {"event": "defer", "project": "demo", "run": "asked", "why": "質問"},
            {"event": "work", "project": "demo", "runs": ["tried"]},
            {"event": "work", "project": "demo", "runs": ["tried"]},
        ]
        self.auto.write_json(self.auto.auto_dir() / "holds.json", {"demo/kept": {"why": "mine"}})
        self.auto.claim("demo", "busy", "someone", hours=1)
        work = self.auto.worklist(self.config, "demo", self.project, self.runs, events, "T1")
        self.assertEqual([r["id"] for r in work["runs"]], ["ready", "retry"])
        reasons = {s["id"]: s["reason"] for s in work["skipped"]}
        self.assertEqual(set(reasons), {"fresh", "asked", "tried", "kept", "busy"})
        self.assertIn("quiet_hours", reasons["fresh"])

    def test_a_planned_submission_is_settled_by_the_next_tick(self) -> None:
        self.add_run("S", status="submitted")
        self.runs[-1]["job_id"] = "77"
        self.add_run("N")
        events = [
            {"event": "planned", "project": "demo", "run": "S", "tick": "T0", "kind": "derive"},
            {"event": "planned", "project": "demo", "run": "N", "tick": "T0", "kind": "derive"},
        ]
        notes = self.auto.reconcile("demo", self.runs, events)
        self.assertEqual(len(notes), 2)
        recorded = {e["run"]: e for e in self.auto.ledger()}
        self.assertEqual((recorded["S"]["event"], recorded["S"]["job_id"]), ("submit", "77"))
        self.assertEqual(recorded["N"]["event"], "abandoned")

    def test_auto_yields_when_a_person_runs_the_same_continuation(self) -> None:
        self.add_run("P", status="completed", by="human")
        self.add_run("A", status="running", parent="P", params={"run.batch_count": 200})
        self.add_run("H", status="running", parent="P", by="human", params={"run.batch_count": 300})
        calls = []
        self.auto.runo = lambda project, *args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0, "", "")
        events = [{"event": "submit", "project": "demo", "run": "A", "kind": "continue", "at": "2026-01-01T00:00:00+09:00"}]
        notes = self.auto.cancel_duplicates(self.config, "demo", self.project, self.runs, events)
        self.assertEqual(calls[0][:2], ("cancel", "A"))
        self.assertIn("another continuation of P", notes[0])

    def test_the_wrappers_follow_the_sites_submit_tools(self) -> None:
        directory = self.auto.write_shims(self.config)
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["sbatch", "tssrun"])
        (directory / "mine").write_text("#!/bin/sh\n", encoding="utf-8")   # not a wrapper of hub auto: it stays
        self.config["site"] = {"scheduler": "slurm", "resource_style": "standard", "submit_tools": ["sbatch"]}
        self.auto.write_shims(self.config)
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["mine", "sbatch"])
        self.config["site"] = {"scheduler": "none"}
        self.auto.write_shims(self.config)
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["mine"])
        self.config["site"] = {"scheduler": "pbs", "submit_tools": ["qsub"], "cores_per_socket": 32}
        self.auto.write_shims(self.config)
        self.assertEqual(sorted(p.name for p in directory.iterdir()), ["mine", "qsub"])
        self.config["site"] = {"scheduler": "pbs"}
        with self.assertRaisesRegex(self.auto.AutoError, "needs cores_per_socket"):
            self.auto.write_shims(self.config)

    def test_an_agent_is_stopped_at_its_time_limit_or_on_pause_now(self) -> None:
        self.configure_fake_agent(sleep=30)
        self.config["auto"]["agent_timeout_min"] = 0.01
        tick_dir = self.auto.auto_dir() / "ticks" / "T1"
        tick_dir.mkdir(parents=True)
        started = time.monotonic()
        result = self.auto.run_agent(self.config, "demo", self.project, "T1", tick_dir, "prompt",
                                     lambda: "", lambda **_: None)
        self.assertEqual(result["reason"], "timeout")
        self.assertLess(time.monotonic() - started, 20)
        self.config["auto"]["agent_timeout_min"] = 10
        result = self.auto.run_agent(self.config, "demo", self.project, "T1", tick_dir, "prompt",
                                     lambda: "pause --now", lambda **_: None)
        self.assertEqual(result["reason"], "pause --now")

    def test_a_tick_hands_unwritten_runs_to_the_agent_and_reports(self) -> None:
        self.write_log()
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.configure_fake_agent(sleep=0)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual((result["result"], result["agents"], result["failures"]), ("ok", 1, 0))
        report = Path(result["report"]).read_text(encoding="utf-8")
        self.assertIn("### demo — agent exit 0", report)
        self.assertIn("fake agent was here", report)
        self.assertEqual(self.auto.claims(), [])
        prompt = next((self.auto.auto_dir() / "ticks").glob("T*/demo.prompt.md")).read_text(encoding="utf-8")
        self.assertIn('"id": "ready"', prompt)
        self.assertNotIn("$worklist", prompt)
        again = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(again["agents"], 1)  # still unwritten: a second try
        third = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(third["agents"], 0)  # given up after give_up_after tries

    def test_the_loop_follows_the_control_file(self) -> None:
        self.auto.set_project_table("demo", None)  # an empty tick; the loop itself is under test
        env = {**os.environ, "RUNOPS_HUB_DIR": str(self.hub), "HUB_AUTO_POLL": "0.1"}
        env.pop("TMUX", None)
        loop = subprocess.Popen([sys.executable, str(REPO / "lib" / "hubcmd.py"), "auto", "loop"], env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: loop.poll() is None and loop.kill())

        def wait_for(state: str) -> dict:
            for _ in range(100):
                beat = self.auto.heartbeat()
                if beat.get("state") == state and beat.get("pid") == loop.pid:
                    return beat
                time.sleep(0.1)
            self.fail(f"loop never reached {state}: {self.auto.heartbeat()}")

        wait_for("waiting")
        second = subprocess.run([sys.executable, str(REPO / "lib" / "hubcmd.py"), "auto", "loop"], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(second.returncode, 1)
        self.auto.set_control(want="paused")
        wait_for("paused")
        self.auto.set_control(want="run")
        wait_for("waiting")
        self.auto.set_control(want="stopped")
        self.assertEqual(loop.wait(timeout=30), 0)
        self.assertEqual(self.auto.heartbeat()["state"], "stopped")
        self.assertFalse(self.auto.loop_alive())

    # ------------------------------------------------------------ branches, claims, holds, usage

    def approval(self, text: str = "上限 段2 100 core-h・段3 150 core-h", day: str = "") -> str:
        return f"分岐（承認 {day or self.auto.now().strftime('%Y-%m-%d')}、{text}）: 合格なら R2 と R3 を投入する"

    def test_a_branch_the_person_approved_goes_within_its_cap(self) -> None:
        self.add_run("P", status="completed", by="human", attempts=self.finished(10),
                     notes=[{"at": "2026-01-01T00:00:00+09:00", "by": "agent", "text": self.approval()}])
        self.add_run("R1")                  # auto made it: 112 core-h
        self.add_run("R2", by="agent")      # a person made it; the approval names it
        self.add_run("R4", by="agent")      # a person made it; nothing names it
        plans, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "branch", branch_of="P")
        self.assertEqual(problems, [])
        self.assertIn("cap 250 core-h", plans[0]["approval"])
        plans, problems = self.auto.gate(self.config, "demo", self.project, ["R1", "R2"], "branch", branch_of="P")
        self.assertEqual(problems, [])  # 2 × 112 = 224 of 250
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R4"], "branch", branch_of="P")
        self.assertTrue(any("created by agent" in p for p in problems), problems)
        # what went before under the same approval counts against the cap
        self.auto.ledger_add(event="submit", kind="branch", project="demo", run="X", reserved_core_h=200,
                             approval_key=plans[0]["approval_key"])
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "branch", branch_of="P")
        self.assertTrue(any("312" in p and "approved cap 250" in p for p in problems), problems)

    def test_a_branch_counts_what_was_sent_under_it_and_ignores_words_from_the_tick(self) -> None:
        day = self.auto.now().strftime("%Y-%m-%d")
        old = self.auto.stamp(self.auto.now() - timedelta(hours=5))
        self.add_run("R20990101-0001", status="completed", by="human", attempts=self.finished(10),
                     notes=[{"at": old, "by": "agent", "text": self.approval("上限 200 core-h")}])
        self.add_run("R1")
        # the session already sent a run under it (its why names the run with the approval)
        sent = self.add_run("S", status="running", by="agent", why="R20990101-0001 が合格したので段2")
        manifest = self.project / sent["run_dir"] / "manifest.toml"
        manifest.write_text(manifest.read_text(encoding="utf-8").replace(
            '"status" = "running"', f'"status" = "running", "created_at" = "{day}T00:00:00+09:00"'), encoding="utf-8")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "branch", branch_of="R20990101-0001")
        self.assertTrue(any("224" in p and "S" in p for p in problems), problems)
        # an approval written after the tick began is the tick's own word
        self.runs.pop(-1)
        tick = f"T{self.auto.now() - timedelta(hours=1):%Y%m%d-%H%M%S}"
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "branch", holder=tick,
                                     branch_of="R20990101-0001")
        self.assertEqual(problems, [])
        later = f"T{self.auto.now() - timedelta(hours=6):%Y%m%d-%H%M%S}"
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "branch", holder=later,
                                     branch_of="R20990101-0001")
        self.assertTrue(any("no approved branch" in p for p in problems), problems)

    def test_a_branch_needs_a_persons_approval_and_branch_on(self) -> None:
        self.add_run("P", status="completed", by="human", attempts=self.finished(10),
                     notes=[{"at": "x", "by": "hub-auto", "text": self.approval()}])  # auto's own words
        self.add_run("R1")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "branch", branch_of="P")
        self.assertTrue(any("no approved branch" in p for p in problems), problems)
        # the approval may sit in the why of a run a person made and left created
        self.add_run("R2", by="agent", why=f"段3（{self.approval('上限 500 core-h')}）")
        plans, problems = self.auto.gate(self.config, "demo", self.project, ["R2"], "branch")
        self.assertEqual(problems, [])
        self.assertEqual(plans[0]["branch_of"], "R2")
        # runs that carry the same approval in their why share its cap
        self.auto.ledger_add(event="submit", kind="branch", project="demo", run="R2", reserved_core_h=400,
                             approval_key=plans[0]["approval_key"])
        self.add_run("R3", by="agent", why=f"段3（{self.approval('上限 500 core-h')}）")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R3"], "branch")
        self.assertTrue(any("512" in p and "approved cap 500" in p for p in problems), problems)
        self.auto.set_project_table("demo", {"analyze": True, "continue": False, "derive": False})
        config = self.auto.load_config()
        self.assertFalse(self.auto.project_settings(config, "demo")["branch"])
        _, problems = self.auto.gate(config, "demo", self.project, ["R2"], "branch")
        self.assertTrue(any("branch is off" in p for p in problems), problems)

    def test_a_submits_only_hold_lets_auto_analyse_but_not_submit(self) -> None:
        self.write_log()
        self.add_run("done", status="completed", attempts=self.finished(30))
        self.add_run("R1")
        self.auto.write_json(self.auto.auto_dir() / "holds.json", {"demo": {"why": "old inputs", "scope": "submits"}})
        self.assertEqual(self.auto.held("demo"), "")
        work = self.auto.worklist(self.config, "demo", self.project, self.runs, [], "T1")
        self.assertEqual([r["id"] for r in work["runs"]], ["done"])
        self.assertIn("old inputs", work["submit_hold"])
        self.assertIn("投入は hold 中", self.auto.build_prompt(self.config, work, "T1"))
        _, problems = self.auto.gate(self.config, "demo", self.project, ["R1"], "derive")
        self.assertTrue(any("submissions on hold (old inputs)" in p for p in problems), problems)

    def test_a_persons_claim_ends_after_the_run_finishes_or_with_its_session(self) -> None:
        holder = "me@node"
        self.auto.claim("demo", "R1", holder, 12, "writing it up", after_end=True)
        self.assertIn("writing it up", self.auto.claimed_by_other("demo", "R1", "T1"))  # still running
        ended = self.auto.now() - timedelta(hours=1)
        self.assertIn("claimed by me@node", self.auto.claimed_by_other("demo", "R1", "T1", ended))
        # a claim made long before the run ended lasts 12 h from the end, not from the claim
        data = self.auto.read_json(self.auto.claim_file("demo", "R1"), {})
        data["at"] = self.auto.stamp(self.auto.now() - timedelta(days=3))
        self.auto.write_json(self.auto.claim_file("demo", "R1"), data)
        self.assertEqual(self.auto.claimed_by_other("demo", "R1", "T1", self.auto.now() - timedelta(hours=13)), "")
        self.assertFalse(self.auto.claim_file("demo", "R1").exists())
        self.assertEqual([e["event"] for e in self.auto.ledger()], ["claim-ended"])
        # the session that claimed it has ended (this node can tell): the claim ends with the run
        gone = {"host": self.auto.HOST, "pid": 999999999, "agent": "claude", "start": "1"}
        self.auto.claim("demo", "R2", holder, 12, "mine", after_end=True, session=gone)
        self.assertIn("claimed", self.auto.claimed_by_other("demo", "R2", "T1"))
        self.assertEqual(self.auto.claimed_by_other("demo", "R2", "T1", ended), "")

    def test_claim_and_hold_need_a_reason_and_leave_a_ledger_line(self) -> None:
        quiet = open(os.devnull, "w")
        self.addCleanup(quiet.close)
        with unittest.mock.patch("sys.stdout", quiet), unittest.mock.patch("sys.stderr", quiet):
            self.assertEqual(self.auto.main(["claim", "demo/R1"]), 2)
            self.assertEqual(self.auto.main(["hold", "demo"]), 2)
            self.assertEqual(self.auto.main(["claim", "demo/R1", "--why", "analysing now", "--hours", "6"]), 0)
            self.assertEqual(self.auto.main(["hold", "demo", "--why", "old inputs", "--submits-only"]), 0)
        events = self.auto.ledger()
        self.assertEqual([e["event"] for e in events], ["claim", "hold"])
        self.assertEqual((events[0]["after_end_hours"], events[1]["scope"]), (6, "submits"))
        self.assertEqual(self.auto.holds()["demo"]["scope"], "submits")

    def test_the_worklist_names_why_runs_are_left_and_what_waits_on_a_result(self) -> None:
        self.write_log()
        self.add_run("fresh", status="completed", attempts=self.finished(1))
        self.add_run("check", status="completed", attempts=self.finished(30), by="agent",
                     notes=[{"at": "2026-01-01T00:00:00+09:00", "by": "agent", "text": self.approval()}])
        self.add_run("next", by="agent", why=f"check の結果を見てから（{self.approval('上限 900 core-h')}）。R1-placeholder")
        self.auto.write_json(self.auto.auto_dir() / "holds.json", {})
        # the waiting run names check by its id
        data = (self.project / "runs/next/manifest.toml").read_text(encoding="utf-8")
        (self.project / "runs/next/manifest.toml").write_text(data.replace("R1-placeholder", "R20990101-0001"),
                                                              encoding="utf-8")
        self.runs[1]["id"] = "R20990101-0001"
        work = self.auto.worklist(self.config, "demo", self.project, self.runs, [], "T1")
        self.assertEqual({s["id"]: s["kind"] for s in work["skipped"]}, {"fresh": "quiet"})
        item = work["runs"][0]
        self.assertEqual(item["approved_branches"][0]["cap"], 250)
        self.assertEqual([w["id"] for w in item["created_runs_waiting_on_it"]], ["next"])
        self.assertEqual(item["created_runs_waiting_on_it"][0]["approved_branches"][0]["cap"], 900)

    def test_a_tick_records_its_summary_and_a_held_project_makes_no_report(self) -> None:
        self.write_log()
        self.auto.write_json(self.auto.auto_dir() / "holds.json", {"demo": {"why": "mine"}})
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertNotIn("report", result)
        self.assertEqual(result["summary"]["held"], ["demo"])
        tick = [e for e in self.auto.ledger() if e["event"] == "tick"]
        self.assertEqual((len(tick), tick[0]["held"], tick[0]["agents"]), (1, ["demo"], 0))
        self.assertIn("held: demo", self.auto.describe_summary(result["summary"]))
        self.auto.write_json(self.auto.auto_dir() / "holds.json", {})
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_run("fresh", status="completed", attempts=self.finished(1))
        self.configure_fake_agent(sleep=0)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(result["summary"]["left"], {"quiet": 1})
        self.assertIn("1 runs for agents (left: quiet 1)", self.auto.describe_summary(result["summary"]))
        agent = [e for e in self.auto.ledger() if e["event"] == "agent"]
        self.assertEqual((agent[0]["project"], agent[0]["exit"]), ("demo", 0))

    def test_a_tick_commits_the_hubs_records_and_leaves_the_config(self) -> None:
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        with unittest.mock.patch.dict(os.environ, env):
            git = lambda *args: subprocess.run(["git", "-C", str(self.hub), *args], capture_output=True,  # noqa: E731
                                               text=True, check=True).stdout
            git("init", "-q")
            (self.hub / "README.md").write_text("hub\n", encoding="utf-8")
            git("add", "README.md")
            git("commit", "-q", "-m", "start")
            self.write_log()
            self.auto.write_json(self.auto.auto_dir() / "holds.json", {"demo": {"why": "mine"}})
            said: list[str] = []
            result = self.auto.run_tick(self.config, sync=False, say=said.append)
            self.assertEqual(git("log", "-1", "--format=%s").strip(), f"[auto] {result['tick']} の台帳")
            self.assertEqual(set(git("show", "--name-only", "--format=", "HEAD").split()),
                             {"auto/ledger.jsonl", "auto/holds.json"})
            self.assertTrue(any(line.startswith("hub: git commit ") for line in said), said)
            left = git("status", "--porcelain", "--untracked-files=all").splitlines()
            self.assertIn("?? auto/config.toml", left)               # the person commits it with their change
            self.assertNotIn("auto/ledger.jsonl", " ".join(left))

    def test_usage_counts_what_auto_did_and_who_wrote_up_the_runs(self) -> None:
        self.write_log()
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_run("mine", status="completed", attempts=self.finished(30))
        (self.project / "LOG.md").write_text(
            f"# Log\n\n## 2026-01-01 — start\n\n## {self.auto.now():%Y-%m-%d} — result\n\nmine は定常。\n", encoding="utf-8")
        self.runs[1]["id"] = "R20990101-0002"
        log = (self.project / "LOG.md").read_text(encoding="utf-8").replace("mine は", "R20990101-0002 は")
        (self.project / "LOG.md").write_text(log, encoding="utf-8")
        self.configure_fake_agent(sleep=0)
        self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.auto.ledger_add(event="submit", kind="analysis", project="demo", reserved_core_h=2.5)
        out = io.StringIO()
        with unittest.mock.patch("sys.stdout", out):
            self.assertEqual(self.auto.main(["usage", "--days", "3"]), 0)
        text = out.getvalue()
        self.assertIn("ticks: 1 (ok 1); an agent ran in 1, 100%", text)
        self.assertIn("runs handed to them: 1", text)
        self.assertIn("analysis 1 (2 core-h)", text)
        self.assertIn("auto wrote up 1 of the 2 runs", text)
        self.assertIn("people 1", text)

    def test_an_older_member_note_is_brought_up_to_date(self) -> None:
        agents = self.project / "AGENTS.md"
        agents.write_text("# p\n\n## runops hub\n\n- rule\n- hub auto may visit this project on a schedule: old\n"
                          "  text that\n  goes on\n- next rule\n", encoding="utf-8")
        self.assertTrue(self.auto.add_member_note(self.project))
        text = agents.read_text(encoding="utf-8")
        self.assertNotIn("old\n", text)
        self.assertIn("Do not claim runs when you create them", text)
        self.assertTrue(text.endswith("- next rule\n"))
        self.assertFalse(self.auto.add_member_note(self.project))



class AgentRoleTest(AutoBase):
    """[agents] and [roles]: which agent takes a writing role, the claude kind, the next agent when one fails."""

    CLAUDE = """
        import json, os, shutil, sys
        args = sys.argv[1:]
        prompt = sys.stdin.read()
        assert args[0] == "-p" and "acceptEdits" in args and "stream-json" in args, args
        assert args[args.index("--add-dir") + 1] == os.path.join(os.environ["RUNOPS_HUB_DIR"], "auto"), args
        assert shutil.which("sbatch").startswith(os.path.join(os.environ["RUNOPS_HUB_DIR"], "auto")), "no shim"
        with open(os.path.join(os.path.dirname(sys.argv[0]), "claude.calls"), "a") as f:
            f.write(os.getcwd() + "\\n")
        print(json.dumps({"type": "system", "subtype": "init"}))
        print(json.dumps({"type": "result", "is_error": False, "result": "- 解析: claude was here"}))
    """

    def add_tables(self, text: str) -> None:
        path = self.auto.auto_dir() / "config.toml"
        path.write_text(path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + textwrap.dedent(text),
                        encoding="utf-8")
        self.config = self.auto.load_config()

    def times_called(self, name: str) -> int:
        path = Path(self.hub.parent) / "readerbin" / f"{name}.calls"
        return len(path.read_text(encoding="utf-8").splitlines()) if path.is_file() else 0

    def test_a_writing_role_takes_an_agent_without_os_sandbox_only_when_the_config_says_so(self) -> None:
        self.add_tables("""
            [agents.claude]
            kind = "claude"
            [readers.gemini]
            kind = "agy"
            [roles]
            experiment = ["codex", "claude"]
        """)
        with self.assertRaisesRegex(self.auto.AutoError, "allow_unconfined_write = true in \\[agents.claude\\]"):
            self.auto.role_agents(self.config, "experiment")
        self.assertEqual(self.auto.role_agents(self.config, "writer"), ["codex"])   # a role not named: codex
        self.config["agents"]["claude"]["allow_unconfined_write"] = True
        self.assertEqual(self.auto.role_agents(self.config, "experiment"), ["codex", "claude"])
        self.config["roles"]["digest"] = ["gemini"]
        with self.assertRaisesRegex(self.auto.AutoError, "cannot take a writing role"):
            self.auto.role_agents(self.config, "digest")
        self.config["roles"] = {"review": ["claude"]}
        with self.assertRaisesRegex(self.auto.AutoError, "no role review"):
            self.auto.role_agents(self.config, "experiment")
        self.config["roles"] = {"experiment": ["nobody"]}
        with self.assertRaisesRegex(self.auto.AutoError, "no agent 'nobody'"):
            self.auto.role_agents(self.config, "experiment")
        self.config["readers"]["claude"] = {"kind": "claude"}   # [readers.NAME] is the older [agents.NAME]
        with self.assertRaisesRegex(self.auto.AutoError, "keep one"):
            self.auto.agent_table(self.config)
        del self.config["readers"]["claude"]
        self.config["agents"]["claude"]["allow_unconfined_write"] = "yes"
        with self.assertRaisesRegex(self.auto.AutoError, "true or false"):
            self.auto.agent_table(self.config)

    def test_a_tick_refuses_an_agent_the_config_does_not_allow_and_says_so(self) -> None:
        self.write_log()
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_tables("""
            [agents.claude]
            kind = "claude"
            [roles]
            experiment = ["claude"]
        """)
        self.fake_cli("claude", self.CLAUDE)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual((result["agents"], result["failures"]), (1, 1))
        self.assertEqual(self.times_called("claude"), 0)
        self.assertIn("allow_unconfined_write", Path(result["report"]).read_text(encoding="utf-8"))
        self.assertIn("roles: !! auto/config.toml: [roles] experiment",
                      "\n".join(self.auto.reader_lines(self.config, brief=True)))

    def test_claude_takes_the_experiment_with_edits_the_wrappers_and_the_auto_dir(self) -> None:
        self.write_log()
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_tables("""
            [agents.claude]
            kind = "claude"
            args = ["--model", "opus"]
            allow_unconfined_write = true
            [roles]
            experiment = ["claude"]
        """)
        self.fake_cli("claude", self.CLAUDE)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual((result["agents"], result["failures"]), (1, 0))
        self.assertEqual(self.times_called("claude"), 1)
        self.assertIn("claude was here", Path(result["report"]).read_text(encoding="utf-8"))
        agent = [e for e in self.auto.ledger() if e["event"] == "agent"]
        self.assertEqual(agent[0]["agent"], "claude")
        self.assertIn("experiment", "\n".join(self.auto.reader_lines(self.config)))

    def test_the_next_agent_takes_the_experiment_when_the_first_fails_at_once(self) -> None:
        self.write_log()
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_tables("""
            [agents.claude]
            kind = "claude"
            allow_unconfined_write = true
            [roles]
            experiment = ["codex", "claude"]
        """)
        self.config["auto"]["runner"] = [self.fake_cli("codex", """
            import os, sys
            with open(os.path.join(os.path.dirname(sys.argv[0]), "codex.calls"), "a") as f:
                f.write("x\\n")
            sys.stderr.write("You have hit your usage limit\\n")
            sys.exit(1)
        """)]
        self.fake_cli("claude", self.CLAUDE)
        said: list[str] = []
        result = self.auto.run_tick(self.config, sync=False, say=said.append)
        self.assertEqual((result["agents"], result["failures"]), (1, 0), said)
        self.assertEqual((self.times_called("codex"), self.times_called("claude")), (1, 1))
        events = self.auto.ledger()
        self.assertEqual([(e["reader"], e["role"]) for e in events if e["event"] == "reader"],
                         [("codex", "experiment")])
        self.assertEqual([e.get("agent") for e in events if e["event"] == "agent"], ["claude"])
        self.assertIn("usage limit", self.auto.reader_blocks()["codex"]["why"])
        self.assertTrue(any("claude takes it" in line for line in said), said)
        # while codex is left out, the role starts with claude
        again = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual((again["agents"], again["failures"]), (1, 0))
        self.assertEqual((self.times_called("codex"), self.times_called("claude")), (1, 2))

    def test_an_agent_that_failed_after_changing_the_project_is_not_followed_by_the_next(self) -> None:
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        patcher = unittest.mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_log()
        for args in (["init", "-q"], ["add", "LOG.md"], ["commit", "-q", "-m", "start"]):
            subprocess.run(["git", "-C", str(self.project), *args], check=True, capture_output=True)
        self.add_run("ready", status="completed", attempts=self.finished(30))
        self.add_tables("""
            [agents.claude]
            kind = "claude"
            allow_unconfined_write = true
            [roles]
            experiment = ["codex", "claude"]
        """)
        self.config["auto"]["runner"] = [self.fake_cli("codex", """
            import sys
            cwd = sys.argv[sys.argv.index("--cd") + 1]
            open(cwd + "/LOG.md", "a").write("half a conclusion\\n")
            sys.exit(1)
        """)]
        self.fake_cli("claude", self.CLAUDE)
        said: list[str] = []
        result = self.auto.run_tick(self.config, sync=False, say=said.append)
        self.assertEqual((result["agents"], result["failures"]), (1, 1))
        self.assertEqual(self.times_called("claude"), 0)
        self.assertEqual(self.auto.reader_blocks(), {})
        self.assertTrue(any("no other agent this time" in line for line in said), said)


class DigestTest(AutoBase):
    def setUp(self) -> None:
        super().setUp()
        self.box = self.hub.parent / "sent.eml"
        catcher = self.hub.parent / "sendmail.py"
        catcher.write_text(f"import sys\nopen({str(self.box)!r}, 'wb').write(sys.stdin.buffer.read())\n", encoding="utf-8")
        self.config["digest"].update(to="me@example.org", at="06:00", sendmail=[sys.executable, str(catcher)])
        self.auto.command_text = lambda command, timeout=300: "status of the hub\n"

    def test_the_mails_text_goes_into_the_hubs_repository(self) -> None:
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        with unittest.mock.patch.dict(os.environ, env):
            git = lambda *args: subprocess.run(["git", "-C", str(self.hub), *args], capture_output=True,  # noqa: E731
                                               text=True, check=True).stdout
            git("init", "-q")
            (self.hub / "README.md").write_text("hub\n", encoding="utf-8")
            git("add", "README.md")
            git("commit", "-q", "-m", "start")

            def agent(config, name, folder, tick, logs, prompt, *rest, **kw):
                (folder / "mail.md").write_text("件名: 朝\n\n本文\n", encoding="utf-8")
                (folder / "figures" / "01.png").write_bytes(bytes.fromhex("89504e470d0a1a0a"))
                return {"exit": 0, "reason": "", "minutes": 0.1, "last": ""}

            self.auto.run_agent = agent
            result = self.auto.run_digest(self.config, lambda: "", lambda **_: None, lambda _: None, send=False)
            self.assertFalse(result["problem"])
            day = Path(result["folder"]).name
            self.assertEqual(set(git("show", "--name-only", "--format=", "HEAD").split()),
                             {f"auto/digest/{day}/mail.md", "auto/ledger.jsonl"})   # not the figures, eml, inputs

    def test_the_mail_is_due_once_a_day_from_the_set_time(self) -> None:
        day = self.auto.now().replace(hour=5, minute=0, second=0, microsecond=0)
        self.assertTrue(self.auto.digest_due(self.config, day))                      # nothing sent yet
        self.auto.write_json(self.auto.auto_dir() / "digest" / "state.json",
                             {"sent_at": self.auto.stamp(day - timedelta(hours=22))})  # yesterday 07:00
        self.assertFalse(self.auto.digest_due(self.config, day))                     # 05:00: not yet
        self.assertTrue(self.auto.digest_due(self.config, day + timedelta(hours=1, minutes=1)))
        self.auto.write_json(self.auto.auto_dir() / "digest" / "state.json",
                             {"sent_at": self.auto.stamp(day - timedelta(hours=22)),
                              "tried_at": self.auto.stamp(day + timedelta(hours=1, minutes=5))})
        self.assertFalse(self.auto.digest_due(self.config, day + timedelta(hours=2)))  # a failed try waits
        self.assertTrue(self.auto.digest_due(self.config, day + timedelta(hours=4)))
        self.config["digest"]["to"] = ""
        self.assertFalse(self.auto.digest_due(self.config, day + timedelta(hours=4)))
        self.config["digest"]["at"] = "25:00"
        with self.assertRaises(self.auto.AutoError):
            self.auto.digest_clock(self.config)

    def test_the_agents_mail_goes_out_with_its_figures(self) -> None:
        png = bytes.fromhex("89504e470d0a1a0a") + b"x" * 32

        def agent(config, name, folder, tick, logs, prompt, *rest, **kw):
            self.assertNotIn("$", prompt)
            self.assertIn("input/status.txt", prompt)
            (folder / "mail.md").write_text(
                "件名: 12-07 朝の進捗\n\n## 決めること\n\n- **提案 #4** を承認するか\n\n"
                "![半径ごとの電場](figures/01-field.png)\n\n![外の file](../../config.toml)\n", encoding="utf-8")
            (folder / "figures" / "01-field.png").write_bytes(png)
            (folder / "figures" / "02-extra.png").write_bytes(png)
            (folder / "figures" / "03-big.png").write_bytes(b"x" * 4_000_000)
            return {"exit": 0, "reason": "", "minutes": 0.1, "last": ""}

        self.auto.run_agent = agent
        said = []
        result = self.auto.run_digest(self.config, lambda: "", lambda **_: None, said.append)
        self.assertTrue(result["sent"], said)
        import email
        import email.policy
        message = email.message_from_bytes(self.box.read_bytes(), policy=email.policy.default)
        self.assertEqual(message["To"], "me@example.org")
        self.assertEqual(message["Subject"], "[hub] 12-07 朝の進捗")
        text = message.get_body(("plain",)).get_content()
        self.assertIn("［図 01-field.png］半径ごとの電場", text)
        self.assertNotIn("件名", text)
        names = [part.get_filename() for part in message.walk() if part.get_content_maintype() == "image"]
        self.assertEqual(names, ["01-field.png", "02-extra.png"])
        self.assertIn("cid:fig1", message.get_body(("html",)).get_content())
        self.assertTrue(any("03-big.png" in note for note in result["notes"]))
        self.assertFalse(self.auto.digest_due(self.config))
        self.assertEqual([e["sent"] for e in self.auto.ledger() if e["event"] == "digest"], [True])
        self.assertIn("digest: daily mail at 06:00", self.auto.digest_line(self.config))

    def test_the_sites_mailer_sends_the_mail_before_the_older_sendmail(self) -> None:
        box = self.hub.parent / "site.eml"
        mailer = self.hub.parent / "mailer.py"
        mailer.write_text(f"import sys\nopen({str(box)!r}, 'wb').write(sys.stdin.buffer.read())\n", encoding="utf-8")
        self.config["site"] = {**self.config["site"], "mailer": [sys.executable, str(mailer)]}

        def agent(config, name, folder, tick, logs, prompt, *rest, **kw):
            (folder / "mail.md").write_text("件名: 朝\n\n本文\n", encoding="utf-8")
            return {"exit": 0, "reason": "", "minutes": 0.1, "last": ""}

        self.auto.run_agent = agent
        result = self.auto.run_digest(self.config, lambda: "", lambda **_: None, lambda _: None)
        self.assertTrue(result["sent"], result)
        self.assertTrue(box.is_file())
        self.assertFalse(self.box.exists())          # [digest] sendmail was not used

    def test_no_mail_is_sent_when_the_agent_writes_none(self) -> None:
        self.auto.run_agent = lambda *a, **kw: {"exit": 0, "reason": "", "minutes": 0.1, "last": ""}
        result = self.auto.run_digest(self.config, lambda: "", lambda **_: None, lambda _: None)
        self.assertFalse(result["sent"])
        self.assertIn("no mail.md", result["problem"])
        self.assertFalse(self.box.exists())
        self.assertFalse(self.auto.digest_due(self.config))      # waits retry_hours before the next try


class AutoCommitTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name) / "hub"
        (self.hub / ".hub").mkdir(parents=True)
        self.auto = load("auto", self.hub)
        self.project = Path(tmp.name) / "project"
        self.project.mkdir()
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        patcher = unittest.mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init", "-q")
        (self.project / "LOG.md").write_text("# Log\n")
        (self.project / "notes.md").write_text("draft\n")
        self.git("add", "LOG.md")
        self.git("commit", "-q", "-m", "start")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.project), *args], capture_output=True, text=True,
                              check=True).stdout

    def test_commits_only_what_the_agent_changed(self) -> None:
        before = self.auto.git_changes(self.project)
        self.assertEqual(set(before), {"notes.md"})
        time.sleep(0.01)
        (self.project / "LOG.md").write_text("# Log\n\n## [auto] result\n")
        (self.project / "analysis").mkdir()
        (self.project / "analysis" / "fig[1].png").write_bytes(b"png")
        line = self.auto.commit_agent_changes(self.project, "T1", before)
        self.assertTrue(line.startswith("git commit "), line)
        self.assertIn("(2 files)", line)
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "[auto] T1 の記録")
        self.assertEqual(self.git("status", "--porcelain").split(), ["??", "notes.md"])

    def test_pushes_to_the_upstream_when_asked(self) -> None:
        remote = self.project.parent / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "-u", "origin", "HEAD")
        before = self.auto.git_changes(self.project)
        time.sleep(0.01)
        (self.project / "LOG.md").write_text("# Log\n\n## [auto] pushed\n")
        line = self.auto.commit_agent_changes(self.project, "T2", before, push=True)
        self.assertTrue(line.endswith(", pushed"), line)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "@{u}"))

    def test_does_nothing_outside_a_repository_or_without_changes(self) -> None:
        plain = self.project.parent / "plain"
        plain.mkdir()
        self.assertIsNone(self.auto.git_changes(plain))
        self.assertEqual(self.auto.commit_agent_changes(plain, "T1", None), "")
        before = self.auto.git_changes(self.project)
        self.assertEqual(self.auto.commit_agent_changes(self.project, "T1", before), "")


    def hub_repository(self) -> None:
        subprocess.run(["git", "-C", str(self.hub), "init", "-q"], check=True)
        (self.hub / "README.md").write_text("hub\n")
        subprocess.run(["git", "-C", str(self.hub), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(self.hub), "commit", "-q", "-m", "start"], check=True)

    def test_the_hub_commits_only_auto_records(self) -> None:
        self.hub_repository()
        auto = self.hub / "auto"
        files = {"ledger.jsonl": "{}\n", "readers.json": "{}", "proposals/0001.json": "{}",
                 "reports/2026-12.md": "# r\n", "digest/2026-12-13/mail.md": "mail\n",
                 "digest/2026-12-13/input/status.txt": "x", "digest/2026-12-13/mail.eml": "x",
                 "config.toml": "[auto]\n", "control.json": "{}", "ticks/T1/demo.prompt.md": "x"}
        for name, text in files.items():
            (auto / name).parent.mkdir(parents=True, exist_ok=True)
            (auto / name).write_text(text)
        (self.hub / "FEEDBACK.md").write_text("mine\n")
        line = self.auto.commit_hub_records({"auto": {"push_after_commit": False}}, "T1")
        self.assertTrue(line.startswith("git commit ") and "(5 files)" in line, line)
        shown = subprocess.run(["git", "-C", str(self.hub), "show", "--name-only", "--format=%s", "HEAD"],
                               capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(shown[0], "[auto]")
        self.assertEqual(set(shown[3:]), {"auto/ledger.jsonl", "auto/readers.json", "auto/proposals/0001.json",
                                          "auto/reports/2026-12.md", "auto/digest/2026-12-13/mail.md"})
        self.assertEqual(self.auto.commit_hub_records({"auto": {}}, "T2"), "")   # nothing new

    def test_the_hub_commits_nothing_unless_it_is_its_own_repository(self) -> None:
        (self.hub / "auto").mkdir()
        (self.hub / "auto" / "ledger.jsonl").write_text("{}\n")
        self.assertEqual(self.auto.commit_hub_records({"auto": {}}, "T1"), "")    # no repository at all
        outer = self.hub.parent
        subprocess.run(["git", "-C", str(outer), "init", "-q"], check=True)       # the hub is a folder in another
        self.assertEqual(self.auto.commit_hub_records({"auto": {}}, "T1"), "")
        log = subprocess.run(["git", "-C", str(outer), "log", "--oneline"], capture_output=True, text=True)
        self.assertNotEqual(log.returncode, 0)                                    # still no commit there


class ResearchTest(AutoBase):
    """hub auto's research mode: the charter's table, the research gate, the triggers and the guards."""

    TICK = "T20261127-010101"
    BASE = "R20261120-0001"

    def setUp(self) -> None:
        super().setUp()
        self.auto.set_project_table("demo", {"mode": "research", "analyze": True, "continue": True,
                                             "derive": True, "branch": True})
        self.base_config = (self.auto.auto_dir() / "config.toml").read_text(encoding="utf-8")
        today = self.auto.now().date()
        # the last weekly review falls before the term starts, whatever weekday the tests run on;
        # the separate review is off unless a test turns it on
        quiet = self.auto.WEEKDAYS[(today - timedelta(days=3)).weekday()].title()
        self.research(start=(today - timedelta(days=2)).isoformat(), end=(today + timedelta(days=20)).isoformat(),
                      weekly=f"{quiet} 00:00", review_hours=0, directions_hours=0)
        self.base_params = {"species": [{"wp": 2.0, "temperature_ev": 10.0}], "geometry": {"radius_um": 50},
                            "jobcon": {"nstep": 1000}, "memo": {"note": "base"}}
        self.add_run(self.BASE, status="completed", by="human", adapter="emses", params=self.base_params,
                     attempts=self.finished(24 * 4))
        # the person passed the base run before the term (a heading of the term would be people's news)
        (self.project / "LOG.md").write_text(f"# Log\n\n## {today - timedelta(days=3)} — base run {self.BASE}\n",
                                             encoding="utf-8")

    def research(self, **changes) -> None:
        table = {"base_run": self.BASE, "partitions": ["gr20001a"], "autonomy": 0.3, "week_core_h": 1000,
                 "term_core_h": 3000, "per_run_core_h": 400, "per_tick_core_h": 0, "smoke_core_h": 20,
                 "max_cores": 0, "plan_min_hours": 6, "weekly": "Mon 09:00", "agent_minutes_per_day": 240,
                 **getattr(self, "table", {}), **changes}
        self.table = table
        fixed = table.pop("fixed", {"species.0.temperature_ev": 10.0})
        body = "".join(f"{k} = {inline(v)}\n" for k, v in table.items())
        text = (self.base_config.rstrip("\n") + "\n\n[research.demo]\n" + body
                + "\n[research.demo.fixed]\n" + "".join(f'"{k}" = {inline(v)}\n' for k, v in fixed.items()))
        table["fixed"] = fixed
        (self.auto.auto_dir() / "config.toml").write_text(text, encoding="utf-8")
        self.config = self.auto.load_config()

    def params(self, **changes) -> dict:
        params = copy.deepcopy(self.base_params)
        for key, value in changes.items():
            node = params
            parts = key.split(".")
            for part in parts[:-1]:
                node = node[int(part)] if isinstance(node, list) else node[part]
            node[parts[-1]] = value
        return params

    def own(self, rid: str, why: str = "[research T] Q1。予想: 1〜2。判定: 1 を超えれば次。", core_h: float = 10,
            **changes) -> dict:
        return self.add_run(rid, adapter="emses", why=why, params=self.params(**changes),
                            job={"processes": 1, "cores": 10, "threads": 10,
                                 "walltime": f"{int(core_h // 10)}:{int(core_h % 10 * 6):02d}:00"},
                            tags=changes.pop("tags", None) if "tags" in changes else None)

    def problems(self, rids: list[str], kind: str = "research", smoke: str = "", holder: str = "") -> list[str]:
        return self.auto.gate(self.config, "demo", self.project, rids, kind, holder=holder, smoke=smoke)[1]

    # ------------------------------------------------------------ the table

    def test_a_research_table_is_checked_before_anything_uses_it(self) -> None:
        self.research(weekly="Mon 09:00")
        rs = self.auto.research_settings(self.config, "demo")
        self.assertEqual(rs["autonomy"], 0.3)
        self.assertEqual(rs["end_at"] - rs["start_at"], timedelta(days=23))
        self.assertEqual(rs["weekly_at"], (0, 9, 0))
        self.config["research"]["demo"].update(autonomy=2, weekly="Funday 9:00", partitions=[])
        self.config["research"]["demo"]["free"] = ["*"]
        with self.assertRaises(self.auto.AutoError) as caught:
            self.auto.research_settings(self.config, "demo")
        for word in ("autonomy", "weekly", "partitions is required", "free is no longer used"):
            self.assertIn(word, str(caught.exception))
        del self.config["research"]["demo"]
        with self.assertRaisesRegex(self.auto.AutoError, r"no \[research.demo\] table"):
            self.auto.research_settings(self.config, "demo")
        self.config["projects"]["demo"]["mode"] = "wild"
        with self.assertRaisesRegex(self.auto.AutoError, "mode = 'wild'"):
            self.auto.research_settings(self.config, "demo")
        self.config["projects"]["demo"].pop("mode")
        self.assertIsNone(self.auto.research_settings(self.config, "demo"))

    def test_a_broken_table_skips_the_project_and_refuses_its_submits(self) -> None:
        (self.auto.auto_dir() / "config.toml").write_text(self.base_config, encoding="utf-8")  # mode, but no table
        self.config = self.auto.load_config()
        self.own("R1")
        self.assertTrue(any("no [research.demo] table" in p for p in self.problems(["R1"])))
        result = self.auto.run_tick(self.config, sync=False, agents=False, say=lambda _: None)
        self.assertEqual(result["agents"], 0)
        self.assertIn("skipped until the table is fixed", Path(result["report"]).read_text(encoding="utf-8"))

    # ------------------------------------------------------------ the research gate

    def test_research_compares_known_builds_on_identical_input(self) -> None:
        base = self.runs[0]
        base["exe_hash"] = "stock"
        run = self.own("patched")
        run.update(input_hash=base["input_hash"], exe_hash="new")
        self.assertEqual(self.problems(["patched"]), [])
        for fingerprint in ("stock", ""):
            run["exe_hash"] = fingerprint
            self.assertTrue(any("same input" in problem for problem in self.problems(["patched"])))
        run["exe_hash"] = "new"
        self.assertTrue(self.auto.duplicate_input(base, run, compare_builds=False))
        base["status"] = run["status"] = "running"
        events = [{"event": "submit", "project": "demo", "run": "patched", "kind": "derive"}]
        self.assertEqual(self.auto.cancel_duplicates(self.config, "demo", self.project, self.runs, events), [])

    def test_the_gate_holds_runs_to_the_charter(self) -> None:
        self.own("R1", **{"geometry.radius_um": 120, "jobcon.nstep": 5000, "memo.note": "r120"})
        self.assertEqual(self.problems(["R1"]), [])
        self.own("R2", **{"species.0.temperature_ev": 0.1})
        self.assertTrue(any("fixes species.0.temperature_ev = 10.0; the run has 0.1" in p for p in self.problems(["R2"])))
        self.own("R3", **{"geometry.radius_um": 500, "species.0.wp": 3.0})  # every key the charter does not fix is free
        self.assertEqual(self.problems(["R3"]), [])
        self.own("R5", why="[research T] Q1 の続き")
        problems = self.problems(["R5"])
        self.assertTrue(any("「予想」" in p for p in problems) and any("「判定」" in p for p in problems), problems)
        self.own("R6", why="予想: 1。判定: 次")
        self.assertTrue(any("names no question" in p for p in self.problems(["R6"])))
        self.add_run("H1", by="human", adapter="emses", params=self.params(), why="Q1 予想 判定")
        self.assertTrue(any("created by human" in p for p in self.problems(["H1"])))

    def test_the_gate_reads_the_input_files_not_only_the_overrides(self) -> None:
        # The manifest keeps only overrides; a run made from an edited case carries its change in input/.
        self.own("R1", **{"geometry.radius_um": 120})
        folder = self.project / "runs" / "R1" / "input"
        folder.mkdir()
        (folder / "plasma.toml").write_text('[[species]]\nwp = 2.0\ntemperature_ev = 0.1\n', encoding="utf-8")
        self.assertTrue(any("fixes species.0.temperature_ev = 10.0; the run has 0.1" in p for p in self.problems(["R1"])))
        (folder / "plasma.toml").write_text('[[species]]\nwp = 2.0\ntemperature_ev = 10.0\n'
                                            '[geometry]\nradius_um = 500\n', encoding="utf-8")
        self.assertEqual(self.problems(["R1"]), [])

    def test_only_smoke_runs_go_before_the_base_run_is_set(self) -> None:
        self.research(base_run="")
        self.add_run("S1", adapter="emses", params=self.params(**{"species.0.wp": 9.0}), tags=["smoke"],
                     why="[research T] smoke Q1。確かめる: 底面からの供給がゼロ",
                     job={"processes": 1, "cores": 10, "threads": 10, "walltime": "1:00:00"})
        self.assertEqual(self.problems(["S1"], kind="smoke"), [])
        self.own("R1")
        self.assertTrue(any("base_run is not set" in p for p in self.problems(["R1"])))

    def test_a_smoke_is_small_tagged_and_says_what_it_checks(self) -> None:
        self.add_run("S1", adapter="emses", params=self.params(), why="[research T] smoke Q1",
                     job={"processes": 1, "cores": 10, "threads": 10, "walltime": "3:00:00"})
        problems = self.problems(["S1"], kind="smoke")
        for word in ("over smoke_core_h 20", "tag smoke", "「確かめる」"):
            self.assertTrue(any(word in p for p in problems), (word, problems))

    def test_a_run_larger_than_a_smoke_needs_a_smoke_that_passed(self) -> None:
        self.own("R1", core_h=200)
        self.assertTrue(any("name the smoke run that passed" in p for p in self.problems(["R1"])))
        self.add_run("S1", status="completed", adapter="emses", params=self.params(), tags=["smoke"],
                     attempts=self.finished(2))
        problems = self.problems(["R1"], smoke="S1")
        self.assertTrue(any("no hub-auto note 「smoke 合格" in p for p in problems), problems)
        self.runs.pop()
        self.add_run("S2", status="completed", adapter="emses", params=self.params(), tags=["smoke"],
                     attempts=self.finished(2),
                     notes=[{"at": self.auto.stamp(), "by": "hub-auto", "text": "[research T1] smoke 合格: 底面供給 0"}])
        self.assertEqual(self.problems(["R1"], smoke="S2"), [])
        self.own("R9", core_h=500)
        self.assertTrue(any("over per_run_core_h 400" in p for p in self.problems(["R9"], smoke="S2")))

    def test_the_autonomous_share_and_the_project_limits_follow_autonomy(self) -> None:
        self.research(smoke_core_h=200)
        self.own("R1", core_h=100)
        at = self.auto.stamp()
        self.auto.ledger_add(event="submit", project="demo", run="X1", kind="research", reserved_core_h=250,
                             cores=10, partition="gr20001a", at=at)
        self.assertTrue(any("autonomous share of the week would reach 350 of 300" in p for p in self.problems(["R1"])))
        self.research(autonomy=0.5)
        self.assertEqual(self.problems(["R1"]), [])
        self.auto.ledger_add(event="submit", project="demo", run="X2", kind="approved", reserved_core_h=700,
                             cores=10, partition="gr20001a", at=at)
        problems = self.problems(["R1"])
        self.assertEqual([p for p in problems if "autonomous" in p], [])  # approved proposals are outside the share
        self.assertTrue(any("project's week would reach 1,050 of 1,000" in p for p in problems), problems)
        self.research(autonomy=1.0, week_core_h=5000, per_tick_core_h=120)
        self.auto.ledger_add(event="submit", project="demo", run="X3", kind="smoke", reserved_core_h=50,
                             cores=10, partition="gr20001a", tick=self.TICK, at=at)
        self.assertTrue(any("this tick would submit 150 of per_tick_core_h 120" in p
                            for p in self.problems(["R1"], holder=self.TICK)))
        self.assertTrue(any("research partitions" in p for p in self.problems(["R1"])) is False)

    def test_the_term_and_the_partitions_bound_the_submits(self) -> None:
        today = self.auto.now().date()
        self.research(start=(today + timedelta(days=1)).isoformat(), end=(today + timedelta(days=9)).isoformat())
        self.own("R1")
        self.assertTrue(any("starts on" in p for p in self.problems(["R1"])))
        self.research(start=(today - timedelta(days=9)).isoformat(), end=(today - timedelta(days=1)).isoformat())
        self.assertTrue(any("ended on" in p for p in self.problems(["R1"])))
        self.research(end=(today + timedelta(days=9)).isoformat(), partitions=["gr10451a"])
        self.assertTrue(any("not in the research partitions" in p for p in self.problems(["R1"])))

    def test_research_kinds_belong_to_research_projects(self) -> None:
        self.config["projects"]["demo"].pop("mode")
        self.own("R1")
        self.assertTrue(any("for research-mode projects" in p for p in self.problems(["R1"])))

    def test_the_gate_refuses_once_the_config_or_charter_changed_under_the_agent(self) -> None:
        self.own("R1")
        os.environ["HUB_AUTO_CONFIG_SHA"] = "0" * 64
        self.addCleanup(os.environ.pop, "HUB_AUTO_CONFIG_SHA", None)
        self.assertTrue(any("auto/config.toml changed since this agent started" in p for p in self.problems(["R1"])))

    # ------------------------------------------------------------ why the agent wakes

    def work(self) -> dict:
        rs = self.auto.research_settings(self.config, "demo")
        return self.auto.worklist(self.config, "demo", self.project, self.runs, self.auto.ledger(), "T1", research=rs)

    def kinds(self) -> list[str]:
        return [t["kind"] for t in self.work()["research"]["triggers"]]

    def remember(self, minutes: float = 5) -> None:
        self.auto.after_research_agent("demo", self.project, dict(self.work(), tick="T1"), minutes, self.auto.now())

    def test_the_agent_plans_when_nothing_of_its_own_runs_and_then_waits(self) -> None:
        self.assertEqual(self.kinds(), ["plan"])
        self.remember()
        self.assertEqual(self.kinds(), [])
        self.research(autonomy=0.0)
        state = self.auto.research_state("demo")
        state["plan_at"] = self.auto.stamp(self.auto.now() - timedelta(hours=7))
        self.auto.save_research_state("demo", state)
        self.assertEqual(self.kinds(), [])  # no autonomous share left
        self.research(autonomy=0.3)
        self.add_run("A1", status="running", adapter="emses", params=self.params())
        self.assertEqual(self.kinds(), [])  # its own run waits; PLAN.md has no queue
        (self.project / "research").mkdir()
        (self.project / "research" / "PLAN.md").write_text(
            "# 計画\n\n## 次の実験\n\n| # | 問い |\n|---|---|\n| 1 | Q2 |\n\n## 今週の配分\n", encoding="utf-8")
        self.assertEqual(self.kinds(), ["plan"])

    def test_finished_runs_go_to_the_agent_at_once(self) -> None:
        self.add_run("A1", status="completed", adapter="emses", params=self.params(), attempts=self.finished(0.1))
        work = self.work()
        self.assertEqual([r["id"] for r in work["runs"]], ["A1"])
        self.assertIn("completed", [t["kind"] for t in work["research"]["triggers"]])

    def test_the_weekly_review_the_inbox_and_the_end_of_the_term(self) -> None:
        at = self.auto.now()
        self.research(weekly=f"{self.auto.WEEKDAYS[at.weekday()].title()} 00:00")
        self.assertIn("weekly", self.kinds())
        inbox = self.project / "research" / "INBOX.md"
        inbox.parent.mkdir()
        inbox.write_text("# INBOX\n\n", encoding="utf-8")
        self.assertNotIn("inbox", self.kinds())
        with open(inbox, "a", encoding="utf-8") as handle:
            handle.write("- 2026-11-27 半径 30 µm も見て\n")
        self.assertIn("inbox", self.kinds())
        self.remember()
        self.assertNotIn("weekly", self.kinds())
        self.assertNotIn("inbox", self.kinds())
        inbox.write_text("# INBOX\n\n- 2026-11-27 半径 30 µm も見て → 済 T20261127-010101（PLAN に足した）\n"
                         "- 2026-11-28 3D も 1 点\n", encoding="utf-8")
        self.assertEqual(len(self.auto.inbox_open(inbox)), 1)
        self.assertIn("inbox", self.kinds())
        today = at.date()
        self.research(start=(today - timedelta(days=2)).isoformat(), end=(today - timedelta(days=1)).isoformat())
        self.assertEqual(sorted(self.kinds()), ["final", "inbox"])

    def test_people_runs_go_to_the_agent_at_once_unless_claimed(self) -> None:
        self.add_run("P1", status="completed", by="human", adapter="emses", params=self.params(),
                     attempts=self.finished(0.5))
        self.add_run("P2", status="completed", by="human", adapter="emses", params=self.params(),
                     attempts=self.finished(0.5, job_id="2"))
        self.add_run("A1", status="completed", adapter="emses", params=self.params(), attempts=self.finished(0.5, job_id="3"))
        self.assertEqual(self.quiet_main("claim", "demo/P2", "--why", "this session writes it up"), 0)
        work = self.work()
        self.assertEqual(sorted(r["id"] for r in work["runs"]), ["A1", "P1"])
        self.assertEqual([(s["id"], s["kind"]) for s in work["skipped"]], [("P2", "claim")])

    def test_people_runs_and_log_entries_wake_the_agent_until_it_has_seen_them(self) -> None:
        self.remember()
        self.assertEqual(self.kinds(), [])
        now, today = self.auto.now(), self.auto.now().date()
        self.add_run("P0", status="running", by="human", adapter="emses",
                     params=self.params())["created_at"] = self.auto.stamp(now - timedelta(days=5))  # before the term
        self.add_run("P1", status="running", by="human", adapter="emses", params=self.params(),
                     why="Q1 の上端の位置を人が確かめる")["created_at"] = self.auto.stamp(now - timedelta(hours=1))
        log = self.project / "LOG.md"
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"\n## {today}　上端の位置を変えて準中性域を調べた\n\n- 人の解析\n"
                         f"\n## {today} — [research] 自分の記録\n\n## {today} — [auto] 安全網の記録\n")
        work = self.work()
        trigger = next(t for t in work["research"]["triggers"] if t["kind"] == "people")
        self.assertEqual((trigger["runs"], len(trigger["headings"])), (["P1"], 1))
        text = self.auto.people_text(work)
        self.assertIn("新しい run P1", text)
        self.assertIn("上端の位置を変えて準中性域", text)
        self.assertNotIn("自分の記録", text)
        self.assertNotIn("P0", text)
        self.remember()
        self.assertNotIn("people", self.kinds())
        self.assertIn("人の run P1（running", self.auto.people_text(self.work()))  # listed, without waking the agent
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(f"\n## {today} — P1 の結果\n")
        self.assertIn("people", self.kinds())
        rs = self.auto.research_settings(self.config, "demo")
        table = self.auto.review_runs_table(self.project, self.runs, self.BASE, start=rs["start_at"])
        self.assertIn("| P1 | 人 |", table)
        self.assertIn(f"| {self.BASE} | 基準 |", table)
        self.assertNotIn("| P0 |", table)

    def test_an_own_run_that_does_not_move_is_checked_once(self) -> None:
        start = self.auto.stamp(self.auto.now() - timedelta(minutes=40))
        self.add_run("A1", status="running", adapter="emses", params=self.params(),
                     attempts=[{"job_id": "7", "started_at": start}])
        self.assertIn("early", self.kinds())
        self.remember()
        self.assertNotIn("early", self.kinds())
        self.runs.pop()
        self.add_run("A2", status="running", adapter="emses", params=self.params(),
                     attempts=[{"job_id": "8", "started_at": start, "progress": {"done": 300, "start": 0}}])
        self.assertNotIn("early", self.kinds())

    def test_spent_agent_minutes_keep_the_agent_asleep(self) -> None:
        self.add_run("A1", status="completed", adapter="emses", params=self.params(), attempts=self.finished(0.1))
        self.remember(minutes=300)
        work = self.work()
        self.assertEqual((work["runs"], work["research"]["triggers"]), ([], []))
        self.assertIn("agent minutes are spent", work["research"]["notes"][0])

    def test_the_plan_queue_counts_list_items_and_table_rows(self) -> None:
        plan = self.project / "PLAN.md"
        plan.write_text("## 次の実験\n\n1. Q1 半径 30\n- Q2 3D\n\n## 人の答え待ちの線\n- x\n", encoding="utf-8")
        self.assertEqual(self.auto.plan_queue(plan), 2)
        plan.write_text("## 次の実験\n\n| # | 問い |\n|---|---|\n\n## 今週\n", encoding="utf-8")
        self.assertEqual(self.auto.plan_queue(plan), 0)

    # ------------------------------------------------------------ the tick, the guards and the commands

    def test_a_research_tick_uses_its_own_prompt_and_restores_the_charter(self) -> None:
        charter = self.project / "research" / "CHARTER.md"
        charter.parent.mkdir()
        charter.write_text("# charter\n", encoding="utf-8")
        self.configure_fake_agent(sleep=0)
        os.environ["FAKE_AGENT_TOUCH"] = str(charter)
        self.addCleanup(os.environ.pop, "FAKE_AGENT_TOUCH", None)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(result["agents"], 1)
        prompt = next((self.auto.auto_dir() / "ticks").glob("T*/demo.prompt.md")).read_text(encoding="utf-8")
        self.assertIn("研究モード", prompt)
        self.assertIn("plan（次の実験を計画して投入する", prompt)
        self.assertIn("`species.0.temperature_ev` = 10.0", prompt)
        self.assertNotIn("$research_budget", prompt)
        self.assertIn("## 人が足した run と記録\n", prompt)
        self.assertNotIn("$people", prompt)
        self.assertEqual(charter.read_text(encoding="utf-8"), "# charter\n")
        self.assertEqual(self.auto.control()["want"], "paused")
        self.assertIn("changed by the agent", next((self.auto.auto_dir() / "ticks").glob("T*/demo.changed.CHARTER.md"))
                      .read_text(encoding="utf-8"))
        report = Path(result["report"]).read_text(encoding="utf-8")
        self.assertIn("!! ", report)
        self.assertEqual([e["event"] for e in self.auto.ledger() if e["event"] == "protected"], ["protected"])
        self.assertIsNotNone(self.auto.research_state("demo").get("plan_at"))

    def test_a_read_only_review_comes_before_the_research_agent_which_answers_it(self) -> None:
        self.research(review_hours=24)
        self.configure_fake_agent(sleep=0)
        os.environ["FAKE_REVIEW"] = ("## 1. 結論か次の一手を変えうる点\n- [R1] 半径の範囲が目的の一部だけ。根拠: PLAN。\n\n"
                                     "## 2. 進め方の案\n- [I1] 大きい半径を先に見積もる。\n")
        self.addCleanup(os.environ.pop, "FAKE_REVIEW", None)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(result["agents"], 1)
        tick_dir = next((self.auto.auto_dir() / "ticks").glob("T*"))
        self.assertIn("点検者", (tick_dir / "demo.review.prompt.md").read_text(encoding="utf-8"))
        reviews = sorted((self.project / "research" / "reviews").glob("*.md"))
        self.assertEqual(len(reviews), 1)
        self.assertIn("[R1] 半径の範囲", reviews[0].read_text(encoding="utf-8"))
        prompt = (tick_dir / "demo.prompt.md").read_text(encoding="utf-8")
        self.assertIn("answer（別の agent の点検・見どころに答える", prompt)
        self.assertIn("[R1] 半径の範囲", prompt)
        self.assertNotIn("$", prompt.split("## 起きた理由")[1].split("## 最初に読むもの")[0])
        events = [e for e in self.auto.ledger() if e["event"] in ("review", "agent")]
        self.assertEqual([(e["event"], e.get("items")) for e in events], [("review", 2), ("agent", None)])
        self.assertIn("answer", events[1]["research"])
        state = self.auto.research_state("demo")
        self.assertTrue(state["review_at"] and state["asked"] and state["review_log_sha"])
        self.assertIn("review", Path(result["report"]).read_text(encoding="utf-8"))
        # the same review neither runs again within review_hours nor asks again for answers it already asked for
        triggers, _ = self.auto.research_triggers(self.config, self.auto.research_settings(self.config, "demo"),
                                                  "demo", self.project, self.runs, [], self.auto.ledger())
        self.assertFalse({"review", "answer"} & {t["kind"] for t in triggers})
        # an answer anywhere in an item's block closes it
        text = reviews[0].read_text(encoding="utf-8").replace(
            "根拠: PLAN。", "根拠: PLAN。\n  続き → 済 T20261130-000000（採る: 次の実験 1）")
        reviews[0].write_text(text, encoding="utf-8")
        self.assertEqual([line[:6] for line in self.auto.review_open(reviews[0])], ["- [I1]"])

    def test_a_review_with_nothing_to_answer_does_not_wake_the_research_agent(self) -> None:
        self.research(review_hours=24)
        self.configure_fake_agent(sleep=0)
        os.environ["FAKE_REVIEW"] = "## 1. 結論か次の一手を変えうる点\n- なし\n\n## 2. 進め方の案\n- なし\n"
        self.addCleanup(os.environ.pop, "FAKE_REVIEW", None)
        self.own("R1")["status"] = "running"   # something of auto's own runs: no plan is due
        self.auto.save_research_state("demo", {"plan_at": self.auto.stamp(), "weekly_at": self.auto.stamp()})
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual([e["event"] for e in self.auto.ledger() if e["event"] in ("review", "agent")], ["review"])
        self.assertIn("研究の agent は起こさない", Path(result["report"]).read_text(encoding="utf-8"))
        self.research(review_hours=0)
        (self.project / "LOG.md").write_text("# Log\n\nchanged\n", encoding="utf-8")
        self.auto.save_research_state("demo", {"plan_at": self.auto.stamp(), "weekly_at": self.auto.stamp()})
        triggers, _ = self.auto.research_triggers(self.config, self.auto.research_settings(self.config, "demo"),
                                                  "demo", self.project, self.runs, [], self.auto.ledger())
        self.assertNotIn("review", [t["kind"] for t in triggers])

    # ------------------------------------------------------------ readers: review and directions by other models

    def readers(self, **tables) -> None:
        self.base_config = self.base_config.rstrip("\n") + "\n" + "".join(
            f"\n[readers.{name}]\n" + "".join(f"{k} = {inline(v)}\n" for k, v in table.items())
            for name, table in tables.items())
        self.research()

    DIRECTIONS = ("## 見どころ\n- [D1] 影の電位は帯電の途中。根拠: LOG。面白い理由: 半径依存が変わる。最初の一手: 既存の解析。\n\n"
                  "## 進め方について\nなし\n")

    def test_every_usable_reader_is_asked_for_directions_and_the_research_agent_answers(self) -> None:
        self.fake_cli("claude", """
            import json, sys
            assert sys.argv[1] == "-p" and "Read,Grep,Glob" in sys.argv, sys.argv
            prompt = sys.stdin.read()
            assert "聞き役" in prompt
            print(json.dumps({"is_error": False, "result": "## 見どころ\\n- [D1] ウェイクは半径に比例する。根拠: 表。\\n"}))
        """)
        self.fake_cli("agy", """
            import json, os, sys
            prompt = sys.argv[sys.argv.index("-p") + 1]
            here = os.getcwd()
            assert here.endswith(".copy") and here in prompt, (here, prompt[:200])
            assert os.path.isfile("LOG.md") and os.path.isfile("research/PLAN.md") and not os.path.exists("analysis/big.h5")
            open("LOG.md", "a").write("a reader wrote here\\n")   # only the copy changes
            print(json.dumps({"status": "SUCCESS", "response": "## 見どころ\\n- [D1] 球で確かめる。根拠: " + here + "/LOG.md\\n"}))
        """)
        self.fake_cli("limited", """
            import sys
            sys.stderr.write("You have hit your usage limit\\n")
            sys.exit(1)
        """)
        (self.project / "research").mkdir(exist_ok=True)
        (self.project / "research" / "PLAN.md").write_text("# 計画\n", encoding="utf-8")
        (self.project / "analysis").mkdir(exist_ok=True)
        (self.project / "analysis" / "big.h5").write_text("x", encoding="utf-8")
        self.readers(claude={"kind": "claude", "args": ["--model", "opus"]}, gemini={"kind": "agy"},
                     over={"kind": "claude", "command": ["limited"]}, absent={"kind": "agy", "command": ["no-such-cli"]})
        self.research(directions_hours=72, directions_readers=["codex", "claude", "over", "absent", "gemini"])
        self.configure_fake_agent(sleep=0)
        os.environ["FAKE_DIRECTIONS"] = self.DIRECTIONS
        self.addCleanup(os.environ.pop, "FAKE_DIRECTIONS", None)
        log_before = (self.project / "LOG.md").read_text(encoding="utf-8")
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertEqual(result["agents"], 1)
        files = sorted(p.name for p in (self.project / "research" / "directions").glob("*.md"))
        self.assertEqual([n.rsplit("-", 1)[1] for n in files], ["claude.md", "codex.md", "gemini.md"])
        gemini = next((self.project / "research" / "directions").glob("*-gemini.md")).read_text(encoding="utf-8")
        self.assertIn(f"{self.project}/LOG.md", gemini)        # the copy's path is written back as the project's
        self.assertNotIn(".copy", gemini)
        self.assertIn("gemini", gemini.splitlines()[0])
        self.assertEqual((self.project / "LOG.md").read_text(encoding="utf-8"), log_before)
        tick_dir = next((self.auto.auto_dir() / "ticks").glob("T*"))
        self.assertFalse(list(tick_dir.glob("*.copy")))
        prompt = (tick_dir / "demo.prompt.md").read_text(encoding="utf-8")
        self.assertEqual(prompt.count("見どころの file"), 3)
        events = self.auto.ledger()
        self.assertEqual(sorted(e["reader"] for e in events if e["event"] == "directions"), ["claude", "codex", "gemini"])
        self.assertEqual([(e["reader"], e["role"]) for e in events if e["event"] == "reader"], [("over", "directions")])
        blocks = self.auto.reader_blocks()
        self.assertEqual(list(blocks), ["over"])               # the failed reader waits; the absent one is just not there
        self.assertIn("usage limit", blocks["over"]["why"])
        usable, notes = self.auto.pick_readers(self.config, ["codex", "over", "absent"], shuffle=False)
        self.assertEqual(usable, ["codex"])
        self.assertEqual(len(notes), 2)
        state = self.auto.research_state("demo")
        self.assertTrue(state["directions_at"] and len(state["asked"]) == 3)
        # asked once: neither the round nor its answers come again until directions_hours have passed
        triggers, _ = self.auto.research_triggers(self.config, self.auto.research_settings(self.config, "demo"),
                                                  "demo", self.project, self.runs, [], self.auto.ledger())
        self.assertFalse({"directions", "answer"} & {t["kind"] for t in triggers})
        self.assertIn("over (left out until", "\n".join(self.auto.reader_lines(self.config, brief=True)))

    def test_the_review_goes_to_one_reader_at_random_and_to_the_next_when_it_fails(self) -> None:
        self.fake_cli("claude", """
            import json, sys
            sys.stdin.read()
            print(json.dumps({"is_error": True, "result": "Not logged in · Please run /login"}))
        """)
        self.readers(claude={"kind": "claude"})
        self.research(review_hours=24, review_readers=["codex", "claude"])
        self.configure_fake_agent(sleep=0)
        os.environ["FAKE_REVIEW"] = "## 1. 結論か次の一手を変えうる点\n- [R1] 範囲。根拠: PLAN。\n\n## 2. 進め方の案\n- なし\n"
        self.addCleanup(os.environ.pop, "FAKE_REVIEW", None)

        class First:   # the reader named first comes up first whatever the seed
            def shuffle(self, items):
                items.sort(key=lambda r: r != "claude")
        self.auto.PICK, real = First(), self.auto.PICK
        self.addCleanup(setattr, self.auto, "PICK", real)
        self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        review = next((self.project / "research" / "reviews").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("codex", review.splitlines()[0])
        events = [e for e in self.auto.ledger() if e["event"] in ("reader", "review")]
        self.assertEqual([(e["event"], e["reader"]) for e in events], [("reader", "claude"), ("review", "codex")])
        self.assertIn("Not logged in", self.auto.reader_blocks()["claude"]["why"])

    def test_no_usable_reader_leaves_the_directions_for_a_later_tick(self) -> None:
        self.readers(absent={"kind": "agy", "command": ["no-such-cli"]})
        self.research(directions_hours=72, directions_readers=["absent"])
        self.configure_fake_agent(sleep=0)
        self.own("R1")["status"] = "running"
        self.auto.save_research_state("demo", {"plan_at": self.auto.stamp(), "weekly_at": self.auto.stamp()})
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        self.assertIn("研究の agent は起こさない", Path(result["report"]).read_text(encoding="utf-8"))
        state = self.auto.research_state("demo")
        self.assertTrue(state["directions_tried_at"] and not state.get("directions_at"))
        triggers, _ = self.auto.research_triggers(self.config, self.auto.research_settings(self.config, "demo"),
                                                  "demo", self.project, self.runs, [], self.auto.ledger())
        self.assertNotIn("directions", [t["kind"] for t in triggers])   # again after reader_retry_hours

    def test_a_reader_the_table_does_not_know_is_refused(self) -> None:
        self.research(review_readers=["nobody"])
        with self.assertRaisesRegex(self.auto.AutoError, "no reader 'nobody'"):
            self.auto.research_settings(self.config, "demo")
        self.research(review_readers=[])
        self.readers(odd={"kind": "telepathy"})
        with self.assertRaisesRegex(self.auto.AutoError, "kind = 'telepathy'"):
            self.auto.reader_table(self.config)

    # ------------------------------------------------------------ the end of a term and the paper

    def quiet_main(self, *argv: str) -> int:
        quiet = open(os.devnull, "w")
        self.addCleanup(quiet.close)
        with unittest.mock.patch("sys.stdout", quiet), unittest.mock.patch("sys.stderr", quiet):
            return self.auto.main(list(argv))

    def test_the_last_days_take_only_runs_that_end_within_the_term(self) -> None:
        # At noon the term below has 36 h left; with the real clock it has 24-48 h, and a 38 h run fits before 10:00.
        noon = self.auto.now().replace(hour=12, minute=0, second=0, microsecond=0)
        patcher = unittest.mock.patch.object(self.auto, "now", return_value=noon)
        patcher.start()
        self.addCleanup(patcher.stop)
        today = noon.date()
        self.research(start=(today - timedelta(days=9)).isoformat(), end=(today + timedelta(days=1)).isoformat(),
                      directions_hours=72)
        rs = self.auto.research_settings(self.config, "demo")
        self.assertEqual(self.auto.research_phase(rs, {}), "wrapup")
        self.assertNotIn("directions", self.kinds())     # no new directions when there is no time to follow them
        self.assertIn("plan", self.kinds())
        self.own("R1", core_h=10)                         # 1 h: ends within the term
        self.assertEqual(self.problems(["R1"]), [])
        self.own("R2", core_h=380, **{"geometry.radius_um": 60})                # 38 h on 10 cores: runs past the end
        self.assertTrue(any("runs past the end of the term" in p for p in self.problems(["R2"])))

    def test_a_declared_finish_stops_the_submits_and_the_report_waits_for_the_runs(self) -> None:
        self.own("R1")
        os.environ["HUB_AUTO_TICK"] = self.TICK
        self.addCleanup(os.environ.pop, "HUB_AUTO_TICK", None)
        self.assertEqual(self.quiet_main("finish", "--why", "目的に答える絵が描けた", "--project", "demo"), 0)
        os.environ.pop("HUB_AUTO_TICK")
        self.assertTrue(any("declared finished" in p for p in self.problems(["R1"])))
        self.assertEqual(self.quiet_main("research", "finish", "demo", "--why", "again"), 2)   # already over
        self.assertEqual(self.kinds(), ["final"])
        self.add_run("A1", status="running", adapter="emses", params=self.params(**{"geometry.radius_um": 70}))
        self.assertEqual(self.kinds(), [])                # the report waits for auto's own run
        state = self.auto.research_state("demo")
        state["finish_at"] = self.auto.stamp(self.auto.now() - timedelta(days=3))
        self.auto.save_research_state("demo", state)
        work = self.work()                                # ... but no longer than final_wait_days
        self.assertEqual([(t["kind"], t["active"]) for t in work["research"]["triggers"]], [("final", ["A1"])])
        self.remember()
        rs = self.auto.research_settings(self.config, "demo")
        self.assertEqual(self.auto.research_phase(rs, self.auto.research_state("demo")), "ended")
        self.assertEqual(self.kinds(), [])
        self.assertIn("decide: ./hub auto research extend demo", self.auto.research_line(self.config, "demo"))

    def test_after_the_report_the_person_extends_or_closes(self) -> None:
        today = self.auto.now().date()
        self.research(start=(today - timedelta(days=9)).isoformat(), end=(today - timedelta(days=1)).isoformat())
        old_end = (today - timedelta(days=1)).isoformat()
        self.assertIn("final", self.kinds())
        self.remember()
        report = self.project / "research" / "REPORT.md"
        report.parent.mkdir(exist_ok=True)
        report.write_text("# 最終報告\n", encoding="utf-8")
        self.assertEqual(self.quiet_main("research", "close", "demo"), 0)
        self.assertIsNone(self.auto.research_settings(self.auto.load_config(), "demo"))
        text = (self.auto.auto_dir() / "config.toml").read_text(encoding="utf-8")
        self.assertIn("# closed ", text)
        self.assertIn("[research.demo]", text)            # kept as the record of the term
        self.assertEqual(self.quiet_main("research", "extend", "demo", "--end", "2099-01-01"), 2)   # not in research mode
        self.auto.set_project_table("demo", {"mode": "research", "analyze": True, "continue": True})
        new_end = (today + timedelta(days=14)).isoformat()
        self.assertEqual(self.quiet_main("research", "extend", "demo", "--end", "soon"), 2)
        self.assertEqual(self.quiet_main("research", "extend", "demo", "--end", new_end, "--term", "5000"), 0)
        rs = self.auto.research_settings(self.auto.load_config(), "demo")
        self.assertEqual((rs["end"], rs["term_core_h"], rs["week_core_h"]), (new_end, 5000, 1000))
        self.assertEqual(self.auto.research_phase(rs, self.auto.research_state("demo")), "run")
        self.assertFalse(report.exists())
        self.assertTrue((self.project / "research" / "reports" / f"{old_end}.md").is_file())
        self.assertEqual([e["event"] for e in self.auto.ledger() if e["event"] in ("close", "extend")], ["close", "extend"])

    def test_the_writer_keeps_the_papers_brief_and_the_research_agent_reads_it(self) -> None:
        paper = self.hub.parent / "paper"
        paper.mkdir()
        (paper / "BRIEF.md").write_text("# BRIEF\n\n## 主張（1文）\n\n<!-- まだ無い -->\n\n## 問いと意義\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(paper)], check=True)
        self.research(paper=str(paper))
        self.assertEqual(self.auto.brief_message(paper / "BRIEF.md"), "")
        self.assertEqual(sorted(self.kinds()), ["paper", "plan"])       # an empty BRIEF is nothing to read yet
        self.configure_fake_agent(sleep=0)
        os.environ["FAKE_BRIEF"] = "# BRIEF\n\n## 主張（1文）\n\n半径 15 m 以上では平面の値に一致する。\n\n## 問いと意義\n"
        self.addCleanup(os.environ.pop, "FAKE_BRIEF", None)
        result = self.auto.run_tick(self.config, sync=False, say=lambda _: None)
        tick_dir = next((self.auto.auto_dir() / "ticks").glob("T*"))
        prompt = (tick_dir / "demo.prompt.md").read_text(encoding="utf-8")
        self.assertNotIn("paper", prompt.split("## 起きた理由")[1].split("## 最初に読むもの")[0])
        self.assertIn("BRIEF はまだ書かれていない", prompt)
        writer = (tick_dir / "demo.paper.prompt.md").read_text(encoding="utf-8")
        self.assertIn("初回", writer)
        self.assertNotIn("$", writer.split("## 研究の状況")[0])
        self.assertIn("半径 15 m", self.auto.brief_message(paper / "BRIEF.md"))
        events = [e for e in self.auto.ledger() if e["event"] in ("agent", "paper")]
        self.assertEqual([(e["event"], e["exit"]) for e in events], [("agent", 0), ("paper", 0)])
        self.assertIn("書く役", Path(result["report"]).read_text(encoding="utf-8"))
        state = self.auto.research_state("demo")
        self.assertTrue(state["paper_at"] and state["paper_log_sha"])
        triggers = self.work()["research"]["triggers"]
        self.assertEqual([t["kind"] for t in triggers], ["brief"])     # the writer waits paper_hours; the agent reads
        self.remember()
        self.assertEqual(self.kinds(), [])

    def test_cancel_own_stops_only_auto_runs_that_wait_or_run(self) -> None:
        calls = []
        self.auto.runo = lambda project, *args, **kw: calls.append(args) or subprocess.CompletedProcess(args, 0, "", "")
        self.add_run("A1", status="running", adapter="emses", params=self.params())
        self.add_run("H1", status="running", by="human", adapter="emses", params=self.params())
        self.add_run("A2", status="completed", adapter="emses", params=self.params())
        quiet = open(os.devnull, "w")
        self.addCleanup(quiet.close)
        with unittest.mock.patch("sys.stdout", quiet):
            self.assertEqual(self.auto.main(["cancel-own", "A1", "--why", "no progress", "--project", "demo"]), 0)
            self.assertEqual(self.auto.main(["cancel-own", "H1", "--why", "x", "--project", "demo"]), 3)
            self.assertEqual(self.auto.main(["cancel-own", "A2", "--why", "x", "--project", "demo"]), 3)
        self.assertEqual([c[:2] for c in calls], [("cancel", "A1")])
        self.assertEqual([(e["run"], e["own"]) for e in self.auto.ledger() if e["event"] == "cancel"], [("A1", True)])
        self.config["projects"]["demo"].pop("mode")
        self.auto.set_project_table("demo", {"analyze": True})
        with unittest.mock.patch("sys.stderr", quiet):
            self.assertEqual(self.auto.main(["cancel-own", "A1", "--why", "x", "--project", "demo"]), 2)

    def test_a_job_that_left_the_queue_wakes_a_tick_in_its_project_alone(self) -> None:
        self.own("R1")["status"] = "running"
        (self.project / "runs/R1/manifest.toml").write_text(
            (self.project / "runs/R1/manifest.toml").read_text(encoding="utf-8").replace(
                'job = { ', 'job = { "attempts" = [{ "job_id" = "77" }], ', 1), encoding="utf-8")
        self.own("R2")["status"] = "completed"   # not waiting or running: no job to watch
        self.assertEqual(self.auto.own_active_jobs(self.project, self.runs), {"77": "R1"})
        queue: list = [{"77", "5"}]
        self.auto.queue_jobs = lambda: queue[0]
        seen: dict = {}
        self.assertEqual(self.auto.wake_projects(self.config, seen), [])      # wake_min is 0: off
        self.research(wake_min=5)
        self.assertEqual(self.auto.wake_projects(self.config, seen), [])      # the job is still in the queue
        queue[0] = {"5"}
        self.assertEqual(self.auto.wake_projects(self.config, seen), [])      # looked less than wake_min ago
        later = self.auto.now()
        for n in range(1, 5):
            later += timedelta(minutes=6)
            woken = self.auto.wake_projects(self.config, seen, at=later)
            self.assertEqual(woken, [("demo", ["R1 (job 77)"])] if n <= self.auto.WAKE_TRIES else [])
        seen.clear()
        queue[0] = None                                                         # squeue did not answer
        self.assertEqual(self.auto.wake_projects(self.config, seen), [])
        seen.clear()
        self.auto.cmd_hold(self.auto.parser().parse_args(["hold", "demo", "--why", "x"]), True)
        queue[0] = set()
        self.assertEqual(self.auto.wake_projects(self.config, seen), [])      # a held project is left alone

    def test_a_wake_tick_keeps_the_time_the_full_tick_was_due(self) -> None:
        self.research(wake_min=5)
        self.configure_fake_agent(0)
        started = self.auto.now() - timedelta(minutes=30)
        self.auto.write_json(self.auto.auto_dir() / "last_tick.json", {"tick": "T0", "started": self.auto.stamp(started),
                                                                  "result": "ok"})
        due = self.auto.next_due(self.config)
        self.assertEqual(due, self.auto.parse_time(self.auto.stamp(started))
                         + timedelta(minutes=float(self.config["auto"]["interval_min"])))
        said: list[str] = []
        result = self.auto.wake_tick(self.config, "demo", ["R1 (job 77)"], lambda: "", lambda **_: None, said.append)
        self.assertEqual(result["result"], "ok")
        self.assertIn("wake: demo: R1 (job 77) left the queue", said[0])
        last = self.auto.read_json(self.auto.auto_dir() / "last_tick.json", {})
        self.assertEqual((last["tick"], last["wake"]), (result["tick"], "demo"))
        self.assertEqual(self.auto.next_due(self.config), due)
        self.assertEqual([e["runs"] for e in self.auto.ledger() if e["event"] == "wake"], [["R1 (job 77)"]])

    def test_enable_again_keeps_research_mode_and_only_research_agents_are_guarded(self) -> None:
        quiet = open(os.devnull, "w")
        self.addCleanup(quiet.close)
        with unittest.mock.patch("sys.stdout", quiet):
            self.assertEqual(self.auto.main(["enable", "demo", "--no-derive"]), 0)
        config = self.auto.load_config()
        self.assertEqual(config["projects"]["demo"]["mode"], "research")
        self.assertEqual(len(self.auto.protected_paths(config, "demo", self.project)), 2)
        config["projects"]["demo"].pop("mode")
        self.assertEqual(self.auto.protected_paths(config, "demo", self.project), [])

    def test_research_init_tell_status_and_usage(self) -> None:
        (self.project / "AGENTS.md").write_text("# p\n\n## runops hub\n\n- rule\n", encoding="utf-8")
        charter = self.project / "research" / "CHARTER.md"
        charter.parent.mkdir()
        charter.write_text("# mine\n", encoding="utf-8")
        out = io.StringIO()
        with unittest.mock.patch("sys.stdout", out):
            self.assertEqual(self.auto.main(["research", "init", "demo"]), 0)
            self.assertEqual(self.auto.main(["research", "init", "demo"]), 0)
            self.assertEqual(self.auto.main(["tell", "demo", "半径 30 µm も"]), 0)
            self.assertEqual(self.auto.main(["status"]), 0)
            self.assertEqual(self.auto.main(["research", "status", "demo"]), 0)
            self.assertEqual(self.auto.main(["usage", "--days", "3", "--no-runs"]), 0)
        self.assertEqual(charter.read_text(encoding="utf-8"), "# mine\n")  # never overwritten
        for name in ("PLAN.md", "INBOX.md", "weekly/.gitkeep"):
            self.assertTrue((self.project / "research" / name).exists(), name)
        self.assertIn("半径 30 µm も", self.auto.inbox_open(self.project / "research" / "INBOX.md")[0])
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(agents.count("research mode"), 1)
        self.assertIn("People add runs and analyses here", agents)
        # an older note (people did not make runs then) is brought up to date in place, once
        older = ("- This project runs in hub auto's research mode: auto's agent leads the work within\n"
                 "  `research/CHARTER.md`. People do not make or submit runs here directly.\n")
        (self.project / "AGENTS.md").write_text(agents.replace(
            agents[agents.index(self.auto.RESEARCH_NOTE_MARK):].split("\n\n")[0].rstrip("\n") + "\n", older),
            encoding="utf-8")
        self.assertTrue(self.auto.add_research_note(self.project, "demo"))
        self.assertFalse(self.auto.add_research_note(self.project, "demo"))
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertNotIn("do not make or submit", agents)
        self.assertEqual(agents.count(self.auto.RESEARCH_NOTE_MARK), 1)
        text = out.getvalue()
        self.assertIn("research: demo (day 3 of 23, autonomy 0.3)", text)
        self.assertIn("research mode:", text)


class PbsAutoTest(AutoBase):
    """hub auto at a PBS site (the grand profile): the sockets a run holds, the qsub wrapper, and the loop
    making the agents' submissions outside their sandbox."""

    PBS_JOB = {"scheduler": "pbs", "partition": "sc", "queue": "sc", "nodes": 1, "ntasks": 4, "sockets": 1,
               "mpiprocs": 4, "ompthreads": 2, "group": "g1", "walltime": "2:00:00"}

    def setUp(self) -> None:
        super().setUp()
        grand_site(self.auto)
        self.config = self.auto.load_config()
        self.bin = Path(self.hub.parent) / "pbsbin"
        self.bin.mkdir()
        self.qsub_log = self.bin / "qsub.args"
        fake = self.bin / "qsub"   # the real qsub, as far as these tests go: it says what it was asked
        fake.write_text(f"#!{sys.executable}\nimport json, sys\n"
                        f"open({str(self.qsub_log)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                        "print('774290.sjms')\n", encoding="utf-8")
        fake.chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{self.bin}{os.pathsep}{old}"
        self.addCleanup(os.environ.__setitem__, "PATH", old)

    def job_script(self, path: Path, select: str = "1:nsockets=1:mpiprocs=4:ompthreads=2", queue: str = "sc",
                   walltime: str = "2:00:00", group: str = "g1", *more: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"#PBS -q {queue}", f"#PBS -l select={select}", f"#PBS -l walltime={walltime}",
                 f"#PBS -W group_list={group}", *more]
        path.write_text("#!/bin/bash -l\n" + "".join(f"{line}\n" for line in lines) + "true\n", encoding="utf-8")
        return path

    def qsub_calls(self) -> list[list[str]]:
        if not self.qsub_log.is_file():
            return []
        return [json.loads(line) for line in self.qsub_log.read_text(encoding="utf-8").splitlines()]

    def test_the_gate_counts_the_sockets_a_pbs_run_reserves_and_reads_its_script(self) -> None:
        run = self.add_run("P1", job=self.PBS_JOB)
        script = self.job_script(self.project / run["run_dir"] / "submit" / "job.sh")
        plans, problems = self.auto.gate(self.config, "demo", self.project, ["P1"], "derive")
        self.assertEqual(problems, [])
        self.assertEqual((plans[0]["partition"], plans[0]["cores"], plans[0]["reserved_core_h"]), ("sc", 32, 64))
        self.job_script(script, "1:nsockets=2:mpiprocs=4:ompthreads=2")   # 64 cores would run where 32 are counted
        _, problems = self.auto.gate(self.config, "demo", self.project, ["P1"], "derive")
        self.assertTrue(any("nodes:nsockets:mpiprocs:ompthreads" in p for p in problems), problems)
        self.job_script(script, group="other")
        _, problems = self.auto.gate(self.config, "demo", self.project, ["P1"], "derive")
        self.assertTrue(any("PBS group other is not one of [site] groups (g1)" in p for p in problems), problems)
        site = self.auto.site_settings(self.config)
        self.assertEqual(self.auto.used({"job": {**self.PBS_JOB, "attempts": self.finished(1, hours=0.5)}}, site), 16)

    def test_a_pbs_continuation_keeps_its_sockets_and_may_change_its_queue(self) -> None:
        parent = {"job": self.PBS_JOB, "origin": {}}
        child = {"job": {**self.PBS_JOB, "partition": "lc", "queue": "lc", "last_pbs_state": "Q"},
                 "origin": {"continued": True, "continue_extra": []}}
        self.assertEqual(self.auto.continuation_problems(self.config, parent, child), [])
        child["job"]["sockets"] = 2
        problems = self.auto.continuation_problems(self.config, parent, child)
        self.assertTrue(any("layout differs from the parent: sockets" in p for p in problems), problems)

    def test_the_prompt_tells_the_agent_how_to_write_a_pbs_job(self) -> None:
        words = self.auto.submit_words(self.config)
        self.assertEqual((words["submit_tool"], words["submit_tools"]), ("qsub", "qsub"))
        self.assertIn("`qsub SCRIPT`", words["analysis_submit"])
        self.assertIn("-W group_list=g1", words["analysis_submit"])
        self.assertIn("nodes × nsockets × 32", self.auto.analysis_limit(self.config))
        kudpc = self.auto.load_config()
        kudpc["site"] = {}   # the words of the template before PBS, for a hub without [site]
        self.assertEqual(self.auto.submit_words(kudpc), {"submit_tool": "sbatch", "submit_tools": "sbatch・tssrun",
                                                         "analysis_submit": "`sbatch`"})
        self.assertEqual(self.auto.analysis_limit(kudpc), "sc、32 コア以内、1 時間以内")

    def test_the_qsub_wrapper_sends_what_it_read_and_records_the_job(self) -> None:
        script = self.job_script(self.project / "analysis" / "plot.pbs", "1:nsockets=1:ompthreads=8", "sc", "0:30:00",
                                 "g1", "#PBS -N plot", "#PBS -j oe", "#PBS -o logs/plot.log")
        shims = self.auto.write_shims(self.config)
        env = {**os.environ, "PATH": f"{shims}{os.pathsep}{os.environ['PATH']}", "RUNOPS_HUB_DIR": str(self.hub),
               "HUB_AUTO_TICK": "T1", "HUB_AUTO_PROJECT": "demo"}

        def qsub(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["qsub", *args], capture_output=True, text=True, env=env, cwd=self.project)

        ok = qsub("analysis/plot.pbs")
        self.assertEqual((ok.returncode, ok.stdout), (0, "774290.sjms\n"), ok.stderr)
        self.assertEqual(self.qsub_calls(), [["-C", "", "-q", "sc", "-W", "group_list=g1", "-N", "plot", "-j", "oe",
                                              "-o", "logs/plot.log", "-l", "select=1:nsockets=1:ompthreads=8",
                                              "-l", "walltime=0:30:00", str(script.resolve())]])
        events = [e for e in self.auto.ledger() if e.get("kind") == "analysis"]
        self.assertEqual([(e["tool"], e["job_id"], e["partition"], e["cores"], e["walltime_h"]) for e in events],
                         [("qsub", "774290.sjms", "sc", 32, 0.5)])
        run = self.add_run("R9")
        analysis = self.project / "analysis"
        for args, words in (
            (["-q", "sc", "analysis/plot.pbs"], "no options"),
            (["-V", "analysis/plot.pbs"], "no options"),                     # -V asks qsub nothing; it is refused
            ([str(self.job_script(analysis / "big.pbs", "2:nsockets=1", "sc", "0:10:00"))], "64 cores is over 32"),
            ([str(self.job_script(analysis / "other.pbs", "1:nsockets=1", "sc", "0:10:00", "other"))], "PBS group other"),
            ([str(self.job_script(analysis / "away.pbs", "1:nsockets=1", "sc", "0:10:00", "g1", "#PBS -o /tmp/x.log"))],
             "-o/-e /tmp/x.log"),
            ([str(self.job_script(Path(self.hub.parent) / "outside.pbs", "1:nsockets=1", "sc", "0:10:00"))],
             "outside demo"),
            ([str(self.job_script(self.project / run["run_dir"] / "submit" / "job.sh", "1:nsockets=1", "sc", "0:10:00"))],
             "hub auto submit"),
        ):
            refused = qsub(*args)
            self.assertEqual(refused.returncode, 1, refused.stdout)
            self.assertIn("hub auto refused this qsub", refused.stderr)
            self.assertIn(words, refused.stderr)
        self.assertEqual(len(self.qsub_calls()), 1)
        self.assertEqual(qsub("--version").returncode, 0)
        self.assertEqual(self.qsub_calls()[-1], ["--version"])

    def test_an_agents_qsub_goes_through_the_loop_outside_its_sandbox(self) -> None:
        self.job_script(self.project / "plot.pbs", "1:nsockets=1", "sc", "0:20:00")
        agent = Path(self.hub.parent) / "relay_agent.py"
        agent.write_text(textwrap.dedent("""\
            import os, subprocess, sys
            args = sys.argv[1:]
            sys.stdin.read()
            last = args[args.index("--output-last-message") + 1]
            res = subprocess.run(["qsub", "plot.pbs"], capture_output=True, text=True)
            with open(last, "w") as f:
                f.write(f"relay={os.environ.get('HUB_AUTO_RELAY')} code={res.returncode} "
                        f"out={res.stdout.strip()} err={res.stderr.strip()}\\n")
        """), encoding="utf-8")
        self.config["auto"]["runner"] = [sys.executable, str(agent)]
        tick_dir = self.auto.auto_dir() / "ticks" / "T1"
        tick_dir.mkdir(parents=True)
        result = self.auto.run_agent(self.config, "demo", self.project, "T1", tick_dir, "prompt", lambda: "",
                                     lambda **_: None)
        self.assertIn(f"relay={tick_dir / 'demo.relay'} code=0 out=774290.sjms", result["last"])
        self.assertEqual(len(self.qsub_calls()), 1)
        events = [e for e in self.auto.ledger() if e.get("kind") == "analysis"]
        self.assertEqual([(e["tick"], e["project"], e["job_id"]) for e in events], [("T1", "demo", "774290.sjms")])
        self.assertEqual(len(list((tick_dir / "demo.relay").glob("*.response"))), 1)

    def test_hub_auto_submit_in_a_relaying_agent_is_run_by_the_loop(self) -> None:
        requests = self.auto.auto_dir() / "ticks" / "T1" / "demo.relay"
        requests.mkdir(parents=True)
        seen: list = []

        def run_request(payload, *rest):
            seen.append(payload)
            return {"stdout": "checked by the loop\n", "stderr": "", "code": 3}

        out, codes = io.StringIO(), []
        with unittest.mock.patch.dict(os.environ, {"HUB_AUTO_RELAY": str(requests), "HUB_AUTO_TICK": "T1"}), \
                unittest.mock.patch.object(self.auto, "run_request", run_request), redirect_stdout(out):
            agent = threading.Thread(target=lambda: codes.append(
                self.auto.main(["submit", "R1", "--kind", "derive", "--basis", "b"])))
            agent.start()
            while agent.is_alive():
                self.auto.serve(requests, "demo", self.project, "T1")
                time.sleep(0.05)
            agent.join()
        self.assertEqual(codes, [3])
        self.assertIn("checked by the loop", out.getvalue())
        self.assertEqual(seen[0]["argv"], ["submit", "R1", "--kind", "derive", "--basis", "b"])

    def test_the_loop_runs_only_an_agents_own_commands_in_its_project(self) -> None:
        def run(argv, cwd=self.project) -> dict:
            return self.auto.run_request({"argv": argv, "cwd": str(cwd)}, "demo", self.project, "T1", {}, None)

        self.assertIn("not status", run(["status"])["stderr"])
        escape = [sys.executable, "-c", "open('escaped', 'w')", "--version"]   # a path for a tool, asking only a version
        self.assertIn("not shim", run(["shim", *escape])["stderr"])
        self.assertIn("not one of [site] submit_tools", self.auto.run_request(
            {"argv": ["shim", "python3", *escape[1:]], "cwd": str(self.project)}, "demo", self.project, "T1", {},
            None)["stderr"])
        self.assertFalse((self.project / "escaped").exists())
        self.assertIn("in its project", run(["shim", "qsub", "x.pbs"], cwd=self.hub)["stderr"])
        self.assertIn("no command line", self.auto.run_request(None, "demo", self.project, "T1", {}, None)["stderr"])
        other = run(["submit", "R1", "--kind", "derive", "--basis", "b", "--proj", "elsewhere"])
        self.assertEqual(other["code"], 2, other)
        self.assertIn("in its project demo only", other["stderr"])

    def test_only_a_writing_agent_in_its_own_project_relays(self) -> None:
        tick_dir = self.auto.auto_dir() / "ticks" / "T1"
        tick_dir.mkdir(parents=True)
        seen = []

        def process(command, cwd, stdin, out, err, timeout_min, name, tick, should_stop, beat, env=None,
                    serve=None) -> dict:
            seen.append((env.get("HUB_AUTO_RELAY"), serve is not None))
            return {"exit": 0, "reason": "", "minutes": 0.0, "error": ""}

        spec = self.auto.agent_table(self.config)["codex"]
        with unittest.mock.patch.object(self.auto, "run_process", process):
            for i, (write, cwd) in enumerate(((True, self.project), (False, self.project), (True, self.hub.parent))):
                self.auto.run_spec(self.config, spec, "demo", Path(cwd), "T1", tick_dir, "p", lambda: "",
                                   lambda **_: None, write=write, label=f"x{i}", timeout_min=1, add_dirs=[])
        self.assertEqual(seen, [(str(tick_dir / "x0.relay"), True), (None, False), (None, False)])


if __name__ == "__main__":
    unittest.main()
