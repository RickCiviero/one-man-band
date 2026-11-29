"""verify (spec 6.2, G6): after an apply, re-scan and prove that each selected surface loads the canonical content once, that no consolidated file
is still active, that nothing shadows the canonical file and that the budgets hold. Read-only. Rows are (check, ok|warn|fail, detail): ids and
paths, never instruction text."""

import os
from collections.abc import Mapping
from pathlib import Path

from .lock import Lock
from .registry import shipped
from .safe_io import has_link_below, is_link, read_instruction
from .scan import scan
from .schema import check_budgets

Row = tuple[str, str, str]
LOADED = ("always", "scoped")


def _norm(text: str) -> str:
    return text.replace("\r\n", "\n").lstrip("﻿")


def read_rel(root: Path, rel: str) -> str | None:
    """Text of a project file through the safe reader; None for a missing file, a link or one the reader skips."""
    p = root / rel
    try:
        if is_link(p) or has_link_below(p.parent, root):
            return None
        got = read_instruction(p, root=root)
    except OSError:
        return None
    return got[0] if got else None


def verify(root: Path, lock: Lock, *, env: Mapping[str, str], platform: str) -> list[Row]:
    root = Path(os.path.abspath(root))
    canon_path = lock.canonical["path"]
    canon = read_rel(root, canon_path)
    if canon is None or not canon.strip():
        return [("canonical", "fail", f"{canon_path} is missing, a link or empty")]
    o = lock.options
    try:
        inv = scan(root, surfaces=list(lock.surfaces), mode=o.get("mode", "lossless"), keep_scoped=o.get("keep_scoped", False),
                   user_level=o.get("user_level", "report"), excludes=list(lock.excludes),
                   claude_mode=o.get("claude_mode", "claude-md-or-agents-md"), env=env, platform=platform)
    except ValueError as e:
        return [("scan", "fail", str(e))]
    cn = _norm(canon)
    known = {canon_path, *(e["path"] for e in (*lock.glue, *lock.private, *lock.mirrors))}
    disp = {s["path"]: s["disposition"] for s in lock.sources}
    rows: list[Row] = []
    local = (root / "CLAUDE.local.md").exists()
    suppressed = any(f.code == "claude-agents-md-suppressed" for f in inv.findings)

    for sid in lock.surfaces:
        if sid not in inv.activations:
            rows.append((f"{sid}: selected", "warn", "denied by policy: not checked"))
            continue
        acts = inv.activations[sid]
        rel_acts = [a for a in acts if not os.path.isabs(a.file)]
        same = [a.file for a in rel_acts if a.state in LOADED and not a.dup_of and _norm(read_rel(root, a.file) or "\0") == cn]
        if len(same) == 1:
            rows.append((f"{sid}: loaded once", "ok", same[0]))
        elif not same and sid == "claude-code" and (local or suppressed):
            rows.append((f"{sid}: loaded once", "warn", "Claude Code skips AGENTS.md while a CLAUDE.local.md or a parent CLAUDE.md exists"))
        elif not same:
            rows.append((f"{sid}: loaded once", "fail", f"{canon_path} is not loaded by {sid}"))
        else:
            rows.append((f"{sid}: loaded once", "fail", f"the canonical content is loaded {len(same)} times: {', '.join(same)}"))

        keep_nested = o.get("keep_scoped", False)
        active = sorted({
            a.file for a in rel_acts
            if a.state in LOADED and a.file not in known and (d := disp.get(a.file)) in ("consolidated", "kept")
            and (d == "consolidated" or (a.state == "always" and a.file != "CLAUDE.local.md" and not (keep_nested and "/" in a.file)))
        })
        rows.append((f"{sid}: no consolidated file is still active", "fail" if active else "ok", ", ".join(active) or "none"))

        if sid == "zed":
            first = next((a for a in sorted(rel_acts, key=lambda a: a.order) if a.state == "always"), None)
            ok = first is not None and (first.file == canon_path or _norm(read_rel(root, first.file) or "\0") == cn)
            rows.append(("zed: nothing shadows the canonical file", "ok" if ok else "fail", first.file if first else "nothing is read"))

    for level, why in check_budgets(canon, lock.surfaces, shipped(), env):
        rows.append(("budgets", level, why))
    if "claude-code" in lock.surfaces:
        if local:
            rows.append(("CLAUDE.local.md", "warn", "exists: Claude Code skips AGENTS.md while it does; set the user-level Project instructions "
                                                    "to claude-md-and-agents-md"))
        if suppressed:
            rows.append(("parent CLAUDE.md", "warn", "a CLAUDE.md above the project stops Claude Code reading AGENTS.md; set the user-level "
                                                     "Project instructions to claude-md-and-agents-md"))
        if o.get("claude_glue", "none") == "none":
            rows.append(("claude-code: glue none", "warn", "relies on Claude Code >= 2.1.277 and may miss the first session after an upgrade"))
    reg = shipped()
    unverified = [s for s in lock.surfaces if s in reg.ids() and not reg.surface(s)["verified"]]
    if unverified:
        rows.append(("unverified surfaces", "warn", ", ".join(unverified)))
    return rows
