"""Codex (spec 6.3): reads AGENTS.md natively. An AGENTS.override.md would replace it, so a consolidated one moves."""

from ..model import Draft
from ..scan import Inventory
from . import FileChange, GlueOptions, moves


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    why = "folded into AGENTS.md; it used to replace AGENTS.md for Codex"
    return moves(inv, opts, lambda f: f.path.rsplit("/", 1)[-1] == "AGENTS.override.md", why)
