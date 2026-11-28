"""Antigravity resolver (spec 6.1): from the workspace up to the repo root and never below it; rules are flat; only `@[label](path)` inlines.

Any file over 24,000 bytes after include expansion is cut there (finding `truncated:antigravity`). A rule with a missing or invalid `trigger`
(or without the description or globs its trigger needs) is silently dropped by the tool: `not-loaded` plus `antigravity-rule-discarded`.
"""

from .. import frontmatter, paths
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, add_load, expand_imports, matches_touched, read_user_why, safe_scope, where

NAME = "antigravity"
LIMIT = 24_000
TRIGGERS = {"always_on": "always", "model_decision": "on-demand", "glob": "scoped", "manual": "manual"}
FILES = ("AGENTS.md", "GEMINI.md", ".agents/AGENTS.md", ".agents/GEMINI.md")
RULE_DIRS = (".agents/rules/", ".agent/rules/")  # the second is the legacy spelling


def _classify(f: str) -> tuple[str, int, str] | None:
    """(base directory, pattern index, kind) of a file Antigravity knows, else None. kind: file, rule or nested-rule."""
    g = "/" + f
    for i, r in enumerate(RULE_DIRS):
        at = g.find("/" + r)
        if at != -1 and g.endswith(".md"):
            return g[1:at], len(FILES) + i, "nested-rule" if "/" in g[at + 1 + len(r) :] else "rule"
    for i, n in sorted(enumerate(FILES), key=lambda p: -len(p[1])):  # `.agents/AGENTS.md` before `AGENTS.md`
        if g.endswith("/" + n):
            return g[1 : len(g) - len(n) - 1], i, "file"
    return None


def _rule(view: ProjectView, f: str, fm: dict, broken: bool, touched: list[str], platform: str) -> tuple[str, str | None]:
    t = fm.get("trigger")
    state = TRIGGERS.get(t) if isinstance(t, str) else None
    ok = bool(state) and not broken
    if ok and t == "model_decision":
        ok = isinstance(fm.get("description"), str) and bool(fm["description"].strip())  # the docs: a description is required
    if ok and t == "glob":
        ok = fm.get("globs") not in (None, "", [])  # the docs: patterns are required
    if not ok or state is None:
        view.add("antigravity-rule-discarded", f, "warn", "missing or invalid trigger, description or globs; Antigravity drops this rule")
        return "not-loaded", "antigravity-rule-discarded"
    if t == "glob":
        scope = safe_scope(view, f, {"globs": fm["globs"]}, "antigravity-rule")
        if scope is None:
            return "scoped", "frontmatter-scope-unusable"
        return "scoped", "matches-touched" if matches_touched(scope.globs, touched, platform) else None
    return state, None


def _body_size(view: ProjectView, f: str) -> int:
    text = view.read(f) or ""
    try:
        text = frontmatter.parse(text)[1]  # an included file's frontmatter is stripped
    except frontmatter.FrontmatterError:
        pass
    return len(text.encode("utf-8"))


def _check_size(view: ProjectView, f: str, size: int) -> None:
    if size > LIMIT:
        view.add("truncated:antigravity", f, "warn", f"{size} bytes after includes; Antigravity cuts it at byte offset {LIMIT}")


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    w = where(view, ctx)  # `touched` only matters for `glob` rules: files below the workspace load nothing
    cwd, ws = w.cwd_dirs[-1], set(w.cwd_dirs)
    native: set[str] = set()  # files the walk evaluated itself, as opposed to files only an import reached

    gem = paths.home_dir(ctx.env) / ".gemini"
    for u in paths.tool_user_files(ctx.env, ctx.platform).get(NAME, []):  # global files: user level
        f = u.as_posix()
        text, why = read_user_why(view, u)  # a file that cannot be read says why (link, oversized, unreadable), in a finding too
        if text is None:
            out.add(f, "not-loaded", reason=why)
            continue
        rel = u.relative_to(gem).parts
        state, reason = "always", None
        if rel[:2] == ("config", "rules"):
            if len(rel) > 3:
                out.add(f, "not-loaded", reason="nested-rule")
                continue
            try:
                fm, _, _, broken = frontmatter.parse(text)
            except frontmatter.FrontmatterError:
                fm, broken = {}, True
            if broken:
                view.add("frontmatter-broken", f, "warn", "frontmatter is unclosed or unsupported")
            state, reason = _rule(view, f, fm, broken, w.touched, ctx.platform)
        out.add(f, state, reason=reason or "user")
        if state != "not-loaded":
            _check_size(view, f, len(text.encode("utf-8")))  # user files have no include syntax

    known = [(c[0].count("/") + 1 if c[0] else 0, c[1], f, c) for f in sorted(view.files) if (c := _classify(f))]
    for _, _, f, (base, _, kind) in sorted(known):  # from the repo root down to the workspace
        if kind == "nested-rule" or base not in ws:
            continue
        native.add(f)
        vf = view.files[f]
        state, reason = "always", None
        if kind == "rule":
            state, reason = _rule(view, f, vf.frontmatter, vf.broken, w.touched, ctx.platform)
        add_load(view, out, f, state, reason=reason)  # a file an import already inlined is a double load
        if state != "not-loaded":
            inlined = expand_imports(view, out, f, state, "antigravity")
            # shortcut: each import edge counts once and the `@[label](path)` text is not subtracted; exact offsets need the real expansion
            _check_size(view, f, vf.size + sum(_body_size(view, t) for t in inlined))

    for _, _, f, (base, _, kind) in sorted(known):  # known files the surface does not read from this workspace
        if f in native or out.first_load(f):  # evaluated above, or inlined by an import
            continue
        below = not cwd or base == cwd or base.startswith(cwd + "/")
        out.add(f, "not-loaded", reason="nested-rule" if kind == "nested-rule" else "below-workspace" if below else "off-path")
    return out.items
