"""Copilot resolvers (spec 6.1): four surfaces that share the repository files and read different subsets of them.

Built from the docs read on 2026-11-25 (see registry.json); `verified` stays false until the canary probe (Task 18) agrees.
"""

import hashlib
from dataclasses import dataclass

from .. import frontmatter, paths
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, add_load, expand_imports, matches_touched, read_user_why, safe_scope, where

REPO_WIDE = ".github/copilot-instructions.md"
INSTRUCTIONS = ".github/instructions/"


@dataclass(frozen=True)
class _Surface:
    sid: str
    root_only: tuple[str, ...] = ()  # read at the repository root only
    walked: tuple[str, ...] = ()  # also read in the working directory, the directories between and on the path of each touched file
    imports: bool = False  # `@relative` includes (the dialect itself limits them to three file names)
    dedupe: bool = False  # identical copies are read once
    user: bool = False


_VSCODE = _Surface("copilot-vscode", root_only=(REPO_WIDE,), walked=("AGENTS.md",), user=True)
_CLI = _Surface("copilot-cli", walked=(REPO_WIDE, "AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md", "GEMINI.md"), imports=True, dedupe=True, user=True)
_GITHUB = _Surface("copilot-github", root_only=(REPO_WIDE, "AGENTS.md", "CLAUDE.md", "GEMINI.md", "REVIEW.md"))
_ONLY = _Surface("copilot-instructions-only", root_only=(REPO_WIDE,))


def _norm_sha(text: str) -> str:
    """Hash of the text after line-ending normalisation; the file reader has already dropped a BOM.
    [builder call: the docs do not say what "identical" means; the probe decides]"""
    return hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()


def _path_state(view: ProjectView, f: str, fm: dict, broken: bool, touched: list[str], platform: str) -> tuple[str, str | None]:
    """State of a path-specific `.instructions.md`: `applyTo` makes it scoped; a malformed one is never widened; none means manual."""
    if broken:
        return "scoped", "frontmatter-scope-unusable"
    if "applyTo" not in fm:
        return "manual", "no-applyTo"
    scope = safe_scope(view, f, {"applyTo": fm["applyTo"]}, "scoped")
    if scope is None:
        return "scoped", "frontmatter-scope-unusable"
    return "scoped", "matches-touched" if matches_touched(scope.globs, touched, platform) else None


def _resolve(s: _Surface, view: ProjectView, ctx: ResolveContext, path_specific: bool = True) -> list[Activation]:
    out = Collector(s.sid)
    w = where(view, ctx)
    native: set[str] = set()  # files read by the walk itself, as opposed to through an import
    first: dict[str, str] = {}  # normalised hash -> the first file with that text

    def load(f: str, text: str, reason: str | None = None, includes: bool = True) -> None:
        native.add(f)
        h = _norm_sha(text) if s.dedupe else None
        if h is not None and h in first and not out.first_load(f):  # identical copies in different files, documented for the CLI
            out.add(f, "always", dup_of=first[h], reason="identical-copy")  # one copy is read, so this copy's own includes are not followed
            return
        if h is not None:
            first.setdefault(h, f)
        add_load(view, out, f, "always", reason=reason)  # a file an import already read is a double load, not a copy
        if s.imports and includes:
            expand_imports(view, out, f, "always", "copilot-cli")

    if s.user:
        for u in paths.tool_user_files(ctx.env, ctx.platform).get(s.sid, []):
            f = u.as_posix()
            text, why = read_user_why(view, u)  # a file that cannot be read says why (link, oversized, unreadable), in a finding too
            if text is None:
                out.add(f, "not-loaded", reason=why)
                continue
            if u.name == "copilot-instructions.md":
                load(f, text, "user", includes=False)
            elif u.name.endswith(".instructions.md"):
                try:
                    fm, _, _, broken = frontmatter.parse(text)
                except frontmatter.FrontmatterError:
                    fm, broken = {}, True
                if broken:
                    view.add("frontmatter-broken", f, "warn", "frontmatter is unclosed or unsupported")
                state, reason = _path_state(view, f, fm, broken, w.touched, ctx.platform)
                out.add(f, state, reason=reason or "user")

    for d in w.active if s.walked else [""]:
        pre = f"{d}/" if d else ""
        for n in s.walked if d else (*s.root_only, *s.walked):
            f = pre + n
            if f in view.files and f not in native:
                load(f, view.read(f) or "", "code-review-only" if n == "REVIEW.md" else None)

    for f in sorted(view.files):  # `.github/instructions/` at the root only (the CLI also skips the directories between)
        if not (f.startswith(INSTRUCTIONS) and f.endswith(".instructions.md")):
            continue
        if not path_specific:
            out.add(f, "not-loaded", reason="path-specific-unsupported")
            continue
        vf = view.files[f]
        state, reason = _path_state(view, f, vf.frontmatter, vf.broken, w.touched, ctx.platform)
        add_load(view, out, f, state, reason=reason)

    if s.walked:  # nested files: read when the work reaches their directory
        for f in sorted(view.files):
            if f not in native and any(f == n or f.endswith("/" + n) for n in s.walked):
                add_load(view, out, f, "on-demand")
    return out.items


def resolve_vscode(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    return _resolve(_VSCODE, view, ctx)


def resolve_cli(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    return _resolve(_CLI, view, ctx)


def resolve_github(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    return _resolve(_GITHUB, view, ctx)


def resolve_instructions_only(view: ProjectView, ctx: ResolveContext, *, with_path_specific: bool = False) -> list[Activation]:
    """`with_path_specific` is for Visual Studio, JetBrains and Xcode; GitHub.com chat, Eclipse and VS Code code review ignore `.instructions.md`."""
    return _resolve(_ONLY, view, ctx, with_path_specific)
