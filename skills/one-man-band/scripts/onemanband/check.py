"""check (spec G7, S14): drift lint against the lock, for CI and pre-commit. No model, no run directory, nothing written except the mirrors
with `fix_mirrors`. Problems are Findings (ids and paths, never instruction text); any `fail` ends the command with exit 6."""

import os
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from . import discover
from . import lock as lockmod
from .model import Finding
from .registry import shipped
from .safe_io import UnsafePathError, atomic_write_bytes, has_link_below, is_link, read_bytes_capped
from .scan import scan
from .schema import check_budgets

Problem = Finding
LIMIT = 2_000_000


def _bytes(root: Path, rel: str) -> bytes | None:
    p = root / rel
    try:
        if is_link(p) or has_link_below(p.parent, root):
            return None
        return read_bytes_capped(p, LIMIT)
    except OSError:
        return None


def inventory(root: Path) -> list[str]:
    """Every project instruction file under `root`: the lock's `excludes` cannot narrow this (S14)."""
    return sorted(f.path for f in discover.walk(Path(root), excludes=[], registry=shipped()).files if f.trust == "project")


def check(root: Path, *, fix_mirrors: bool = False) -> list[Problem]:
    root = Path(os.path.abspath(root))
    out: list[Problem] = []

    def add(code: str, path: str, severity: str, detail: str) -> None:
        out.append(Finding(code, path, None, severity, detail))  # type: ignore[arg-type]

    lp = root / lockmod.NAME
    if not (lp.exists() or is_link(lp)):
        return [Finding("lock-missing", lockmod.NAME, None, "fail", "no lock file: run One Man Band first")]
    try:
        if is_link(lp):
            raise lockmod.LockError("the lock is a link")
        lk = lockmod.load(lp)
    except (lockmod.LockError, OSError) as e:
        return [Finding("lock-invalid", lockmod.NAME, None, "fail", str(e)[:200])]

    canon_path = lk.canonical["path"]
    canon = _bytes(root, canon_path)
    if canon is None:
        add("lock-invalid", canon_path, "fail", "the canonical file is missing or is a link")
        canon = b""

    for e in (*lk.glue, *lk.private):
        got = _bytes(root, e["path"])
        if got is None or sha256(got).hexdigest() != e["sha256"]:
            add("glue-changed", e["path"], "fail", "missing or changed since the run: restore it or rerun One Man Band")

    for e in lk.mirrors:
        got = _bytes(root, e["path"])
        src = canon if e["of"] == canon_path else _bytes(root, e["of"]) or b""
        if got == src:
            continue
        detail = f"differs from {e['of']}"
        if fix_mirrors:
            try:
                atomic_write_bytes(root / e["path"], src, root=root, expect_sha256=sha256(got).hexdigest() if got is not None else None)
                detail += ": rewritten"
            except (OSError, UnsafePathError) as err:
                detail += f": could not be rewritten ({err})"
        add("mirror-drift", e["path"], "fail", detail)

    o = lk.options
    try:
        inv = scan(root, surfaces=list(lk.surfaces), mode=o.get("mode", "lossless"), keep_scoped=o.get("keep_scoped", False), user_level="off",
                   excludes=[], claude_mode=o.get("claude_mode", "claude-md-or-agents-md"), env=os.environ, platform=sys.platform)
    except ValueError as e:
        return [*out, Finding("lock-invalid", lockmod.NAME, None, "fail", str(e)[:200])]

    expected = {canon_path, *(e["path"] for e in (*lk.glue, *lk.private, *lk.mirrors))}
    disp = {s["path"]: s["disposition"] for s in lk.sources}
    state: dict[str, str] = {}
    for acts in inv.activations.values():
        for a in acts:
            if a.state in ("always", "scoped"):
                state[a.file] = "always"
            elif a.state in ("on-demand", "manual"):
                state.setdefault(a.file, "on-demand")
    for path, st in sorted(state.items()):
        if os.path.isabs(path) or path in expected or disp.get(path) in ("kept", "on-demand"):
            continue
        if st == "always":
            add("new-instruction-file", path, "fail", "an instruction file the lock does not know (or one it consolidated, back again)")
        elif path not in disp:
            add("new-on-demand-file", path, "warn", "a new on-demand instruction file the lock does not know")

    text = canon.decode("utf-8", errors="replace")
    for level, why in check_budgets(text, lk.surfaces, shipped(), os.environ):
        add("budget-exceeded", canon_path, level, why)

    optout = {d["signature"] for d in lk.decisions if d["kind"] == "fixture-like"}
    for f in inv.findings:
        if os.path.isabs(f.path):
            continue
        if f.code == "hidden-unicode" or f.code.startswith("secret:"):
            out.append(replace(f, severity="fail"))
        elif f.code == "fixture-like" and f.path not in optout:
            out.append(replace(f, severity="fail"))
    return out
