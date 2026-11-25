"""Gemini CLI resolver (spec 6.1): GEMINI.md (or the names in `context.fileName`) in the workspace and its parents, `@file` imports inlined."""

import json
import posixpath

from .. import paths
from ..safe_io import read_text
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, expand_imports, where

NAME = "gemini-cli"
DEFAULT = ("GEMINI.md",)


def _names(view: ProjectView, ctx: ResolveContext) -> list[str]:
    """`context.fileName` from the project settings, else the user settings, else GEMINI.md [builder call: the project file wins].

    Strict JSON only: JSONC (comments, trailing commas) is a finding and is never guessed at; a settings file with a problem ends the search.
    """
    user = paths.home_dir(ctx.env) / ".gemini" / "settings.json"
    try:
        user_text = read_text(user)
    except OSError:
        user_text = None
    for label, text in ((".gemini/settings.json", view.read(".gemini/settings.json")), (user.as_posix(), user_text)):
        if text is None:
            continue
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            view.add("jsonc-settings", label, "warn", "settings are not strict JSON (comments or trailing commas?); context.fileName is ignored")
            return list(DEFAULT)
        block = data.get("context", {}) if isinstance(data, dict) else None
        if not isinstance(block, dict):
            view.add("settings-json-invalid", label, "warn", "settings must be an object with an object `context`; context.fileName is ignored")
            return list(DEFAULT)
        raw = block.get("fileName")
        if raw is None:
            continue
        names = [raw] if isinstance(raw, str) else raw
        if not (isinstance(names, list) and names and all(isinstance(n, str) for n in names)):
            view.add("settings-json-invalid", label, "warn", "context.fileName must be a string or a list of strings")
            return list(DEFAULT)
        good: list[str] = []
        for n in names:
            if "/" in n or "\\" in n or n in ("", ".", ".."):
                view.add("gemini-filename-invalid", label, "warn", "a context.fileName entry must be a bare file name")
            elif n not in good:
                good.append(n)
        return good or list(DEFAULT)
    return list(DEFAULT)


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    names = _names(view, ctx)
    w = where(view, ctx)
    loaded: set[str] = set()
    gem = paths.home_dir(ctx.env) / ".gemini"
    for n in names:  # the global file comes first in the prompt
        if (gem / n).is_file():
            out.add((gem / n).as_posix(), "always", reason="user")
    for d in w.active:  # the workspace and its parents, plus the directories a touched file sits in (loaded just in time)
        for n in names:
            f = f"{d}/{n}" if d else n
            if f in view.files and f not in loaded:
                loaded.add(f)
                out.add(f, "always")
                expand_imports(view, out, f, "always", "gemini", loaded)
    for f in sorted(view.files):  # loaded when a tool touches a file in that directory
        if posixpath.basename(f) in names and f not in loaded:
            loaded.add(f)
            out.add(f, "on-demand")
            expand_imports(view, out, f, "on-demand", "gemini", loaded)
    return out.items
