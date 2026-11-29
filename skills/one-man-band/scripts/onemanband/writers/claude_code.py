"""Claude Code (spec 6.3). `none`: no CLAUDE.md is left on the path, so Claude Code >= 2.1.277
reads AGENTS.md itself. `import`: CLAUDE.md is `@AGENTS.md`."""

import posixpath

from ..model import Draft
from ..scan import Inventory
from . import SHIM, FileChange, GlueOptions, keep, moved_links, moves, private, put

RULES = ".claude/rules/"
OWN = ".claude/rules/claude-code.md"


def _claude_md(rel: str) -> bool:
    return posixpath.basename(rel) == "CLAUDE.md"


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    why = "folded into AGENTS.md"
    own = private(draft, inv, "claude-code", OWN, "the rules only Claude Code needs")
    out = moves(inv, opts, lambda f: f.path.startswith(RULES) and (f.path != OWN or not own), why)
    if opts.claude_glue == "import":
        out += put(inv, "CLAUDE.md", SHIM, "a shim for Claude Code older than 2.1.277")
        out += moves(inv, opts, lambda f: _claude_md(f.path), why, skip="CLAUDE.md")
        out += moved_links(inv, lambda p: _claude_md(p) and p != "CLAUDE.md", why)
    else:
        out += moves(inv, opts, lambda f: _claude_md(f.path), why + "; Claude Code reads AGENTS.md itself")
        out += moved_links(inv, _claude_md, why)
    out += own
    out += [
        keep(inv, f.path, "CLAUDE.local.md is personal, so it stays; while it exists Claude Code does not read AGENTS.md (set Project instructions)")
        for f in inv.files
        if f.path == "CLAUDE.local.md"
    ]
    return out
