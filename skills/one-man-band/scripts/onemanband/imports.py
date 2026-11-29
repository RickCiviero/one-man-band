"""`@` import resolution per dialect. Pure over a read callback; never reads outside the project root."""

import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .safe_io import UnsafePathError, read_instruction

Status = Literal["ok", "outside-root", "home", "absolute", "cycle", "too-deep", "missing"]
Dialect = Literal["claude", "copilot-cli", "gemini", "antigravity"]

MAX_EDGES = 2000
_COPILOT_FILES = ("copilot-instructions.md", "AGENTS.md", "CLAUDE.md")
_AT = re.compile(r"(?<![\w@/.\-`])@([^\s`<>()\[\]{}\"',;|]+)")
_LABEL = re.compile(r"@\[[^\]\n]*\]\(([^)\s]+)\)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_SPAN = re.compile(r"`[^`\n]*`")
_WIN_ABS = re.compile(r"[A-Za-z]:[\\/]")


@dataclass(frozen=True)
class ImportEdge:
    src: str
    target: str
    depth: int
    status: Status


def _refs(text: str, dialect: str) -> list[str]:
    rx, out, fence = (_LABEL if dialect == "antigravity" else _AT), [], None
    for line in text.splitlines():
        m = _FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
            continue
        if m:
            fence = m.group(1)
            continue
        if len(line) > 100_000:
            continue
        for r in rx.findall(_SPAN.sub(" ", line)):
            r = r if dialect == "antigravity" else r.rstrip(".:!?")
            if r:
                out.append(r)
    return list(dict.fromkeys(out))


def _locate(src: str, ref: str) -> tuple[Status, str]:
    if ref.startswith("~"):
        return "home", ref
    if ref.startswith(("/", "\\")) or _WIN_ABS.match(ref):
        return "absolute", ref
    rel = posixpath.normpath(posixpath.join(posixpath.dirname(src), ref.replace("\\", "/")))
    if rel == ".." or rel.startswith("../"):
        return "outside-root", ref
    return "ok", rel


def _disk_reader(root: Path) -> Callable[[str], str | None]:
    def read(rel: str) -> str | None:
        try:
            got = read_instruction(Path(root) / rel, root=root)
        except (UnsafePathError, OSError, ValueError):  # ValueError: a NUL byte in the path
            return None
        return got[0] if got else None

    return read


def resolve(
    file: str,
    text: str,
    *,
    dialect: Dialect,
    root: Path,
    max_depth: int = 5,
    read: Callable[[str], str | None] | None = None,
) -> list[ImportEdge]:
    """All `@` imports reachable from `file` (repo-relative, `/`-separated), depth 1 = written in `file` itself.

    Claude Code loads four hops: a fifth is `too-deep`. Other dialects use `max_depth`. A too-deep or cycle edge is not followed.
    `read(rel)` returns a repo-relative file's text or None; the default reads from disk under `root` through read_instruction.
    """
    read = read or _disk_reader(root)
    limit = min(4, max_depth) if dialect == "claude" else max_depth
    edges: list[ImportEdge] = []
    seen = {file}

    def walk(src: str, txt: str, depth: int, chain: tuple[str, ...]) -> None:
        if dialect == "copilot-cli" and posixpath.basename(src) not in _COPILOT_FILES:
            return
        for ref in _refs(txt, dialect):
            if len(edges) >= MAX_EDGES:
                return
            status, tgt = _locate(src, ref)
            body = None
            if status == "ok":
                if tgt in chain:
                    status = "cycle"
                elif depth > limit:
                    status = "too-deep"
                else:
                    body = read(tgt)
                    if body is None:
                        status = "missing"
            edges.append(ImportEdge(src, tgt, depth, status))
            if status == "ok" and body is not None and tgt not in seen:
                seen.add(tgt)
                walk(tgt, body, depth + 1, (*chain, tgt))

    walk(file, text, 1, (file,))
    return edges
