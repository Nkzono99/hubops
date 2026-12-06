// Activate the bundled extension against a hub with a stand-in for the vscode module, and walk
// everything it would show. HUBOPS_SMOKE_HUB=DIR walks a real hub instead (read-only) and prints it.
const assert = require("node:assert/strict");
const fs = require("fs");
const Module = require("module");
const path = require("path");
const test = require("node:test");
const stub = require("./vscode-stub.cjs");
const { makeHub } = require("./helpers.cjs");

const stubPath = path.join(__dirname, "vscode-stub.cjs");
const resolve = Module._resolveFilename;
Module._resolveFilename = (request, ...rest) => (request === "vscode" ? stubPath : resolve(request, ...rest));
const extension = require("../out/extension.js");

async function walk(provider, node, depth, lines) {
  for (const child of await provider.getChildren(node)) {
    const item = provider.getTreeItem(child);
    const mark = ["  ", "▸ ", "▾ "][item.collapsibleState];
    lines.push(`${"  ".repeat(depth)}${mark}[${item.iconPath?.id ?? ""}] ${item.label}`
      + (item.description ? `  — ${item.description}` : ""));
    assert.ok(item.tooltip, `no tooltip on ${item.label}`);
    await walk(provider, child, depth + 1, lines);
  }
  return lines;
}

function explorerMarks(hub, provider) {
  const marks = [];
  const scan = (dir) => {
    for (const name of fs.readdirSync(dir)) {
      const mark = provider.provideFileDecoration(stub.Uri.file(path.join(dir, name)));
      if (mark) marks.push(`${path.relative(hub, path.join(dir, name))} [${mark.badge}] ${mark.color?.id ?? "-"}  ${mark.tooltip}`);
      else if (fs.lstatSync(path.join(dir, name)).isDirectory()) scan(path.join(dir, name));
    }
  };
  scan(path.join(hub, "projects"));
  scan(path.join(hub, "papers"));
  return marks.sort();
}

test("activate and walk the views", async (t) => {
  const real = process.env.HUBOPS_SMOKE_HUB;
  const hub = real || makeHub().hub;
  const state = stub.__state;
  state.folders = [hub];
  const subscriptions = [];
  extension.activate({ subscriptions });
  t.after(() => subscriptions.forEach((item) => item.dispose?.())); // the refresh timer would keep Node alive
  await state.commands["hubops.refresh"](); // joins the first load
  await state.commands["hubops.refresh"]();
  const projects = await walk(state.trees["hubops.projects"].provider, undefined, 0, []);
  const auto = await walk(state.trees["hubops.auto"].provider, undefined, 0, []);
  const marks = explorerMarks(hub, state.decorations[0]);
  if (real) {
    console.log(["== projects", ...projects, "", "== hub auto", ...auto, "", "== Explorer", ...marks, "",
                 `== status bar: ${state.status[0].text}`].join("\n"));
    return;
  }
  const has = (lines, text) => assert.ok(lines.some((line) => line.includes(text)), `${text}\n--- in ---\n${lines.join("\n")}`);
  assert.deepEqual(state.contexts, { "hubops.found": true, "hubops.auto": true });
  has(projects, "[sync~spin] crater  — emses · auto 研究 · いま agent · run 1 実行 / 1 待ち · あなた待ち 2");
  has(projects, "[hubot] dust_charging  — beach, grain · auto · 投入 hold");
  has(projects, "[circle-outline] loose");
  has(projects, "[question] Q1 境は半径 7.5–15 m。");
  has(projects, "[history] 2026-12-05 — 三つ目");
  has(projects, "研究モード  — autonomy 1 · 2026-11-28〜2026-12-26 · 週 5,000 / 期間 20,000 core-h");
  has(projects, "[play] R20261205-0002 running  — second · job 123 · gr10451a · 80 cores × 01:00:00 · auto");
  has(projects, "INBOX  — 未対応 1 件");
  has(projects, "後回し  — 1 project");
  has(projects, "[book] papers  — 投稿 1 · 進捗 1 · 区分なし 1");
  has(projects, "    [send] sheath  — 投稿 · シースの論文");
  has(projects, "    [file-text] release  — 進捗 · 離脱の論文");
  has(auto, "control: paused");
  has(auto, "あなた待ち  — 2 件");
  has(auto, "old_one  — skip（後回し）");
  has(auto, "gone  — hub に無い project の設定");
  has(auto, "interval_min  — 120");
  assert.deepEqual(marks.map((line) => line.split("  ")[0]),
                   ["papers/release [進] charts.blue", "papers/sheath [投] charts.orange",
                    "projects/dust/dust_charging [AH] charts.yellow", "projects/loose [–] -", "projects/obs/moon/orbit [–] -",
                    "projects/terrain/crater [R●] charts.green"]);
  assert.match(state.status[0].text, /sync~spin\) hub auto: crater（paused） \$\(bell\) 2/);
  assert.equal(state.trees["hubops.auto"].badge.value, 2);
  await state.commands["hubops.autoStatus"]();
  assert.deepEqual(state.terminals[0].sent, ["./hub auto status"]);
  assert.equal(state.terminals[0].options.cwd, hub);

  // What waits for the person: nothing reaches the terminal unless they press the button.
  const autoTree = state.trees["hubops.auto"].provider;
  const waiting = await autoTree.getChildren((await autoTree.getChildren()).find((node) => node.id === "waiting"));
  const proposal = waiting.find((node) => node.proposal);
  const question = waiting.find((node) => node.question);
  assert.deepEqual([proposal.contextValue, question.contextValue], ["proposal.open", "question.research"]);
  const sent = () => state.terminals.flatMap((term) => term.sent).slice(1);
  await state.commands["hubops.approve"](proposal); // the dialog is closed
  await state.commands["hubops.reject"](proposal);
  await state.commands["hubops.release"](question);
  assert.deepEqual(sent(), []);
  assert.match(state.asked[0].detail, /R20261205-0001 をいま投入します（約 27 core-h）/);
  state.answers.push("承認する");
  await state.commands["hubops.approve"](proposal);
  state.answers.push("却下する", "箱が違う; rm -rf 'x'");
  await state.commands["hubops.reject"](proposal);
  state.answers.push("却下する", undefined); // Esc at the reason: nothing is done
  await state.commands["hubops.reject"](proposal);
  state.answers.push("却下する", "");
  await state.commands["hubops.reject"](proposal);
  state.answers.push("0.5 m の方を使う");
  await state.commands["hubops.answer"](question);
  state.answers.push("auto に戻す");
  await state.commands["hubops.release"](question);
  await state.commands["hubops.release"]({ question: { project: "crater; x", run: "R2", why: "" } });
  const apostrophe = "'\\''"; // how a quote inside single quotes is written for the shell
  assert.deepEqual(sent(), [
    "./hub auto approve 2 --yes",
    `./hub auto reject 2 && ./hub auto tell crater '提案 #2 を却下: 箱が違う; rm -rf ${apostrophe}x${apostrophe}'`,
    "./hub auto reject 2",
    "./hub auto tell crater 'R2 の質問への答え: 0.5 m の方を使う' && ./hub auto release crater/R2",
    "./hub auto release crater/R2",
  ]);

  const plan = state.opened.length;
  await state.commands["hubops.openAt"](path.join(hub, "auto/config.toml"), 9);
  assert.deepEqual(state.opened[plan].options.selection.args, [9, 0, 9, 0]);
});
