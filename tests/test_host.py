"""Runs on every system: reads both modules as text, so a Mac also notices a gap in the Windows one."""

import ast
from pathlib import Path

import pytest

from jungle_display import host, lang

FOLDER = Path(host.__file__).parent


def public_names(module):
    """{name: parameter names, or None for a constant}."""
    names = {}
    for node in ast.parse((FOLDER / f"{module}.py").read_text(encoding="utf-8-sig")).body:
        if isinstance(node, ast.FunctionDef):
            names[node.name] = [a.arg for a in node.args.args]
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                for name in getattr(target, "elts", [target]):
                    if isinstance(name, ast.Name):
                        names[name.id] = None
    return names


def used_names():
    tree = ast.parse((FOLDER / "host.py").read_text(encoding="utf-8-sig"))
    return {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "_system"}


def test_windows_and_macos_provide_the_same_names():
    windows, macos, used = public_names("windows"), public_names("macos"), used_names()
    assert len(used) >= 12
    for name in used:
        assert name in windows and name in macos, name
        assert windows[name] == macos[name], name


@pytest.mark.parametrize("path", sorted(FOLDER.glob("*.py")), ids=lambda p: p.name)
def test_only_host_imports_the_system_modules(path):
    if path.name == "host.py":
        return
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.ImportFrom) and node.level:
            assert not {node.module, *(a.name for a in node.names)} & {"windows", "macos"}


@pytest.mark.parametrize("module", ["windows", "macos"])
def test_window_texts_have_an_english_version(module):
    tree = ast.parse((FOLDER / f"{module}.py").read_text(encoding="utf-8-sig"))
    texts = {node.targets[0].id: node.value.value for node in tree.body if isinstance(node, ast.Assign)
             and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)}
    for name in ("AUTOSTART_TEXT", "AUTOSTART_ERROR", "HOTKEY_TEXT", "NO_WINDOW_TEXT"):
        assert texts[name] in lang.ENGLISH, name
