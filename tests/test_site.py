"""The computing site ([site]): its settings, what a job line asks for, the profiles, init --site, doctor."""
from __future__ import annotations

import io
import os
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from helpers import REPO, load


class SiteTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        (self.hub / ".hub").mkdir(parents=True)
        self.site = load("site", self.hub)
        self.template = (REPO / "templates" / "auto_config.toml").read_text(encoding="utf-8")

    def test_settings_without_a_table_are_what_hub_auto_did_before(self) -> None:
        legacy = self.site.settings(None)
        self.assertEqual((legacy["scheduler"], legacy["resource_style"], legacy["submit_tools"], legacy["allocation"]),
                         ("slurm", "rsc", ["sbatch", "tssrun"], ["show_my_time"]))
        generic = self.site.settings(tomllib.loads(self.template)["site"])
        self.assertEqual((generic["resource_style"], generic["submit_tools"], generic["allocation"]),
                         ("standard", ["sbatch"], []))
        self.assertEqual(self.site.settings({"scheduler": "none"})["submit_tools"], [])
        self.assertEqual((legacy["cores_per_socket"], legacy["groups"], legacy["relay_submits"]), (0, [], False))
        for table, words in (({"scheduler": "pbs"}, "needs cores_per_socket"), ({"scheduler": "lsf"}, "slurm, pbs, none"),
                             ({"resource_style": "x"}, "standard, rsc"), ({"queue": "q"}, "unknown key queue"),
                             ({"submit_tools": "sbatch"}, "list of strings"), ({"groups": "g1"}, "groups must be"),
                             ({"cores_per_socket": "32"}, "whole number"), ({"relay_submits": 1}, "true or false")):
            with self.assertRaisesRegex(self.site.SiteError, words):
                self.site.settings(table)

    def test_cores_come_from_rsc_only_where_the_site_uses_it(self) -> None:
        line = ["-p", "gr10451a", "--rsc", "p=2:t=4:c=4", "-n", "3", "-c", "5", "-t", "0:30:00", "--wrap", "x"]
        self.assertEqual(self.site.job_request("sbatch", line, "rsc")["cores"], 8)
        self.assertEqual(self.site.job_request("sbatch", line, "standard")["cores"], 15)
        request = self.site.job_request("sbatch", ["-p", "cpu", "--ntasks=4", "--cpus-per-task", "2", "--wrap", "x"],
                                        "standard")
        self.assertEqual((request["partition"], request["cores"], request["hours"]), ("cpu", 8, None))
        self.assertEqual(self.site.submitted_id("Submitted batch job 4242\n"), "4242")
        self.assertEqual(self.site.submitted_id("4243;cluster\n"), "4243")
        self.assertEqual(self.site.submitted_id("sbatch: error\n"), "")
        self.assertEqual(self.site.queue_ids({"scheduler": "none"}), set())
        self.assertIsNone(self.site.allocation({"allocation": []}))

    def test_a_profile_takes_the_place_of_the_site_table_and_keeps_the_rest(self) -> None:
        text = self.site.apply_profile(self.template, "kudpc")
        data = tomllib.loads(text)
        self.assertEqual(data["site"]["submit_tools"], ["sbatch", "tssrun"])
        self.assertEqual(text.count("\n[site]\n"), 1)
        self.assertIn("# 利用先に合わせて", text)                # the comment of the next table stays
        self.assertNotIn("# 計算機の場所", text)                  # the template's own comment on [site] goes
        self.assertEqual(self.site.apply_profile(text, "kudpc"), text)
        added = self.site.apply_profile("[auto]\ninterval_min = 60\n", "kudpc")
        self.assertEqual(tomllib.loads(added)["auto"], {"interval_min": 60})
        self.assertEqual(tomllib.loads(added)["site"]["resource_style"], "rsc")
        with self.assertRaisesRegex(self.site.SiteError, "no site profile 'nowhere'.*kudpc"):
            self.site.apply_profile(self.template, "nowhere")

    def test_doctor_names_what_keeps_auto_from_submitting(self) -> None:
        def doctor(text: str) -> tuple[int, str]:
            (self.hub / "auto").mkdir(exist_ok=True)
            (self.hub / "auto" / "config.toml").write_text(text, encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = self.site.main([])
            return code, out.getvalue()

        self.assertEqual(self.site.main([]), 0)                     # no auto/config.toml: nothing to say
        code, out = doctor(self.template)
        self.assertEqual((code, out), (0, "site: slurm, standard, submit tools sbatch\n"))
        code, out = doctor(self.template + "\n[projects.demo]\nanalyze = true\n")
        self.assertEqual(code, 1)
        self.assertIn("[budget.partition] names no partition", out)
        self.assertIn("[analysis] partitions is empty", out)
        code, out = doctor("[auto]\n")
        self.assertEqual(code, 0)
        self.assertIn("has no [site]", out)
        code, out = doctor('[site]\nscheduler = "pbs"\n')
        self.assertEqual(code, 1)
        self.assertIn("needs cores_per_socket", out)
        grand = self.site.apply_profile(self.template, "grand")
        code, out = doctor(grand + "\n[projects.demo]\nanalyze = true\n")
        self.assertEqual(code, 1)
        self.assertIn("[site] groups names no PBS group", out)
        code, out = doctor(grand.replace("groups = []", 'groups = ["g1"]'))
        self.assertEqual((code, out), (0, "site: pbs, 32 cores per socket, groups g1, submit tools qsub, "
                                          "the loop makes the agents' submissions\n"))


class PbsSiteTest(unittest.TestCase):
    """PBS (GRAND): what a job script asks for, the cores of a run, and the queue."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        (self.base / "hub" / ".hub").mkdir(parents=True)
        self.site = load("site", self.base / "hub")
        profile = tomllib.loads((REPO / "templates" / "sites" / "grand.toml").read_text(encoding="utf-8"))["site"]
        self.settings = self.site.settings({**profile, "groups": ["g1"]})

    def script(self, *lines: str, name: str = "job.sh") -> Path:
        path = self.base / name
        path.write_text("#!/bin/bash -l\n" + "".join(f"{line}\n" for line in lines) + "echo run\n#PBS -q late\n",
                        encoding="utf-8")
        return path

    def fake(self, name: str, body: str) -> None:
        """A stand-in for a PBS command, first on PATH for this test."""
        directory = self.base / "bin"
        directory.mkdir(exist_ok=True)
        (directory / name).write_text("#!/bin/sh\n" + body, encoding="utf-8")
        (directory / name).chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = f"{directory}{os.pathsep}{old}"
        self.addCleanup(os.environ.__setitem__, "PATH", old)

    def test_the_grand_profile_is_pbs_with_sockets_of_32_cores_and_the_loop_submitting(self) -> None:
        self.assertEqual((self.settings["scheduler"], self.settings["submit_tools"], self.settings["cores_per_socket"],
                          self.settings["relay_submits"]), ("pbs", ["qsub"], 32, True))
        self.assertFalse(self.site.settings({"scheduler": "none", "relay_submits": True})["relay_submits"])
        self.assertTrue(self.site.info_only(self.settings, ["--version"]))
        self.assertFalse(self.site.info_only(self.settings, ["-h", "job.sh"]))   # qsub -h holds the job
        self.assertFalse(self.site.info_only(self.settings, ["-V", "job.sh"]))   # and -V passes the environment
        self.assertTrue(self.site.info_only(self.site.settings(None), ["-V"]))

    def test_a_job_script_is_read_as_qsub_reads_it_and_sent_with_what_was_read(self) -> None:
        script = self.script("#PBS -N plot", "# a comment", "", "#PBS -q sc",
                             "#PBS -l select=2:nsockets=1:mpiprocs=4:ompthreads=8", "#PBS -l walltime=0:30:00",
                             "#PBS -W group_list=g1", "#PBS -j oe", "#PBS -o logs/plot.log")
        request = self.site.pbs_request(["job.sh"], self.settings, cwd=self.base)
        self.assertEqual((request["partition"], request["group"], request["cores"], request["hours"], request["layout"]),
                         ("sc", "g1", 64, 0.5, (2, 1, 4, 8)))
        self.assertEqual(request["argv"], ["-C", "", "-N", "plot", "-q", "sc", "-W", "group_list=g1", "-j", "oe",
                                           "-o", "logs/plot.log", "-l", "select=2:nsockets=1:mpiprocs=4:ompthreads=8",
                                           "-l", "walltime=0:30:00", str(script)])
        self.assertEqual(request["outputs"], ["logs/plot.log"])
        good = ["#PBS -q sc", "#PBS -l select=1:nsockets=1", "#PBS -l walltime=1:00:00", "#PBS -W group_list=g1"]
        self.assertEqual(self.site.pbs_request([str(self.script(*good))], self.settings)["cores"], 32)
        for args, lines, words in (
            (["-q", "sc", "job.sh"], good, "no options"),
            (["job.sh"], good[1:], "lack -q QUEUE"),
            (["job.sh"], good[:3], "lack -W group_list"),
            (["job.sh"], good + ["#PBS -q lc"], "each once"),
            (["job.sh"], good + ["#PBS -V"], "one option and its value"),
            (["job.sh"], good + ["#PBS -m abe"], "#PBS -m"),
            (["job.sh"], good + ["#PBS -l mem=10gb"], "-l mem=10gb"),
            (["job.sh"], [good[0], "#PBS -l select=1:ngpus=1", *good[2:]], "one CPU chunk"),
            (["job.sh"], [good[0], "#PBS -l select=1:nsockets=1+1:nsockets=2", *good[2:]], "one CPU chunk"),
            (["job.sh"], [good[0], "#PBS -l select=1:nsockets=1:mpiprocs=8:ompthreads=8", *good[2:]], "over the 32 cores"),
            (["job.sh"], [*good[:2], "#PBS -l walltime=90", good[3]], "H:MM:SS"),
            (["job.sh"], [*good[:3], "#PBS -W depend=afterok:1"], "group_list=GROUP only"),
            (["nowhere.sh"], good, "nowhere.sh"),
        ):
            self.script(*lines)
            with self.assertRaisesRegex(self.site.SiteError, words):
                self.site.pbs_request(args, self.settings, cwd=self.base)

    def test_a_pbs_run_holds_the_cores_of_its_sockets_and_its_script_must_ask_for_its_manifest(self) -> None:
        job = {"scheduler": "pbs", "partition": "lc", "queue": "lc", "nodes": 2, "ntasks": 8, "sockets": 1,
               "ompthreads": 2, "group": "g1", "walltime": "20:00:00"}
        self.assertEqual(self.site.pbs_job_cores(job, 32), 64)
        self.assertEqual(self.site.pbs_job_cores({**job, "sockets": 2}, 32), 128)
        self.assertEqual(self.site.pbs_job_cores({**job, "mpiprocs": 40}, 32), 160)   # more ranks × threads than cores
        self.assertEqual(self.site.pbs_job_cores({"scheduler": "pbs", "nodes": 1, "mpiprocs": 32}, 32), 32)
        lines = ["#PBS -N R1", "#PBS -l select=2:nsockets=1:mpiprocs=4:ompthreads=2", "#PBS -l walltime=20:00:00",
                 "#PBS -q lc", "#PBS -W group_list=g1"]
        self.assertEqual(self.site.pbs_run_problems(self.settings, self.script(*lines), job), [])
        problems = self.site.pbs_run_problems(self.settings, self.script(*lines), {**job, "walltime": "24:00:00"})
        self.assertIn("another walltime", problems[0])
        lines[1] = "#PBS -l select=2:nsockets=2:mpiprocs=4:ompthreads=2"
        self.assertIn("nodes:nsockets:mpiprocs:ompthreads", self.site.pbs_run_problems(self.settings, self.script(*lines),
                                                                                        job)[0])
        lines[1], lines[4] = "#PBS -l select=2:nsockets=1:mpiprocs=4:ompthreads=2", "#PBS -W group_list=other"
        problems = self.site.pbs_run_problems(self.settings, self.script(*lines), {**job, "group": "other"})
        self.assertEqual(len(problems), 1)
        self.assertIn("PBS group other is not one of [site] groups (g1)", problems[0])
        self.assertIn("GPU", self.site.pbs_run_problems(self.settings, self.script(*lines), {**job, "gpus": 1})[0])

    def test_the_queue_and_the_finished_jobs_come_from_qstat(self) -> None:
        self.assertEqual(self.site.submitted_id("774290.sjms\n", "pbs"), "774290.sjms")
        self.assertEqual(self.site.submitted_id("qsub: Unknown queue\n", "pbs"), "")
        self.fake("qstat", "\n".join([
            'if [ "$1" = -w ]; then',
            "  printf '%s\\n' '' 'sjms: ' 'Job ID   Username Queue' '-------- -------- -----'"
            " '773568.sjms   me   lc   R1   1  32  240gb 20:00 R 06:09' '774300[].sjms me sc R2'"
            " '1234567890123456789012345678*  me sc R3'",
            'elif [ "$1" = -x ]; then',
            "  printf '%s\\n' 'Job Id: 101.sjms' '    job_state = F' '    queue = sc' '' 'Job Id: 103.sjms'"
            " '    job_state = R' 'Job Id: 106.sjms' '    job_state = F'",
            "  echo 'qstat: Unknown Job Id 104.sjms' >&2; exit 153",
            "fi", ""]))
        self.assertEqual(self.site.queue_ids(self.settings),
                         {"773568.sjms", "773568", "774300[].sjms", "774300[]", "1234567890123456789012345678"})
        self.assertEqual(self.site.finished_jobs(self.settings, ["101", "103", "104", "106.sjms"]), {"101", "106.sjms"})


class InitSiteTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Path(tmp.name).resolve() / "hub"
        from hubops import cli
        self.cli = cli

    def init(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.cli.main(["init", str(self.hub), *args])
        return code, out.getvalue(), err.getvalue()

    def test_init_with_a_site_writes_its_table_into_a_new_config_and_leaves_one_of_its_own(self) -> None:
        code, _, err = self.init("--site", "nowhere")
        self.assertEqual(code, 2)
        self.assertIn("no site profile 'nowhere'", err)
        self.assertFalse(self.hub.exists())                       # nothing was made
        code, out, err = self.init("--site", "kudpc")
        self.assertEqual(code, 0, err)
        config = self.hub / "auto" / "config.toml"
        data = tomllib.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(data["site"]["allocation"], ["show_my_time"])
        self.assertEqual(data["budget"]["partition"], {})          # the partitions are the hub's to name
        self.assertIn("name the partitions", out)
        config.write_text(config.read_text(encoding="utf-8").replace('resource_style = "rsc"',
                                                                     'resource_style = "standard"'), encoding="utf-8")
        code, out, _ = self.init("--site", "kudpc")
        self.assertIn("left alone", out)
        self.assertEqual(tomllib.loads(config.read_text(encoding="utf-8"))["site"]["resource_style"], "standard")
        config.write_text("[auto]\ninterval_min = 60\n", encoding="utf-8")
        code, out, _ = self.init("--site", "kudpc")
        self.assertIn("added the [site] of kudpc", out)
        self.assertEqual(tomllib.loads(config.read_text(encoding="utf-8"))["auto"], {"interval_min": 60})

    def test_init_with_grand_writes_a_pbs_site_whose_groups_the_hub_names(self) -> None:
        code, out, err = self.init("--site", "grand")
        self.assertEqual(code, 0, err)
        site = tomllib.loads((self.hub / "auto" / "config.toml").read_text(encoding="utf-8"))["site"]
        self.assertEqual((site["scheduler"], site["submit_tools"], site["cores_per_socket"], site["groups"]),
                         ("pbs", ["qsub"], 32, []))


if __name__ == "__main__":
    unittest.main()
