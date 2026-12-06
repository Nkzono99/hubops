// The views of a hub directory: a tree of the projects (what each one is doing), a tree of hub
// auto (the loop, what waits for the person, which projects it works on and how it is set),
// marks on the project directories in the Explorer, and one item in the status bar.
// It only reads (src/model.ts). The one thing it passes on is the person's answer to what waits for
// them (approve or reject a proposal, hand a question back): after asking, it runs ./hub auto in a terminal.
import * as path from "path";
import * as vscode from "vscode";
import {
  Auto, Detail, Hub, Project, Proposal, Question, RunInfo, RunSummary, ago, autoWords, hm, isHub, loadDetail, loadHub, loadRuns,
  loopWords, toml,
} from "./model";

interface Node {
  id?: string;
  label: string;
  description?: string;
  tooltip?: string | vscode.MarkdownString;
  icon?: vscode.ThemeIcon;
  children?: Node[] | (() => Promise<Node[]>);
  expanded?: boolean;
  command?: vscode.Command;
  contextValue?: string;
  project?: Project;
  proposal?: Proposal;
  question?: Question;
}

const icon = (name: string, color?: string) =>
  new vscode.ThemeIcon(name, color ? new vscode.ThemeColor(color) : undefined);
const GREEN = "charts.green", BLUE = "charts.blue", PURPLE = "charts.purple", YELLOW = "charts.yellow",
  RED = "charts.red", ORANGE = "charts.orange";

/** The colour of a paper's track (区分): 投稿 orange, 進捗 blue, none for no track. */
function trackColor(track: string): string | undefined {
  return track === "投稿" ? ORANGE : track === "進捗" ? BLUE : undefined;
}

function openAt(file: string, line = -1): vscode.Command {
  return { command: "hubops.openAt", title: "開く", arguments: [file, line] };
}

function num(value: unknown): string {
  return typeof value === "number" ? value.toLocaleString("en-US") : String(value ?? "-");
}

class Store {
  hub?: Hub;
  runs = new Map<string, RunSummary>();
  details = new Map<string, { at: number; detail: Detail }>();
  runsAt = 0;
  private busy?: Promise<void>;
  readonly changed = new vscode.EventEmitter<void>();

  async root(): Promise<string | undefined> {
    const set = vscode.workspace.getConfiguration("hubops").get<string>("hubPath", "").trim();
    if (set) return (await isHub(set)) ? set : undefined;
    for (const folder of vscode.workspace.workspaceFolders ?? []) {
      if (folder.uri.scheme === "file" && (await isHub(folder.uri.fsPath))) return folder.uri.fsPath;
    }
    return undefined;
  }

  refresh(withRuns: boolean): Promise<void> {
    if (!this.busy) {
      this.busy = this.load(withRuns).finally(() => {
        this.busy = undefined;
      });
    }
    return this.busy;
  }

  private async load(withRuns: boolean): Promise<void> {
    const root = await this.root();
    try {
      this.hub = root ? await loadHub(root) : undefined;
    } catch (exc) {
      this.hub = undefined;
      console.error("hubops: could not read the hub", exc);
    }
    if (this.hub && (withRuns || this.runsAt === 0)) {
      this.runsAt = Date.now();
      this.details.clear();
      this.changed.fire(); // the projects first; the runs follow
      const runs = new Map<string, RunSummary>();
      for (const project of this.hub.projects.filter((item) => item.state === "active")) {
        const summary = await loadRuns(project).catch(() => undefined);
        if (summary) runs.set(project.name, summary);
      }
      this.runs = runs;
    }
    this.changed.fire();
  }

  async detail(project: Project): Promise<Detail> {
    const cached = this.details.get(project.name);
    if (cached && Date.now() - cached.at < 60_000) return cached.detail;
    const detail = await loadDetail(project);
    this.details.set(project.name, { at: Date.now(), detail });
    return detail;
  }
}

class Tree implements vscode.TreeDataProvider<Node> {
  private readonly emitter = new vscode.EventEmitter<Node | undefined>();
  readonly onDidChangeTreeData = this.emitter.event;

  constructor(store: Store, private readonly roots: () => Node[]) {
    store.changed.event(() => this.emitter.fire(undefined));
  }

  getTreeItem(node: Node): vscode.TreeItem {
    const state = !node.children ? vscode.TreeItemCollapsibleState.None
      : node.expanded ? vscode.TreeItemCollapsibleState.Expanded : vscode.TreeItemCollapsibleState.Collapsed;
    const item = new vscode.TreeItem(node.label, state);
    item.id = node.id;
    item.description = node.description;
    item.tooltip = node.tooltip ?? (node.description ? `${node.label} ${node.description}` : node.label);
    item.iconPath = node.icon;
    item.command = node.command;
    item.contextValue = node.contextValue;
    return item;
  }

