"""Where hubops runs: the hub directory it works on, and the hubops tree it runs from.

The hub is the directory ``./hub`` exports as ``RUNOPS_HUB_DIR`` (run by hand, the current directory).
It is read the first time a command asks for it, not when a module is imported, so one process (the
tests) can work on more than one hub through ``use_hub``.

``CODE`` is the hubops tree that holds ``hub``, ``lib/``, ``templates/`` and ``skills/``: ``.hub/runtime/``
in a hub, or a clone of the repository. A command that starts another hubops process (the loop of hub
auto, the agents' sbatch wrappers) builds its command line with ``command``.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parents[2]   # lib/hubops/hubdir.py -> the tree
TEMPLATES = CODE / "templates"
LAUNCHER = CODE / "lib" / "hubcmd.py"

_root: Path | None = None


def hub_root() -> Path:
    """The hub directory: ``RUNOPS_HUB_DIR``, else the current directory (read once, then kept)."""
    global _root
    if _root is None:
        _root = Path(os.environ.get("RUNOPS_HUB_DIR") or Path.cwd()).resolve()
    return _root


def use_hub(path: Path | str) -> Path:
    """Work on PATH from now on (the tests make a hub for each case)."""
    global _root
    _root = Path(path).resolve()
    return _root


def command(module: str, *args: str) -> list[str]:
    """The command line that runs ``hubops.MODULE`` with ARGS in a new process of this interpreter."""
    return [sys.executable, str(LAUNCHER), module, *args]
