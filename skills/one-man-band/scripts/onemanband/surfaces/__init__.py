"""Resolvers: which files a surface loads, when, and in which order. Types shared by every resolver live here."""

import os
import posixpath
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Literal

from .. import frontmatter, imports
from ..safe_io import has_link_below, read_text
from ..scope import Scope, _split_commas, glob_match, scope_of
from ..view import ProjectView


@dataclass(frozen=True)
class Activation:
    file: str  # repo-relative, or absolute for user and managed files
    surface: str
    state: str  # always | scoped | on-demand | manual | shadowed | not-loaded
    via: str | None = None  # the importing file
    order: int = 0
    dup_of: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ResolveContext:
    cwd: Path
    touched: tuple[Path, ...] = ()
    claude_mode: Literal["claude-md-or-agents-md", "claude-md-and-agents-md", "claude-md"] = "claude-md-or-agents-md"
    codex_fallbacks: tuple[str, ...] = ()
    codex_max_bytes: int = 32768
    env: Mapping = field(default_factory=dict)
    platform: str = sys.platform


Resolver = Callable[[ProjectView, ResolveContext], list[Activation]]


LOADING = ("always", "scoped", "on-demand", "manual")  # the states in which a file is read when its conditions hold


class Collector:
    """Builds the activation list and numbers it in load order."""

    def __init__(self, surface: str) -> None:
        self.surface, self.items = surface, []
        self._first: dict[str, Activation] = {}  # the first activation of each file that is read in some state
        self._seen: set[str] = set()

    def add(self, file: str, state: str, *, via: str | None = None, dup_of: str | None = None, reason: str | None = None) -> None:
        a = Activation(file, self.surface, state, via, len(self.items), dup_of, reason)
        self.items.append(a)
        self._seen.add(file)
        if state in LOADING:
            self._first.setdefault(file, a)

    def first_load(self, file: str) -> Activation | None:
        return self._first.get(file)

    def has(self, file: str) -> bool:
        return file in self._seen


def safe_scope(view: ProjectView, path: str, fm: dict, kind: str) -> Scope | None:
    """scope_of, but a malformed value (wrong type, empty, dot-only, bad glob) records a finding and returns None, never ROOT."""
    try:
        if fm.get("alwaysApply") is not True:
            for key in ("applyTo", "globs", "paths"):
                if key not in fm:
                    continue
                v = fm[key]
                items = [v] if isinstance(v, str) else v
                if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                    raise TypeError(key)
                parts = [p for i in items for p in _split_commas(i)]
                if not parts or any(not p.strip("./ ") for p in parts):
                    raise ValueError(key)
        return scope_of(path, fm, kind)
    except (ValueError, TypeError):
        view.add("frontmatter-scope-unusable", path, "warn", "scope in the frontmatter is malformed; treated as scoped, never widened")
        return None


@dataclass(frozen=True)
class Where:
    cwd_dirs: list[str]  # repo-relative directories from the root down to the working directory; "" is the root
    touched: list[str]  # repo-relative paths of the touched files that lie inside the root
    active: list[str]  # cwd_dirs plus the directories on the way to each touched file, root first, no repeats


def dirs_to(rel_dir: str) -> list[str]:
    parts = [] if rel_dir in ("", ".") else rel_dir.split("/")
    return ["/".join(parts[:i]) for i in range(len(parts) + 1)]


def where(view: ProjectView, ctx: ResolveContext) -> Where:
    """Working directory and touched files relative to the root. A `cwd` outside the root raises ValueError, as for Codex."""
    root = view.root.resolve()
    cwd_dirs = dirs_to(posixpath.normpath(ctx.cwd.resolve().relative_to(root).as_posix()))
    touched: list[str] = []
    for p in ctx.touched:
        p = Path(p) if Path(p).is_absolute() else view.root / p
        try:
            touched.append(posixpath.normpath(p.resolve().relative_to(root).as_posix()))
        except ValueError:
            continue  # outside the project: no instruction file of this project depends on it
    active = list(cwd_dirs)
    for t in touched:
        active += [d for d in dirs_to(posixpath.dirname(t)) if d not in active]
    return Where(cwd_dirs, touched, active)


def matches_touched(globs: Iterable[str], touched: list[str], platform: str) -> bool:
    case = not platform.startswith(("win", "darwin"))
    for g in globs:
        for t in touched:
            try:
                if glob_match(g, t, case_sensitive=case):
                    return True
            except ValueError:
                pass  # safe_scope vetted the globs; a path that cannot be matched is simply no match
    return False


def _how(via: str | None) -> str:
    return f"imported by {via}" if via else "read directly"


def add_load(view: ProjectView, out: Collector, f: str, state: str, *, via: str | None = None, reason: str | None = None) -> None:
    """Add the activation of a file the surface reads. When it already reads that file (an import plus a native load, or two imports)
    the new activation is kept, with reason `double-load` and a `double-load` finding: a repeated load counts as a duplicate until a
    probe shows the tool de-duplicates it (spec, Review Focus 2). `dup_of` stays None here: the documented de-duplication is for
    identical copies in different files, which the Copilot CLI resolver models itself.
    """
    first = out.first_load(f) if state in LOADING else None
    if first:
        detail = f"loaded twice ({_how(first.via)} and {_how(via)}); a duplicate until a probe shows {out.surface} de-duplicates it"
        view.add("double-load", f, "warn", detail)
        reason = "double-load"
    out.add(f, state, via=via, reason=reason)


