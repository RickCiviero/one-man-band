# Conflicts: classes and how to ask

## Classes

| Class | Meaning | Resolution | Who decides |
|---|---|---|---|
| `scope` | The scopes never overlap (`apps/web/**` against `apps/api/**`) | Not a conflict: both kept, scoped | Code |
| `audience` | One rule is about one tool ("in Copilot, use `#codebase`") | Not a conflict: tool-private | You classify; shown in the diff |
| `nested` | A deeper file overrides the root for its subtree | An explicit exception: "In `packages/legacy/**`: use `yarn` (overrides the root rule)" | Code; shown in the diff |
| `evidence` | Strong repository evidence picks one value (the only lockfile is `pnpm-lock.yaml`) | The evidenced rule wins; the other is stale, with the evidence cited | Code proposes; the owner confirms once, as a batch |
| `superseded` | A source says it replaces the other ("we moved from Jest to Vitest") | The newer one wins | You propose; the owner confirms |
| `divergent` | The selected tools resolve it differently today (Claude Code reads only `CLAUDE.md`, Codex only `AGENTS.md`; Cursor's "earlier wins" against Codex's "closer wins") | Ask | Owner |
| `genuine` | Same scope, same audience, no evidence | Ask | Owner |

A class may only become stricter than the candidate class in the analysis. `superseded` needs a cue in the winner's quote and the loser's value in it. `evidence` needs evidence ids that match a key of the winner.

Cross-level conflicts with user-level or managed files are reported, never resolved in the project file. A managed policy always wins: never write a project rule that contradicts it. A personal rule is the owner's to change: suggest narrowing the personal rule instead of adding a compensating one. The current CLI does not list these conflicts itself; mention one only if the scan card or the analysis shows it.

## Question style

- One question at a time. Never bundle two decisions.
- 2 to 4 options. Each option is a rule of the conflict, or `custom`.
- One line of evidence per option: where the rule comes from (file path), which tools read that file, and any lockfile or config evidence. No instruction text beyond the rule's own short quote.
- Put the better-supported option first and say why in that same line. Do not choose for the owner.
- `question` is at most 160 characters, one line.

Example: "Indent with 2 spaces or with tabs?" Options: `R2` "Use 2-space indentation." (`AGENTS.md`, read by Codex and Cursor); `R1` "Use tabs for indentation." (`.cursorrules`, read by Cursor); `custom`.

## Batch questions

`decide --list` also shows grouped questions: `widening` (rules from one tool now reaching others: shared, review, private), `conflicts-evidence` (apply the evidence-backed winners or review each), `drops` and `claude-glue`. Ask each as one question with its options and a count.
