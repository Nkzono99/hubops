// A stand-in for the `vscode` module, enough to activate the extension under plain Node and walk
// its trees. test/smoke.test.cjs puts it in the module cache before loading out/extension.js.
const path = require("path");

class EventEmitter {
  constructor() {
    this.handlers = [];
    this.event = (handler) => {
      this.handlers.push(handler);
      return { dispose() {} };
    };
  }
  fire(value) {
    for (const handler of this.handlers) handler(value);
  }
  dispose() {}
}

class Uri {
  constructor(fsPath) {
    this.fsPath = fsPath;
    this.scheme = "file";
  }
  static file(fsPath) {
    return new Uri(fsPath);
  }
  static parse(text) {
    return new Uri(text.replace(/^file:\/\//, ""));
  }
  toString() {
    return `file://${this.fsPath}`;
  }
}

const state = {
  folders: [], settings: {}, trees: {}, decorations: [], status: [], commands: {}, contexts: {}, opened: [], terminals: [], asked: [], answers: [],
};
const disposable = { dispose() {} };

module.exports = {
  __state: state,
  EventEmitter,
  Uri,
  Disposable: class {
    constructor(fn) {
      this.dispose = fn;
    }
  },
  ThemeIcon: class {
    constructor(id, color) {
      this.id = id;
      this.color = color;
    }
  },
  ThemeColor: class {
    constructor(id) {
      this.id = id;
    }
  },
  MarkdownString: class {
    constructor(value = "") {
      this.value = value;
    }
    appendMarkdown(text) {
      this.value += text;
      return this;
    }
  },
  TreeItem: class {
    constructor(label, collapsibleState) {
      this.label = label;
      this.collapsibleState = collapsibleState;
    }
  },
  TreeItemCollapsibleState: { None: 0, Collapsed: 1, Expanded: 2 },
  FileDecoration: class {
    constructor(badge, tooltip, color) {
      Object.assign(this, { badge, tooltip, color });
    }
  },
  Range: class {
    constructor(...args) {
      this.args = args;
    }
  },
  RelativePattern: class {
    constructor(base, pattern) {
      Object.assign(this, { base, pattern });
    }
  },
  StatusBarAlignment: { Left: 1, Right: 2 },
  window: {
    state: { focused: true },
    createTreeView(id, options) {
      state.trees[id] = { provider: options.treeDataProvider, dispose() {} };
      return state.trees[id];
    },
    createStatusBarItem() {
      const item = { show() { item.visible = true; }, hide() { item.visible = false; }, dispose() {} };
      state.status.push(item);
      return item;
    },
    registerFileDecorationProvider(provider) {
      state.decorations.push(provider);
      return disposable;
    },
    createTerminal(options) {
      const term = { options, sent: [], show() {}, sendText(text) { term.sent.push(text); } };
      state.terminals.push(term);
      return term;
    },
    async showTextDocument(uri, options) {
      state.opened.push({ file: uri.fsPath, options });
    },
    // Answers queued by a test: state.answers.push("承認する") is the button the person presses next.
    async showWarningMessage(message, options, ...items) {
      state.asked.push({ message, detail: options?.detail, items });
      return state.answers.shift();
    },
    async showInputBox(options) {
      state.asked.push({ message: options.title, detail: options.prompt, items: [] });
      return state.answers.shift();
    },
  },
  workspace: {
    get workspaceFolders() {
      return state.folders.map((dir) => ({ uri: Uri.file(dir), name: path.basename(dir) }));
    },
    getConfiguration() {
      return { get: (key, fallback) => (key in state.settings ? state.settings[key] : fallback) };
    },
    onDidChangeConfiguration: () => disposable,
    onDidChangeWorkspaceFolders: () => disposable,
    createFileSystemWatcher: () => ({ onDidChange() {}, onDidCreate() {}, onDidDelete() {}, dispose() {} }),
  },
  commands: {
    registerCommand(name, handler) {
      state.commands[name] = handler;
      return disposable;
    },
    async executeCommand(name, ...args) {
      if (name === "setContext") {
        state.contexts[args[0]] = args[1];
        return undefined;
      }
      return state.commands[name] ? state.commands[name](...args) : undefined;
    },
  },
};
