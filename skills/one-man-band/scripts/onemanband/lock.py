"""The lock file `.one-man-band.lock.json` (spec 6.2, 7.4, 10.2 S14): what a run wrote, which decisions the owner took, what was consolidated.
Schema 1, strict: unknown keys are rejected, the file is size-capped, and it holds no instruction text."""

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from . import __version__
from .safe_io import read_bytes_capped

NAME = ".one-man-band.lock.json"
MAX_LOCK = 256 * 1024
DISPOSITIONS = ("consolidated", "kept", "on-demand")
_SHA = re.compile(r"[0-9a-f]{64}")
_OPTIONS = {"claude_glue": ("none", "import"), "gemini_glue": ("import", "settings"), "keep_scoped": bool, "mode": ("lossless", "lean"),
            "user_level": ("off", "report", "analyze"), "claude_mode": ("claude-md-or-agents-md", "claude-md-and-agents-md", "claude-md")}


class LockError(ValueError):
    pass


@dataclass
class Lock:
    surfaces: list
    options: dict
    canonical: dict  # {path, sha256}
    glue: list  # [{path, sha256}]
    mirrors: list  # [{path, of}]
    private: list  # [{path, sha256}]
    decisions: list  # [{signature, kind, choice, text?}]
    excludes: list
    sources: list  # [{path, sha256, disposition}]
    schema: int = 1
    tool: str = "one-man-band"
    version: str = __version__


def _fail(where: str, why: str) -> LockError:
    return LockError(f"{where}: {why}")


def _obj(v, keys: set[str], where: str, optional: frozenset = frozenset()) -> dict:
    if not isinstance(v, dict):
        raise _fail(where, "expected an object")
    if extra := set(v) - keys - optional:
        raise _fail(where, f"unknown key {sorted(extra)[0]!r}")
    if missing := keys - set(v):
        raise _fail(where, f"missing key {sorted(missing)[0]!r}")
    return v


def _str(v, where: str, limit: int = 1000) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise _fail(where, "expected a short string")
    return v


def _path(v, where: str) -> str:
    p = _str(v, where, 4096)
    if not p or p.startswith("/") or "\\" in p or ":" in p or ".." in p.split("/"):
        raise _fail(where, "expected a path relative to the project")
    return p


def _sha(v, where: str) -> str:
    if not isinstance(v, str) or not _SHA.fullmatch(v):
        raise _fail(where, "expected a sha256 hex digest")
    return v


def _list(v, where: str, limit: int = 5000) -> list:
    if not isinstance(v, list) or len(v) > limit:
        raise _fail(where, "expected a list")
    return v


def loads(text: str) -> Lock:
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        raise _fail("lock", "not valid JSON") from None
    d = _obj(doc, {f for f in Lock.__dataclass_fields__}, "lock")
    if d["schema"] != 1 or isinstance(d["schema"], bool):
        raise _fail("schema", "only schema 1 is known")
    if d["tool"] != "one-man-band":
        raise _fail("tool", "not a One Man Band lock")
    _str(d["version"], "version", 40)
    for n, s in enumerate(_list(d["surfaces"], "surfaces")):
        _str(s, f"surfaces/{n}", 80)
    opts = d["options"]
    if not isinstance(opts, dict):
        raise _fail("options", "expected an object")
    for k, v in opts.items():
        allowed = _OPTIONS.get(k)
        if allowed is None:
            raise _fail("options", f"unknown key {k!r}")
        if (allowed is bool and not isinstance(v, bool)) or (allowed is not bool and v not in allowed):
            raise _fail(f"options/{k}", "unexpected value")
    c = _obj(d["canonical"], {"path", "sha256"}, "canonical")
    _path(c["path"], "canonical/path")
    _sha(c["sha256"], "canonical/sha256")
    for key in ("glue", "private"):
        for n, e in enumerate(_list(d[key], key)):
            e = _obj(e, {"path", "sha256"}, f"{key}/{n}")
            _path(e["path"], f"{key}/{n}/path")
            _sha(e["sha256"], f"{key}/{n}/sha256")
    for n, e in enumerate(_list(d["mirrors"], "mirrors")):
        e = _obj(e, {"path", "of"}, f"mirrors/{n}")
        _path(e["path"], f"mirrors/{n}/path")
        _path(e["of"], f"mirrors/{n}/of")
    for n, e in enumerate(_list(d["decisions"], "decisions")):
        e = _obj(e, {"signature", "kind", "choice"}, f"decisions/{n}", frozenset({"text"}))
        for k in ("signature", "kind", "choice"):
            _str(e[k], f"decisions/{n}/{k}", 200)
        if "text" in e:
            _str(e["text"], f"decisions/{n}/text", 240)
    for n, e in enumerate(_list(d["excludes"], "excludes")):
        _str(e, f"excludes/{n}", 4096)
    for n, e in enumerate(_list(d["sources"], "sources", 20000)):
        e = _obj(e, {"path", "sha256", "disposition"}, f"sources/{n}")
        _path(e["path"], f"sources/{n}/path")
        _sha(e["sha256"], f"sources/{n}/sha256")
        if e["disposition"] not in DISPOSITIONS:
            raise _fail(f"sources/{n}/disposition", "unexpected value")
    return Lock(**d)


def load(path: Path) -> Lock:
    """Read and validate a lock file. Raises LockError (a ValueError) for a bad one, OSError when it cannot be read or is over 256 KiB."""
    return loads(read_bytes_capped(Path(path), MAX_LOCK).decode("utf-8-sig", errors="replace"))


def dump(lock: Lock) -> str:
    return json.dumps(asdict(lock), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
