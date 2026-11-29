"""Tier 2 (spec 6.3): guidance only. Each file here is kept, with the reason it may still matter to a tool the owner uses."""

from ..model import Draft
from ..scan import Inventory
from . import FileChange, GlueOptions, keep, project_files

ZED = (".rules", ".cursorrules", ".windsurfrules", ".clinerules")


def write(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    out = []
    for f in project_files(inv):
        p, why = f.path, []
        if "zed" in opts.surfaces and p in ZED:
            why.append("Zed reads only the first match of its list and this file comes before AGENTS.md: move it away by hand")
        if "cline" in opts.surfaces and p in (".cursorrules", ".windsurfrules"):
            why.append("Cline loads this file by itself, next to AGENTS.md")
        if "windsurf" in opts.surfaces and (p.startswith(".windsurf/") or p == ".windsurfrules"):
            why.append("a legacy Windsurf file, still read")
        if why:
            out.append(keep(inv, p, "; ".join(why)))
    return out
