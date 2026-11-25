import re
import tomllib

import pytest
from onemanband.emit import md_escape, toml_str, yaml_str

HOSTILE = [
    ": x", "#c", "&a *a", "!!python/object:os.system", "\n- model: evil", "]]", "key: value\nother: v", "- ", "---", "...",
    "@x", "%TAG ! tag:x", "null", "true", "1e3", "~", " x", " ", "\x85", "﻿", 'quote"inside', "back\\slash",
    "😀 emoji", "tab\there", "ctl\x01\x7f", "'single'", "a: b: c", "{a: b}", "[1, 2]", "| literal", "> folded", "é ü ñ", "", " lead",
    "trail ", "line1\r\nline2", "\\u0041", "\\n", "x" * 5000,
]


_ESCAPES = {'"': '"', "\\": "\\", "n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}
_TOKEN = re.compile(r'[^"\\]|\\(?:u[0-9a-f]{4}|U[0-9a-f]{8}|["\\nrtbf])')


def _yaml_unquote(q):
    """Stdlib-only reader for the one scalar form yaml_str emits (a YAML 1.2 double-quoted string)."""
    assert len(q) >= 2 and q[0] == q[-1] == '"'
    out, body, i = [], q[1:-1], 0
    while i < len(body):
        m = _TOKEN.match(body, i)
        assert m, f"stray quote or backslash at {i} in {q!r}"  # anything else would end the scalar early
        t = m.group()
        out.append(t if len(t) == 1 else chr(int(t[2:], 16)) if t[1] in "uU" else _ESCAPES[t[1]])
        i = m.end()
    return "".join(out)


@pytest.mark.parametrize("s", HOSTILE)
def test_yaml_roundtrip_hostile(s):
    assert _yaml_unquote(yaml_str(s)) == s
    # one physical line per scalar, so a hostile value can never add keys or items to the document
    doc = f"- model: {yaml_str('opus')}\n  when: {yaml_str(s)}\n- model: next\n"
    assert doc.splitlines() == [f"- model: {yaml_str('opus')}", f"  when: {yaml_str(s)}", "- model: next"]
    assert len(doc.splitlines()) == 3


@pytest.mark.parametrize("s", HOSTILE)
def test_toml_roundtrip_hostile(s):
    assert tomllib.loads(f"k = {toml_str(s)}")["k"] == s
    assert tomllib.loads(f"[a]\nk = {toml_str(s)}\n[b]\nz = 1\n") == {"a": {"k": s}, "b": {"z": 1}}


def test_emitted_scalars_are_single_line():
    for s in HOSTILE:
        assert "\n" not in yaml_str(s) and "\n" not in toml_str(s)
        assert "\r" not in yaml_str(s) and " " not in yaml_str(s)


@pytest.mark.parametrize("s", HOSTILE)
def test_md_escape_neutralises_markup_and_newlines(s):
    out = md_escape(s)
    assert "\n" not in out and "\r" not in out
    for ch in "`*_[]<>#|":
        # an occurrence is safe only when preceded by an odd number of backslashes
        for m in re.finditer(re.escape(ch), out):
            backslashes = len(out[: m.start()]) - len(out[: m.start()].rstrip("\\"))
            assert backslashes % 2 == 1, (ch, out)


def test_md_escape_examples():
    assert md_escape("a *b* `c`\nd") == "a \\*b\\* \\`c\\` d"
    assert md_escape("<!-- x -->") == "\\<!-- x --\\>"
    assert md_escape("| a | b") == "\\| a \\| b"
    assert md_escape("back\\slash") == "back\\\\slash"
