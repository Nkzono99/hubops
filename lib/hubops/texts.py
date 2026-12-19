"""Prose the code fills in, kept in templates/ instead of in the code.

Two kinds live there:

- **files**: a skeleton the hub writes once for a person or an agent to fill in (``research/CHARTER.md``,
  ``slides/card.toml``, ``codes/AGENTS.md``, ...). ``file(TEMPLATE, **fields)`` reads ``templates/TEMPLATE``.
- **words**: short sentences the code chooses between, in ``templates/words.toml``. Most go into the agents'
  prompts besides the prompt files themselves (``auto_*.md``): what a trigger or a phase means, the per-tool
  wording, the rows of the lists the code builds. A few are optional lines of a skeleton.
  ``word("phase.wrapup", days_left="3.0")`` reads one.

Both use ``$name`` (string.Template) and fill strictly: a field the code does not give is an error, so a
template and the code cannot drift apart unseen. The prompt files themselves are filled leniently by
``hubops.auto.prompts`` as before (they may hold a ``$`` of their own). Markers the code parses (``## 主張``,
``smoke 合格:``) and one-line records (LOG lines, budget lines, warnings) stay in the code next to their logic.
"""
from __future__ import annotations

import tomllib
from functools import cache
from string import Template

from .hubdir import TEMPLATES

WORDS = "words.toml"


@cache
def raw(name: str) -> str:
    """The text of templates/NAME."""
    return (TEMPLATES / name).read_text(encoding="utf-8")


def file(template: str, /, **fields) -> str:
    """templates/TEMPLATE with its $fields filled (all of them must be given)."""
    return Template(raw(template)).substitute({k: str(v) for k, v in fields.items()})


@cache
def words() -> dict:
    return tomllib.loads(raw(WORDS))


def word(key: str, /, **fields) -> str:
    """The string at KEY ("table.key", or deeper) of templates/words.toml, with its $fields filled."""
    value = words()
    for part in key.split("."):
        value = value[part]
    if not isinstance(value, str):
        raise KeyError(f"{WORDS}: {key} is a table, not a string")
    return Template(value).substitute({k: str(v) for k, v in fields.items()})


def table(key: str) -> dict:
    """The table at KEY of templates/words.toml (its strings unfilled)."""
    value = words()
    for part in key.split("."):
        value = value[part]
    return value
