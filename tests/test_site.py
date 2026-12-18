"""The computing site ([site]): its settings, what a job line asks for, the profiles, init --site, doctor."""
from __future__ import annotations

import io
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
        for table, words in (({"scheduler": "pbs"}, "not supported yet"), ({"scheduler": "lsf"}, "slurm, none"),
                             ({"resource_style": "x"}, "standard, rsc"), ({"queue": "q"}, "unknown key queue"),
                             ({"submit_tools": "sbatch"}, "list of strings")):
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
        self.assertIn("not supported yet", out)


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


if __name__ == "__main__":
    unittest.main()
