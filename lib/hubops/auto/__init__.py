"""hub auto: a periodic agent for the member projects.

Every ``interval_min`` the loop syncs the enabled projects (``runo sync``) and lists the runs
that completed or failed at least ``quiet_hours`` ago and that nothing records yet (the sign
``./hub status`` uses). When a project has such runs, the tick claims them and starts one agent
there (the agent of ``[roles] experiment``: by default ``codex exec`` in the project, sandboxed to the
project and ``auto/``; another kind of agent is in backends.py and roster.py). The agent analyses
them, appends its conclusions to ``LOG.md``, and submits the follow-up runs that are clearly
needed through ``hub auto submit``. That gate checks the budget, the conditions of a
continuation and duplicates before it calls ``runo submit``; what does not pass becomes a
proposal for ``./hub auto approve``. A tick without such runs starts no agent.

All state is in files under ``<hub>/auto/`` on the shared file system, so every login node sees
the same state and can pause, resume or stop the loop:

    config.toml         what to do and how much (``enable``/``disable`` edit ``[projects.*]``)
    control.json        what the person wants: run, paused or stopped (``now``: stop the agent too)
    heartbeat.json      what the loop is doing, rewritten every few seconds
    ledger.jsonl        submissions (planned, submitted, failed), hand-overs, deferrals, releases
    claims/P/RUN.json   runs that a tick or a person holds, each with an expiry
    holds.json          projects and runs auto leaves alone
    proposals/N.json    follow-ups beyond the automatic limits: open until approved, rejected or superseded
                        (by a later proposal, or because its runs went ahead without it)
    reports/YYYY-MM.md  what each tick did
    research/NAME.json  a research project's state: last plan, weekly review, INBOX hash, agent minutes,
                        people's runs and LOG entries the agent was shown
    ticks/ID/           worklist, prompt, agent events and final message of one tick
    loop.log            the loop's own output
    bin/                wrappers of [site] submit_tools (sbatch, tssrun, qsub) put first on the agent's PATH

A project with ``mode = "research"`` (and a ``[research.NAME]`` table) is one where the agent
leads the work within the person's charter: see the "research mode" section below.

The modules, from the bottom up (each imports only from those above it):

    base          auto/, time stamps, JSON files, locks, shared constants
    backends      how each kind of agent CLI is called (codex, claude, agy)
    config        auto/config.toml
    members       the member projects, their runs and manifests (runo, obso)
    ledger        core-hours, auto/ledger.jsonl, the week's budget
    claims        claims, holds, deferrals
    control       control.json and heartbeat.json
    proposals     proposals/N.json
    roster        the agents ([agents.NAME]), the roles' choice of them ([roles]), who is left out
    research      research mode: settings, term, budget, the gate's research checks
    triggers      what wakes a research agent; the files it must not change
    gate          the checks of ``hub auto submit``
    relay         the submissions the loop makes for an agent whose sandbox keeps the scheduler out (PBS)
    jobs          the wrappers of the submit tools (sbatch, tssrun, qsub) on an agent's PATH
    agents        running an agent in a writing or a reading role, the next one when it fails
    worklist      what a tick hands to one project's agent
    prompts       the agents' prompts from templates/auto_*.md
    records       commits, hub auto's records, the tick report
    roles         the review, the directions and the writer
    tick          one tick
    digest        the daily mail
    loop          the loop, its wake ticks and the mail's time
    cmd_agent     the commands for the agent in a tick (submit, propose, defer)
    cmd_research  the research-mode commands, readers, tell
    cmd_people    the commands for people (status, start, pause, approve, ...)
    main          the command line of ``./hub auto``

Run ``./hub auto help`` for the commands.
"""
