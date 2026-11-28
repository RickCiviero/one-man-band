"""Claude Code resolver (spec 6.1). Built from the spec; docs were not re-checked, so the registry entry stays `verified: false`."""

import json
import posixpath

from .. import frontmatter, imports, markdown, paths
from ..scope import glob_match
from ..view import CLAUDE_NAMES, SETTINGS, ProjectView
from . import Activation, Collector, ResolveContext, read_user, safe_scope

NAME = "claude-code"
AGENTS_NAMES = ("AGENTS.md", ".claude/AGENTS.md")


def _excludes(view: ProjectView) -> list[str]:
    pats: list[str] = []
    for f in SETTINGS:
        text = view.read(f)
        if text is None:
            continue
        try:
            data = json.loads(text)  # strict JSON: comments and trailing commas are rejected
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            view.add("settings-json-invalid", f, "warn", "not strict JSON; claudeMdExcludes ignored")
            continue
        got = data.get("claudeMdExcludes", [])
        if isinstance(got, list) and all(isinstance(x, str) for x in got):
            pats += got
        else:
            view.add("settings-json-invalid", f, "warn", "claudeMdExcludes must be a list of strings")
    return pats


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    rel_cwd = posixpath.normpath(ctx.cwd.resolve().relative_to(view.root.resolve()).as_posix())
    parts = [] if rel_cwd == "." else rel_cwd.split("/")
    dirs = ["/".join(parts[:i]) for i in range(len(parts) + 1)]  # "", "a", "a/b"
    pre = lambda d: f"{d}/" if d else ""  # noqa: E731
    pats = _excludes(view)
    case = not ctx.platform.startswith(("win", "darwin"))
    bad_globs: set[str] = set()
    loaded: set[str] = set()

    def excluded(f: str) -> bool:
        absolute = (view.root.resolve() / f).as_posix()
        for p in pats:
            try:
                if glob_match(p, f, case_sensitive=case) or glob_match(p, absolute, case_sensitive=case):
                    return True
            except ValueError:
                if p not in bad_globs:
                    bad_globs.add(p)
                    view.add("settings-json-invalid", ".claude/settings.json", "warn", "a claudeMdExcludes glob is invalid and is ignored")
        return False

    def note_comments(f: str) -> None:
        text = view.read(f)
        if text is None:
            return
        try:
            _, body, start, _ = frontmatter.parse(text)
        except frontmatter.FrontmatterError:
            body, start = text, 1
        n = sum(b.type == "html-comment" for b in markdown.segment(f, body, first_line=start))
        if n:
            view.add("html-comment-stripped", f, "info", f"{n} HTML comment block(s) are stripped by Claude Code")

    def expand(f: str, state: str) -> None:
        text = view.read(f)
        if text is None:
            return
        for e in imports.resolve(f, text, dialect="claude", root=view.root, read=view.read):
            if e.status == "ok":
                if e.target not in loaded:
                    loaded.add(e.target)
                    out.add(e.target, state, via=e.src)
                    note_comments(e.target)
            elif e.status == "too-deep":
                view.add("import-too-deep", e.src, "warn", f"{e.target} is {e.depth} hops deep; Claude Code will not load this")
                if e.target not in loaded:
                    out.add(e.target, "not-loaded", via=e.src, reason="import-too-deep")
            elif e.status == "cycle":
                view.add("import-cycle", e.src, "warn", f"import of {e.target} closes a cycle")
            elif e.status == "home":
                view.add("import-home", e.src, "warn", "import from the home directory is never read")
            elif e.status in ("outside-root", "absolute"):
                view.add("import-outside-root", e.src, "warn", f"import {e.target} points outside the project and is never read")

    def load(f: str, state: str, reason: str | None = None) -> None:
        if f in loaded:
            return
        loaded.add(f)
        if excluded(f):
            out.add(f, "not-loaded", reason="claudeMdExcludes")
            return
        out.add(f, state, reason=reason)
        if state == "always":
            note_comments(f)
            expand(f, state)

    # managed and user level first (the managed CLAUDE.md cannot be excluded)
    managed = paths.managed_claude_md(ctx.platform)
    if managed.is_file():
        out.add(managed.as_posix(), "always", reason="managed")
    for u in paths.tool_user_files(ctx.env, ctx.platform).get(NAME, []):
        state = "always"
        if u.name != "CLAUDE.md":  # a user rule: `paths` makes it scoped; one that cannot be read (a finding says why) or parsed is never `always`
            text = read_user(view, u)
            try:
                state = "scoped" if text is None or "paths" in frontmatter.parse(text)[0] else "always"
            except frontmatter.FrontmatterError:
                state = "scoped"
        out.add(u.as_posix(), state, reason="user")

    mode = ctx.claude_mode
    blockers = [f"{d}{n}" for d in map(pre, dirs) for n in CLAUDE_NAMES if f"{d}{n}" in view.files] + list(view.parent_claude_files)
    suppressed: list[str] = []
    for d in dirs:
        for n in CLAUDE_NAMES:
            if pre(d) + n in view.files:
                load(pre(d) + n, "always")
        for n in AGENTS_NAMES:
            f = pre(d) + n
            if f not in view.files:
                continue
            if mode == "claude-md-and-agents-md" or (mode == "claude-md-or-agents-md" and not blockers):
                load(f, "always")
            else:
                suppressed.append(f)

    for d in dirs:  # .claude/rules on the path
        for f in sorted(view.files):
            if not (f.startswith(pre(d) + ".claude/rules/") and f.endswith(".md")) or f in loaded:
                continue
            vf = view.files[f]
            if vf.broken or ("paths" in vf.frontmatter and safe_scope(view, f, {"paths": vf.frontmatter["paths"]}, "claude-rule") is None):
                load(f, "scoped", "frontmatter-scope-unusable")
            else:
                load(f, "scoped" if "paths" in vf.frontmatter else "always")

    for f in suppressed:
        if f not in loaded:
            out.add(f, "not-loaded", reason="claude-md-present" if mode == "claude-md-or-agents-md" else "mode-claude-md")
            if mode == "claude-md-or-agents-md":
                view.add("claude-agents-md-suppressed", f, "warn", "Claude Code skips it because of: " + ", ".join(blockers))

    for f in sorted(view.files):  # subdirectory files load when Claude reads a file there
        d, name = posixpath.dirname(f), posixpath.basename(f)
        if name in ("CLAUDE.md", "AGENTS.md") and d not in dirs and f not in loaded:
            loaded.add(f)
            if excluded(f):
                out.add(f, "not-loaded", reason="claudeMdExcludes")
            else:
                out.add(f, "on-demand")
    return out.items
