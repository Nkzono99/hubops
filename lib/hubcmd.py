#!/usr/bin/env python3
"""Run one hubops command: ``hubcmd.py MODULE [ARGS...]`` runs ``hubops.MODULE`` as ``__main__``.

``./hub`` calls it with the hub's Python (3.11 or later). Python puts this file's directory, ``lib/``,
first on ``sys.path``, so ``hubops`` is the package beside it (``.hub/runtime/lib/hubops`` in a hub)
and nothing is added to the environment that the commands' child processes (runo, the agents) inherit.
"""
import runpy
import sys

if __name__ == "__main__":
    if len(sys.argv) < 2 or not sys.argv[1].replace("_", "").isalnum():
        print("usage: hubcmd.py MODULE [ARGS...]", file=sys.stderr)
        sys.exit(2)
    module = sys.argv.pop(1)
    runpy.run_module(f"hubops.{module}", run_name="__main__", alter_sys=True)
