## runops hub

This project is also reachable from the hub at `{hub}` (`./hub list` and `./hub status` there
give the cross-project view). Work here as usual. The hub's rules are in `{hub}/AGENTS.md`;
a session started in the hub has them already, and the lines below are what a session started
here needs. Read the section named in a line when that line applies.

- Other agents may be working here: own your runs, cases and `notes/<topic>.md`, and add to
  `LOG.md` with `cat >> LOG.md <<'EOF'`. Commit the files you changed without asking once a
  piece of work is done; push only when the user asks.
- Decide what can be undone and report it. Ask before simulation submits that need
  confirmation, push, release, deletion, changes to the claims of a submission-track paper,
  results that no agreed branch covers, and a requested value that disagrees with the input
  (作業の進め方: 戻せる判断, 事前に決めた分岐).
- Name the paper a run answers in its `why`. That paper's track decides which checks the run
  needs (作業の進め方: 論文の区分; the tracks are in the paper table under 論文).
