// A small hub directory on disk, shaped like the one `hubops init` and hub auto make.
const fs = require("fs");
const os = require("os");
const path = require("path");

function write(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text);
}

function manifest(id, label, status) {
  return `schema = 2\n\n[run]\nid = "${id}"\nlabel = "${label}"\nstatus = "${status}"\nwhy = "a = [1"\n\n`
    + `[origin]\ncreated_by = "hub-auto"\n\n[job]\njob_id = "123"\npartition = "gr10451a"\nwalltime = "01:00:00"\n`
    + "processes = 40\nthreads = 2\n";
}

function makeHub() {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "hubops-vscode-"));
  const hub = path.join(base, "hub");
  const now = new Date().toISOString();
  for (const [name, marker] of [["crater", "runops.toml"], ["dust_charging", "runops.toml"], ["orbit", "obsops.toml"],
                                ["old_one", "runops.toml"], ["loose", "runops.toml"]]) {
    write(path.join(base, `project_${name}`, marker), "schema = 2\n");
  }
  fs.mkdirSync(path.join(hub, ".hub"), { recursive: true });
  const link = (target, at) => {
    fs.mkdirSync(path.dirname(path.join(hub, at)), { recursive: true });
    fs.symlinkSync(path.join(base, target), path.join(hub, at));
  };
  link("project_crater", "projects/terrain/crater");
  link("project_dust_charging", "projects/dust/dust_charging");
  link("project_orbit", "projects/obs/moon/orbit");
  link("project_loose", "projects/loose");
  link("project_old_one", "deferred/projects/old_one");
  fs.mkdirSync(path.join(hub, "papers", "sheath"), { recursive: true });
  write(path.join(hub, "papers", "release", "paper.toml"), '[paper]\ntrack = "progress"  # 区分\n');
  fs.mkdirSync(path.join(hub, "papers", "bare"), { recursive: true });
  write(path.join(hub, "AGENTS.md"), [
    "# hub", "", "| dir | simulator | 内容 |", "|---|---|---|",
    "| `projects/terrain/crater/` | emses | クレーターの帯電 |",
    "| `projects/dust/dust_charging/` | beach, grain | 粒子層の帯電（a | b） |",
    "| `projects/obs/moon/orbit/` | obsops | 軌道の解析 |",
    "", "| dir | source | 内容 |", "|---|---|---|", "| `papers/sheath/` | `projects/terrain/crater/` | 区分: 投稿（先に出す。2026-11-23）。シースの論文 |",
    "| `papers/release/` | `projects/dust/dust_charging/` | 区分: 投稿。離脱の論文 |", "",
  ].join("\n"));
  write(path.join(hub, ".hub", "shelf.toml"), [
    '["projects/old_one"]', 'since = "2026-11-21"', 'why = "後回し"', 'group = "terrain"',
    'row = "| `projects/old_one/` | emses | 古い計算 |"', "",
  ].join("\n"));
  write(path.join(hub, "auto", "config.toml"), [
    "[auto]", "interval_min = 120", "", "[budget]", "total = 50000", "", "[budget.partition]", "gr10451a = 30000", "",
    "[projects.crater]", 'mode = "research"', "analyze = true", "continue = true", "derive = true", "",
    "[projects.dust_charging]  # hand-written", "analyze = true", "",
    "[projects.old_one]", "continue = true", "", "[projects.gone]", "analyze = true", "",
    "[research.crater]", 'start = "2026-11-28"', 'end = "2026-12-26"', "autonomy = 1.0", "week_core_h = 5000",
    "term_core_h = 20000", "", "[research.crater.fixed]", '"esorem.emflag" = 0', "",
  ].join("\n"));
  write(path.join(hub, "auto", "heartbeat.json"), JSON.stringify({
    host: "camphor31", pid: 1, session: "hub-auto-x", at: now, state: "agent", project: "crater", tick: "T20261205-003855",
  }));
  write(path.join(hub, "auto", "control.json"), JSON.stringify({ want: "paused", at: now, by: "me@camphor31" }));
  write(path.join(hub, "auto", "last_tick.json"),
        JSON.stringify({ tick: "T20261205-002601", result: "ok", agents: 1, failures: 0 }));
  write(path.join(hub, "auto", "holds.json"), JSON.stringify({
    dust_charging: { at: now, why: "取り直し中", scope: "submits" }, "crater/R20261114-0006": { at: now, why: "著者判断" },
  }));
  write(path.join(hub, "auto", "proposals", "0001.json"), JSON.stringify({ id: 1, status: "rejected", project: "crater" }));
  write(path.join(hub, "auto", "proposals", "0002.json"), JSON.stringify({
    id: 2, status: "open", project: "crater", kind: "other", title: "スレッド数の比較", why: "Q2", core_h: 26.7, runs: ["R20261205-0001"],
  }));
  write(path.join(hub, "auto", "ledger.jsonl"), [
    { event: "defer", project: "crater", run: "R1", why: "どちらを使うか", tick: "T1" },
    { event: "defer", project: "crater", run: "R2", why: "箱の大きさ", tick: "T1" },
    { event: "release", project: "crater", run: "R1" },
    { event: "defer", project: "dust_charging", run: "R9", why: "x", tick: "T2" },
    { event: "release", project: "dust_charging" },
  ].map((event) => JSON.stringify(event)).join("\n") + "\n{broken\n");
  write(path.join(hub, "auto", "claims", "crater", "R3.json"), JSON.stringify({
    project: "crater", run: "R3", holder: "me", why: "書く", until: new Date(Date.now() + 3600e3).toISOString(),
  }));
  write(path.join(hub, "auto", "claims", "crater", "R4.json"), JSON.stringify({
    project: "crater", run: "R4", holder: "me", until: "2020-01-01T00:00:00+09:00",
  }));
  write(path.join(hub, "auto", "research", "crater.json"),
        JSON.stringify({ review_at: now, minutes: { "2026-12-05": 5.4 } }));
  const crater = path.join(base, "project_crater");
  write(path.join(crater, ".runops", "index.toml"), [
    "[runs]", 'R20261204-0001 = "runs/a/R20261204-0001--first"', 'R20261205-0002 = "runs/a/R20261205-0002--second"',
    'R20261205-0003 = "runs/a/R20261205-0003--third"', 'R20261205-0004 = "runs/a/R20261205-0004--no-manifest"', "",
  ].join("\n"));
  write(path.join(crater, "runs/a/R20261204-0001--first/manifest.toml"), manifest("R20261204-0001", "first", "completed"));
  write(path.join(crater, "runs/a/R20261205-0002--second/manifest.toml"), manifest("R20261205-0002", "second", "running"));
  write(path.join(crater, "runs/a/R20261205-0003--third/manifest.toml"), manifest("R20261205-0003", "third", "submitted"));
  write(path.join(crater, "LOG.md"),
        "# LOG\n\n## 2026-12-03 — 一つ目\n\n- a\n\n## 2026-12-04 — 二つ目\n\n## 2026-12-05 — 三つ目\n");
  write(path.join(crater, "research", "PLAN.md"), [
    "# 計画（最終更新 T1）", "", "## 問いの状態", "", "- **Q1　境は半径 7.5–15 m。** 詳細", "- **Q2　半密度距離は維持。** 詳細",
    "- 太字のない行", "", "## 今の仮説", "", "- **仮説。** これは問いではない", "",
  ].join("\n"));
  write(path.join(crater, "research", "INBOX.md"),
        "# INBOX\n\n説明\n- 2026-11-27 一つ目 → 済 T1（対応）\n- 2026-12-05 二つ目\n");
  write(path.join(crater, "research", "CHARTER.md"), "# charter\n");
  return { base, hub };
}

module.exports = { makeHub, write, manifest };
