"""File-system helpers shared by the Task 9 tests: build a tree, make links, tell whether the disk ignores case.

The `mklink` call is test setup only (an NTFS junction needs no privilege): runtime code never starts a process.
"""

import subprocess
import sys
from pathlib import Path

import pytest


def put(root: Path, rel: str, text) -> None:
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))  # exact bytes: no newline translation on Windows


def build(tmp_path: Path, files: dict, name: str = "repo") -> Path:
    root = tmp_path / name
    (root / ".git").mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        put(root, rel, text)
    return root


def link_dir(link: Path, target: Path) -> None:
    """`link` -> the directory `target`: a symlink where that works, else an NTFS junction; skips where neither can be made."""
    try:
        link.symlink_to(target, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32" and subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0:
        return
    pytest.skip("directory links unavailable")


def link_file(link: Path, target: Path) -> None:
    """`link` -> the file `target`; skips where a file symlink cannot be made (Windows without the privilege)."""
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")


def ignores_case(tmp_path: Path) -> bool:
    """True when this disk treats `a` and `A` as one name (Windows, and macOS by default)."""
    probe = Path(tmp_path) / "case-probe"
    probe.write_text("x", encoding="utf-8")
    try:
        return (Path(tmp_path) / "CASE-PROBE").exists()
    finally:
        probe.unlink()
