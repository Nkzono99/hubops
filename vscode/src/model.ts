// What a hub directory says about itself, read from its files. No VS Code API here, so that
// `npm test` can run it with plain Node.
//
// Everything is read-only and derived: projects/ (links and groups), the tables in AGENTS.md,
// .hub/shelf.toml, auto/config.toml and the state files hub auto writes in auto/, and in each
// member .runops/index.toml, the run manifests, LOG.md and research/PLAN.md. Numbers that hub auto
// computes from its ledger (core-h used) are left to `./hub auto status`.
import * as fs from "fs/promises";
import * as path from "path";
import { parse as parseToml } from "smol-toml";

export type Table = Record<string, unknown>;

export interface AutoSettings {
  /** The four things auto may do in the project (lib/hubops/auto/config.py project_settings). */
  analyze: boolean;
  continue: boolean;
  derive: boolean;
  branch: boolean;
  total?: number;
  mode: string; // "" or "research"
  /** False for a table with enabled = false, and for a project set aside (auto skips it). */
  active: boolean;
  why: string; // why it is not active, "" otherwise
  line: number; // 0-based line of [projects.NAME] in auto/config.toml, -1 if not found
}

export interface Research {
  table: Table; // [research.NAME] as written
  line: number;
  state: Table; // auto/research/NAME.json
}

export interface Hold {
  key: string; // PROJECT or PROJECT/RUN
  project: string;
  run: string;
  submitsOnly: boolean;
  why: string;
  at: string;
}

export interface Proposal {
  id: number;
  status: string;
  project: string;
  kind: string;
  title: string;
  why: string;
  coreH: number;
  runs: string[]; // the created runs that approving submits; none: the next tick makes them
  file: string;
}

export interface Question {
  project: string;
  run: string;
  why: string;
  tick: string;
}

export interface Claim {
  project: string;
  run: string;
  holder: string;
  why: string;
  until: string;
}

export interface Project {
  name: string;
  group: string; // "" at the top of projects/
  link: string; // path in the hub
  real: string; // where it really is
  tool: "runo" | "obso";
  simulator: string;
  desc: string;
  state: "active" | "deferred" | "archived";
  shelf?: { since?: string; until?: string; why?: string };
  auto?: AutoSettings;
  research?: Research;
  holds: Hold[];
  proposals: Proposal[];
  questions: Question[];
  claims: Claim[];
  /** hub auto is in this project right now ("agent", "sync", ...), "" otherwise. */
  working: string;
}

export interface Paper {
  name: string;
  link: string;
  source: string;
  desc: string; // the row of the table, without its leading "区分: …。"
  /** "投稿" or "進捗": [paper] track of the paper's paper.toml, else what the row of the table says; "" for none. */
  track: string;
  trackNote: string; // what the row adds to the track in brackets
}

export interface Loop {
  /** "running" (fresh heartbeat), "silent" (stopped or hung; only a flock on the node can tell), "none". */
  state: "running" | "silent" | "none";
  heartbeat: Table;
  ageSeconds: number;
  control: Table;
  currentTick: Table;
  lastTick: Table;
}

export interface Auto {
  dir: string;
  configFile: string;
  configError: string;
  config: Table;
  /** 0-based line of each table header in config.toml, by its name ("auto", "projects.x"). */
  lines: Record<string, number>;
  loop: Loop;
  holds: Hold[];
  proposals: Proposal[];
  questions: Question[];
  claims: Claim[];
  allocation: Table;
  /** Tables in config.toml for names that are no member of the hub. */
  unknownProjects: string[];
}

export interface Hub {
  root: string;
  projects: Project[];
  papers: Paper[];
  auto?: Auto;
}

export interface RunInfo {
  id: string;
  label: string;
  status: string;
  manifest: string;
  jobId: string;
  partition: string;
  cores: number;
  walltime: string;
  submittedAt: string;
  createdBy: string;
}

