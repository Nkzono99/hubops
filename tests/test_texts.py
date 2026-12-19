from __future__ import annotations

import ast
import re
import tomllib
import unittest
from string import Template

from helpers import REPO

TEMPLATES = REPO / "templates"
SKELETONS = sorted(p for d in ("research", "slides", "codes", "rules") for p in (TEMPLATES / d).iterdir() if p.is_file())
# Tables the code reads whole or by a key it computes (table("trigger"), f"phase.{...}", f"tool.{tool}.{k}").
DYNAMIC = ("trigger.", "tool.", "phase.")


def leaves(table: dict, prefix: str = "") -> dict[str, str]:
    found = {}
    for key, value in table.items():
        if isinstance(value, dict):
            found.update(leaves(value, f"{prefix}{key}."))
        else:
            found[f"{prefix}{key}"] = value
    return found


class TextsTest(unittest.TestCase):
    """templates/words.toml and the skeleton files against the code that fills them."""

    def setUp(self) -> None:
        self.words = leaves(tomllib.loads((TEMPLATES / "words.toml").read_text(encoding="utf-8")))
        self.code = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "lib" / "hubops").rglob("*.py"))

    def test_every_word_is_a_valid_template_and_every_skeleton_fills_completely(self) -> None:
        for key, value in self.words.items():
            self.assertIsInstance(value, str, key)
            self.assertTrue(Template(value).is_valid(), key)
        self.assertGreaterEqual(len(SKELETONS), 10)
        for path in SKELETONS:
            template = Template(path.read_text(encoding="utf-8"))
            self.assertTrue(template.is_valid(), path.name)
            filled = template.substitute({k: "X" for k in template.get_identifiers()})
            self.assertNotIn("$", filled, path.name)

    def test_the_code_names_only_words_that_exist_and_uses_every_word(self) -> None:
        named = set(re.findall(r"""word\(\s*["']([a-z_.]+)["']""", self.code))
        named |= set(re.findall(r'"((?:[a-z_]+\.)+[a-z_]+)" if ', self.code))   # word("a.b" if ... else "a.c")
        named |= set(re.findall(r' else "((?:[a-z_]+\.)+[a-z_]+)"', self.code))
        self.assertTrue(named)
        missing = sorted(k for k in named if k not in self.words and not k.endswith(".md") and not k.endswith(".toml"))
        self.assertEqual(missing, [], "words the code names but words.toml lacks")
        unused = sorted(k for k in self.words
                        if not k.startswith(DYNAMIC) and f'"{k}"' not in self.code and f"'{k}'" not in self.code)
        self.assertEqual(unused, [], "words.toml keys no code names")

    def test_every_call_gives_exactly_the_fields_its_text_holds(self) -> None:
        """word("k", a=..) and file("n", a=..) anywhere in the code, also on paths no test runs."""
        checked = 0
        for path in (REPO / "lib" / "hubops").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if name not in ("word", "file"):
                    continue
                first = node.args[0]
                keys = ([first.body, first.orelse] if isinstance(first, ast.IfExp) else [first])
                keys = [k.value for k in keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                given = {k.arg for k in node.keywords}
                if None in given:          # **fields: not known here
                    continue
                for key in keys:
                    if name == "word":
                        if key not in self.words:
                            continue        # the test above reports it
                        text = self.words[key]
                    else:
                        if not (TEMPLATES / key).is_file():
                            continue
                        text = (TEMPLATES / key).read_text(encoding="utf-8")
                    wanted = set(Template(text).get_identifiers())
                    where = f"{path.name}:{node.lineno} {name}({key!r})"
                    self.assertEqual(given, wanted, where)
                    checked += 1
        self.assertGreater(checked, 100)

    def test_every_skeleton_is_used(self) -> None:
        for path in SKELETONS:
            rel = path.relative_to(TEMPLATES).as_posix()
            self.assertIn(f'"{rel}"', self.code, rel)


if __name__ == "__main__":
    unittest.main()
