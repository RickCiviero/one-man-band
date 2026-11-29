# Supported tools

The target formats the writers produce (Task 15). The builder did not re-check the vendor documentation in this task: every row below comes from
spec section 6.1, checked on 2026-11-25, and stays *unverified* until the canary probe (Task 18) has run against the tool.

| Surface | What the writer produces | Tool version | Status |
|---|---|---|---|
| Claude Code | `CLAUDE.md` = `@AGENTS.md` (import), or none; `.claude/rules/claude-code.md` | 2.1.277 or later reads `AGENTS.md` itself | unverified: canary |
| Codex | `AGENTS.md` only; `AGENTS.override.md` moved | `project_doc_max_bytes` default 32 768 | unverified: canary |
| Copilot | `.github/copilot-instructions.md` mirror; `.github/instructions/copilot.instructions.md` with `applyTo: "**"` | VS Code, CLI, GitHub.com | unverified: de-duplication of the mirror |
| Cursor | `.cursor/rules/cursor.mdc` with `alwaysApply: true` | IDE and CLI | unverified: canary |
| Gemini CLI | `GEMINI.md` = `@AGENTS.md`, or `.gemini/settings.json` `context.fileName` | project-scope `settings.json` | unverified: canary |
| Antigravity | `.agents/rules/antigravity.md` with `trigger: always_on`; canonical file at most 24 000 bytes | App, CLI `agy`, IDE | unverified: canary |
| Tier 2 | guidance only (Zed, Cline, Windsurf) | none | not applicable |