export interface RunSummary {
  counts: Record<string, number>; // by status, over the runs looked at
  looked: number;
  total: number;
  active: RunInfo[];
  latest?: RunInfo;
}

export interface Heading {
  text: string;
  line: number; // 0-based
}

export interface Detail {
  log: Heading[]; // the latest entries of LOG.md, newest first
  logFile: string;
  questions: Heading[]; // the lines under "問いの状態" of research/PLAN.md
  planFile: string;
  planTitle: string;
  inboxOpen: number;
  files: { label: string; file: string }[];
}

/** A heartbeat older than this means the loop is gone or hung (STALE in lib/hubops/auto/base.py). */
export const STALE_SECONDS = 120;
const ACTIVE = new Set(["submitted", "running"]);
/** [paper] track of paperops, in the words the hub's table uses. */
const TRACKS: Record<string, string> = { submission: "投稿", progress: "進捗" };
const MARKERS: [string, "runo" | "obso"][] = [["runops.toml", "runo"], ["obsops.toml", "obso"]];

async function readText(file: string): Promise<string | undefined> {
  try {
    return await fs.readFile(file, "utf8");
  } catch {
    return undefined;
  }
}

async function readJson(file: string): Promise<Table> {
  const text = await readText(file);
  if (text === undefined) return {};
  try {
    const data = JSON.parse(text);
    return data && typeof data === "object" && !Array.isArray(data) ? data : {};
  } catch {
    return {}; // caught in the middle of a write; the next look reads it whole
  }
}

async function isDir(p: string): Promise<boolean> {
  try {
    return (await fs.stat(p)).isDirectory();
  } catch {
    return false;
  }
}

async function isFile(p: string): Promise<boolean> {
  try {
    return (await fs.stat(p)).isFile();
  } catch {
    return false;
  }
}

async function names(dir: string): Promise<string[]> {
  try {
    return (await fs.readdir(dir)).filter((n) => !n.startsWith(".")).sort();
  } catch {
    return [];
  }
}

function asTable(value: unknown): Table {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Table) : {};
}

function str(value: unknown): string {
  return value === undefined || value === null ? "" : String(value);
}

/** A hub directory has .hub/ and projects/ (what `hubops init` makes). */
export async function isHub(dir: string): Promise<boolean> {
  return (await isDir(path.join(dir, ".hub"))) && (await isDir(path.join(dir, "projects")));
}

async function memberTool(dir: string): Promise<"runo" | "obso" | undefined> {
  for (const [marker, tool] of MARKERS) {
    if (await isFile(path.join(dir, marker))) return tool;
  }
  return undefined;
}