  async getChildren(node?: Node): Promise<Node[]> {
    if (!node) return this.roots();
    return typeof node.children === "function" ? node.children() : node.children ?? [];
  }
}

// ---------------------------------------------------------------- the project tree

function heldWords(project: Project): string {
  const whole = project.holds.find((hold) => !hold.run);
  return !whole ? "" : whole.submitsOnly ? "投入 hold" : "hold";
}

function projectLine(project: Project, runs?: RunSummary): string {
  const parts = [project.simulator || project.tool];
  if (project.auto?.active) parts.push(project.auto.mode === "research" ? "auto 研究" : "auto");
  if (project.working) parts.push(`いま ${project.working}`);
  const held = heldWords(project);
  if (held) parts.push(held);
  if (runs?.active.length) {
    const running = runs.active.filter((run) => run.status === "running").length;
    parts.push(`run ${running} 実行 / ${runs.active.length - running} 待ち`);
  }
  const waiting = project.proposals.length + project.questions.length;
  if (waiting) parts.push(`あなた待ち ${waiting}`);
  return parts.join(" · ");
}

function projectIcon(project: Project): vscode.ThemeIcon {
  if (project.working) return icon("sync~spin", GREEN);
  if (project.holds.some((hold) => !hold.run && !hold.submitsOnly)) return icon("debug-pause", YELLOW);
  if (project.auto?.active) return project.auto.mode === "research" ? icon("beaker", PURPLE) : icon("hubot", BLUE);
  return icon("circle-outline");
}

function researchLine(table: Record<string, unknown>): string {
  return `autonomy ${num(table.autonomy ?? 0.3)} · ${table.start ?? "?"}〜${table.end ?? "?"} · `
    + `週 ${num(table.week_core_h)} / 期間 ${num(table.term_core_h)} core-h`;
}

function projectTooltip(project: Project, runs?: RunSummary): vscode.MarkdownString {
  const md = new vscode.MarkdownString();
  md.appendMarkdown(`**${project.name}**${project.group ? `（${project.group}）` : ""} — ${project.simulator || project.tool}\n\n`);
  if (project.desc) md.appendMarkdown(`${project.desc}\n\n`);
  md.appendMarkdown(`\`${project.real}\`\n\n`);
  if (project.shelf) {
    md.appendMarkdown(`${project.state === "deferred" ? "後回し" : "archive"} ${project.shelf.since ?? ""}`
      + `${project.shelf.until ? `（${project.shelf.until} まで）` : ""}: ${project.shelf.why || "-"}\n\n`);
  }
  if (project.auto) {
    md.appendMarkdown(`hub auto: ${autoWords(project.auto)}${project.auto.active ? "" : `（止まっている: ${project.auto.why}）`}\n\n`);
  } else if (project.state === "active") {
    md.appendMarkdown("hub auto: 対象外\n\n");
  }
  if (project.research) md.appendMarkdown(`研究モード: ${researchLine(project.research.table)}\n\n`);
  for (const hold of project.holds) {
    md.appendMarkdown(`hold${hold.submitsOnly ? "（投入だけ）" : ""} ${hold.key}: ${hold.why}\n\n`);
  }
  if (runs) {
    md.appendMarkdown(`run（新しい ${runs.looked} / ${runs.total} 本）: `
      + Object.entries(runs.counts).map(([status, count]) => `${status} ${count}`).join(", ") + "\n");
  }
  return md;
}

function runNode(run: RunInfo): Node {
  const running = run.status === "running";
  return {
    label: `${run.id} ${run.status}`,
    description: [run.label, run.jobId && `job ${run.jobId}`, run.partition, `${run.cores} cores × ${run.walltime}`,
                  run.createdBy === "hub-auto" && "auto"].filter(Boolean).join(" · "),
    icon: running ? icon("play", GREEN) : icon("clock"),
    command: openAt(run.manifest),
  };
}

