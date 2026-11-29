"""Cursor (spec 6.3). `.cursorrules` and the `always` and `glob` `.mdc` rules are folded and move. A rule that is on demand (a description) or
manual stays: folding it into an always-on file would add context."""

from ..model import Draft, SourceFile
from ..scan import Inventory
from . import FileChange, GlueOptions, keep, moves, private, project_files

OWN = ".cursor/rules/cursor.mdc"


def _folded(f: SourceFile) -> bool:
    fm = f.frontmatter
    return f.path.endswith(".mdc") and not f.frontmatter_broken and (fm.get("alwaysApply") is True or fm.get("globs") not in (None, "", []))


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    own = private(draft, inv, "cursor", OWN, "the rules only Cursor needs")
    out = moves(inv, opts, lambda f: f.path == ".cursorrules" or _folded(f) and (f.path != OWN or not own), "folded into AGENTS.md")
    out += [
        keep(inv, f.path, "an on-demand or manual rule: left in place")
        for f in project_files(inv)
        if f.path.endswith(".mdc") and not _folded(f) and f.path != OWN
    ]
    return out + own
