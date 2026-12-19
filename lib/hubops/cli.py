"""Install the existing hub helper and its assets into the user's workspace."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import __version__


PACKAGE = Path(__file__).resolve().parent


def runtime_source() -> Path:
    """The tree to copy: ``_runtime`` beside the installed package, or the clone this package sits in."""
    packaged = PACKAGE / "_runtime"
    return packaged if packaged.is_dir() else PACKAGE.parents[1]


def record_seen_templates(root: Path, templates: Path) -> None:
    """Seed .hub/templates-seen/ from TEMPLATES (hubops.template_diff), when it holds nothing yet."""
    if not templates.is_dir():
        return
    from . import template_diff
    template_diff.seed(root, templates)


def initialize(directory: Path) -> None:
    """Copy runtime assets; never link a workspace to uv's disposable tool cache."""
    root = directory.expanduser().resolve()
    source = runtime_source()
    if root == source:
        raise ValueError("choose a workspace directory outside the hubops source directory")
    entry = root / "hub"
    state = root / ".hub"
    runtime = state / "runtime"
    if entry.exists() or entry.is_symlink():
        if not entry.is_symlink() or entry.resolve() not in (runtime / "hub", source / "hub"):
            raise ValueError(f"{entry} already exists and is not managed by this initializer; left alone")

    state.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".init-", dir=state) as staging_dir:
        staging = Path(staging_dir)
        replacement = staging / "runtime"
        replacement.mkdir()
        shutil.copy2(source / "hub", replacement / "hub")
        (replacement / "hub").chmod(0o755)
        shutil.copy2(source / "LICENSE", replacement / "LICENSE")
        # the version, for what reads it from the runtime (./hub rules check)
        (replacement / "VERSION").write_text(__version__ + "\n", encoding="utf-8")
        skip = shutil.ignore_patterns("__pycache__", "*.pyc", "_runtime")
        for name in ("lib", "templates", "skills"):
            if name == "skills" and not (source / name).is_dir():
                continue   # a source tree from before the hub shipped skills of its own
            shutil.copytree(source / name, replacement / name, ignore=skip)
        # the commands' package: in a clone it is lib/hubops already; installed, it is this package
        if not (replacement / "lib" / "hubops").is_dir():
            shutil.copytree(PACKAGE, replacement / "lib" / "hubops", ignore=skip)
        previous = staging / "previous"
        if runtime.exists():
            runtime.rename(previous)
        try:
            replacement.rename(runtime)
        except OSError:
            if previous.exists():
                previous.rename(runtime)
            raise
        # The hub's own copies (AGENTS.md, member sections, ...) came from the replaced hubops's templates
        # (from these on a new hub): record those, unless something is recorded already, so that
        # ./hub templates shows what a later hubops changed.
        record_seen_templates(root, (previous if previous.exists() else runtime) / "templates")

        # init preserves AGENTS.md, CLAUDE.md, member instructions, and all project state.
        env = {k: v for k, v in os.environ.items() if k != "RUNOPS_HUB_DIR"}
        subprocess.run(["bash", str(runtime / "hub"), "init", str(root)], env=env, check=True)
        launcher = staging / "hub-link"
        launcher.symlink_to(".hub/runtime/hub")
        launcher.replace(entry)

        # Resolve the venv's Python symlink to the base interpreter, outside the uvx cache.
        interpreter = staging / "python"
        interpreter.write_text(str(Path(sys.executable).resolve()) + "\n", encoding="utf-8")
        interpreter.replace(state / "python")


def write_site(root: Path, name: str, templates: Path) -> str:
    """Profile NAME's [site] in the hub's auto/config.toml: a new config from the template, or the table
    added to a config that has none. A config with a [site] of its own is left alone."""
    import tomllib
    from . import site
    path = root / "auto" / "config.toml"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        text = (templates / "auto_config.toml").read_text(encoding="utf-8")
        path.write_text(site.apply_profile(text, name, templates / "sites"), encoding="utf-8")
        return f"auto/config.toml: made with the [site] of {name}; name the partitions in it before ./hub auto start"
    text = path.read_text(encoding="utf-8")
    if "site" in tomllib.loads(text):
        return (f"auto/config.toml has a [site] table already; left alone "
                f"(the profile is {templates / 'sites' / (name + '.toml')})")
    path.write_text(site.apply_profile(text, name, templates / "sites"), encoding="utf-8")
    return f"auto/config.toml: added the [site] of {name}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="hubops",
        description="Create a hub directory, then open an agent there to manage your projects.",
    )
    parser.add_argument("--version", action="version", version=f"hubops {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="create or refresh a hub directory; preserve its instructions and state")
    init.add_argument("directory", type=Path, nargs="?", default=Path("."), help="workspace directory (default: .)")
    init.add_argument("--site", metavar="NAME",
                      help="the computing site's profile for hub auto (templates/sites/NAME.toml, e.g. kudpc, grand): "
                           "its [site] table goes into auto/config.toml")
    args = parser.parse_args(argv)
    templates = runtime_source() / "templates"
    try:
        if args.site:
            from . import site
            site.profile_block(args.site, templates / "sites")   # a wrong name stops before anything changes
        initialize(args.directory)
        if args.site:
            print(write_site(args.directory.expanduser().resolve(), args.site, templates))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"hubops: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
