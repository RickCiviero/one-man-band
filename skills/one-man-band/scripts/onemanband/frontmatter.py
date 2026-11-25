"""A deliberately small YAML-frontmatter subset: flat keys, scalars, booleans, flow and block lists.

No YAML library: anchors, aliases, tags and nested mappings are rejected. Every regex is linear and every scan is one pass.
Error messages carry line numbers only, never keys or values.
"""

import re

MAX_KEYS = 64
MAX_ITEMS = 256
MAX_BYTES = 16 * 1024

_LINES = re.compile(r"[^\n]*\n|[^\n]+")
_KEY = re.compile(r"([A-Za-z_][\w.-]*)[ \t]*:(?:[ \t]+(.*))?")
_ITEM = re.compile(r"[ \t]*-(?:[ \t]+(.*))?")
_DQ = re.compile(r'(?:[^"\\]|\\.)*')
_SQ = re.compile(r"(?:[^']|'')*")
_ALIAS = re.compile(r"\*[A-Za-z0-9_-]+")  # a bare name is an alias; `*.py` and `**/*.ts` are globs
_BOOL = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}


class FrontmatterError(ValueError):
    pass


def _err(msg: str, no: int) -> FrontmatterError:
    return FrontmatterError(f"frontmatter line {no}: {msg}")


def _cut_comment(s: str, no: int) -> str:
    """Drop a trailing ` # comment`, honouring quotes; reject an unterminated quote."""
    q = ""
    i = 0
    while i < len(s):
        c = s[i]
        if q:
            if q == '"' and c == "\\":
                i += 1
            elif c == q:
                if q == "'" and s[i + 1 : i + 2] == "'":
                    i += 1
                else:
                    q = ""
        elif c in "'\"" and (i == 0 or s[i - 1] in " \t[,"):
            q = c
        elif c == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i].rstrip()
        i += 1
    if q:
        raise _err("unterminated quote", no)
    return s.rstrip()


def _str(tok: str, no: int) -> tuple[str, bool]:
    """One scalar token as (text, was_quoted)."""
    if tok[:1] in ("'", '"'):
        q, inner = tok[0], tok[1:-1]
        ok = len(tok) >= 2 and tok[-1] == q and (_DQ if q == '"' else _SQ).fullmatch(inner)
        if not ok:
            raise _err("bad quoted string", no)
        return (re.sub(r'\\(["\\])', r"\1", inner) if q == '"' else inner.replace("''", "'")), True
    if not tok or tok[0] in "&!|>{}[]%@`" or _ALIAS.fullmatch(tok) or ": " in tok or tok.endswith(":"):
        raise _err("unsupported YAML construct", no)
    return tok, False


def _flow(tok: str, no: int) -> list[str]:
    inner, items, q, start = tok[1:-1], [], "", 0
    i = 0
    while i <= len(inner):
        c = inner[i] if i < len(inner) else ","
        if q:
            if q == '"' and c == "\\":
                i += 1
            elif c == q:
                q = ""
        elif c in "'\"" and (i == start or inner[i - 1] in " \t"):
            q = c
        elif c == ",":
            part = inner[start:i].strip()
            start = i + 1
            if part:
                items.append(_str(part, no)[0])
            elif i < len(inner):
                raise _err("empty list item", no)
        i += 1
    return items


def parse(text: str) -> tuple[dict[str, str | bool | list[str]], str, int, bool]:
    lines = _LINES.findall(text)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return {}, text, 1, False
    close = next((i for i in range(1, len(lines)) if lines[i].rstrip("\r\n") == "---"), None)
    if close is None:
        return {}, text, 1, True  # tools disagree on an unclosed fence: record it, do not guess
    if sum(map(len, lines[1:close])) > MAX_BYTES:
        raise _err("block too large", 1)
    fields: dict[str, str | bool | list[str]] = {}
    cur: str | None = None
    cur_list: list[str] | None = None
    for no, raw in enumerate(lines[1:close], 2):
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _ITEM.fullmatch(line)
        if m:
            if cur is None:
                raise _err("list item without a key", no)
            val = _cut_comment((m.group(1) or "").strip(), no)
            if not val:
                raise _err("empty list item", no)
            if cur_list is None:
                cur_list = []
                fields[cur] = cur_list
            if len(cur_list) >= MAX_ITEMS:
                raise _err("too many list items", no)
            cur_list.append(_str(val, no)[0])
            continue
        m = _KEY.fullmatch(line)
        if not m:
            raise _err("unsupported line (nested mapping or bad syntax)", no)
        key = m.group(1)
        if key in fields:
            raise _err("duplicate key", no)
        if len(fields) >= MAX_KEYS:
            raise _err("too many keys", no)
        val = _cut_comment((m.group(2) or "").strip(), no)
        cur, cur_list = (None if val else key), None
        if not val:
            fields[key] = ""
        elif val[0] == "[":
            if val[-1] != "]":
                raise _err("unterminated list", no)
            items = _flow(val, no)
            if len(items) > MAX_ITEMS:
                raise _err("too many list items", no)
            fields[key] = items
        else:
            s, quoted = _str(val, no)
            fields[key] = s if quoted else _BOOL.get(s.lower(), s)
    return fields, "".join(lines[close + 1 :]), close + 2, False
