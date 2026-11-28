"""Gemini CLI resolver (spec 6.1): GEMINI.md (or the names in `context.fileName`) in the workspace and its parents, `@file` imports inlined."""

import json
import posixpath

from .. import paths
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, add_load, expand_imports, read_noting, read_user, where

NAME = "gemini-cli"
DEFAULT = ("GEMINI.md",)
MAX_NAMES = 16


def _bad_name(n: str) -> bool:
    """A name is a bare file name of at most 255 bytes. `:` is out (a Windows drive-relative name). Checked before any stat call."""
    try:
        size = len(n.encode("utf-8"))
    except UnicodeEncodeError:  # a lone surrogate from a JSON \ud800 escape
        return True
    return size > 255 or "/" in n or "\\" in n or ":" in n or "\x00" in n or n in ("", ".", "..")


def _names(view: ProjectView, ctx: ResolveContext) -> list[str]:
    """`context.fileName` from the project settings, else the user settings, else GEMINI.md [builder call: the project file wins].

    Each settings file is read on its own, both always: a file with a problem gets its own finding and counts for nothing, the other
    one still counts. Strict JSON only: JSONC (comments, trailing commas) is a finding and is never guessed at.
    """
    user = paths.home_dir(ctx.env) / ".gemini" / "settings.json"
    chosen: list[str] = []
    project, personal = read_noting(view, ".gemini/settings.json"), read_user(view, user, missing_ok=True)
    for label, text in ((".gemini/settings.json", project), (user.as_posix(), personal)):
        if text is None:
            continue
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            view.add("jsonc-settings", label, "warn", "settings are not strict JSON (comments or trailing commas?); context.fileName is ignored")
            continue
        block = data.get("context", {}) if isinstance(data, dict) else None
        if not isinstance(block, dict):
            view.add("settings-json-invalid", label, "warn", "settings must be an object with an object `context`; context.fileName is ignored")
            continue
        raw = block.get("fileName")
        if raw is None:
            continue
        names = [raw] if isinstance(raw, str) else raw
        if not (isinstance(names, list) and names and all(isinstance(n, str) for n in names)):
            view.add("settings-json-invalid", label, "warn", "context.fileName must be a string or a list of strings")
            continue
        names = list(dict.fromkeys(names))
        if len(names) > MAX_NAMES:
            view.add("gemini-filename-invalid", label, "warn", f"too many names ({len(names)}); only the first {MAX_NAMES} are used")
            names = names[:MAX_NAMES]
        good = []
        for n in names:
            if _bad_name(n):
                view.add("gemini-filename-invalid", label, "warn", "a context.fileName entry must be a bare name of at most 255 bytes, without `:`")
            else:
                good.append(n)
        chosen = chosen or good
    return chosen or list(DEFAULT)


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    names = _names(view, ctx)
    view.load_named(names)  # names from the settings are not in the registry: the view holds them only when asked
    w = where(view, ctx)
    gem = paths.home_dir(ctx.env) / ".gemini"
    for n in names:  # the global file comes first in the prompt
        u = gem / n
        try:
            if u.is_file():
                out.add(u.as_posix(), "always", reason="user")
        except OSError:  # a name that passed the checks can still be one the file system cannot look up
            view.add("gemini-filename-invalid", u.as_posix(), "warn", "the file system cannot look this name up")
    native: set[str] = set()
    for d in w.active:  # the workspace and its parents, plus the directories a touched file sits in (loaded just in time)
        for n in names:
            # shortcut: only .md and .mdc names can be in view.files, so a project file under any other name is never reported as loaded;
            # widen view.is_candidate (Task 8 or 9) when such names matter
            f = f"{d}/{n}" if d else n
            if f in view.files:
                native.add(f)
                add_load(view, out, f, "always")
                expand_imports(view, out, f, "always", "gemini")
    for f in sorted(view.files):  # loaded when a tool touches a file in that directory
        if posixpath.basename(f) in names and f not in native:
            add_load(view, out, f, "on-demand")
            expand_imports(view, out, f, "on-demand", "gemini")
    return out.items
