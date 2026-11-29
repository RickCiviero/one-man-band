"""Fixture world for the renderer and writer tests: a repo on disk, its scan, and one fixed draft."""

from fs_support import build
from onemanband.model import Draft, Item, ScopedGroup, Verbatim
from onemanband.scan import scan
from onemanband.writers import GlueOptions

TABLE = "| a | b |\n|---|---|\n| 1 | 2 |"


def item(n, text, modality="must"):
    return Item(f"I{n}", text, (f"R{n}",), modality)


def do_scan(root, tmp_path, surfaces=None, keep_scoped=False):
    return scan(
        root, surfaces=surfaces, mode="lossless", keep_scoped=keep_scoped, user_level="off", excludes=[], claude_mode="claude-md-or-agents-md",
        env={"HOME": str(tmp_path / "home")}, platform="linux", home=root.parent,
    )


def table_block(inv):
    return next((b.id for f in inv.files for b in f.blocks if b.type == "table"), None)


def fixed_draft(inv=None):
    return Draft(
        sections={
            "overview": [item(1, "Monorepo managed with `pnpm`.", "info")],
            "commands": [item(2, "Always run `pnpm test` before pushing.")],
            "security": [item(3, "Never print the API key or token.", "must_not")],
        },
        scoped=[ScopedGroup(("apps/web/**", "apps/api/**"), [item(4, "Always use `vitest` here.")])],
        tool_notes=[item(5, "Codex: run `pnpm lint` first.", "must")],
        private={
            "claude-code": [item(6, "Always run `/compact` when a session grows long.")],
            "copilot": [item(7, "Prefer inline chat.", "should")],
            "cursor": [item(8, "Prefer the `@file` mention.", "should")],
            "antigravity": [item(9, "Prefer short plans.", "should")],
        },
        verbatim=[Verbatim("V1", table_block(inv), "commands")] if inv and table_block(inv) else [],
        review={},
    )


def opts(*surfaces, claude="none", gemini="import", keep_scoped=False):
    return GlueOptions(list(surfaces), claude, gemini, keep_scoped)


SPRAWL = {
    "AGENTS.md": "# T\n\n- Run `pnpm test`.\n\n" + TABLE + "\n",
    "CLAUDE.md": "- Claude says hi.\n",
    "GEMINI.md": "- Use gemini.\n",
    "AGENTS.override.md": "- Override.\n",
    ".cursorrules": "- Prefer named exports.\n",
    ".cursor/rules/always.mdc": "---\nalwaysApply: true\n---\n- Always rule.\n",
    ".cursor/rules/glob.mdc": '---\nglobs: "src/**"\n---\n- Glob rule.\n',
    ".cursor/rules/demand.mdc": "---\ndescription: when asked\n---\n- Demand rule.\n",
    ".cursor/rules/manual.mdc": "---\nalwaysApply: false\n---\n- Manual rule.\n",
    ".github/copilot-instructions.md": "- Copilot says hi.\n",
    ".github/instructions/web.instructions.md": '---\napplyTo: "apps/web/**"\n---\n- Web rule.\n',
    ".claude/rules/old.md": "- Old claude rule.\n",
    ".claude/rules/scoped.md": "---\npaths:\n  - src/**\n---\n- Scoped claude rule.\n",
    ".agents/rules/on.md": "---\ntrigger: always_on\n---\n- Antigravity on.\n",
    ".agents/rules/model.md": "---\ntrigger: model_decision\n---\n- Antigravity model.\n",
    "apps/web/AGENTS.md": "- Web nested.\n",
}


def sprawl(tmp_path, **kw):
    root = build(tmp_path, SPRAWL)
    return root, do_scan(root, tmp_path, **kw)


def by_path(changes):
    return {c.path.relative_to(c.root).as_posix(): c for c in changes}
