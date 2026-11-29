# Changelog

## 1.0.0 (unreleased) - 2026-11-29

First release. Nothing has been published yet.

- Sound check (`scan`) over the instruction files of Claude Code, Codex, GitHub Copilot, Cursor, Gemini CLI and Antigravity, with guidance for the tier 2 tools.
- One canonical `AGENTS.md`, with the thinnest glue each tool needs, written only after your approval of the diff, with a backup and `undo`.
- Code gates P0 to P9 for information preservation; every contradiction becomes a question to the owner.
- Installed-skills pass, `check` (drift against the lock), `verify`, `doctor`, `report`.
- Security: no dependencies, no network code, threat model, ASVS L2 map, penetration-test suite, signed reproducible release.
- Brand, README and wiki.
- Dogfood: read-only `scan` on two of the owner's repositories (see the wiki FAQ). `apply` was not run on either.
- Penetration-test report: `docs/security/pentest-report.md` (192 passed, 5 skipped on Windows, 0 failed).

Not verified:

- Install channels: none of the install commands in the README has been run on a clean machine.
- Probes: the live probe cases (`-m probe`) have not been run against the real tools.
- Release signing: the signed, reproducible release workflow has never run; no tag exists and the signature and attestation are unchecked.
- Scanners on CI: CodeQL, semgrep, bandit, gitleaks and Scorecard are configured but their results on GitHub Actions are not confirmed.