function researchNode(project: Project, auto: Auto): Node {
  const research = project.research!;
  const table = research.table;
  const state = research.state;
  const minutes = state.minutes as Record<string, number> | undefined;
  const today = minutes ? Object.entries(minutes).sort().pop() : undefined;
  const rows: Node[] = [];
  for (const [label, key] of [["最後の計画", "plan_at"], ["週報", "weekly_at"], ["点検", "review_at"],
                              ["聞き役", "directions_at"]]) {
    if (state[key]) rows.push({ label: `${label}: ${hm(state[key])}`, icon: icon("history") });
  }
  if (today) {
    rows.push({ label: `agent の時間 ${today[0]}: ${today[1]} 分 / ${num(table.agent_minutes_per_day ?? "-")} 分`,
                icon: icon("watch") });
  }
  for (const [key, value] of Object.entries(table)) {
    const nested = value && typeof value === "object" && !Array.isArray(value);
    rows.push({
      label: key,
      description: nested ? `${Object.keys(value as object).length} 項目` : toml(value),
      icon: icon("symbol-constant"),
      command: openAt(auto.configFile, research.line),
      children: nested
        ? Object.entries(value as object).map(([k, v]) => ({ label: k, description: toml(v), icon: icon("lock") }))
        : undefined,
    });
  }
  return {
    id: `research:${project.name}`,
    label: "研究モード",
    description: Object.keys(table).length ? researchLine(table) : `[research.${project.name}] がありません`,
    tooltip: "auto/config.toml の [research.NAME]。使った core-h は ./hub auto status に出ます。",
    icon: icon("beaker", PURPLE),
    command: openAt(auto.configFile, research.line),
    children: rows,
  };
}

async function projectChildren(store: Store, project: Project): Promise<Node[]> {
  const hub = store.hub!;
  const rows: Node[] = [];
  if (project.desc) rows.push({ label: project.desc, tooltip: project.desc, icon: icon("info") });
  if (project.shelf) {
    rows.push({ label: `${project.state === "deferred" ? "後回し" : "archive"}: ${project.shelf.why || "-"}`,
                description: [project.shelf.since, project.shelf.until && `〜${project.shelf.until}`].filter(Boolean).join(" "),
                icon: icon("archive") });
  }
  if (hub.auto) {
    const auto = hub.auto;
    if (project.auto) {
      rows.push({
        label: `auto: ${autoWords(project.auto)}`,
        description: [project.auto.active ? "" : `止まっている（${project.auto.why}）`,
                      project.auto.total !== undefined ? `週 ${num(project.auto.total)} core-h まで` : ""]
          .filter(Boolean).join(" · "),
        tooltip: "analyze: 完了・失敗した run を解析して LOG に書く / continue: 継続を投入 / derive: 小さい派生を投入 / "
          + "branch: 人が承認した分岐を実行。auto/config.toml の [projects.NAME]。",
        icon: icon("hubot", project.auto.active ? BLUE : undefined),
        command: openAt(auto.configFile, project.auto.line),
      });
      if (project.research) rows.push(researchNode(project, auto));
    } else if (project.state === "active") {
      rows.push({ label: "auto: 対象外", icon: icon("circle-slash"),
                  tooltip: `対象にするには、hub で「projects/${project.name} を hub auto の対象にして」と頼む（./hub auto enable ${project.name}）。` });
    }
    for (const hold of project.holds) {
      rows.push({ label: `hold${hold.submitsOnly ? "（投入だけ）" : ""}${hold.run ? ` ${hold.run}` : ""}: ${hold.why}`,
                  description: hm(hold.at), tooltip: hold.why, icon: icon("debug-pause", YELLOW),
                  command: openAt(path.join(auto.dir, "holds.json")) });
    }
    for (const proposal of project.proposals) rows.push(proposalNode(proposal));
    for (const question of project.questions) rows.push(questionNode(question, false, Boolean(project.research)));
    for (const claim of project.claims) {
      rows.push({ label: `claim ${claim.run}: ${claim.holder}`, description: `〜${hm(claim.until)} ${claim.why}`,
                  icon: icon("lock") });
    }
  }
  const runs = store.runs.get(project.name);
  if (runs) {
    rows.push(...runs.active.map(runNode));
    rows.push({
      label: `run: ${Object.entries(runs.counts).map(([status, count]) => `${status} ${count}`).join(" · ") || "なし"}`,
      description: runs.total > runs.looked ? `新しい ${runs.looked} / ${runs.total} 本` : `${runs.total} 本`,
      tooltip: runs.latest ? `最新: ${runs.latest.id} ${runs.latest.label}（${runs.latest.status}）` : undefined,
      icon: icon("list-unordered"),
      command: runs.latest ? openAt(runs.latest.manifest) : undefined,
    });
  }
  const detail = await store.detail(project);
  for (const question of detail.questions) {
    rows.push({ label: question.text, tooltip: `${detail.planTitle}\n${question.text}`, icon: icon("question", PURPLE),
                command: openAt(detail.planFile, question.line) });
  }
  for (const entry of detail.log) {
    rows.push({ label: entry.text, tooltip: `LOG.md: ${entry.text}`, icon: icon("history"),
                command: openAt(detail.logFile, entry.line) });
  }
  for (const file of detail.files) {
    const inbox = file.label === "INBOX" && detail.inboxOpen ? `未対応 ${detail.inboxOpen} 件` : "";
    rows.push({ label: file.label, description: inbox, icon: icon("file"), command: openAt(file.file) });
  }
  return rows;
}

