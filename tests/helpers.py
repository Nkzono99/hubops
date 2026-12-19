"""Load a hubops module bound to a temporary hub directory."""
from __future__ import annotations

import importlib
import os
import pkgutil
import sys
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parent.parent


sys.path.insert(0, str(REPO / "lib"))

from hubops import hubdir  # noqa: E402


class AutoModules:
    """hub auto's modules (``hubops.auto.*``) as one namespace, as the tests knew hub auto when it was one file.

    Reading a name finds it in the module that has it. Setting a name sets it in every module that has it,
    so a test that replaces ``list_runs`` or ``now`` reaches every module that calls it; deleting it (as
    ``unittest.mock.patch.object`` does when it ends) puts the originals back.
    """

    def __init__(self, modules: list[ModuleType]) -> None:
        object.__setattr__(self, "_modules", modules)
        object.__setattr__(self, "_saved", {})

    def __getattr__(self, name: str):
        for module in self._modules:
            if name in vars(module):
                return vars(module)[name]
        raise AttributeError(name)

    def __setattr__(self, name: str, value) -> None:
        holders = [m for m in self._modules if name in vars(m)]
        if not holders:
            raise AttributeError(f"no hub auto module has {name}")
        self._saved.setdefault(name, {m.__name__: vars(m)[name] for m in holders})
        for module in holders:
            setattr(module, name, value)

    def __delattr__(self, name: str) -> None:
        saved = self._saved.pop(name, None)
        if saved is None:
            raise AttributeError(name)
        for module in self._modules:
            if module.__name__ in saved:
                setattr(module, name, saved[module.__name__])


def fresh(names: list[str]) -> list[ModuleType]:
    """Import NAMES again, so that what one test replaced in them does not reach the next."""
    for name in list(sys.modules):
        if name in names or any(name.startswith(n + ".") for n in names):
            del sys.modules[name]
    return [importlib.import_module(name) for name in names]


def load(name: str, hub: Path):
    """``hubops.NAME`` imported afresh and working on HUB; for ``auto``, all of hub auto's modules as one."""
    os.environ["RUNOPS_HUB_DIR"] = str(hub)
    hubdir.use_hub(hub)
    if name != "auto":
        return fresh([f"hubops.{name}"])[0]
    package = fresh(["hubops.auto"])[0]
    names = [f"hubops.auto.{m.name}" for m in pkgutil.iter_modules(package.__path__) if m.name != "__main__"]
    modules = [importlib.import_module(n) for n in names]
    return AutoModules(modules + [importlib.import_module("hubops.sections")])


def kudpc_site(auto) -> None:
    """auto/config.toml as the tests know it: the KUDPC profile's [site] and the partitions these tests use
    (gr20001a with a floor, hpa, gr10451a for analysis jobs), which the template leaves to the hub."""
    import re
    from hubops import site
    path = auto.ensure_config()
    text = site.apply_profile(path.read_text(encoding="utf-8"), "kudpc")
    for pattern, value in ((r"^floor_partitions = \[\][^\n]*$", 'floor_partitions = ["gr20001a"]'),
                           (r"^\[budget\.partition\][^\n]*\n(?:#[^\n]*\n)*",
                            "[budget.partition]\ngr20001a = 20000\nhpa = 30000\ngr10451a = 30000\n"),
                           (r"^partitions = \[\][^\n]*$", 'partitions = ["gr10451a"]')):
        text, count = re.subn(pattern, value, text, count=1, flags=re.M)
        assert count == 1, f"the template has no {pattern}"
    path.write_text(text, encoding="utf-8")


def grand_site(auto, groups: tuple[str, ...] = ("g1",)) -> None:
    """auto/config.toml as kudpc_site left it, with the GRAND profile's [site] in place of KUDPC's: PBS, qsub, 32 cores
    a socket, the loop making the agents' submissions; GROUPS for -W group_list, and the queues sc and lc in place
    of the KUDPC partitions (sc also for analysis jobs)."""
    import re
    from hubops import site
    path = auto.ensure_config()
    text = site.apply_profile(path.read_text(encoding="utf-8"), "grand")
    for pattern, value in ((r"^groups = \[\][^\n]*$", "groups = [" + ", ".join(f'"{g}"' for g in groups) + "]"),
                           (r'^floor_partitions = \["gr20001a"\]$', "floor_partitions = []"),
                           (r"^\[budget\.partition\]\n(?:\w+ = \d+\n)+", "[budget.partition]\nsc = 20000\nlc = 30000\n"),
                           (r'^partitions = \["gr10451a"\]$', 'partitions = ["sc"]')):
        text, count = re.subn(pattern, value, text, count=1, flags=re.M)
        assert count == 1, f"the config has no {pattern}"
    path.write_text(text, encoding="utf-8")


def member(hub: Path, name: str, marker: str = "runops.toml") -> Path:
    """A member project: a real directory beside the hub, linked into it.

    *marker* ``obsops.toml`` makes it an obsops project instead of a runops one.
    """
    project = hub.parent / f"project_{name}"
    project.mkdir()
    (project / marker).write_text("[project]\n", encoding="utf-8")
    (hub / "projects").mkdir(exist_ok=True)
    (hub / "projects" / name).symlink_to(f"../../project_{name}")
    return project
