"""The skills pass (spec 5.6): choose installed skills, snapshot every instruction file, record the files again after the skills ran, undo.

One Man Band runs no skill here. The pass has its own run directory `runs/skills-<id>/`, apart from any scan run. Nothing is deleted:
a file the pass created moves to `backup/` of that directory.
"""

import hashlib
import json
import os
import re
import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from .model import Finding
from .safe_io import atomic_write, is_link, load_json, move_to_backup, read_bytes_capped, sha256_file
from .skills import SkillCandidate

RECORD = "skills-pass.json"
MAX_RECORD = 1_048_576
MAX_FILE = 1_048_576
ABSENT = "absent"
_ID = re.compile(r"[0-9A-Za-z-]{1,64}")


class NoSelection(Exception):
    """No selection was given and nobody can be asked (CLI exit 5)."""


class RunLookup(ValueError):
    """No run, an ambiguous newest run or an unusable run (CLI exit 2)."""


class UndoRefused(ValueError):
    """Files changed since `after`."""


@dataclass
class SkillsPass:
    run_id: str
    created: str
    selected: list[int]
    snapshot: dict[str, str]  # path -> sha256 or "absent"
    sizes: dict[str, int]
    after: dict[str, str] | None = None


def _digest(path: Path) -> str:
    return sha256_file(path) or ABSENT


def _save(d: Path, rec: SkillsPass) -> None:
    f = d / RECORD
    atomic_write(f, json.dumps(asdict(rec), indent=1) + "\n", root=d, expect_sha256=sha256_file(f))  # mkstemp: mode 0600


def _parse(obj: object, name: str) -> SkillsPass | None:
    if not isinstance(obj, dict) or set(obj) != {"run_id", "created", "selected", "snapshot", "sizes", "after"}:
        return None

    def ok_map(m, t) -> bool:
        return isinstance(m, dict) and all(isinstance(k, str) and isinstance(v, t) for k, v in m.items())

    try:
        datetime.fromisoformat(obj["created"])
    except (TypeError, ValueError):
        return None
    if not (
        obj["run_id"] == name and _ID.fullmatch(name) and isinstance(obj["selected"], list) and all(type(n) is int for n in obj["selected"])
        and ok_map(obj["snapshot"], str) and ok_map(obj["sizes"], int) and (obj["after"] is None or ok_map(obj["after"], str))
    ):
        return None
    return SkillsPass(**obj)


def load(run_dir: Path) -> SkillsPass:
    rec = _parse(load_json(run_dir / RECORD, MAX_RECORD), run_dir.name.removeprefix("skills-"))
    if rec is None:
        raise RunLookup(f"{run_dir.name}: unusable skills-pass.json")
    return rec


def find_run(runs_dir: Path, run_id: str | None = None) -> tuple[Path, list[Finding]]:
    """The run to act on and the findings for runs left out. Judged by `created`, never by mtime."""
    found: list[tuple[datetime, Path]] = []
    bad: list[Finding] = []
    for d in sorted(runs_dir.glob("skills-*")) if runs_dir.is_dir() else []:
        try:
            if is_link(d) or not d.is_dir():
                continue
            found.append((datetime.fromisoformat(load(d).created), d))
        except (RunLookup, OSError):
            bad.append(Finding("skills-run-invalid", d.name, None, "warn", "skills-pass.json is missing, unreadable or invalid"))
    if run_id is not None:
        match = [d for _, d in found if d.name == f"skills-{run_id}"]
        if not match:
            raise RunLookup(f"no usable skills run {run_id!r}")
        return match[0], bad
    if not found:
        raise RunLookup("no skills run")
    newest = max(t for t, _ in found)
    tied = [d for t, d in found if t == newest]
    if len(tied) > 1:
        ids = ", ".join(d.name.removeprefix("skills-") for d in tied)
        raise RunLookup(f"ambiguous: several skills runs share the newest time, give --run ID: {ids}")
    return tied[0], bad


