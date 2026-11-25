"""Literal extraction: the exact strings (commands, paths, flags, versions...) a rule must preserve.

Every regex is linear: single quantifiers over disjoint classes, with lookbehinds so a match can only start at a run's beginning.
"""

import re

from .textutil import number_words_to_digits

_SPAN = re.compile(r"`([^`\n]+)`")
_URL = re.compile(r"https?://[^\s`<>]+")
_HOME = re.compile(r"(?<![\w\-./~])~/[\w\-./]+")
_WIN = re.compile(r"(?<!\w)[A-Za-z]:\\[\w\-.\\]+")
_PATH = re.compile(r"(?<![\w\-./~])[\w\-.]+(?:/[\w\-.]+)+")
_DOT = re.compile(r"(?<![\w\-./~])\.[A-Za-z][\w\-]*(?:\.[\w\-]+)*(?![\w\-/]|\.[\w\-])")
_FLAG = re.compile(r"(?<![\w\-/])(?:--[A-Za-z][\w\-]*|-[A-Za-z]{1,3})(?![\w\-])")
_ENV = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
_VER = re.compile(r"(?<![\w.])v?\d+(?:\.\d+)+")
_AT = re.compile(r"@\d+(?:\.\d+)*")
_IMPORT = re.compile(r"@import[ \t]+['\"]?([^\s'\";]+)")
_UNIT = re.compile(
    r"(?<![\w.])(\d{1,9}(?:\.\d{1,9})?)[ -]?(spaces?|tabs?|characters?|chars?|lines?|words?|ms|mb|kb|gb"
    r"|seconds?|secs?|minutes?|mins?|hours?|days?|s|h)\b",
    re.I,
)
_WS = re.compile(r"\s+")
_LETTER = re.compile(r"[A-Za-z]")

PATTERNS = (_SPAN, _URL, _HOME, _WIN, _PATH, _DOT, _FLAG, _ENV, _VER, _AT, _IMPORT, _UNIT, _WS, _LETTER)

_STEMS = tuple((k, k) for k in ("char", "space", "tab", "line", "word", "day", "min")) + (("hour", "h"), ("sec", "s"))


def _stem(unit: str) -> str:
    u = unit.lower()
    if u in ("ms", "mb", "kb", "gb"):
        return u
    return next((v for k, v in _STEMS if u.startswith(k)), u)


def _units(s: str) -> str:
    return _UNIT.sub(lambda m: f"{m[1]} {_stem(m[2])}", s)


def _clean(lit: str) -> str:
    return number_words_to_digits(lit.replace("`", "")).strip().rstrip(".,;:!?").strip()


def extract(s: str) -> frozenset[str]:
    out: set[str] = set()
    outside: list[str] = []
    fenced = False
    for line in s.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced:
            out.add(_clean(line))
        else:
            outside.append(line)
    text = "\n".join(outside)
    found = [m[1] for m in _SPAN.finditer(text)] + [m[1] for m in _IMPORT.finditer(text)]
    found += [m.group().rstrip(".,;:!?)\"'") for m in _URL.finditer(text)]  # shortcut: URLs with a closing ")" lose it
    for rx in (_HOME, _WIN, _DOT, _FLAG, _ENV, _VER, _AT):
        found += [m.group() for m in rx.finditer(text)]
    for m in _PATH.finditer(text):
        p = m.group().rstrip(".,;:!?")
        last = p.rsplit("/", 1)[-1]
        if p.startswith(".") or ("." in last and _LETTER.search(last)):  # bare "and/or" or "1/2" is not a path
            found.append(p)
    out.update(_clean(x) for x in found)
    out.update(f"{m[1]} {_stem(m[2])}" for m in _UNIT.finditer(number_words_to_digits(text)))
    out.discard("")
    return frozenset(out)


def _flat(s: str) -> str:
    return _units(number_words_to_digits(_WS.sub(" ", s.replace("`", "")))).strip()


def contains(text: str, literal: str) -> bool:
    return _flat(literal) in _flat(text)