function projectNode(store: Store, project: Project): Node {
  const runs = store.runs.get(project.name);
  return {
    id: `project:${project.state}:${project.name}`,
    label: project.name,
    description: project.state === "active" ? projectLine(project, runs)
      : `${project.simulator || project.tool} · ${project.shelf?.why || ""}`,
    tooltip: projectTooltip(project, runs),
    icon: project.state === "active" ? projectIcon(project) : icon("archive"),
    contextValue: project.auto ? "project.auto" : "project",
    project,
    children: () => projectChildren(store, project),
  };
}

function projectRoots(store: Store): Node[] {
  const hub = store.hub;
  if (!hub) return [];
  const roots: Node[] = [];
  const active = hub.projects.filter((item) => item.state === "active");
  roots.push(...active.filter((item) => !item.group).map((item) => projectNode(store, item)));
  for (const group of [...new Set(active.map((item) => item.group).filter(Boolean))].sort()) {
    const members = active.filter((item) => item.group === group);
    const auto = members.filter((item) => item.auto?.active).length;
    roots.push({ id: `group:${group}`, label: group, description: `${members.length} project、auto ${auto}`,
                 icon: icon("folder"), expanded: true, children: members.map((item) => projectNode(store, item)) });
  }
  if (hub.papers.length) {
    // 投稿 first: those are the ones where the author decides what changes.
    const order = (track: string) => (track === "投稿" ? 0 : track ? 1 : 2);
    const papers = [...hub.papers].sort((a, b) => order(a.track) - order(b.track) || a.name.localeCompare(b.name));
    const tracks = [...new Set(papers.map((paper) => paper.track))];
    roots.push({
      id: "papers", label: "papers", icon: icon("book"),
      description: tracks.map((track) => `${track || "区分なし"} ${papers.filter((paper) => paper.track === track).length}`).join(" · "),
      children: papers.map((paper): Node => ({
        label: paper.name,
        description: [paper.track, paper.desc].filter(Boolean).join(" · "),
        icon: icon(paper.track === "投稿" ? "send" : "file-text", trackColor(paper.track)),
        tooltip: new vscode.MarkdownString(`**papers/${paper.name}**${paper.track ? ` — 区分: ${paper.track}` : ""}`
          + `${paper.trackNote ? `（${paper.trackNote}）` : ""}\n\n${paper.desc}\n\nsource: ${paper.source}`),
        command: { command: "revealInExplorer", title: "表示", arguments: [vscode.Uri.file(paper.link)] },
      })),
    });
  }
  for (const [state, label] of [["deferred", "後回し"], ["archived", "archive"]] as const) {
    const members = hub.projects.filter((item) => item.state === state);
    if (members.length) {
      roots.push({ id: `shelf:${state}`, label, description: `${members.length} project`, icon: icon("archive"),
                   children: members.map((item) => projectNode(store, item)) });
    }
  }
  return roots;
}

// ---------------------------------------------------------------- the hub auto tree

function proposalNode(proposal: Proposal, withProject = false): Node {
  return {
    label: `提案 #${proposal.id}${withProject ? ` ${proposal.project}` : ""}: ${proposal.title}`,
    description: `${proposal.status} · ${proposal.kind} · 約 ${num(Math.round(proposal.coreH))} core-h`,
    tooltip: `${proposal.title}\n\n${proposal.why}\n\n右クリックで承認・却下（./hub auto approve ${proposal.id} / reject ${proposal.id}）`,
    icon: icon("lightbulb", YELLOW),
    command: openAt(proposal.file),
    contextValue: proposal.status === "open" ? "proposal.open" : "proposal.accepted",
    proposal,
  };
}

function questionNode(question: Question, withProject: boolean, research = false): Node {
  return {
    label: `質問 ${withProject ? `${question.project}/` : ""}${question.run}: ${question.why}`,
    description: question.tick,
    tooltip: `${question.why}\n\n右クリックで auto に戻す（./hub auto release ${question.project}/${question.run}）`,
    icon: icon("comment-unresolved", YELLOW),
    contextValue: research ? "question.research" : "question",
    question,
  };
}

function sectionNode(auto: Auto, name: string, table: unknown): Node | undefined {
  if (!table || typeof table !== "object") return undefined;
  const entries = Object.entries(table as object).filter(([, value]) => !(value && typeof value === "object" && !Array.isArray(value)));
  if (!entries.length) return undefined;
  return {
    id: `section:${name}`, label: `[${name}]`, description: `${entries.length} 項目`, icon: icon("settings"),
    command: openAt(auto.configFile, auto.lines[name] ?? -1),
    children: entries.map(([key, value]) => ({ label: key, description: toml(value), icon: icon("symbol-constant"),
                                               command: openAt(auto.configFile, auto.lines[name] ?? -1) })),
  };
}

