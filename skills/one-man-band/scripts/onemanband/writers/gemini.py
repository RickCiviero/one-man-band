"""Gemini CLI (spec 6.3). `import`: GEMINI.md is `@AGENTS.md`. `settings`: `.gemini/settings.json` gets `context.fileName = ["AGENTS.md"]` and
nothing else changes; a file with comments (JSONC) is never rewritten."""

import json
import posixpath
import re

from ..model import Draft
from ..safe_io import UnsafePathError, read_instruction
from ..scan import Inventory
from . import SHIM, FileChange, GlueOptions, keep, moved_links, moves, put

SETTINGS = ".gemini/settings.json"
_INDENT = re.compile(r"^([ \t]+)\S", re.M)
_HAND = 'set context.fileName to ["AGENTS.md"] by hand'


def _gemini_md(rel: str) -> bool:
    return posixpath.basename(rel) == "GEMINI.md"


def _lists_agents(inv: Inventory) -> bool:
    """True when a strict-JSON settings file already lists AGENTS.md in context.fileName."""
    try:
        got = read_instruction(inv.root / SETTINGS, root=inv.root)
        names = json.loads(got[0])["context"]["fileName"] if got else []
    except (OSError, UnsafePathError, ValueError, KeyError, TypeError, RecursionError):
        return False
    return "AGENTS.md" in (names if isinstance(names, list) else [names])


def _settings(inv: Inventory) -> list[FileChange]:
    p = inv.root / SETTINGS
    why = "points Gemini CLI at AGENTS.md"
    if not (p.exists() or p.is_symlink()):
        return put(inv, SETTINGS, json.dumps({"context": {"fileName": ["AGENTS.md"]}}, indent=2) + "\n", why)
    try:
        got = read_instruction(p, root=inv.root)
    except (OSError, UnsafePathError):
        got = None
    if got is None:
        return [keep(inv, SETTINGS, f"not read (a link, or too large): {_HAND}")]
    text = got[0]
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or not isinstance(data.setdefault("context", {}), dict):
            raise ValueError("shape")
    except (ValueError, RecursionError):
        return [keep(inv, SETTINGS, f"not strict JSON (JSONC or another shape), so never rewritten: {_HAND}")]
    data["context"]["fileName"] = ["AGENTS.md"]
    m = _INDENT.search(text)
    eol = "\r\n" if "\r\n" in text else "\n"
    out = json.dumps(data, indent=m.group(1) if m else 2, ensure_ascii=False).replace("\n", eol) + (eol if text.endswith("\n") else "")
    return put(inv, SETTINGS, out, why)


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    why = "folded into AGENTS.md"
    if opts.gemini_glue == "settings":
        return moves(inv, opts, lambda f: _gemini_md(f.path), why) + moved_links(inv, _gemini_md, why) + _settings(inv)
    if _lists_agents(inv):  # the settings already load AGENTS.md: a pointer would load it twice, so GEMINI.md is folded like any other
        return moves(inv, opts, lambda f: _gemini_md(f.path), why) + moved_links(inv, _gemini_md, why)
    out = put(inv, "GEMINI.md", SHIM, "a pointer to AGENTS.md for Gemini CLI")
    out += moves(inv, opts, lambda f: _gemini_md(f.path), why, skip="GEMINI.md")
    return out + moved_links(inv, lambda p: _gemini_md(p) and p != "GEMINI.md", why)
