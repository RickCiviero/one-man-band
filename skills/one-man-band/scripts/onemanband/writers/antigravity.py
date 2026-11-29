"""Antigravity (spec 6.3): AGENTS.md natively. `.agents/rules/*.md` with `always_on` or `glob` are folded and move; the others stay."""

from ..model import Draft, SourceFile
from ..scan import Inventory
from . import FileChange, GlueOptions, keep, moves, private, project_files

OWN = ".agents/rules/antigravity.md"
_DIRS = (".agents/rules/", ".agent/rules/")


def _rule(f: SourceFile) -> bool:
    return f.path.startswith(_DIRS)


def _folded(f: SourceFile) -> bool:
    return _rule(f) and not f.frontmatter_broken and f.frontmatter.get("trigger") in ("always_on", "glob")


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    own = private(draft, inv, "antigravity", OWN, "the rules only Antigravity needs")
    out = moves(inv, opts, lambda f: _folded(f) and (f.path != OWN or not own), "folded into AGENTS.md")
    out += [
        keep(inv, f.path, "a rule Antigravity loads on a model decision or by hand: left in place")
        for f in project_files(inv)
        if _rule(f) and not _folded(f) and f.path != OWN
    ]
    return out + own
