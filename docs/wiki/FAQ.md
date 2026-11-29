# FAQ

## Has it been tried on real repositories?

Yes, read-only. On 2026-11-29 the `scan` command (the sound check) was run on two of the owner's own repositories. `scan` makes no model call and changes nothing. The figures below are counts and finding codes only; no instruction text is copied.

| Repository | Instruction files | claude-code (est. tokens) | copilot-cli | gemini-cli | Findings |
|---|---|---|---|---|---|
| Yardmaster | 3 | 57 | 0 | 0 | 3 warn, `fixture-like` |
| Deckhand | 1 | 1,048 | 991 | 0 | none |

Yardmaster: the three warnings are all `fixture-like`, on `tests/writers/golden/claude-code/CLAUDE.md`, `tests/writers/golden/codex/AGENTS.md` and `tests/writers/golden/copilot-cli/AGENTS.md`. They are test fixtures, flagged as such. The plan expected the root `CLAUDE.md` routing block to appear in this scan. It did not appear. This was not investigated further, so there is no explanation yet.

Deckhand: one instruction file, read by claude-code (about 1,048 tokens) and copilot-cli (about 991 tokens), not by gemini-cli, and no findings.

## Was `apply` run on them?

No. `apply` writes into the repository, and these are the owner's repositories, so it needs the owner's explicit yes. It was not run on Yardmaster or Deckhand. Only the read-only `scan` was.

## Is it released?

No. See the [README](../../README.md) and the `CHANGELOG.md` entry for 1.0.0, which lists what is not verified.
