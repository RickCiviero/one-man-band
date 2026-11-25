"""Every filesystem touch in One Man Band goes through here: capped, contained, symlink-aware."""

import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

MAX_FILE = 200_000_000
_BOM = b"\xef\xbb\xbf"
_REPARSE_POINT = 0x400  # Windows symlink/junction attribute


class UnsafePathError(Exception):
    pass


def contained(path: Path, root: Path) -> Path:
    """Resolve `path` and require it to live inside `root`."""
    p, r = Path(path).resolve(), Path(root).resolve()
    try:
        p.relative_to(r)
    except ValueError:
        raise UnsafePathError(f"{p} is outside {r}") from None
    if p == r:
        raise UnsafePathError(f"{p} is the root itself")
    return p


def _is_link(p: Path) -> bool:
    if p.is_symlink():
        return True
    try:
        attrs = getattr(os.lstat(p), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & _REPARSE_POINT)


def has_link_below(path: Path, root: Path) -> bool:
    """True if any component of `path` BELOW `root` is a symlink or junction (root itself may be one a user made)."""
    abs_p, abs_root = Path(os.path.abspath(path)), Path(os.path.abspath(root))
    try:
        rel = abs_p.relative_to(abs_root)
    except ValueError:
        return True
    cur = abs_root
    for part in rel.parts:
        cur = cur / part
        if (cur.exists() or cur.is_symlink()) and _is_link(cur):
            return True
    return False


def _open_fd(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    return os.open(path, flags)


def read_bytes_capped(path: Path, max_bytes: int = MAX_FILE) -> bytes:
    fd = _open_fd(Path(path))
    with os.fdopen(fd, "rb") as f:
        if os.fstat(f.fileno()).st_size > max_bytes:
            raise OSError(f"{path} is larger than {max_bytes} bytes")
        return f.read(max_bytes + 1)


def read_text(path: Path, max_bytes: int = MAX_FILE) -> str:
    return read_bytes_capped(path, max_bytes).decode("utf-8-sig", errors="replace")


def load_json(path: Path, max_bytes: int = MAX_FILE) -> object | None:
    try:
        return json.loads(read_text(path, max_bytes))
    except (OSError, ValueError, RecursionError):
        return None


def _under(p: Path, base: str | None) -> bool:
    if not base:
        return False
    try:
        Path(os.path.normcase(p.resolve())).relative_to(os.path.normcase(Path(base).resolve()))
        return True
    except ValueError:
        return False


def make_private_dir() -> Path:
    """A fresh owner-only temp dir. The CALLER owns cleanup."""
    d = Path(tempfile.mkdtemp(prefix="omb-"))
    try:
        if sys.platform == "win32":
            # shortcut: no ctypes ACL edit; rely on the per-user temp dir and refuse anything else
            if not any(_under(d, os.environ.get(k)) for k in ("LOCALAPPDATA", "USERPROFILE")):
                raise UnsafePathError(f"temp dir {d} is outside the user profile")
        else:
            os.chmod(d, 0o700)  # nosem: python.lang.security.audit.insecure-file-permissions.insecure-file-permissions (owner-only on purpose)
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    return d


@contextmanager
def private_tempdir() -> Iterator[Path]:
    d = make_private_dir()
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def sha256_file(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def check_target(path: Path, root: Path, expect_sha256: str | None) -> Path:
    """Raise unless `path` is inside `root`, has no link on the way, and still has the approved hash."""
    abs_p, abs_root = Path(os.path.abspath(path)), Path(os.path.abspath(root))
    try:
        rel = abs_p.relative_to(abs_root)
    except ValueError:
        raise UnsafePathError(f"{abs_p} is outside {abs_root}") from None
    cur = abs_root
    for part in rel.parts:  # no symlink or junction anywhere below the root
        cur = cur / part
        if (cur.exists() or cur.is_symlink()) and _is_link(cur):
            raise UnsafePathError(f"{cur} is a link")
    target = contained(abs_p, abs_root)
    if sha256_file(target) != expect_sha256:
        raise UnsafePathError(f"{target} changed since it was previewed")
    return target


def atomic_write(path: Path, text: str, *, root: Path, expect_sha256: str | None) -> None:
    """Replace `path` with `text` only if it still has the hash the user approved. Never follows links."""
    target = check_target(path, root, expect_sha256)

    bom, crlf = False, False
    if target.exists():
        old = target.read_bytes()
        bom, crlf = old.startswith(_BOM), b"\r\n" in old
    body = text.replace("\r\n", "\n")
    if crlf:
        body = body.replace("\n", "\r\n")
    data = (_BOM if bom else b"") + body.encode("utf-8")

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".omb-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@dataclass(frozen=True)
class FileMeta:
    eol: Literal["\n", "\r\n", "mixed"]
    bom: bool
    sha256: str
    bytes: int


def read_instruction(path: Path, *, root: Path, max_bytes: int = 1_048_576) -> tuple[str, FileMeta] | None:
    """Read one instruction file inside `root`, never through a link. None above the cap (caller records `oversized`)."""
    p = Path(os.path.abspath(path))
    if has_link_below(p, root):
        raise UnsafePathError(f"{p} is outside {root} or has a link on the way")
    contained(p, root)
    with os.fdopen(_open_fd(p), "rb") as f:  # O_NOFOLLOW where available
        if os.fstat(f.fileno()).st_size > max_bytes:
            return None
        data = f.read(max_bytes + 1)
    if len(data) > max_bytes:
        return None
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    eol = "mixed" if crlf and lf else "\r\n" if crlf else "\n"
    meta = FileMeta(eol, data.startswith(_BOM), hashlib.sha256(data).hexdigest(), len(data))
    return data.decode("utf-8-sig", errors="replace"), meta


def move_to_backup(path: Path, *, root: Path, backup_dir: Path) -> Path:
    """Move `path` (inside `root`) into `backup_dir`, keeping bytes and mtime. A link moves as a link. Never deletes."""
    p, r = Path(os.path.abspath(path)), Path(os.path.abspath(root))
    if has_link_below(p.parent, r) or r not in p.parents:
        raise UnsafePathError(f"{p} is outside {r} or has a link on the way")
    if not (p.exists() or p.is_symlink()):
        raise FileNotFoundError(p)
    backup_dir = Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest, n = backup_dir / p.name, 0
    while dest.exists() or dest.is_symlink():
        n += 1
        dest = backup_dir / f"{p.name}.{n}"
    try:
        os.replace(p, dest)  # acts on the link itself, never opens the target
    except OSError:
        shutil.move(p, dest)  # another volume: copy2 keeps mtime, a link is recreated as a link
    return dest
