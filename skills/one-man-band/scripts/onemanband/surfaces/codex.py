"""Codex resolver (spec 6.1): one file per directory from the root to the working directory, 32 KiB cap on the chain."""

import posixpath

from .. import paths
from ..view import ProjectView
from . import Activation, Collector, ResolveContext, read_user_why

NAME = "codex"


def resolve(view: ProjectView, ctx: ResolveContext) -> list[Activation]:
    out = Collector(NAME)
    rel_cwd = posixpath.normpath(ctx.cwd.resolve().relative_to(view.root.resolve()).as_posix())
    parts = [] if rel_cwd == "." else rel_cwd.split("/")
    dirs = ["/".join(parts[:i]) for i in range(len(parts) + 1)]
    names: list[str] = []
    for n in ("AGENTS.override.md", "AGENTS.md", *ctx.codex_fallbacks):
        if n in names:
            continue
        if "/" in n or "\\" in n or n in ("", ".", ".."):
            view.add("codex-fallback-invalid", n, "warn", "a fallback filename must be a bare file name")
            continue
        names.append(n)
    view.load_named(names)  # the fallback names are not in the registry: the view holds them only when asked

    winner = None  # the user-level file: $CODEX_HOME override, else AGENTS.md; not counted in the project cap
    for u in paths.tool_user_files(ctx.env, ctx.platform).get(NAME, []):
        text, why = read_user_why(view, u)  # a file that cannot be read says why (link, oversized, unreadable); only a blank one is `empty`
        if text is None:
            out.add(u.as_posix(), "not-loaded", reason=why)
        elif not text.strip():
            out.add(u.as_posix(), "not-loaded", reason="empty")
        elif winner:
            out.add(u.as_posix(), "shadowed", reason=f"overridden-by:{winner}")
        else:
            winner = u.name
            out.add(u.as_posix(), "always", reason="user")

    running, over, on_path = 0, False, set()
    for d in dirs:
        pre = f"{d}/" if d else ""
        present = [pre + n for n in names if pre + n in view.files]
        on_path.update(present)
        win = None
        for f in present:
            vf = view.files[f]
            if vf.empty:
                out.add(f, "not-loaded", reason="empty")
            elif win:
                out.add(f, "shadowed", reason=f"overridden-by:{posixpath.basename(win)}")
            else:
                win = f
                if not over and running + vf.size > ctx.codex_max_bytes:
                    over = True
                    view.add("codex-size-limit", f, "warn", f"the chain would pass {ctx.codex_max_bytes} bytes here; Codex stops adding files")
                if over:
                    out.add(f, "shadowed", reason="size-limit")
                else:
                    running += vf.size
                    out.add(f, "always")
    for f in sorted(view.files):  # below the working directory, or in a sibling: Codex never reads these
        if posixpath.basename(f) in names and f not in on_path:
            out.add(f, "not-loaded", reason="off-path")
    return out.items
