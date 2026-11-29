---
description: Merge every AI-agent instruction file into one smaller AGENTS.md (One Man Band)
argument-hint: "[doctor | check | undo | verify | report]"
---

Use the **one-man-band** skill and follow its instructions exactly, including its safety rules.

Arguments: $ARGUMENTS

- No arguments: run the full protocol, from the first scan to the final preview.
- `doctor`: run only the health check.
- `check`: run only the drift lint against the lock.
- `undo`: restore the files changed by the last run.
- `verify`: confirm that every selected surface loads the canonical content once.
- `report`: print the run report.

Never write an instruction file yourself and never skip the owner's explicit approval of the diff.
