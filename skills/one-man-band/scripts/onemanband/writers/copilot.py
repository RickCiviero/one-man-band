"""Copilot (spec 6.3): AGENTS.md natively; `copilot-instructions-only` needs a byte-identical mirror. Folded path-specific files move."""

from ..model import Draft
from ..scan import Inventory
from . import FileChange, GlueOptions, moves, private, put

MIRROR = ".github/copilot-instructions.md"
OWN = ".github/instructions/copilot.instructions.md"


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    own = private(draft, inv, "copilot", OWN, "the rules only Copilot needs")
    out = moves(
        inv, opts, lambda f: f.path.startswith(".github/instructions/") and f.path.endswith(".instructions.md") and (f.path != OWN or not own),
        "folded into AGENTS.md",
    )
    if "copilot-instructions-only" in opts.surfaces:
        out += put(inv, MIRROR, text, "a mirror of AGENTS.md, which this surface does not read", exact=True)
    else:
        out += moves(inv, opts, lambda f: f.path == MIRROR, "folded into AGENTS.md")
    return out + own
