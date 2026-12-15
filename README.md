<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg"><img src="assets/logo.svg" alt="One Man Band logo" width="160"></picture></p>

# One Man Band

*Every instrument. One player. No wrong notes.*

Merge every AI-agent instruction file in a project into one smaller `AGENTS.md`, with no rule lost and every contradiction settled by you.

## Meet the One Man Band

He plays the same street corner every day: a bass drum on his back, cymbals strapped between his knees, a harmonica on a wire at his mouth and a guitar in his hands. A band needs five players, and five players argue about the key. He plays every part himself, each one once, and the song comes out shorter and tighter than any band's. When two parts would clash, he stops mid-bar and asks you which key the song is in. He writes the answer in the set list tucked in his hat, so he never has to ask twice.

More in [Meet the One Man Band](docs/wiki/Meet-the-One-Man-Band.md).

*Every instrument. One player. No wrong notes.*

## What it does

| By hand | With One Man Band |
|---|---|
| Open every file each agent loads and guess what it sees | A sound check lists every instruction file each tool loads, with token counts |
| Copy, paste and hope nothing drops | Merge into one `AGENTS.md`; code gates check that every rule, number and command survives |
| Spot contradictions by eye | Each clash becomes a question to you ("which key?"), never a guess |
| Watch the files drift apart again | `check` compares the project with the set list (the lock) and reports drift |

## Install

Every channel below is **not yet verified** on a clean machine. Where a step fails, the install-check workflow records it.

Claude Code:

```sh
/plugin marketplace add RickCiviero/one-man-band
/plugin install one-man-band@one-man-band
```

Any agent (the skills CLI), or one agent at a time:

```sh
npx skills add RickCiviero/one-man-band
npx skills add RickCiviero/one-man-band -a codex
npx skills add RickCiviero/one-man-band -a github-copilot
npx skills add RickCiviero/one-man-band -a cursor
npx skills add RickCiviero/one-man-band -a gemini-cli
npx skills add RickCiviero/one-man-band -a antigravity
```

GitHub CLI:

```sh
gh skill install RickCiviero/one-man-band one-man-band
```

Codex plugin (not yet verified: if it fails, use the `-a codex` line above):

```sh
codex plugin marketplace add RickCiviero/one-man-band
```

Gemini CLI:

```sh
gemini extensions install https://github.com/RickCiviero/one-man-band
```

Command only (CI), with the wheel URL from a release:

```sh
pipx install <wheel URL>
```

Pre-commit, in `.pre-commit-config.yaml` (hooks `one-man-band-check` and `one-man-band-fix-mirrors`):

```yaml
repos:
  - repo: https://github.com/RickCiviero/one-man-band
    rev: v1.0.0
    hooks:
      - id: one-man-band-check
```

Manual: download the signed release zip, check it as in "Verify a release", and unzip it into the agent's skills folder. No release has been published yet.

## Quick start

```
/one-man-band
/one-man-band scan
/one-man-band skills
/one-man-band check
/one-man-band undo
```

- `/one-man-band`: the full run, from the sound check to a preview of the diff. Nothing is written until you say yes.
- `scan`: the sound check only. No model, no changes.
- `skills`: list the installed skills that change instruction files, and run the ones you pick.
- `check`: report drift against the lock.
- `undo`: restore the files the last run changed.

Also available: `verify`, `doctor`, `report`.

## Supported tools

Generated from the tool registry (as of 2026-11-25). Tier 1 tools get a writer; tier 2 tools get guidance only. A row stays "not yet verified" until a recorded canary probe matches. See the [activation matrix](docs/wiki/Activation-matrix.md) and [supported tools](docs/wiki/Supported-tools.md).

| Surface | Tier | What it reads | Glue | Verified |
|---|---|---|---|---|
| claude-code | 1 | `CLAUDE.md`, `.claude/CLAUDE.md`, `CLAUDE.local.md` | CLAUDE.md import, or none | not yet verified |
| codex | 1 | `AGENTS.override.md`, `AGENTS.md` | none | not yet verified |
| copilot-vscode | 1 | `.github/copilot-instructions.md`, `AGENTS.md`, `**/AGENTS.md` | mirror, if needed | not yet verified |
| copilot-cli | 1 | `.github/copilot-instructions.md`, `AGENTS.md`, `CLAUDE.md` | mirror, if needed | not yet verified |
| copilot-github | 1 | `.github/copilot-instructions.md`, `AGENTS.md`, `CLAUDE.md` | mirror, if needed | not yet verified |
| copilot-instructions-only | 1 | `.github/copilot-instructions.md`, `.github/instructions/**/*.instructions.md` | mirror | not yet verified |
| cursor | 1 | `AGENTS.md`, `**/AGENTS.md`, `.cursor/rules/**/*.mdc` | always-on rule | not yet verified |
| gemini-cli | 1 | `GEMINI.md`, `**/GEMINI.md` | GEMINI.md import, or settings | not yet verified |
| antigravity | 1 | `AGENTS.md`, `GEMINI.md`, `.agents/AGENTS.md` | always-on rule | not yet verified |
| windsurf | 2 | `AGENTS.md`, `AGENTS.local.md`, `AGENT.md` | guidance only | not yet verified |
| zed | 2 | `.rules`, `.cursorrules`, `.windsurfrules` | guidance only | not yet verified |
| cline | 2 | `.clinerules/*.md`, `.cline/rules/*.md`, `.clinerules` | guidance only | not yet verified |
| opencode | 2 | `AGENTS.md`, `CLAUDE.md` | guidance only | not yet verified |
| amp | 2 | `AGENTS.md`, `AGENT.md`, `CLAUDE.md` | guidance only | not yet verified |
| kiro | 2 | `AGENTS.md`, `.kiro/steering/*.md` | guidance only | not yet verified |
| junie | 2 | `.junie/guidelines.md` | guidance only | not yet verified |

## Guarantees

Ten code gates (P0 to P9) run on every draft. In plain words:

- Every block of input is cited by a rule or skipped with a reason (P0).
- Every rule has one fate: kept, merged, moved, superseded or dropped (P1), and cites its source (P2).
- Every literal (a path, a command, a number) survives word for word (P3), and none is invented (P4).
- A must-not never loses its negation (P5), and no rule gets wider scope (P6).
- A safety rule is never dropped or weakened without your decision (P7), and your decision's winner is always carried (P8).
- The result fits each selected tool's size limit (P9).

## Security

- No third-party dependencies and no network code. See [COMPLIANCE.md](COMPLIANCE.md).
- Instruction text is treated as data: fenced, redacted, and checked by code gates. See the [threat model](docs/security/threat-model.md).
- Writes only to allow-listed paths after your approval, each with a backup. See the [data flow](docs/security/data-flow.md).
- The OWASP ASVS 4.0.3 L2 map, with a test cited for every control: [asvs-l2.md](docs/security/asvs-l2.md).
- Report a vulnerability privately: [SECURITY.md](SECURITY.md).

## Verify a release

```sh
sha256sum -c SHA256SUMS
gh attestation verify one-man-band-<version>.zip --repo RickCiviero/one-man-band
```

The full steps, including `cosign verify-blob`, are in [COMPLIANCE.md](COMPLIANCE.md). No release has been published yet, so these commands have not been run against a real release.

## Contributing

Python 3.11 or newer, standard library only. Run `python -m pytest -q` and `python -m ruff check .` before a pull request. The design is in `docs/superpowers/specs/`. New tool support follows one pattern: verify the format, add fixtures, resolver, writer, canary probe, pentest cases and a docs row.

## Licence

MIT. See [LICENSE](LICENSE).
