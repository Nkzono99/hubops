## runops hub

This obsops project (satellite data analysis) is also reachable from the hub at `{hub}`
(`./hub list`, `./hub status` and `./hub board` there give the cross-project view). Work here
as usual, with `obso` and the rules above. The hub's rules are in `{hub}/AGENTS.md`; a session
started in the hub has them already, and the lines below are what a session started here needs.
Read the section named in a line when that line applies.

- Other agents may be working here: own your topics under `analysis/` and the runs you start,
  and add to `LOG.md` with `cat >> LOG.md <<'EOF'`. Commit the files you changed without asking
  once a piece of work is done; push only when the user asks. Of `results/`, only
  `manifest.toml` and `out/results.json` go into git.
- Decide what can be undone and report it. Ask before long Slurm jobs that need confirmation,
  rebuilding data products other runs depend on, push, release, deletion, changes to the claims
  of a submission-track paper, and results that no agreed branch covers (作業の進め方: 戻せる判断).
- Name the paper a run answers in its `--why`. Conclusions for a submission-track paper come
  from `--scope full` runs whose inputs `obso stale` does not flag (the tracks are in the paper
  table under 論文).
- The hub board reads the `<!-- board -->` block of `analysis/README.md`. Name the runs of a
  row by run id (or `results/<topic>/` in backticks) in `対象 run`, so the board can tell when
  newer runs finished after the answer was confirmed.
