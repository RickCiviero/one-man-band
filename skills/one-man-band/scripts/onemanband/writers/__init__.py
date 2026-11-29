"""Glue writers (spec 6.2, 6.3). A writer PLANS the changes its tool needs; it writes nothing. `route` (Task 16) shows the plan as a diff, and
applies it through `safe_io` (`atomic_write`, `check_target`, `move_to_backup`) only after the owner approves it.

A `write` change carries the exact text for the file. For a mirror that must be byte-identical to `AGENTS.md`, apply `new` with
`atomic_write_bytes`: `atomic_write` converts the line endings to the ones of the file it replaces.
"""

import posixpath
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..model import Draft, SourceFile
from ..safe_io import UnsafePathError, is_link, read_instruction
from ..scan import Inventory
from ..scope import Scope


@dataclass
class FileChange:
    """One planned change. `old` is the text now on disk (None when the file is absent, or is a link that is never read), `new` the text to write."""

    path: Path
    root: Path
    old: str | None
    new: str | None
    action: Literal["write", "move-to-backup", "keep"]
    reason: str


@dataclass
class GlueOptions:
    surfaces: list[str]
    claude_glue: Literal["none", "import"]
    gemini_glue: Literal["import", "settings"]
    keep_scoped: bool


Writer = Callable[[Draft, Inventory, GlueOptions, str], list[FileChange]]

SHIM = "@AGENTS.md\n"


# ---- helpers for the writers --------------------------------------------------------------------------------------------------------------------


def project_files(inv: Inventory) -> list[SourceFile]:
    return [f for f in inv.files if f.trust == "project"]


def is_root(f: SourceFile) -> bool:
    try:
        return f.scope.normalized() == Scope.ROOT
    except ValueError:
        return False


def holds_back(f: SourceFile, opts: GlueOptions) -> bool:
    """True for a file the owner asked to leave where it is: a natively scoped file under `--keep-scoped`."""
    return opts.keep_scoped and not is_root(f)


def linked(inv: Inventory, rel: str) -> bool:
    return any(p == rel for p, _ in inv.links) or is_link(inv.root / rel)


def old_text(inv: Inventory, rel: str) -> str | None:
    p = inv.root / rel
    if linked(inv, rel) or not p.is_file():
        return None
    try:
        got = read_instruction(p, root=inv.root)
    except (OSError, UnsafePathError):
        return None
    return got[0] if got else None


def move(inv: Inventory, rel: str, reason: str) -> FileChange:
    link = linked(inv, rel)
    note = " (a link: moved as a link, never followed)" if link else ""
    return FileChange(inv.root / rel, inv.root, old_text(inv, rel), None, "move-to-backup", reason + note)


def keep(inv: Inventory, rel: str, reason: str) -> FileChange:
    return FileChange(inv.root / rel, inv.root, old_text(inv, rel), None, "keep", reason)


def put(inv: Inventory, rel: str, text: str, reason: str, *, exact: bool = False) -> list[FileChange]:
    """Write `text` to `rel`. A link there is moved first (the write never goes through it); a file that already has the text is kept
    (`exact`, for a mirror: byte for byte; otherwise line endings are ignored)."""
    p = inv.root / rel
    if linked(inv, rel):
        return [move(inv, rel, reason), FileChange(p, inv.root, None, text, "write", reason)]
    old = old_text(inv, rel)
    if old is not None and (old == text if exact else old.replace("\r\n", "\n") == text.replace("\r\n", "\n")):
        return [FileChange(p, inv.root, old, None, "keep", f"{reason}: already as it should be")]
    return [FileChange(p, inv.root, old, text, "write", reason)]


def moves(inv: Inventory, opts: GlueOptions, pred: Callable[[SourceFile], bool], reason: str, *, skip: str | None = None) -> list[FileChange]:
    """Move every consolidated file `pred` names, except natively scoped ones under `--keep-scoped` (kept) and `skip` (the caller writes it)."""
    out = []
    for f in project_files(inv):
        if f.path != skip and pred(f):
            out.append(keep(inv, f.path, "left in place: --keep-scoped") if holds_back(f, opts) else move(inv, f.path, reason))
    return out


def moved_links(inv: Inventory, pred: Callable[[str], bool], reason: str) -> list[FileChange]:
    return [move(inv, p, reason) for p, _ in inv.links if pred(p)]


def private(draft: Draft, inv: Inventory, surface: str, rel: str, why: str) -> list[FileChange]:
    from ..render import render_private

    text = render_private(draft, surface)
    return put(inv, rel, text, why) if text is not None else []


# ---- the canonical file and the composition -----------------------------------------------------------------------------------------------------


def canonical(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    """`AGENTS.md` is always written. A nested `AGENTS.md` and the ones in a tool folder were folded into it, so they move."""
    out = put(inv, "AGENTS.md", text, "the canonical instructions")
    out += moves(
        inv, opts, lambda f: posixpath.basename(f.path) == "AGENTS.md" and f.path != "AGENTS.md", "folded into AGENTS.md"
    )
    return out


def _keys(surfaces: list[str]) -> list[str]:
    keys = []
    for s in surfaces:
        own = ("claude-code", "codex", "cursor", "antigravity")
        k = "copilot" if s.startswith("copilot-") else "gemini" if s == "gemini-cli" else s if s in own else "guidance"
        if k not in keys:
            keys.append(k)
    return sorted(keys, key=lambda k: k == "guidance")  # the guidance goes last: a file another writer handles is not reported again


def plan_changes(draft: Draft, inv: Inventory, opts: GlueOptions, text: str) -> list[FileChange]:
    """The canonical file and what each selected surface's writer adds. One change per path, the first one wins; a link that is moved and then
    replaced is the one path that has two."""
    seen: dict[str, str] = {}
    out = []
    for c in [*canonical(draft, inv, opts, text), *(c for k in _keys(opts.surfaces) for c in WRITERS[k](draft, inv, opts, text))]:
        key = c.path.as_posix()
        if key in seen and not (seen[key] == "move-to-backup" and c.action == "write"):
            continue
        seen[key] = c.action
        out.append(c)
    return out


from . import antigravity, claude_code, codex, copilot, cursor, gemini, guidance  # noqa: E402

WRITERS: dict[str, Writer] = {
    "claude-code": claude_code.write, "codex": codex.write, "copilot": copilot.write, "cursor": cursor.write, "gemini": gemini.write,
    "antigravity": antigravity.write, "guidance": guidance.write,
}
