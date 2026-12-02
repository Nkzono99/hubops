## runops hub

This obsops project (satellite data analysis) is also reachable from the hub at `{hub}`
(`./hub list`, `./hub status`, `./hub board` there give the cross-project view). Work here as usual,
with `obso` and the rules above.

- Several agents can work here at once when each owns its own topics under `analysis/` and
  the runs it starts. Add to `LOG.md` with `cat >> LOG.md <<'EOF'`; appends from different
  agents do not overwrite each other.
- When this project is a git repository, commit the files you changed once a piece of work
  is done, staging them by path (no need to ask), and leave other agents' work in progress
  out. Of `results/`, only `manifest.toml` and `out/results.json` go into git (the obsops
  block of `.gitignore` keeps the rest out). Push only when the user asks.
- Decide reversible things yourself and report them: the analysis method and figures,
  conclusions in `LOG.md` and the topic READMEs, the wording of board rows and reports, and
  any choice you can recommend. Go with your recommendation, list what you decided at the
  end of the report, and write the reason and the options not taken in `LOG.md`. Ask about
  long Slurm jobs that need confirmation, rebuilding data products other runs depend on,
  push, release, deletion, changes to the claims of a submission-track paper, and results
  that no agreed branch covers.
- A run follows the track of the paper it answers. The tracks are in the paper table of the
  hub's `AGENTS.md`; name the paper in the run's `--why`. Conclusions for a submission-track
  paper come from `--scope full` runs whose inputs `obso stale` does not flag.
- The hub board reads the `<!-- board -->` block of `analysis/README.md`. Name the runs of a
  row by run id (or `results/<topic>/` in backticks) in `対象 run`, so the board can tell when
  newer runs finished after the answer was confirmed.