function autoRoots(store: Store): Node[] {
  const hub = store.hub;
  const auto = hub?.auto;
  if (!hub || !auto) return [];
  const loop = auto.loop;
  const roots: Node[] = [];
  if (auto.configError) {
    roots.push({ label: `auto/config.toml を読めません: ${auto.configError}`, icon: icon("error", RED),
                 command: openAt(auto.configFile) });
  }
  roots.push({
    label: loopWords(loop),
    description: loop.state === "running" && loop.heartbeat.tick ? String(loop.heartbeat.tick) : "",
    tooltip: `session ${loop.heartbeat.session ?? "-"}、pid ${loop.heartbeat.pid ?? "-"}、開始 ${hm(loop.heartbeat.started)}。`
      + (loop.state === "silent" ? "止まっているのか応答がないのかは ./hub auto status で分かります。" : ""),
    icon: loop.state === "running" ? (loop.heartbeat.state === "waiting" ? icon("watch", GREEN) : icon("sync~spin", GREEN))
      : icon("circle-slash"),
  });
  const control = loop.control;
  if (control.want) {
    const paused = control.want !== "run";
    roots.push({
      label: `control: ${control.want}${control.now ? "（now）" : ""}${control.kick ? " + kick" : ""}`,
      description: `${hm(control.at)} ${control.by ?? ""}${control.reason ? ` — ${control.reason}` : ""}`,
      tooltip: paused && loop.state === "running" && loop.heartbeat.state !== "waiting" && loop.heartbeat.state !== "paused"
        ? "動いている agent が終わったら止まります。" : undefined,
      icon: paused ? icon("debug-pause", YELLOW) : icon("debug-start"),
    });
  }
  const last = loop.lastTick;
  if (last.tick) {
    roots.push({
      label: `前回の tick: ${last.result ?? "?"}、agent ${last.agents ?? 0}、失敗 ${last.failures ?? 0}`,
      description: `${last.tick} ${hm(last.started)}–${hm(last.ended).slice(6)} ${last.host ?? ""}`,
      tooltip: typeof last.report === "string" ? `報告: ${last.report}` : undefined,
      icon: icon(Number(last.failures) > 0 ? "warning" : "check", Number(last.failures) > 0 ? YELLOW : undefined),
      command: typeof last.report === "string" ? openAt(last.report) : undefined,
    });
  }
  const waiting = [...auto.proposals.map((proposal) => proposalNode(proposal, true)),
                   ...auto.questions.map((question) => questionNode(
                     question, true, hub.projects.some((item) => item.name === question.project && item.research)))];
  roots.push({ id: "waiting", label: "あなた待ち", description: waiting.length ? `${waiting.length} 件` : "なし",
               icon: icon("bell", waiting.length ? YELLOW : undefined), expanded: true,
               children: waiting.length ? waiting : undefined });

  const listed = hub.projects.filter((item) => item.auto);
  roots.push({
    id: "targets", label: "対象の project", expanded: true, icon: icon("hubot", BLUE),
    description: `${listed.filter((item) => item.auto!.active).length} / ${hub.projects.filter((item) => item.state === "active").length}`,
    children: [
      ...listed.map((item): Node => ({
        label: item.name,
        description: (item.auto!.active ? "" : `skip（${item.state === "deferred" ? "後回し" : item.state === "archived" ? "archive" : item.auto!.why}） · `)
          + autoWords(item.auto!) + (item.auto!.mode === "research" ? " · 研究モード" : "") + (heldWords(item) ? ` · ${heldWords(item)}` : ""),
        tooltip: projectTooltip(item, store.runs.get(item.name)),
        icon: item.auto!.active ? projectIcon(item) : icon("circle-slash"),
        command: openAt(auto.configFile, item.auto!.line),
      })),
      ...hub.projects.filter((item) => item.state === "active" && !item.auto).map((item): Node => ({
        label: item.name, description: "対象外", icon: icon("circle-outline"), tooltip: projectTooltip(item),
      })),
      ...auto.unknownProjects.map((name): Node => ({
        label: name, description: "hub に無い project の設定", icon: icon("warning", YELLOW),
        command: openAt(auto.configFile, auto.lines[`projects.${name}`] ?? -1),
      })),
    ],
  });
  if (auto.holds.length) {
    roots.push({ id: "holds", label: "hold", description: `${auto.holds.length} 件`, icon: icon("debug-pause", YELLOW),
                 children: auto.holds.map((hold) => ({
                   label: `${hold.key}${hold.submitsOnly ? "（投入だけ）" : ""}`, description: `${hm(hold.at)} ${hold.why}`,
                   tooltip: hold.why, icon: icon("debug-pause"), command: openAt(path.join(auto.dir, "holds.json")),
                 })) });
  }
  if (auto.claims.length) {
    roots.push({ id: "claims", label: "claim（触らない run）", description: `${auto.claims.length} 件`, icon: icon("lock"),
                 children: auto.claims.map((claim) => ({
                   label: `${claim.project}/${claim.run}`, description: `${claim.holder} 〜${hm(claim.until)} ${claim.why}`,
                   icon: icon("lock"),
                 })) });
  }
  const sections = ["auto", "budget", "budget.partition", "analysis", "continue", "continue.keys", "digest"]
    .map((name) => sectionNode(auto, name, name.split(".").reduce<unknown>(
      (table, key) => (table && typeof table === "object" ? (table as Record<string, unknown>)[key] : undefined), auto.config)));
  const readers = auto.config.readers && typeof auto.config.readers === "object"
    ? Object.entries(auto.config.readers as object).map(([name, spec]): Node => ({
        label: `reader ${name}`, icon: icon("eye"), command: openAt(auto.configFile, auto.lines[`readers.${name}`] ?? -1),
        description: Object.entries(spec as object).map(([key, value]) => `${key} = ${toml(value)}`).join(", "),
      })) : [];
  roots.push({ id: "config", label: "設定（auto/config.toml）", icon: icon("gear"),
               tooltip: "書いてある値だけを出します（書いていない key は既定値）。変えた値は次の tick から効きます。",
               command: openAt(auto.configFile),
               children: [...sections.filter((node): node is Node => Boolean(node)), ...readers] });
  const left = auto.allocation;
  if (typeof left.remaining === "number" && typeof left.allocated === "number" && left.allocated > 0) {
    roots.push({ label: `show_my_time: 残り ${num(Math.round(left.remaining))} / ${num(Math.round(left.allocated))}`,
                 description: `${Math.round((100 * left.remaining) / left.allocated)}%（${hm(left.at)}）`, icon: icon("dashboard") });
  }
  roots.push({ label: "使った core-h は ./hub auto status", icon: icon("terminal"),
               command: { command: "hubops.autoStatus", title: "./hub auto status" } });
  return roots;
}

