from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from helpers import REPO, load, member


class FindingsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("HUB_AUTO_TICK", "HUB_AUTO_PROJECT", "HUB_CALLER_DIR"):
            os.environ.pop(name, None)
        self.hub = Path(tmp.name).resolve() / "hub"
        self.hub.mkdir()
        self.project = member(self.hub, "flow")
        (self.project / "analysis").mkdir()
        (self.project / "analysis/README.md").write_text("table\n", encoding="utf-8")
        paper = self.hub.parent / "paper-channel"
        paper.mkdir()
        (self.hub / "papers").mkdir()
        (self.hub / "papers/channel").symlink_to(paper)
        self.findings = load("findings", self.hub)

    def run_dir(self, rid: str, group: str = "outlet", ended: datetime | None = None, status: str = "completed") -> Path:
        path = self.project / "runs" / group / f"{rid}--x"
        path.mkdir(parents=True)
        stamp = (ended or datetime.now().astimezone() - timedelta(days=1)).isoformat()
        (path / "manifest.toml").write_text(
            f'[run]\nid = "{rid}"\nstatus = "{status}"\n\n[[job.attempts]]\nfinished_at = "{stamp}"\n', encoding="utf-8")
        return path

    def call(self, *args: str, stdin: object = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        text = stdin if isinstance(stdin, str) else json.dumps(stdin, ensure_ascii=False)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(text)):
            code = self.findings.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def add(self, claim: str = "幅 20 mm で損失は半分になる", *, expect: int = 0, target: str = "flow", **given) -> str:
        """Add a finding; its id, or what the command said when it is expected to refuse."""
        data = {"question": "outlet-loss", "text": "出口の幅で損失はどう変わるか", "claim": claim, "limits": "格子 1 種類",
                "sources": ["analysis/README.md"], **given}
        code, out, err = self.call("add", target, stdin={k: v for k, v in data.items() if v is not None})
        self.assertEqual(code, expect, out + err)
        return Path(out.split("wrote ")[1].split(" (and")[0].strip()).stem if expect == 0 else err

    def redate(self, rid: str, at: str) -> None:
        path = next((self.project / "findings").glob(f"*/{rid}.json"))
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "at": at}, ensure_ascii=False) + "\n", encoding="utf-8")

    # ------------------------------------------------------------ writing

    def test_a_finding_is_one_json_line_with_the_question_beside_it(self) -> None:
        self.run_dir("R20260105-0001")
        self.run_dir("R20260105-0002")
        rid = self.add(runs=["R20260105-0001〜0002"], papers=["papers/channel"],
                       numbers=[{"name": "損失", "value": [40, 42.0], "unit": "Pa", "at": "幅 10 mm"}])
        path = next((self.project / "findings").glob(f"*/{rid}.json"))
        self.assertEqual(path.read_text(encoding="utf-8").count("\n"), 1)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["runs"], ["R20260105-0001", "R20260105-0002"])
        self.assertEqual(data["papers"], ["channel"])
        self.assertEqual(data["by"], "session")
        self.assertEqual(data["sources"][0]["path"], "analysis/README.md")
        self.assertNotIn("figures", data)
        self.assertEqual(len(list((self.project / "findings").glob("*/F*.json"))), 2)   # the question's own record
        self.assertEqual(list((self.project / "findings").glob("*/.F*")), [])
        self.assertIn("(1) 出口の幅で", self.call("questions", "flow")[1])

    def test_what_is_refused_says_what_to_do(self) -> None:
        self.assertIn("papers/nope", self.add(papers=["nope"], expect=2))
        self.assertIn("no such file: analysis/gone.md", self.add(sources=["analysis/gone.md"], expect=2))
        self.assertIn("sources is missing", self.add(sources=[], expect=2))
        self.assertIn("not in flow: R20260105-0009", self.add(runs=["R20260105-0009"], expect=2))
        self.assertIn("not run ids: all of them", self.add(runs=["all of them"], expect=2))
        self.assertIn("「前回」", self.add("前回より損失が下がった", expect=2))
        self.assertIn("limits is missing", self.add(limits="", expect=2))
        self.assertIn("over 300", self.add("あ" * 301, expect=2))
        self.assertIn("unknown: title", self.add(title="x", expect=2))
        self.assertIn("give name and value", self.add(numbers=[{"name": "損失", "value": "半分"}], expect=2))
        self.assertIn("give name and value", self.add(numbers=[{"name": "損失", "value": 40, "ci": [39]}], expect=2))
        (self.project / "research").mkdir()
        (self.project / "research/RESULTS.md").write_text("x", encoding="utf-8")
        self.assertIn("written anew", self.add(sources=["research/RESULTS.md"], expect=2))
        self.assertIn("a slug", self.add(question="Outlet Loss", expect=2))
        self.assertIn("no project or paper nope", self.add(target="nope", expect=2))
        self.assertIn("not JSON", self.call("add", "flow", stdin="{")[2])
        self.assertFalse((self.project / "findings").exists())      # a refused record leaves nothing, nor its question

    def test_a_kept_record_can_be_written_again_and_a_word_inside_another_is_no_reference(self) -> None:
        rid = self.add("地図上の値は、3 以上の条件で半分になる")
        self.assertIn("「上の値」", self.add("上の値は半分になる", keeps=[rid], expect=2))
        kept = json.loads(next((self.project / "findings").glob(f"*/{rid}.json")).read_text(encoding="utf-8"))
        self.assertIsInstance(kept["sources"][0], dict)
        again = self.add("地図上の値は 3 以上で半分になる", sources=kept["sources"], supersedes=[rid])
        self.assertNotIn(rid, self.call("list")[1])
        self.assertIn(again, self.call("list")[1])
        self.assertIn("list of strings", self.add(sources=[{"file": "x"}], keeps=[again], expect=2))

    def test_a_new_question_needs_its_text_and_an_open_one_can_be_asked_first(self) -> None:
        self.assertIn("give text", self.add(text=None, expect=2))
        code, out, _ = self.call("add", "flow", stdin={"question": "inlet-noise", "text": "入口の雑音はどこから来るか"})
        self.assertEqual(code, 0)
        self.assertIn("inlet-noise (open) 入口の雑音", self.call("questions")[1])
        self.assertIn("inlet-noise: 入口の雑音", self.add(text=None, expect=2))      # the ones to choose from
        self.assertEqual(self.call("add", "flow", stdin={"question": "inlet-noise"})[0], 2)
        self.add(question="inlet-noise", text=None)
        code, out, _ = self.call("add", "flow", stdin={"question": "inlet-noises", "text": "入口の雑音はどこから来るのか"})
        self.assertIn("close to inlet-noise", out)

    def test_an_answered_question_takes_a_decision_on_each_answer_in_force(self) -> None:
        first = self.add()
        self.assertIn(first, self.add("幅 20 mm で損失は 4 割下がる", expect=2))
        second = self.add("流入 6 m/s では幅で損失が変わらない", keeps=[first])
        third = self.add("幅 20 mm で損失は 4 割下がる", supersedes=[first], keeps=[second])
        self.assertIn("not in force", self.add("x", supersedes=[first], keeps=[second, third], expect=2))
        listed = self.call("list", "flow")[1]
        self.assertNotIn(first, listed)
        self.assertIn(second, listed)
        self.assertIn(third, listed)
        self.assertIn(f"{first} outlet-loss", self.call("list", "--all")[1])
        shown = self.call("show", third)[1]
        self.assertIn("question: 出口の幅で", shown)
        self.assertIn(f"also in force: {second}", shown)
        self.assertIn(f"replaced by {third}", self.call("show", first)[1])
        self.assertEqual(self.call("withdraw", second, "--note", "入力の誤り")[0], 0)
        self.assertNotIn(second, self.call()[1])
        self.assertIn("withdrawn by", self.call("show", second)[1])
        self.assertEqual(self.call("withdraw", second, "--note", "x")[0], 2)

    def test_agents_writing_at_once_all_get_a_record(self) -> None:
        self.call("add", "flow", stdin={"question": "outlet-loss", "text": "損失は"})
        store = self.findings.load("flow", self.project)
        threads = [threading.Thread(target=self.findings.write, args=(
            store, {"kind": "finding", "question": "outlet-loss", "claim": str(i)})) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        again = self.findings.load("flow", self.project)
        self.assertEqual({r.get("claim") for r in again.records if r["kind"] == "finding"}, {str(i) for i in range(12)})
        self.assertEqual(again.broken, [])

    # ------------------------------------------------------------ is it still good

    def test_a_later_run_of_the_group_marks_the_answer_until_it_is_confirmed(self) -> None:
        self.run_dir("R20260105-0001")
        rid = self.add(runs=["R20260105-0001"])
        self.assertNotIn("!", self.call("list")[1])
        later = datetime.now().astimezone() + timedelta(hours=1)
        path = self.run_dir("R20260106-0001", ended=later)
        self.run_dir("R20260106-0002", ended=later, status="failed")
        self.run_dir("R20260106-0003", group="inlet", ended=later)
        trial, other = self.run_dir("R20260106-0004", ended=later), self.run_dir("R20260106-0005", ended=later)
        for run, was, now in ((trial, "[run]\n", '[run]\nscope = "quick"\n'),
                              (other, "[run]\n", '[command]\nscript = "analysis/other.py"\n[run]\n')):
            manifest = run / "manifest.toml"
            text = manifest.read_text(encoding="utf-8")
            self.assertIn(was, text)
            manifest.write_text(text.replace(was, now, 1), encoding="utf-8")
        for run in (path, trial, other):
            os.utime(run / "manifest.toml", (time.time() + 3600,) * 2)
        self.assertIn("!newer-run:1", self.call("list")[1])
        self.assertIn("newer-run: R20260106-0001", self.call("show", rid)[1])
        self.assertIn("newer-run: R20260106-0001", self.call("check", "flow")[1])
        self.assertEqual(self.call("confirm", rid, "--note", "同じ幅の繰り返しで、損失は 21.4 Pa")[0], 0)
        self.assertNotIn("!", self.call("list")[1])
        self.assertIn("同じ幅の繰り返し", self.call("show", rid)[1])

    def test_a_source_that_changed_or_went_is_marked(self) -> None:
        rid = self.add()
        source = self.project / "analysis/README.md"
        source.write_text("another table\n", encoding="utf-8")
        self.assertIn("!source-changed", self.call("list")[1])
        self.call("confirm", rid, "--note", "誤字の修正だけ")
        self.assertNotIn("!", self.call("list")[1])
        source.unlink()
        self.assertIn("!source-missing", self.call("list")[1])

    def test_a_note_that_only_grew_is_the_same_source(self) -> None:
        for name, end in (("LOG.md", "\n"), ("analysis/README.md", "")):
            with self.subTest(name):
                note = self.project / name
                note.write_text("## 1\n\n半分になった" + end, encoding="utf-8")
                rid = self.add(sources=[name])
                with note.open("a", encoding="utf-8") as handle:
                    handle.write("\n## 2\n")
                self.assertNotIn("!", self.call("list")[1])
                note.write_text("## 1\n\n変わらなかった\n\n## 2\n", encoding="utf-8")
                self.assertIn("!source-changed", self.call("list")[1])
                self.call("withdraw", rid, "--note", "次の確認のため")

    def test_a_table_that_grew_is_another_source(self) -> None:
        table = self.project / "analysis/table.csv"
        table.write_text("w,loss\n1,2\n", encoding="utf-8")
        self.add(sources=["analysis/table.csv"])
        with table.open("a", encoding="utf-8") as handle:
            handle.write("2,3\n")
        self.assertIn("!source-changed", self.call("list")[1])

    def test_check_counts_runs_in_no_record_and_fails_on_a_broken_one(self) -> None:
        rid = self.add()
        self.redate(rid, (datetime.now().astimezone() - timedelta(days=3)).isoformat(timespec="seconds"))
        self.run_dir("R20260105-0001")
        code, out, _ = self.call("check")
        self.assertEqual(code, 0)
        self.assertIn("in no record: 1 (R20260105-0001)", out)
        month = next((self.project / "findings").iterdir())
        (month / "F20260101-aaaa.json").write_text("{", encoding="utf-8")
        code, out, _ = self.call("check", "flow")
        self.assertEqual(code, 1)
        self.assertIn("F20260101-aaaa.json", out)
        self.assertIn("1 broken", self.call("list")[2])

    # ------------------------------------------------------------ reading

    def test_since_shows_each_question_that_moved_before_and_after(self) -> None:
        old = self.add()
        gone = self.add("粘度を変えても損失は同じ", question="viscosity", text="粘度で損失は変わるか")
        same = self.add("壁の粗さで損失が増える", question="roughness", text="壁の粗さで損失は変わるか")
        for rid in (old, gone, same):
            self.redate(rid, "2026-01-05T10:00:00+09:00")
        new = self.add("幅 20 mm で損失は 4 割下がる", supersedes=[old])
        self.call("withdraw", gone, "--note", "粘度の入力が効いていなかった")
        out = self.call("--since", "2026-01-06")[1]
        self.assertIn(f"was {old}", out)
        self.assertIn(f"now {new}", out)
        self.assertIn(f"withdrawn {gone}: 粘度の入力", out)
        self.assertNotIn("roughness", out)
        self.assertIn("none", self.call("list", "--since", "2099-01-01")[1])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.call("--since", "last week")

    def test_the_list_is_bounded_shared_between_projects_and_says_what_it_left_out(self) -> None:
        other = member(self.hub, "heat")
        (other / "notes.md").write_text("x", encoding="utf-8")
        for i in range(8):
            self.add(f"幅 {i} mm の損失を測った", question=f"width-{i}", text=f"幅 {i} mm の損失はいくつか")
        self.add("熱は壁へ逃げる", target="heat", question="heat-path", text="熱はどこへ逃げるか", sources=["notes.md"])
        out = self.call("list", "--max-bytes", "300")[1]
        self.assertIn("熱は壁へ逃げる", out)
        self.assertIn("left out", out)
        self.assertIn("幅 7 mm", out)                 # the newest come first
        self.assertNotIn("幅 0 mm", out)
        self.assertEqual(len(self.call("list", "--json")[1].splitlines()), 9)

    def test_the_answers_to_one_question_are_listed_together(self) -> None:
        first = self.add()
        self.add("壁の粗さで損失が増える", question="roughness", text="壁の粗さで損失は変わるか")
        self.add("流入 6 m/s では幅で損失が変わらない", keeps=[first])
        self.assertEqual([row.split()[1] for row in self.call("list")[1].splitlines()[1:4]],
                         ["outlet-loss", "outlet-loss", "roughness"])

    def test_find_reads_every_field_and_folds_the_letters(self) -> None:
        self.run_dir("R20260105-0001")
        self.add("BEACH では損失が下がる", runs=["R20260105-0001"], papers=["channel"])
        self.assertIn("BEACH", self.call("list", "--find", "ｂｅａｃｈ", "格子")[1])
        self.assertIn("BEACH", self.call("list", "--find", "R20260105-0001")[1])
        self.assertIn("no findings that match", self.call("list", "--find", "beach", "圧力")[1])
        self.assertIn("BEACH", self.call("list", "--paper", "papers/channel")[1])
        self.assertIn("no findings that match", self.call("list", "--question", "viscosity")[1])

    def test_the_target_is_the_agents_project_and_the_tick_signs_the_record(self) -> None:
        data = {"question": "outlet-loss", "text": "損失は", "claim": "半分になる", "limits": "格子 1 種類",
                "sources": [str(self.project / "analysis/README.md")]}
        with mock.patch.dict(os.environ, HUB_AUTO_PROJECT="flow", HUB_AUTO_TICK="T20260105-100000"):
            self.assertEqual(self.call("add", stdin=data)[0], 0)
        row = json.loads(self.call("list", "--json")[1])
        self.assertEqual((row["target"], row["by"]), ("flow", "auto T20260105-100000"))
        self.assertEqual(row["sources"][0]["path"], "analysis/README.md")
        self.assertIn("name the project", self.call("add", stdin=data)[2])

    def test_the_hub_command_reads_the_callers_directory(self) -> None:
        subprocess.run(["bash", str(REPO / "hub"), "init", str(self.hub)], check=True, capture_output=True)
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        data = {"question": "outlet-loss", "text": "損失は", "claim": "半分になる", "limits": "格子 1 種類", "sources": ["analysis/README.md"]}
        res = subprocess.run([str(self.hub / "hub"), "findings", "add"], cwd=self.project / "analysis", env=env,
                             input=json.dumps(data), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        res = subprocess.run([str(self.hub / "hub"), "findings"], cwd="/", env=env, capture_output=True, text=True)
        self.assertIn("半分になる", res.stdout)

    def test_the_schema_example_is_valid_json_with_the_fields_add_takes(self) -> None:
        text = self.call("schema")[1]
        example = json.loads(text[text.index("{"):text.index("\nJSON\n")])
        self.assertEqual(set(example), set(self.findings.GIVEN))


if __name__ == "__main__":
    unittest.main()
