"""Scope algebra over path globs, and the glob matcher behind it.

Glob syntax: `**` (a whole segment: zero or more segments), `*` and `?` (never cross `/`), `[abc]`, `[a-z]`, `[!x]`, `{a,b}` (at most
32 alternatives after expansion). `/` is the only separator; backslashes are rejected with ValueError. Matching is hand-written (a greedy
wildcard walk with one backtrack point), never a regex, so adversarial patterns cannot blow up.

Callers must split Copilot's comma-separated `applyTo` (and Cursor's comma-separated `globs`) BEFORE calling `glob_match`: commas outside
braces are not separators here. `scope_of` does that split for frontmatter values.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import ClassVar

MAX_ALTERNATIVES = 32
MAX_PATTERN = 1024

Token = tuple  # ("*",) | ("?",) | ("l", ch) | ("c", negated, ((lo, hi), ...))


def _expand(pattern: str) -> list[str]:
    """Brace expansion, iterative, capped at MAX_ALTERNATIVES results (ValueError over the cap)."""
    if len(pattern) > MAX_PATTERN:
        raise ValueError("glob pattern too long")
    out: dict[str, None] = {}
    stack = [pattern]
    while stack:
        s = stack.pop()
        group = None
        i = s.find("{")
        while i != -1 and group is None:
            depth, cuts, j = 0, [], i
            while j < len(s):
                c = s[j]
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        break
                elif c == "," and depth == 1:
                    cuts.append(j)
                j += 1
            if j < len(s):
                group = (i, j, cuts)
            else:
                i = s.find("{", i + 1)  # unbalanced: a literal brace
        if group is None:
            out[s] = None
        else:
            i, j, cuts = group
            bounds = [i, *cuts, j]
            alts = [s[bounds[k] + 1 : bounds[k + 1]] for k in range(len(bounds) - 1)]
            if len(alts) > MAX_ALTERNATIVES:
                raise ValueError("too many brace alternatives")
            stack.extend(s[:i] + a + s[j + 1 :] for a in reversed(alts))
        if len(out) + len(stack) > MAX_ALTERNATIVES:
            raise ValueError("too many brace alternatives")
    return list(out)


def _segment(seg: str) -> tuple[Token, ...]:
    toks: list[Token] = []
    i = 0
    while i < len(seg):
        c = seg[i]
        if c == "*":
            if not toks or toks[-1] != ("*",):
                toks.append(("*",))
        elif c == "?":
            toks.append(("?",))
        elif c == "[":
            j = i + 1
            neg = j < len(seg) and seg[j] in "!^"
            if neg:
                j += 1
            end = seg.find("]", j + 1)  # a `]` first in the class is a literal
            if end == -1:
                toks.append(("l", "["))
            else:
                body, ranges, p = seg[j:end], [], 0
                while p < len(body):
                    if p + 2 < len(body) and body[p + 1] == "-":
                        ranges.append((body[p], body[p + 2]))
                        p += 3
                    else:
                        ranges.append((body[p], body[p]))
                        p += 1
                toks.append(("c", neg, tuple(ranges)))
                i = end
        else:
            toks.append(("l", c))
        i += 1
    return tuple(toks)


def _tok_match(t: Token, ch: str) -> bool:
    if t[0] == "?":
        return True
    if t[0] == "l":
        return t[1] == ch
    return any(lo <= ch <= hi for lo, hi in t[2]) != t[1]


def _star_match(toks, items, is_star, one) -> bool:
    """Wildcard match with one backtrack point (the last star): O(len(toks) * len(items)) worst case, no exponential paths."""
    t = n = 0
    star = mark = -1
    while n < len(items):
        if t < len(toks) and is_star(toks[t]):
            star, mark = t, n
            t += 1
        elif t < len(toks) and one(toks[t], items[n]):
            t += 1
            n += 1
        elif star != -1:
            mark += 1
            n = mark
            t = star + 1
        else:
            return False
    while t < len(toks) and is_star(toks[t]):
        t += 1
    return t == len(toks)


def _seg_match(seg: tuple[Token, ...], text: str) -> bool:
    return _star_match(seg, text, lambda t: t[0] == "*", _tok_match)


def _alt_segments(alt: str) -> list[str]:
    segs: list[str] = []
    for s in alt.split("/"):
        if s in ("", "."):
            continue
        if s == "..":
            raise ValueError("'..' in glob pattern")
        if s == "**" and segs and segs[-1] == "**":
            continue
        segs.append(s)
    return segs


@lru_cache(maxsize=2048)
def _compile(pattern: str) -> tuple[tuple, ...]:
    """Each brace alternative as a tuple of segments; a segment is None for `**`, else a token tuple."""
    if "\\" in pattern:
        raise ValueError("backslash in glob pattern; use /")
    return tuple(tuple(None if s == "**" else _segment(s) for s in _alt_segments(alt)) for alt in _expand(pattern))


def glob_match(pattern: str, path: str, *, case_sensitive: bool) -> bool:
    """True if the relative `/`-separated `path` matches any brace alternative of `pattern`. `**` also matches zero segments."""
    if "\\" in path:
        raise ValueError("backslash in path; use /")
    if not case_sensitive:
        pattern, path = pattern.lower(), path.lower()
    parts = [p for p in path.split("/") if p not in ("", ".")]
    return any(_star_match(segs, parts, lambda s: s is None, lambda s, p: _seg_match(s, p)) for segs in _compile(pattern))


def _lit(seg) -> str | None:
    return "".join(t[1] for t in seg) if seg is not None and all(t[0] == "l" for t in seg) else None


def _seg_covers(a, b) -> bool:
    if a is None or b is None:
        return False
    if a == b or a == (("*",),):
        return True
    lb = _lit(b)
    return lb is not None and _seg_match(a, lb)


def _covers1(a: tuple, b: tuple) -> bool:
    """Does one expanded glob provably match everything another does?"""
    if a == b or a == (None,):
        return True
    if a and a[-1] is None and None not in a[:-1]:  # P/**: b must start with segments P covers
        p = a[:-1]
        return len(b) >= len(p) and all(_seg_covers(x, y) for x, y in zip(p, b, strict=False))
    if a and a[0] is None and None not in a[1:]:  # **/S: b must end with segments S covers
        s = a[1:]
        return len(b) >= len(s) and all(_seg_covers(x, y) for x, y in zip(s, b[len(b) - len(s) :], strict=True))
    if None not in a and None not in b and len(a) == len(b):
        return all(_seg_covers(x, y) for x, y in zip(a, b, strict=True))
    return False


def _ext(segs: tuple) -> str | None:
    """The literal extension of the last segment (`*.py`, `x.md`), or None when it is absent or has a wildcard."""
    if not segs or segs[-1] is None:
        return None
    toks = segs[-1]
    dot = max((i for i, t in enumerate(toks) if t == ("l", ".")), default=-1)
    tail = toks[dot + 1 :]
    return "".join(t[1] for t in tail).lower() if dot != -1 and tail and all(t[0] == "l" for t in tail) else None


def _disjoint1(a: tuple, b: tuple) -> bool:
    ta, tb = (_lit(s[0]) if s else None for s in (a, b))
    if ta is not None and tb is not None and ta.lower() != tb.lower():
        return True
    ea, eb = _ext(a), _ext(b)
    return ea is not None and eb is not None and ea != eb


def _alts(globs) -> list[tuple]:
    return [segs for g in globs for segs in _compile(g)]


@dataclass(frozen=True)
class Scope:
    globs: frozenset[str]

    ROOT: ClassVar[Scope]

    def normalized(self) -> Scope:
        """Brace-expanded, `./` and empty segments dropped, `**` collapses to ROOT, globs covered by another glob removed."""
        keep: dict[str, tuple] = {}
        for g in self.globs:
            for alt in _expand(g):
                segs = _alt_segments(alt)
                keep["/".join(segs) or "**"] = _compile("/".join(segs))[0] if segs else (None,)
        if "**" in keep:
            return Scope.ROOT
        out = [
            g
            for g, s in keep.items()
            if not any(g2 != g and _covers1(s2, s) and (not _covers1(s, s2) or g2 < g) for g2, s2 in keep.items())
        ]
        return Scope(frozenset(out))

    def union(self, other: Scope) -> Scope:
        return Scope(self.globs | other.globs).normalized()

    def covers(self, other: Scope) -> bool:
        """True only when provable that every path `other` matches is matched by `self`."""
        try:
            mine = _alts(self.globs)
            return all(any(_covers1(a, b) for a in mine) for b in _alts(other.globs))
        except ValueError:
            return False

    def disjoint(self, other: Scope) -> bool:
        """True only when provable that no path matches both: different literal top-level directories, or different literal extensions."""
        try:
            return all(_disjoint1(a, b) for a in _alts(self.globs) for b in _alts(other.globs))
        except ValueError:
            return False


Scope.ROOT = Scope(frozenset({"**"}))


def _split_commas(value: str) -> list[str]:
    parts: list[str] = []
    depth, cur = 0, []
    for c in value:
        depth += (c == "{") - (c == "}" and depth > 0)
        if c == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def scope_of(path: str, frontmatter: dict, kind: str) -> Scope:
    """Scope of the instruction file at repo-relative `path`.

    kind "nested": the file's directory (`dir/**`; ROOT at the top level); frontmatter globs, if any, narrow it beneath that directory.
    Any other kind (root, user, path-scoped, cursor-rule, claude-rule, ...): frontmatter `applyTo`, `globs`, `paths` (a string is split on
    commas outside braces, a list is used as is), else ROOT. `alwaysApply: true` means no narrowing. Bad patterns raise ValueError, so a scope
    never widens silently.
    """
    raw: list[str] = []
    for key in ("applyTo", "globs", "paths"):
        v = frontmatter.get(key)
        for item in [v] if isinstance(v, str) else (v if isinstance(v, list) else []):
            raw += _split_commas(item)
    p = path.replace("\\", "/").strip("/")
    prefix = p.rsplit("/", 1)[0] + "/" if kind == "nested" and "/" in p else ""
    if frontmatter.get("alwaysApply") is True or not raw:
        return Scope(frozenset({prefix + "**"})) if prefix else Scope.ROOT
    globs = frozenset(prefix + g.lstrip("/") for g in raw)
    for g in globs:
        _compile(g)  # validate now
    return Scope(globs).normalized()