// ---------------------------------------------------------------- marks in the Explorer

class Marks implements vscode.FileDecorationProvider {
  private readonly emitter = new vscode.EventEmitter<vscode.Uri[]>();
  readonly onDidChangeFileDecorations = this.emitter.event;
  private marks = new Map<string, vscode.FileDecoration>();

  constructor(private readonly store: Store) {
    store.changed.event(() => this.update());
  }

  private update(): void {
    const next = new Map<string, vscode.FileDecoration>();
    const on = vscode.workspace.getConfiguration("hubops").get<boolean>("explorerBadges", true);
    for (const project of on ? this.store.hub?.projects ?? [] : []) {
      if (project.state !== "active") continue;
      if (!project.auto?.active) {
        // No colour: a project auto leaves alone looks as it did, but the mark says the view has read it.
        const why = project.auto ? `止まっている（${project.auto.why}）` : "対象外";
        next.set(vscode.Uri.file(project.link).toString(), new vscode.FileDecoration("–", `hub auto: ${why}`));
        continue;
      }
      const research = project.auto.mode === "research";
      const held = heldWords(project);
      const badge = (research ? "R" : "A") + (project.working ? "●" : held ? "H" : "");
      const words = `hub auto${research ? "（研究モード）" : ""}: ${autoWords(project.auto)}`
        + (project.working ? ` — いま ${project.working}` : "") + (held ? ` — ${held}` : "");
      const color = project.working ? GREEN : held ? YELLOW : research ? PURPLE : BLUE;
      next.set(vscode.Uri.file(project.link).toString(), new vscode.FileDecoration(badge, words, new vscode.ThemeColor(color)));
    }
    for (const paper of on ? this.store.hub?.papers ?? [] : []) {
      const color = trackColor(paper.track);
      if (!color) continue;
      next.set(vscode.Uri.file(paper.link).toString(), new vscode.FileDecoration(
        paper.track[0], `区分: ${paper.track}${paper.trackNote ? `（${paper.trackNote}）` : ""}`, new vscode.ThemeColor(color)));
    }
    const touched = [...new Set([...this.marks.keys(), ...next.keys()])].map((key) => vscode.Uri.parse(key));
    this.marks = next;
    if (touched.length) this.emitter.fire(touched);
  }

  provideFileDecoration(uri: vscode.Uri): vscode.FileDecoration | undefined {
    return this.marks.get(uri.toString());
  }
}

// ---------------------------------------------------------------- activation

