"""English everywhere: the config site, the command line and the messages are written in English in the code and the
templates, without a translation layer."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import jinja2
from jinja2 import nodes

SRC = Path(__file__).resolve().parents[1] / "src" / "voicestm"
TEMPLATES = SRC / "web" / "templates"
# What the translation layer marked texts with, in the code and the templates.
MARKERS = {"_", "N_", "gettext", "ngettext", "npgettext", "pgettext", "page_language"}
LANGUAGES = {"en", "fr", "de", "es"}


def test_the_translation_layer_is_gone():
    assert importlib.util.find_spec("voicestm.locale") is None  # the catalogs
    assert importlib.util.find_spec("voicestm.i18n") is None
    assert not (SRC / "locale").exists() and not (SRC / "i18n.py").exists()


def called(tree: ast.AST) -> list[tuple[str, int]]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
            if name in MARKERS:
                found.append((name, node.lineno))
    return found


def test_no_code_marks_a_text_for_translation():
    found = [f"{path.relative_to(SRC)}:{line} {name}()" for path in SRC.rglob("*.py")
             for name, line in called(ast.parse(path.read_text(encoding="utf-8")))]
    assert found == []


def test_no_template_marks_a_text_for_translation():
    env = jinja2.Environment()
    found = []
    for path in TEMPLATES.rglob("*.html"):
        tree = env.parse(path.read_text(encoding="utf-8"))
        found += [f"{path.name}:{c.lineno} {c.node.name}()" for c in tree.find_all(nodes.Call)
                  if isinstance(c.node, nodes.Name) and c.node.name in MARKERS]
        found += [f"{path.name}:{f.lineno} |{f.name}" for f in tree.find_all(nodes.Filter) if f.name == "shown"]
    assert found == []


def text_tables(tree: ast.AST) -> list[int]:
    """The lines of the dicts keyed by languages ({"en": …, "fr": …}): texts in several languages."""
    return [node.lineno for node in ast.walk(tree) if isinstance(node, ast.Dict)
            and len({k.value for k in node.keys if isinstance(k, ast.Constant)} & LANGUAGES) >= 2]


def test_no_text_comes_in_other_languages():
    found = [f"{path.relative_to(SRC).as_posix()}:{line}" for path in SRC.rglob("*.py")
             for line in text_tables(ast.parse(path.read_text(encoding="utf-8")))]
    assert found == []
    # The check sees a table of texts by language.
    assert text_tables(ast.parse('TEXTS = {"en": {"subject": "Voice message"}, "fr": {"subject": "Message vocal"}}'))