_UNREAD = {"link": "symlink or junction skipped", "oversized": "file is over 1 MiB and is skipped", "unreadable": "exists but is not a readable file"}


def read_noting(view: ProjectView, rel: str) -> str | None:
    """`view.read` for a file that is not a view candidate (`.cursorrules`, `.gemini/settings.json`): when it cannot be read, say why.
    A missing file is not a finding."""
    text = view.read(rel)
    if text is None and (why := view.unread(rel)):
        view.add(why, rel, "warn", _UNREAD[why])
    return text


CAP = 1_048_576  # the per-file cap of the project reader


def is_dir(view: ProjectView, rel: str) -> bool:
    """True when `rel` is a directory of the project, not a link to one: a view file lies under it, or the disk says so (a directory holding no
    .md file, say only `.txt` rules, shows nothing in the view). A stat, not a read, and a symlink or junction is never followed: it is not a
    directory here, so `read_noting` reports it as a `link` and the name counts as present but skipped."""
    if any(f.startswith(rel + "/") for f in view.files):
        return True
    target = view.root / rel
    try:
        return target.is_dir() and not has_link_below(target, view.root)
    except OSError:  # `is_dir` swallows only some errnos; a name the file system cannot look up is not a directory of ours
        return False


def exists(view: ProjectView, rel: str) -> bool:
    """True when something is at `rel`: a view file, or any entry on disk (a link, an oversized or an unreadable file, which the view does not
    hold). A stat, not a read."""
    return rel in view.files or os.path.lexists(view.root / rel)


def read_user(view: ProjectView, path: Path) -> str | None:
    """The text of a user-level file. It lies outside the project root, so `view.read` cannot serve it; the cap is the project reader's.
    When it cannot be read a finding says why (`oversized`, else `unreadable`) and the result is None."""
    try:
        return read_text(path, max_bytes=CAP)
    except OSError:
        try:
            big = path.stat().st_size > CAP
        except OSError:
            big = False
        why = "oversized" if big else "unreadable"
        view.add(why, path.as_posix(), "warn", _UNREAD[why])
        return None


def parse_noting(view: ProjectView, f: str, text: str) -> tuple[dict, bool]:
    """Frontmatter of a file that is not in the view (a user-level file) as (fields, broken); trouble gives the finding the view gives its files."""
    try:
        fm, _, _, broken = frontmatter.parse(text)
    except frontmatter.FrontmatterError:
        fm, broken = {}, True
    if broken:
        view.add("frontmatter-broken", f, "warn", "frontmatter is unclosed or unsupported")
    return fm, broken


def expand_imports(view: ProjectView, out: Collector, src: str, state: str, dialect: str) -> list[str]:
    """Follow the `@` imports of `src` for a dialect other than Claude's. Each target is added in its parent's state, via the parent;
    one the surface already reads is a double load (see add_load). Cycles and too-deep chains are cut by `imports.resolve`.

    Returns every readable target (repeats included), so a caller can add up what was inlined.
    """
    text = view.read(src)
    if text is None:
        return []
    got: list[str] = []
    for e in imports.resolve(src, text, dialect=dialect, root=view.root, read=view.read):
        if e.status == "ok":
            got.append(e.target)
            add_load(view, out, e.target, state, via=e.src)
        elif e.status == "too-deep":
            view.add("import-too-deep", e.src, "warn", f"{e.target} is {e.depth} hops deep; the import is not followed")
            if not out.has(e.target):
                out.add(e.target, "not-loaded", via=e.src, reason="import-too-deep")
        elif e.status == "cycle":
            view.add("import-cycle", e.src, "warn", f"import of {e.target} closes a cycle")
        elif e.status == "home":
            view.add("import-home", e.src, "warn", "import from the home directory is not followed")
        elif e.status in ("outside-root", "absolute"):
            view.add("import-outside-root", e.src, "warn", f"import {e.target} points outside the project and is never read")
    return got


from . import antigravity, claude_code, cline, codex, copilot, cursor, gemini, generic, windsurf, zed  # noqa: E402  (after the types they import)

RESOLVERS: dict[str, Resolver] = {
    "claude-code": claude_code.resolve,
    "codex": codex.resolve,
    "copilot-vscode": copilot.resolve_vscode,
    "copilot-cli": copilot.resolve_cli,
    "copilot-github": copilot.resolve_github,
    "copilot-instructions-only": copilot.resolve_instructions_only,
    "cursor": cursor.resolve,
    "gemini-cli": gemini.resolve,
    "antigravity": antigravity.resolve,
    "windsurf": windsurf.resolve,
    "zed": zed.resolve,
    "cline": cline.resolve,
    **{sid: partial(generic.resolve, surface=sid) for sid in generic.IDS},  # opencode, amp, kiro, junie and Tier 3: the registry drives them
}