function statusText(hub: Hub | undefined): { text: string; tooltip: string } | undefined {
  const auto = hub?.auto;
  if (!auto) return undefined;
  const loop = auto.loop;
  const beat = loop.heartbeat;
  const waiting = auto.proposals.length + auto.questions.length;
  let text = "$(circle-slash) hub auto: 停止";
  if (loop.state === "running") {
    text = beat.state === "waiting" ? `$(watch) hub auto: 次 ${hm(beat.next_tick).slice(6)}`
      : beat.project ? `$(sync~spin) hub auto: ${beat.project}` : `$(hubot) hub auto: ${beat.state ?? "?"}`;
  }
  if (loop.control.want && loop.control.want !== "run") text += `（${loop.control.want}）`;
  if (waiting) text += ` $(bell) ${waiting}`;
  return { text, tooltip: `${loopWords(loop)}\nあなた待ち ${waiting} 件（提案 ${auto.proposals.length}、質問 ${auto.questions.length}）` };
}

export function activate(context: vscode.ExtensionContext): void {
  const store = new Store();
  const projects = vscode.window.createTreeView("hubops.projects", { treeDataProvider: new Tree(store, () => projectRoots(store)) });
  const auto = vscode.window.createTreeView("hubops.auto", { treeDataProvider: new Tree(store, () => autoRoots(store)) });
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 0);
  status.command = "hubops.auto.focus";
  store.changed.event(() => {
    vscode.commands.executeCommand("setContext", "hubops.found", Boolean(store.hub));
    vscode.commands.executeCommand("setContext", "hubops.auto", Boolean(store.hub?.auto));
    const shown = statusText(store.hub);
    if (shown) {
      [status.text, status.tooltip] = [shown.text, shown.tooltip];
      status.show();
    } else {
      status.hide();
    }
    const waiting = (store.hub?.auto?.proposals.length ?? 0) + (store.hub?.auto?.questions.length ?? 0);
    auto.badge = waiting ? { value: waiting, tooltip: `あなた待ち ${waiting} 件` } : undefined;
    projects.description = store.hub ? path.basename(store.hub.root) : undefined;
  });

  const terminal = (command: string, cwd?: string) => {
    const root = cwd ?? store.hub?.root;
    if (!root) return;
    const term = vscode.window.createTerminal({ name: "hub", cwd: root });
    term.show();
    if (command) term.sendText(command);
  };
  // The answers of the person. Each one asks first, then runs ./hub in a terminal, where the hub's own
  // words on what it did stay to be read. Only names that need no quoting reach the shell as they are.
  const plain = (text: string) => /^[A-Za-z0-9_.-]+$/.test(text);
  const quote = (text: string) => `'${text.replace(/\s+/g, " ").trim().replace(/'/g, "'\\''")}'`;
  const ask = async (message: string, detail: string, yes: string) =>
    (await vscode.window.showWarningMessage(message, { modal: true, detail }, yes)) === yes;
  const act = (commands: string[]) => {
    terminal(commands.join(" && "));
    for (const wait of [4000, 20000]) setTimeout(() => void store.refresh(false), wait).unref();
  };
  const proposalWords = (proposal: Proposal) => `${proposal.project}: ${proposal.title}\n\n${proposal.why}`;
  const register = (name: string, handler: (...args: any[]) => unknown) =>
    context.subscriptions.push(vscode.commands.registerCommand(name, handler));
  register("hubops.refresh", () => store.refresh(true));
  register("hubops.openAt", async (file: string, line = -1) => {
    const options: vscode.TextDocumentShowOptions = { preview: true };
    if (line >= 0) options.selection = new vscode.Range(line, 0, line, 0);
    try {
      await vscode.window.showTextDocument(vscode.Uri.file(file), options);
    } catch (exc) {
      vscode.window.showWarningMessage(`hubops: ${file} を開けません（${exc instanceof Error ? exc.message : exc}）`);
    }
  });
  register("hubops.openConfig", () => store.hub?.auto && vscode.commands.executeCommand("hubops.openAt", store.hub.auto.configFile));
  register("hubops.autoStatus", () => terminal("./hub auto status"));
  register("hubops.status", () => terminal("./hub status --peek"));
  register("hubops.approve", async (node?: Node) => {
    const proposal = node?.proposal;
    if (!proposal || !Number.isInteger(proposal.id)) return;
    const what = proposal.runs.length
      ? `作成済みの run ${proposal.runs.join("、")} をいま投入します（約 ${num(Math.round(proposal.coreH))} core-h）。`
      : `run はまだ無く、次の tick で agent が作って投入します（約 ${num(Math.round(proposal.coreH))} core-h の 1.2 倍まで）。`;
    if (await ask(`提案 #${proposal.id} を承認しますか？`, `${proposalWords(proposal)}\n\n${what}`, "承認する")) {
      act([`./hub auto approve ${proposal.id} --yes`]);
    }
  });
  register("hubops.reject", async (node?: Node) => {
    const proposal = node?.proposal;
    if (!proposal || !Number.isInteger(proposal.id)) return;
    const what = proposal.runs.length ? `auto が作った未投入の run（${proposal.runs.join("、")}）は削除されます。` : "";
    if (!(await ask(`提案 #${proposal.id} を却下しますか？`, `${proposalWords(proposal)}\n\n${what}`, "却下する"))) return;
    const commands = [`./hub auto reject ${proposal.id}`];
    const research = store.hub?.projects.some((item) => item.name === proposal.project && item.research);
    if (research && plain(proposal.project)) {
      // Only a research agent reads research/INBOX.md, so only there is a reason worth asking for.
      const why = await vscode.window.showInputBox({
        title: `提案 #${proposal.id} を却下する理由（空なら伝えない）`,
        prompt: `${proposal.project} の research/INBOX.md に 1 行で書かれ、次の tick の agent が読みます。`,
      });
      if (why === undefined) return; // Esc: nothing is done
      if (why.trim()) commands.push(`./hub auto tell ${proposal.project} ${quote(`提案 #${proposal.id} を却下: ${why}`)}`);
    }
    act(commands);
  });
  register("hubops.release", async (node?: Node) => {
    const question = node?.question;
    if (!question || !plain(question.project) || !plain(question.run)) return;
    if (await ask(`${question.project}/${question.run} を auto に戻しますか？`,
                  `${question.why}\n\n質問を閉じ、次の tick で auto がこの run をもう一度扱います。`, "auto に戻す")) {
      act([`./hub auto release ${question.project}/${question.run}`]);
    }
  });
  register("hubops.answer", async (node?: Node) => {
    const question = node?.question;
    if (!question || !plain(question.project) || !plain(question.run)) return;
    const answer = await vscode.window.showInputBox({
      title: `${question.project}/${question.run} の質問に答える`,
      prompt: `${question.why} — 答えは research/INBOX.md に 1 行で書かれ、run は auto に戻ります。`,
    });
    if (!answer?.trim()) return;
    act([`./hub auto tell ${question.project} ${quote(`${question.run} の質問への答え: ${answer}`)}`,
         `./hub auto release ${question.project}/${question.run}`]);
  });
  register("hubops.openLog", (node?: Node) => node?.project
    && vscode.commands.executeCommand("hubops.openAt", path.join(node.project.real, "LOG.md")));
  register("hubops.openProjectConfig", (node?: Node) => node?.project?.auto && store.hub?.auto
    && vscode.commands.executeCommand("hubops.openAt", store.hub.auto.configFile, node.project.auto.line));
  register("hubops.revealProject", (node?: Node) => node?.project
    && vscode.commands.executeCommand("revealInExplorer", vscode.Uri.file(node.project.link)));
  register("hubops.openProjectWindow", (node?: Node) => node?.project
    && vscode.commands.executeCommand("vscode.openFolder", vscode.Uri.file(node.project.real), { forceNewWindow: true }));
  register("hubops.openTerminal", (node?: Node) => node?.project && terminal("", node.project.link));

  const config = () => vscode.workspace.getConfiguration("hubops");
  let timer: NodeJS.Timeout | undefined;
  const schedule = () => {
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
      if (!vscode.window.state.focused) return; // nobody is looking; the next look after focus catches up
      const due = Date.now() - store.runsAt >= config().get<number>("runsRefreshMinutes", 5) * 60_000;
      void store.refresh(due);
    }, Math.max(10, config().get<number>("refreshSeconds", 60)) * 1000);
  };
  schedule();
  context.subscriptions.push(
    projects, auto, status, store.changed,
    vscode.window.registerFileDecorationProvider(new Marks(store)),
    new vscode.Disposable(() => timer && clearInterval(timer)),
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (event.affectsConfiguration("hubops")) {
        schedule();
        void store.refresh(false);
      }
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => void store.refresh(true)),
    // Changes made on this node show at once; the loop on another node is caught by the timer
    // (and so is the heartbeat, which is written every few seconds).
    ...["auto/{config.toml,control.json,holds.json,last_tick.json}", "auto/proposals/*.json", "AGENTS.md", ".hub/shelf.toml"].map((glob) => {
      const folder = vscode.workspace.workspaceFolders?.[0];
      if (!folder) return new vscode.Disposable(() => undefined);
      const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(folder, glob));
      let pending: NodeJS.Timeout | undefined;
      const later = () => {
        if (pending) clearTimeout(pending);
        pending = setTimeout(() => void store.refresh(false), 1500);
      };
      watcher.onDidChange(later);
      watcher.onDidCreate(later);
      watcher.onDidDelete(later);
      return watcher;
    }),
  );
  void store.refresh(true);
}

export function deactivate(): void {
  /* everything is in context.subscriptions */
}
