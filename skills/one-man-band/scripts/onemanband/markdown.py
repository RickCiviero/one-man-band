"""Line-based Markdown block segmenter (no parser library). Every pattern is linear and each line is visited a bounded number of times."""

import re
from bisect import bisect_left

from . import textutil
from .model import Block, BlockType

_LINES = re.compile(r"[^\n]*\n|[^\n]+")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_BULLET = re.compile(r"([ \t]*)(?:[-*+]|\d{1,9}[.)])(?:[ \t]+|$)")
_CELL = re.compile(r":?-+:?")


def _heading(s: str) -> tuple[int, str] | None:
    """(level, text) for an ATX heading; plain string handling keeps it linear."""
    n = len(s) - len(s.lstrip("#"))
    if not 1 <= n <= 6 or n == len(s) or s[n] not in " 	":
        return None
    t = s[n:].strip()
    k = t.rstrip("#")
    if k != t and (not k or k[-1] in " 	"):
        t = k.rstrip()
    return n, t


def _delim(line: str) -> bool:
    t = line.strip()
    return "-" in t and all(_CELL.fullmatch(c.strip()) for c in t.strip("|").split("|"))


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _fence_end(lines: list[str], i: int, fence: str) -> int:
    """Index of the last line of the fence opened at i (end of input if unterminated)."""
    ch, n = fence[0], len(fence)
    for j in range(i + 1, len(lines)):
        s = lines[j].strip()
        if len(s) >= n and s == ch * len(s):
            return j
    return len(lines) - 1


def _table_at(lines: list[str], i: int) -> bool:
    return "|" in lines[i] and i + 1 < len(lines) and _delim(lines[i + 1])


def _starts_block(lines: list[str], i: int) -> bool:
    s = lines[i]
    return bool(_FENCE.match(s) or _heading(s) or _BULLET.match(s) or s.startswith(">") or s.lstrip().startswith("<!--")
                or _table_at(lines, i))


def segment(file_id: str, body: str, *, first_line: int) -> list[Block]:
    lines = [ln.rstrip("\r\n") for ln in _LINES.findall(body)]
    blocks: list[Block] = []
    path: list[tuple[int, str]] = []
    closers = [j for j, ln in enumerate(lines) if ln.rstrip().endswith("-->")]  # sorted; bisect keeps unterminated <!-- linear
    i = 0

    def add(kind: BlockType, a: int, b: int) -> None:
        hp = tuple(t for _, t in path)
        blocks.append(Block(f"{file_id}:B{len(blocks) + 1}", file_id, first_line + a, first_line + b, kind, hp, "\n".join(lines[a : b + 1])))

    while i < len(lines):
        s = lines[i]
        if not s.strip():
            i += 1
            continue
        end: int = i
        kind: BlockType = "paragraph"
        fm, hm, bm = _FENCE.match(s), _heading(s), _BULLET.match(s)
        if fm:
            end, kind = _fence_end(lines, i, fm.group(1)), "code"
        elif hm:
            kind = "heading"
            while path and path[-1][0] >= hm[0]:
                path.pop()
            path.append(hm)
        elif s.lstrip().startswith("<!--") and (k := bisect_left(closers, i)) < len(closers):
            end, kind = closers[k], "html-comment"
        elif _table_at(lines, i):
            end, kind = i + 1, "table"
            while end + 1 < len(lines) and lines[end + 1].strip() and "|" in lines[end + 1]:
                end += 1
        elif s.startswith(">"):
            kind = "quote"
            while end + 1 < len(lines) and lines[end + 1].startswith(">"):
                end += 1
        elif bm:
            kind, ind, last, j = "bullet", len(bm.group(1)), i, i + 1
            while j < len(lines):
                t = lines[j]
                if not t.strip():
                    j += 1
                    continue
                if _BULLET.match(t) or _heading(t):
                    break
                f2 = _FENCE.match(t)
                if f2 and _indent(t) <= ind:
                    break
                if f2:
                    j = last = _fence_end(lines, j, f2.group(1))
                elif _indent(t) > ind or lines[j - 1].strip():
                    last = j  # indented continuation, or lazy continuation with no blank line
                else:
                    break
                j += 1
            end = last
        else:
            while end + 1 < len(lines) and lines[end + 1].strip() and not _starts_block(lines, end + 1):
                end += 1
        add(kind, i, end)
        i = end + 1
    return blocks


def block_sentences(block: Block) -> list[str]:
    if block.type in ("code", "table"):
        return [ln.strip() for ln in block.text.split("\n") if ln.strip()]
    return textutil.sentences(block.text)
