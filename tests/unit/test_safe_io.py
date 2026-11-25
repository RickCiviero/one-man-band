import json
import os
import stat
import sys
from pathlib import Path

import pytest
from onemanband.safe_io import (
    FileMeta,
    UnsafePathError,
    atomic_write,
    contained,
    load_json,
    move_to_backup,
    private_tempdir,
    read_bytes_capped,
    read_instruction,
    read_text,
    sha256_file,
)


def test_contained_rejects_dotdot_and_abs(tmp_path):
    root = tmp_path / "a"
    root.mkdir()
    assert contained(root / "sub" / "f", root) == (root / "sub" / "f").resolve()
    with pytest.raises(UnsafePathError):
        contained(root / ".." / ".." / "x", root)
    with pytest.raises(UnsafePathError):
        contained(tmp_path / "elsewhere", root)
    with pytest.raises(UnsafePathError):
        contained(root.parent, root)


def test_atomic_write_refuses_symlink_target(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    link = root / "router.yml"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(UnsafePathError):
        atomic_write(link, "x", root=root, expect_sha256=sha256_file(link))
    assert outside.read_text() == "secret"


def test_atomic_write_refuses_symlinked_parent(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (root / ".agents").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(UnsafePathError):
        atomic_write(root / ".agents" / "r.yml", "x", root=root, expect_sha256=None)
    assert list(outside.iterdir()) == []


def test_atomic_write_hash_mismatch_aborts(tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("old")
    with pytest.raises(UnsafePathError):
        atomic_write(f, "new", root=tmp_path, expect_sha256="0" * 64)
    assert f.read_text() == "old"
    with pytest.raises(UnsafePathError):  # expected missing, but it exists
        atomic_write(f, "new", root=tmp_path, expect_sha256=None)


def test_atomic_write_creates_parents_and_new_file(tmp_path):
    f = tmp_path / "a" / "b" / "f.txt"
    atomic_write(f, "hello\n", root=tmp_path, expect_sha256=None)
    assert f.read_bytes() == b"hello\n"
    assert not [p for p in f.parent.iterdir() if p.name != "f.txt"]  # no temp leftovers


def test_atomic_write_preserves_crlf_and_bom(tmp_path):
    f = tmp_path / "f.txt"
    f.write_bytes(b"\xef\xbb\xbfx\r\ny\r\n")
    atomic_write(f, "a\nb\n", root=tmp_path, expect_sha256=sha256_file(f))
    assert f.read_bytes() == b"\xef\xbb\xbfa\r\nb\r\n"


def test_atomic_write_rejects_path_outside_root(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    with pytest.raises(UnsafePathError):
        atomic_write(tmp_path / "other.txt", "x", root=root, expect_sha256=None)


def test_load_json_bad_inputs(tmp_path):
    f = tmp_path / "a.json"
    f.write_text('{"a": 1}')
    assert load_json(f) == {"a": 1}
    f.write_text("{nope")
    assert load_json(f) is None
    f.write_bytes(b"[" * 100000)
    assert load_json(f) is None
    assert load_json(tmp_path / "missing.json") is None


def test_read_bytes_capped(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"x" * 100)
    assert read_bytes_capped(f, 100) == b"x" * 100
    with pytest.raises(OSError):
        read_bytes_capped(f, 99)


def test_read_text_strips_bom_and_replaces_bad_bytes(tmp_path):
    f = tmp_path / "a.txt"
    f.write_bytes(b"\xef\xbb\xbfhi \xff")
    assert read_text(f) == "hi �"


def test_private_tempdir_mode_and_cleanup(home):
    with private_tempdir() as d:
        assert d.is_dir()
        (d / "f").write_text("x")
        if sys.platform != "win32":
            assert stat.S_IMODE(d.stat().st_mode) == 0o700
        kept = d
    assert not kept.exists()


def test_private_tempdir_cleans_up_on_exception(home):
    with pytest.raises(RuntimeError), private_tempdir() as d:
        kept = d
        raise RuntimeError("boom")
    assert not kept.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only ACL stand-in")
def test_private_tempdir_windows_refuses_outside_profile(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(elsewhere))
    monkeypatch.setenv("USERPROFILE", str(elsewhere))
    with pytest.raises(UnsafePathError), private_tempdir():
        pass


def test_sha256_file(tmp_path):
    f = tmp_path / "a"
    f.write_bytes(b"abc")
    assert sha256_file(f) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256_file(tmp_path / "missing") is None
    assert json.dumps(None) == "null" and os.sep  # keep imports honest
    assert isinstance(tmp_path, Path)


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junctions")
def test_atomic_write_refuses_junction_parent(tmp_path):
    import subprocess

    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    r = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(root / ".agents"), str(outside)], capture_output=True
    )
    assert r.returncode == 0, r.stderr
    with pytest.raises(UnsafePathError):
        atomic_write(root / ".agents" / "r.yml", "x", root=root, expect_sha256=None)
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize(
    ("raw", "eol", "bom"),
    [(b"a\nb\n", "\n", False), (b"a\r\nb\r\n", "\r\n", False), (b"\xef\xbb\xbfa\r\nb\r\n", "\r\n", True),
     (b"a\r\nb\n", "mixed", False), (b"\xef\xbb\xbfa\n", "\n", True), (b"one line", "\n", False)],
)
def test_read_instruction_cap_and_meta(tmp_path, raw, eol, bom):
    f = tmp_path / "AGENTS.md"
    f.write_bytes(raw)
    text, meta = read_instruction(f, root=tmp_path)
    assert meta == FileMeta(eol=eol, bom=bom, sha256=sha256_file(f), bytes=len(raw))
    assert text == raw.decode("utf-8-sig")
    assert read_instruction(f, root=tmp_path, max_bytes=len(raw)) is not None
    assert read_instruction(f, root=tmp_path, max_bytes=len(raw) - 1) is None


def test_read_instruction_refuses_link_outside_root(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    outside = tmp_path / "outside.md"
    outside.write_text("secret")
    link = root / "AGENTS.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(UnsafePathError):
        read_instruction(link, root=root)
    with pytest.raises(UnsafePathError):
        read_instruction(outside, root=root)


def test_read_instruction_refuses_path_outside_root(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "o.md").write_text("x")
    with pytest.raises(UnsafePathError):
        read_instruction(tmp_path / "o.md", root=root)


def test_move_to_backup_keeps_bytes(tmp_path):
    root, bk = tmp_path / "proj", tmp_path / "bk"
    root.mkdir()
    f = root / "CLAUDE.md"
    f.write_bytes(b"\xef\xbb\xbfa\r\nb\n")
    os.utime(f, (1_000_000_000, 1_000_000_000))
    dest = move_to_backup(f, root=root, backup_dir=bk)
    assert not f.exists() and dest.parent == bk
    assert dest.read_bytes() == b"\xef\xbb\xbfa\r\nb\n" and int(dest.stat().st_mtime) == 1_000_000_000
    g = root / "CLAUDE.md"
    g.write_text("again")
    assert move_to_backup(g, root=root, backup_dir=bk) != dest  # never overwrites a backup
    assert dest.read_bytes().startswith(b"\xef")
    with pytest.raises(UnsafePathError):
        move_to_backup(tmp_path / "other.md", root=root, backup_dir=bk)


def test_move_to_backup_moves_link_not_target(tmp_path):
    root, bk = tmp_path / "proj", tmp_path / "bk"
    root.mkdir()
    target = tmp_path / "target.md"
    target.write_text("keep me")
    link = root / "AGENTS.md"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")
    dest = move_to_backup(link, root=root, backup_dir=bk)
    assert not link.is_symlink() and dest.is_symlink()
    assert target.read_text() == "keep me"