def _snapshot(files: list[Path]) -> tuple[dict[str, str], dict[str, int], dict[str, bytes]]:
    snap, sizes, data = {}, {}, {}
    for f in files:
        p = Path(os.path.abspath(f))
        if not (p.exists() or p.is_symlink()):
            snap[str(p)] = ABSENT
            continue
        try:
            if is_link(p):
                raise OSError("is a link")
            raw = read_bytes_capped(p, MAX_FILE)
            raw.decode("utf-8")
        except (OSError, UnicodeError) as e:
            raise ValueError(f"cannot snapshot {p}: {e}") from None
        snap[str(p)], sizes[str(p)], data[str(p)] = hashlib.sha256(raw).hexdigest(), len(raw), raw
    return snap, sizes, data


def select(
    runs_dir: Path, *, candidates: list[SkillCandidate], selection: str | None, instruction_files: list[Path], interactive: bool
) -> SkillsPass | None:
    if selection is None:
        if not interactive:
            raise NoSelection
        selection = input("Skills to select (none, all or numbers like 1,3): ")
    sel = selection.strip().lower()
    if sel == "none":
        return None
    numbers = {c.n for c in candidates}
    if sel == "all":
        chosen = sorted(numbers)
    else:
        parts = [p.strip() for p in sel.split(",")]
        if not all(p.isdecimal() and int(p) in numbers for p in parts):
            raise ValueError(f"unknown skill number in {selection!r}: give none, all or numbers from `skills --list`")
        chosen = sorted({int(p) for p in parts})
    if not chosen:
        raise ValueError("no skill to select")
    snap, sizes, data = _snapshot(instruction_files)
    created = datetime.now(UTC).isoformat(timespec="microseconds")
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
    d = runs_dir / f"skills-{run_id}"
    d.mkdir(parents=True)
    if os.name == "posix":
        os.chmod(d, 0o700)  # nosem: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions (owner-only on purpose)
    (d / "snapshot").mkdir()
    for path, raw in data.items():
        fd = os.open(d / "snapshot" / _copy_name(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:  # bytes as they are: atomic_write would normalise line endings
            f.write(raw)
    rec = SkillsPass(run_id, created, chosen, snap, sizes)
    _save(d, rec)
    return rec


def _copy_name(path: str) -> str:
    return hashlib.sha256(path.encode()).hexdigest()[:16]


def after(run_dir: Path, instruction_files: list[Path]) -> SkillsPass:
    rec = load(run_dir)
    rec.after = {str(Path(os.path.abspath(f))): _digest(Path(os.path.abspath(f))) for f in instruction_files}
    _save(run_dir, rec)
    return rec


def undo(run_dir: Path, instruction_files: list[Path]) -> list[Path]:
    rec = load(run_dir)
    if rec.after is None:
        raise UndoRefused("no after record: run `skills --after` first")
    todo = [p for p in (Path(os.path.abspath(f)) for f in instruction_files) if str(p) in rec.snapshot]
    changed = [p for p in todo if _digest(p) != rec.after.get(str(p))]
    if changed:
        raise UndoRefused("changed since --after, nothing restored: " + ", ".join(str(p) for p in changed))
    done = []
    for p in todo:
        want, now = rec.snapshot[str(p)], rec.after[str(p)]
        if want == now:
            continue
        if want == ABSENT:
            move_to_backup(p, root=p.parent, backup_dir=run_dir / "backup")
        else:
            # shortcut: atomic_write keeps the BOM and line endings of the file it replaces, so a mixed-EOL or BOM-changing restore is not byte-exact
            text = read_bytes_capped(run_dir / "snapshot" / _copy_name(str(p)), MAX_FILE).decode("utf-8")
            atomic_write(p, text, root=p.parent, expect_sha256=None if now == ABSENT else now)
        done.append(p)
    return done
