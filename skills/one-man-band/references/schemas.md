# JSON shapes

Each example below is validated by the test suite against a two-file fixture: `.cursorrules` (block `F1:B1`, "Use tabs for indentation.") and `AGENTS.md` (blocks `F2:B1` heading, `F2:B2` "Use 2-space indentation.", `F2:B3` "Run tests with `pnpm test`."). Block ids come from the batches. Never invent one.

Write each file into the run directory that `scan` printed.

## rules

Fields of a rule: `id` (R1, R2, ...), `blocks` (ids from one file), `quote` (verbatim, at most 400 characters), `statement` (one line, at most 240), `kind` (`command`, `convention`, `constraint`, `workflow`, `fact`, `pointer`, `persona`, `tooling`), `topic` (lower-case words with hyphens), `keys` (catalog keys such as `indent`, `package-manager`, `test-runner`; custom keys start with `x-`), `modality` (`must`, `must_not`, `should`, `should_not`, `may`, `info`), `scope` (`null` or a list of globs that narrow the file's scope), `audience` (`"all"` or a list of tool ids) and `safety`. `skipped` lists every block no rule cites, with a reason: `heading`, `blank`, `decoration`, `toc` or `meta`. A skipped block may not hold a command, path or number.

## rules.json

```json
{
  "rules": [
    {"id": "R1", "blocks": ["F1:B1"], "quote": "Use tabs for indentation.", "statement": "Indent with tabs.", "kind": "convention", "topic": "indentation", "keys": {"indent": "tab"}, "modality": "info", "scope": null, "audience": "all", "safety": false},
    {"id": "R2", "blocks": ["F2:B2"], "quote": "Use 2-space indentation.", "statement": "Indent with 2 spaces.", "kind": "convention", "topic": "indentation", "keys": {"indent": "2"}, "modality": "info", "scope": null, "audience": "all", "safety": false},
    {"id": "R3", "blocks": ["F2:B3"], "quote": "Run tests with `pnpm test`.", "statement": "Run the tests with `pnpm test`.", "kind": "command", "topic": "testing", "keys": {}, "modality": "info", "scope": null, "audience": "all", "safety": false}
  ],
  "skipped": [{"block": "F2:B1", "reason": "heading"}]
}
```

## plan.json

One entry per conflict of the analysis (`C1`, `C2`, ...). `winner` plus `losers` are all the rules of the conflict. `divergent` and `genuine` need `question` and `options`. `merges` group rules of one cluster. `drops` need a reason the analysis supports (`stale`, `tool-not-selected`; in `lean` mode also `enforced`, `inventory`). `private` names a rule with a tool audience and its surface. `verbatim` lists blocks to copy byte for byte (tables, multi-line code).

```json
{
  "version": 1,
  "merges": [],
  "conflicts": [
    {"id": "C1", "class": "genuine", "winner": "R2", "losers": ["R1"], "evidence": [], "question": "Indent with 2 spaces or with tabs?", "options": ["R2", "R1"]}
  ],
  "drops": [],
  "private": [],
  "verbatim": []
}
```

## draft.json

Sections: `overview`, `commands`, `conventions`, `architecture`, `testing`, `git`, `security`, `notes`. Every rule is carried by an item, or it is superseded, stale or dropped by the plan and the owner's answers: a superseded rule must not appear in any item (here the owner chose `C1=R2`, so `R1` is left out). An item's `text` keeps every literal of its rules, adds none, and its `modality` matches its own cue words. `scoped` groups items under globs; `tool_notes` and `private` (keyed by `claude-code`, `copilot`, `cursor` or `antigravity`) hold tool-specific items; `verbatim` entries are `{"id": "V1", "block": "F2:B3", "section": "commands"}`.

```json
{
  "version": 1,
  "sections": [
    {"name": "commands", "items": [{"id": "I1", "text": "Run the tests with `pnpm test`.", "rules": ["R3"], "modality": "info"}]},
    {"name": "conventions", "items": [{"id": "I2", "text": "Indent with 2 spaces.", "rules": ["R2"], "modality": "info"}]}
  ],
  "scoped": [],
  "tool_notes": [],
  "private": {},
  "verbatim": []
}
```
