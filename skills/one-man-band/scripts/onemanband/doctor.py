"""Read-only health check: what One Man Band can see here, where it would write, and what is still unverified. Includes the lock's validity."""

import os
import sys
from collections.abc import Mapping
from datetime import date
from pathlib import Path

from . import lock, paths
from .registry import load_registry
from .scan import detect_surfaces, project_root
from .settings import load_settings

Row = tuple[str, str, str]  # (check, ok|warn|fail, detail)
LOCK = lock.NAME
STALE_DAYS = 90


def _writable(p: Path) -> tuple[str, str]:
    probe = p
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    if not os.access(probe, os.W_OK):
        return "warn", f"{p} is not writable"
    return "ok", f"{p}" + ("" if p.exists() else " (will be created)")


def doctor(
    env: Mapping[str, str],
    platform: str,
    *,
    root: Path | None = None,
    today: date | None = None,
    policy: Path | None = None,
    config: Path | None = None,
) -> list[Row]:
    """`root` is the project (default: the git root of the working directory); `today`, `policy` and `config` are for tests."""
    root = project_root(root or Path.cwd())
    today = today or date.today()
    rows: list[Row] = []
    v = sys.version_info
    ok = tuple(v[:3]) >= (3, 11, 0)
    rows.append(("python", "ok" if ok else "fail", f"{v[0]}.{v[1]}.{v[2]}" + ("" if ok else " (3.11 or newer is required)")))
    try:
        reg = load_registry()
    except ValueError as e:
        rows.append(("registry", "fail", str(e)))
        return rows
    age = (today - date.fromisoformat(reg.as_of)).days
    stale = age > STALE_DAYS
    note = f"as of {reg.as_of} ({age} days old)" + (", older than 90 days: re-check the docs" if stale else "")
    rows.append(("registry", "warn" if stale else "ok", note))
    unverified = [sid for sid in reg.ids() if not reg.surface(sid)["verified"]]
    names = f"{len(unverified)} of {len(reg.ids())} unverified (no recorded canary probe agrees yet): {', '.join(unverified)}"
    rows.append(("surfaces", "warn", names) if unverified else ("surfaces", "ok", "all verified"))
    found = detect_surfaces(root, env, reg)
    rows.append(("tools", "ok", f"detected here: {', '.join(found)}" if found else "none detected here (the scan then reads the Tier 1 surfaces)"))
    try:
        s = load_settings(env, platform, policy=policy, config=config)
        src = s.sources
        rows.append((
            "settings", "ok",
            f"deny_surfaces={sorted(s.deny_surfaces) or 'none'} ({src['deny_surfaces']}); user_level={s.user_level} ({src['user_level']}); "
            f"max_batches={s.max_batches} ({src['max_batches']}); require_lossless={s.require_lossless} ({src['require_lossless']})",
        ))
    except ValueError as e:
        rows.append(("settings", "fail", str(e)))
    rows.append(("write:project", *_writable(root)))
    rows.append(("write:state", *_writable(paths.state_dir(env, platform) / "runs")))
    if (root / LOCK).is_file():
        try:
            lk = lock.load(root / LOCK)
            rows.append(("lock", "ok", f"{LOCK} is valid ({len(lk.surfaces)} surfaces, {len(lk.decisions)} decisions)"))
        except (OSError, ValueError) as e:
            rows.append(("lock", "fail", f"{LOCK} is not valid: {e}"))
    else:
        rows.append(("lock", "ok", f"no {LOCK} yet: the first run writes it"))
    return rows


def render_doctor(rows: list[Row]) -> str:
    return "\n".join(f"[{status:<4}] {name:<14} {detail}" for name, status, detail in rows) + "\n"
