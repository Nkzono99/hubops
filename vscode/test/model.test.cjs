const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const test = require("node:test");
const model = require("../out/model.js");
const { makeHub, write, manifest } = require("./helpers.cjs");

const named = (data) => Object.fromEntries(data.projects.map((item) => [item.name, item]));

test("members, groups, what is set aside, and the tables in AGENTS.md", async () => {
  const { hub } = makeHub();
  assert.equal(await model.isHub(hub), true);
  assert.equal(await model.isHub(path.dirname(hub)), false);
  const data = await model.loadHub(hub);
  const byName = named(data);
  assert.deepEqual(Object.keys(byName).sort(), ["crater", "dust_charging", "loose", "old_one", "orbit"]);
  assert.equal(byName.crater.group, "terrain");
  assert.equal(byName.orbit.group, "obs/moon");
  assert.equal(byName.orbit.tool, "obso");
  assert.equal(byName.loose.group, "");
  assert.equal(byName.loose.desc, ""); // no row in the table
  assert.equal(byName.crater.desc, "クレーターの帯電");
  assert.equal(byName.dust_charging.simulator, "beach, grain");
  assert.equal(byName.dust_charging.desc, "粒子層の帯電（a | b）");
  assert.equal(byName.crater.real, fs.realpathSync(path.join(hub, "projects/terrain/crater")));
  assert.equal(byName.old_one.state, "deferred");
  assert.deepEqual([byName.old_one.group, byName.old_one.desc, byName.old_one.shelf.why], ["terrain", "古い計算", "後回し"]);
  // The track is the paper's own paper.toml when it has one (release), else the row of the table.
  assert.deepEqual(data.papers.map((paper) => [paper.name, paper.track, paper.trackNote, paper.desc]),
                   [["bare", "", "", ""], ["release", "進捗", "", "離脱の論文"],
                    ["sheath", "投稿", "先に出す。2026-11-23", "シースの論文"]]);
});

test("what hub auto does in each project", async () => {
  const { hub } = makeHub();
  const data = await model.loadHub(hub);
  const byName = named(data);
  const crater = byName.crater.auto;
  assert.deepEqual([crater.analyze, crater.continue, crater.derive, crater.branch, crater.mode, crater.active],
                   [true, true, true, true, "research", true]);
  // Keys left out of a hand-written table: analyse, submit nothing (project_settings in lib/auto.py).
  const dust = byName.dust_charging.auto;
  assert.deepEqual([dust.analyze, dust.continue, dust.derive, dust.branch], [true, false, false, false]);
  assert.equal(model.autoWords(dust), "analyze");
  assert.equal(byName.loose.auto, undefined);
  assert.equal(byName.old_one.auto.active, false); // set aside: its table stays, auto skips it
  assert.deepEqual(data.auto.unknownProjects, ["gone"]);
  const lines = fs.readFileSync(path.join(hub, "auto/config.toml"), "utf8").split("\n");
  assert.equal(lines[crater.line], "[projects.crater]");
  assert.match(lines[dust.line], /^\[projects\.dust_charging\]/);
  assert.equal(lines[byName.crater.research.line], "[research.crater]");
  assert.equal(byName.crater.research.table.week_core_h, 5000);
  assert.equal(byName.crater.research.state.minutes["2026-12-05"], 5.4);
  assert.equal(byName.dust_charging.research, undefined);
});

test("the loop, holds, proposals, questions and claims", async () => {
  const { hub } = makeHub();
  const data = await model.loadHub(hub);
  const byName = named(data);
  assert.equal(data.auto.loop.state, "running");
  assert.equal(byName.crater.working, "agent");
  assert.equal(byName.dust_charging.working, "");
  assert.match(model.loopWords(data.auto.loop), /camphor31.*agent.*crater/);
  assert.deepEqual(byName.dust_charging.holds.map((hold) => [hold.run, hold.submitsOnly]), [["", true]]);
  assert.deepEqual(byName.crater.holds.map((hold) => [hold.run, hold.submitsOnly]), [["R20261114-0006", false]]);
  assert.deepEqual(data.auto.proposals.map((proposal) => proposal.id), [2]);
  assert.deepEqual(data.auto.questions.map((question) => `${question.project}/${question.run}`), ["crater/R2"]);
  assert.deepEqual(data.auto.claims.map((claim) => claim.run), ["R3"]);

  write(path.join(hub, "auto", "heartbeat.json"),
        JSON.stringify({ host: "camphor31", at: "2026-01-01T00:00:00+09:00", state: "agent", project: "crater" }));
  const later = await model.loadHub(hub);
  assert.equal(later.auto.loop.state, "silent");
  assert.equal(named(later).crater.working, "");
});

test("a hub without hub auto, and a config that does not parse", async () => {
  const { hub } = makeHub();
  write(path.join(hub, "auto", "config.toml"), "[projects.crater\n");
  const broken = await model.loadHub(hub);
  assert.notEqual(broken.auto.configError, "");
  assert.equal(named(broken).crater.auto, undefined);
  fs.rmSync(path.join(hub, "auto"), { recursive: true });
  const none = await model.loadHub(hub);
  assert.equal(none.auto, undefined);
  assert.equal(none.projects.length, 5);
});

test("runs of a project, reread when a manifest changes", async () => {
  const { hub, base } = makeHub();
  const byName = named(await model.loadHub(hub));
  const runs = await model.loadRuns(byName.crater);
  assert.deepEqual(runs.counts, { completed: 1, running: 1, submitted: 1 });
  assert.deepEqual([runs.total, runs.looked], [4, 3]);
  assert.deepEqual(runs.active.map((run) => [run.id, run.status, run.cores, run.createdBy]),
                   [["R20261205-0002", "running", 80, "hub-auto"], ["R20261205-0003", "submitted", 80, "hub-auto"]]);
  const file = path.join(base, "project_crater/runs/a/R20261205-0002--second/manifest.toml");
  write(file, manifest("R20261205-0002", "second", "completed"));
  fs.utimesSync(file, new Date(), new Date(Date.now() + 5000));
  assert.deepEqual((await model.loadRuns(byName.crater)).counts, { completed: 2, submitted: 1 });
  assert.equal(await model.loadRuns(byName.orbit), undefined);
  assert.equal(await model.loadRuns(byName.loose), undefined);
});

test("the records of a project", async () => {
  const { hub } = makeHub();
  const byName = named(await model.loadHub(hub));
  const detail = await model.loadDetail(byName.crater, 2);
  assert.deepEqual(detail.log, [{ text: "2026-12-05 — 三つ目", line: 8 }, { text: "2026-12-04 — 二つ目", line: 6 }]);
  assert.deepEqual(detail.questions.map((question) => question.text), ["Q1 境は半径 7.5–15 m。", "Q2 半密度距離は維持。"]);
  assert.equal(detail.questions[0].line, 4);
  assert.equal(detail.inboxOpen, 1);
  assert.deepEqual(detail.files.map((file) => file.label), ["CHARTER", "PLAN", "INBOX"]);
  const bare = await model.loadDetail(byName.loose);
  assert.deepEqual([bare.log, bare.questions, bare.files, bare.inboxOpen], [[], [], [], 0]);
});