/** The rows of the project and paper tables in AGENTS.md, by "projects/NAME" and "papers/NAME". */
export function tableRows(text: string): Map<string, { second: string; desc: string }> {
  const rows = new Map<string, { second: string; desc: string }>();
  for (const line of text.split("\n")) {
    const match = /^\|\s*`((projects|papers)\/[^`]*?)\/?`\s*\|/.exec(line);
    if (!match) continue;
    const cells = line.split("|").slice(1, -1);
    if (cells.length < 3) continue;
    const name = match[1].split("/").pop() as string;
    rows.set(`${match[2]}/${name}`, { second: cells[1].trim(), desc: cells.slice(2).join("|").trim() });
  }
  return rows;
}

/** The 0-based line of every table header ("[auto]", "[projects.x]") in a TOML text. */
export function headerLines(text: string): Record<string, number> {
  const found: Record<string, number> = {};
  text.split("\n").forEach((line, index) => {
    const match = /^\s*\[([^\[\]]+)\]\s*(#.*)?$/.exec(line);
    if (match && !(match[1].trim() in found)) found[match[1].trim()] = index;
  });
  return found;
}

function autoSettings(table: Table, shelved: boolean, line: number): AutoSettings {
  const flag = (key: string, fallback: boolean) => (key in table ? Boolean(table[key]) : fallback);
  const cont = flag("continue", false);
  const derive = flag("derive", false);
  const off = table.enabled === false;
  return {
    analyze: flag("analyze", true),
    continue: cont,
    derive,
    branch: flag("branch", cont || derive),
    total: typeof table.total === "number" ? table.total : undefined,
    mode: str(table.mode) === "safety-net" ? "" : str(table.mode),
    active: !off && !shelved,
    why: off ? "enabled = false" : shelved ? "後回し・archive 中。./hub restore で戻る" : "",
    line,
  };
}

async function walkMembers(hub: string, dir: string, group: string, out: Project[]): Promise<void> {
  for (const name of await names(dir)) {
    const link = path.join(dir, name);
    const tool = await memberTool(link);
    if (tool) {
      out.push(await member(link, name, group, tool, "active"));
      continue;
    }
    let real = false;
    try {
      real = (await fs.lstat(link)).isDirectory(); // a group; a link that is no member is left alone
    } catch {
      /* gone */
    }
    if (real) await walkMembers(hub, link, group ? `${group}/${name}` : name, out);
  }
}

async function member(link: string, name: string, group: string, tool: "runo" | "obso",
                      state: Project["state"]): Promise<Project> {
  let real = link;
  try {
    real = await fs.realpath(link);
  } catch {
    /* a link whose target is gone */
  }
  return { name, group, link, real, tool, simulator: "", desc: "", state, holds: [], proposals: [],
           questions: [], claims: [], working: "" };
}

async function loadAuto(hub: string): Promise<Auto | undefined> {
  const dir = path.join(hub, "auto");
  const configFile = path.join(dir, "config.toml");
  const text = await readText(configFile);
  if (text === undefined) return undefined;
  let config: Table = {};
  let configError = "";
  try {
    config = parseToml(text) as Table;
  } catch (exc) {
    configError = exc instanceof Error ? exc.message.split("\n")[0] : String(exc);
  }
  const [heartbeat, control, currentTick, lastTick, holdData, allocation] = await Promise.all(
    ["heartbeat.json", "control.json", "current_tick.json", "last_tick.json", "holds.json", "allocation.json"]
      .map((name) => readJson(path.join(dir, name))));
  const at = Date.parse(str(heartbeat.at));
  const ageSeconds = Number.isNaN(at) ? Infinity : (Date.now() - at) / 1000;
  const loop: Loop = {
    state: Number.isNaN(at) ? "none" : ageSeconds <= STALE_SECONDS ? "running" : "silent",
    heartbeat, ageSeconds, control, currentTick, lastTick,
  };
  const holds: Hold[] = Object.entries(holdData).map(([key, value]) => {
    const item = asTable(value);
    const [project, run = ""] = key.split("/");
    return { key, project, run, submitsOnly: item.scope === "submits", why: str(item.why), at: str(item.at) };
  });
  const proposals: Proposal[] = [];
  for (const name of await names(path.join(dir, "proposals"))) {
    if (!name.endsWith(".json")) continue;
    const file = path.join(dir, "proposals", name);
    const data = await readJson(file);
    if (data.status !== "open" && data.status !== "accepted") continue;
    proposals.push({ id: Number(data.id), status: str(data.status), project: str(data.project), kind: str(data.kind),
                     title: str(data.title), why: str(data.why), coreH: Number(data.core_h) || 0,
                     runs: Array.isArray(data.runs) ? data.runs.map(str) : [], file });
  }
  const claims: Claim[] = [];
  for (const project of await names(path.join(dir, "claims"))) {
    for (const name of await names(path.join(dir, "claims", project))) {
      if (!name.endsWith(".json")) continue;
      const data = await readJson(path.join(dir, "claims", project, name));
      const until = Date.parse(str(data.until));
      if (Number.isNaN(until) || until < Date.now()) continue; // ended; ./hub auto removes the file
      claims.push({ project, run: name.slice(0, -5), holder: str(data.holder), why: str(data.why), until: str(data.until) });
    }
  }
  return { dir, configFile, configError, config, lines: headerLines(text), loop, holds, proposals,
           questions: await openQuestions(path.join(dir, "ledger.jsonl")), claims, allocation, unknownProjects: [] };
}

const ledgerCache = new Map<string, { stamp: string; questions: Question[] }>();

/** Runs an agent left to the person and nobody released since (deferred() in lib/hubops/auto/claims.py). */
async function openQuestions(file: string): Promise<Question[]> {
  let stamp: string;
  try {
    const stat = await fs.stat(file);
    stamp = `${stat.size}:${stat.mtimeMs}`;
  } catch {
    return [];
  }
  const cached = ledgerCache.get(file);
  if (cached && cached.stamp === stamp) return cached.questions;
  const waiting = new Map<string, Map<string, Question>>();
  for (const line of ((await readText(file)) ?? "").split("\n")) {
    if (!line.includes('"defer"') && !line.includes('"release"')) continue;
    let event: Table;
    try {
      event = JSON.parse(line);
    } catch {
      continue;
    }
    const project = str(event.project);
    const runs = waiting.get(project) ?? new Map<string, Question>();
    waiting.set(project, runs);
    if (event.event === "defer") {
      runs.set(str(event.run), { project, run: str(event.run), why: str(event.why), tick: str(event.tick) });
    } else if (event.event === "release") {
      if (event.run) runs.delete(str(event.run));
      else runs.clear();
    }
  }
  const questions = [...waiting.values()].flatMap((runs) => [...runs.values()]);
  ledgerCache.set(file, { stamp, questions });
  return questions;
}

/** Everything the views show except the runs and records inside each project. */
export async function loadHub(root: string): Promise<Hub> {
  const projects: Project[] = [];
  await walkMembers(root, path.join(root, "projects"), "", projects);
  const shelfText = await readText(path.join(root, ".hub", "shelf.toml"));
  let shelf: Table = {};
  try {
    shelf = shelfText ? (parseToml(shelfText) as Table) : {};
  } catch {
    /* unreadable notes read as none, as in lib/hubops/projects.py */
  }
  for (const [top, state] of [["deferred", "deferred"], ["archive", "archived"]] as const) {
    for (const name of await names(path.join(root, top, "projects"))) {
      const link = path.join(root, top, "projects", name);
      const item = await member(link, name, "", (await memberTool(link)) ?? "runo", state);
      const notes = asTable(shelf[`projects/${name}`]);
      item.shelf = { since: str(notes.since), until: str(notes.until), why: str(notes.why) };
      item.group = str(notes.group);
      const row = tableRows(str(notes.row)).get(`projects/${name}`);
      if (row) [item.simulator, item.desc] = [row.second, row.desc];
      projects.push(item);
    }
  }
  const rows = tableRows((await readText(path.join(root, "AGENTS.md"))) ?? "");
  for (const item of projects) {
    const row = rows.get(`projects/${item.name}`);
    if (row) [item.simulator, item.desc] = [row.second, row.desc];
    if (!item.simulator && item.tool === "obso") item.simulator = "obsops";
  }
  const papers: Paper[] = [];
  for (const name of await names(path.join(root, "papers"))) {
    const link = path.join(root, "papers", name);
    if (!(await isDir(link))) continue;
    const row = rows.get(`papers/${name}`);
    const lead = /^区分[:：]\s*([^。（(]*)(?:[（(]([^）)]*)[）)])?。\s*/.exec(row?.desc ?? "");
    let track = lead ? lead[1].trim() : "";
    try {
      const paper = asTable((parseToml((await readText(path.join(link, "paper.toml"))) ?? "") as Table).paper);
      track = TRACKS[str(paper.track)] ?? track;
    } catch {
      /* a paper.toml that does not parse: the table decides */
    }
    papers.push({ name, link, source: row?.second ?? "", desc: (row?.desc ?? "").slice(lead ? lead[0].length : 0),
                  track, trackNote: lead?.[2] ?? "" });
  }
  const auto = await loadAuto(root);
  if (auto) {
    const tables = asTable(auto.config.projects);
    const research = asTable(auto.config.research);
    const byName = new Map(projects.map((item) => [item.name, item]));
    auto.unknownProjects = Object.keys(tables).filter((name) => !byName.has(name)).sort();
    const beat = auto.loop.heartbeat;
    for (const item of projects) {
      const table = tables[item.name];
      if (table && typeof table === "object") {
        item.auto = autoSettings(asTable(table), item.state !== "active", auto.lines[`projects.${item.name}`] ?? -1);
        if (item.auto.mode === "research") {
          item.research = { table: asTable(research[item.name]), line: auto.lines[`research.${item.name}`] ?? -1,
                            state: await readJson(path.join(auto.dir, "research", `${item.name}.json`)) };
        }
      }
      item.holds = auto.holds.filter((hold) => hold.project === item.name);
      item.proposals = auto.proposals.filter((proposal) => proposal.project === item.name);
      item.questions = auto.questions.filter((question) => question.project === item.name);
      item.claims = auto.claims.filter((claim) => claim.project === item.name);
      if (auto.loop.state === "running" && beat.project === item.name && beat.state !== "waiting") {
        item.working = str(beat.state);
      }
    }
  }
  return { root, projects, papers, auto };
}

// ---------------------------------------------------------------- inside a project

interface CachedRun { mtime: number; info: RunInfo }
const runCache = new Map<string, CachedRun>();
/** How many of a project's newest runs are looked at for their status. */
export const RUN_LIMIT = 300;

async function inBatches<T>(items: T[], size: number, work: (item: T) => Promise<void>): Promise<void> {
  for (let start = 0; start < items.length; start += size) {
    await Promise.all(items.slice(start, start + size).map(work));
  }
}

/** The runs of a runops project: .runops/index.toml and each run's manifest.toml (reread only when it changed). */
export async function loadRuns(project: Project): Promise<RunSummary | undefined> {
  if (project.tool !== "runo") return undefined;
  const text = await readText(path.join(project.real, ".runops", "index.toml"));
  if (text === undefined) return undefined;
  let index: Table;
  try {
    index = asTable((parseToml(text) as Table).runs);
  } catch {
    return undefined;
  }
  const ids = Object.keys(index).sort();
  const looked = ids.slice(-RUN_LIMIT);
  const infos: RunInfo[] = [];
  await inBatches(looked, 24, async (id) => {
    const file = path.join(project.real, str(index[id]), "manifest.toml");
    let mtime: number;
    try {
      mtime = (await fs.stat(file)).mtimeMs;
    } catch {
      return;
    }
    const cached = runCache.get(file);
    if (cached && cached.mtime === mtime) {
      infos.push(cached.info);
      return;
    }
    let data: Table;
    try {
      data = parseToml((await readText(file)) ?? "") as Table;
    } catch {
      return; // caught in the middle of a write
    }
    const run = asTable(data.run);
    const job = asTable(data.job);
    const info: RunInfo = {
      id, label: str(run.label), status: str(run.status), manifest: file, jobId: str(job.job_id),
      partition: str(job.partition), cores: (Number(job.processes) || 1) * (Number(job.threads) || 1),
      walltime: str(job.walltime), submittedAt: str(job.submitted_at), createdBy: str(asTable(data.origin).created_by),
    };
    runCache.set(file, { mtime, info });
    infos.push(info);
  });
  infos.sort((a, b) => a.id.localeCompare(b.id));
  const counts: Record<string, number> = {};
  for (const info of infos) counts[info.status] = (counts[info.status] ?? 0) + 1;
  return { counts, looked: infos.length, total: ids.length, active: infos.filter((info) => ACTIVE.has(info.status)),
           latest: infos[infos.length - 1] };
}

/** The headings of a Markdown text that match *pattern*, with their lines. */
function headings(text: string, pattern: RegExp): Heading[] {
  const found: Heading[] = [];
  text.split("\n").forEach((line, index) => {
    const match = pattern.exec(line);
    if (match) found.push({ text: match[1].trim(), line: index });
  });
  return found;
}

/** The bold lead of each bullet in the first section of research/PLAN.md whose heading has "問い". */
export function planQuestions(text: string): Heading[] {
  const lines = text.split("\n");
  const start = lines.findIndex((line) => /^##\s.*問い/.test(line));
  if (start < 0) return [];
  const found: Heading[] = [];
  for (let index = start + 1; index < lines.length && !/^##\s/.test(lines[index]); index++) {
    const match = /^- \*\*(.+?)\*\*/.exec(lines[index]);
    if (match) found.push({ text: match[1].replace(/　/g, " ").trim(), line: index });
  }
  return found;
}

/** The records of one project: the latest LOG entries, and for research mode the plan and the inbox. */
export async function loadDetail(project: Project, logEntries = 3): Promise<Detail> {
  const logFile = path.join(project.real, "LOG.md");
  const planFile = path.join(project.real, "research", "PLAN.md");
  const detail: Detail = { log: [], logFile, questions: [], planFile, planTitle: "", inboxOpen: 0, files: [] };
  const log = await readText(logFile);
  if (log !== undefined) detail.log = headings(log, /^## (.+)$/).slice(-logEntries).reverse();
  const charter = str(project.research?.table.charter) || "research/CHARTER.md";
  const plan = await readText(planFile);
  if (plan !== undefined) {
    detail.planTitle = headings(plan, /^# (.+)$/)[0]?.text ?? "";
    detail.questions = planQuestions(plan);
  }
  const inbox = await readText(path.join(project.real, "research", "INBOX.md"));
  if (inbox !== undefined) {
    detail.inboxOpen = inbox.split("\n").filter((line) => line.startsWith("- ") && !line.includes("→ 済")).length;
  }
  for (const [label, rel] of [["CHARTER", charter], ["PLAN", "research/PLAN.md"], ["INBOX", "research/INBOX.md"],
                              ["AGENTS.md", "AGENTS.md"]]) {
    const file = path.join(project.real, rel);
    if (await isFile(file)) detail.files.push({ label, file });
  }
  return detail;
}

// ---------------------------------------------------------------- words

/** "12-05 00:48" of an ISO time, "-" for none. */
export function hm(stamp: unknown): string {
  const match = /^\d{4}-(\d{2}-\d{2})T(\d{2}:\d{2})/.exec(str(stamp));
  return match ? `${match[1]} ${match[2]}` : "-";
}

export function ago(seconds: number): string {
  if (!Number.isFinite(seconds)) return "?";
  for (const [unit, size] of [["d", 86400], ["h", 3600], ["m", 60]] as const) {
    if (seconds >= size) return `${Math.floor(seconds / size)}${unit}`;
  }
  return `${Math.max(0, Math.floor(seconds))}s`;
}

/** "analyze · continue · derive · branch", or "sync only". */
export function autoWords(settings: AutoSettings): string {
  const on = (["analyze", "continue", "derive", "branch"] as const).filter((key) => settings[key]);
  return on.length ? on.join(" · ") : "sync only";
}

/** One line on the loop, as `./hub auto status` words it. */
export function loopWords(loop: Loop): string {
  const beat = loop.heartbeat;
  if (loop.state === "none") return "ループは未起動";
  if (loop.state === "silent") {
    return `ループは停止中か応答なし（最後の heartbeat は ${ago(loop.ageSeconds)} 前、${str(beat.host) || "?"}）`;
  }
  const state = str(beat.state) || "?";
  if (state === "waiting") return `実行中（${str(beat.host)}）: 待機、次の tick ${hm(beat.next_tick)}`;
  if (beat.project) return `実行中（${str(beat.host)}）: ${state} — ${str(beat.project)}`;
  return `実行中（${str(beat.host)}）: ${state}`;
}

export function toml(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(toml).join(", ")}]`;
  if (value && typeof value === "object") return `{ ${Object.keys(value).length} keys }`;
  return typeof value === "string" ? JSON.stringify(value) : String(value);
}
