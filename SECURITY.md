# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x | yes |
| earlier | no |

Only the latest release of the current minor version gets fixes.

## Reporting a vulnerability

Report it privately. Do not open a public issue.

Use GitHub private vulnerability reporting: <https://github.com/RickCiviero/one-man-band/security/advisories/new>

Include the version, your operating system, the steps to reproduce, and what you expected. Do not include real secrets. A short instruction file that reproduces the problem is best.

## What to expect

- We acknowledge your report within 72 hours.
- We aim to fix high and critical issues within 30 days. We tell you if we need longer, and why.
- We credit you in the advisory if you want that.

If the private reporting form is unavailable, open a public issue that says only that you need a private channel, with no details.

## Scope

In scope:

- Reading or writing a file outside the allow-listed targets, or outside the project root.
- A way to make the runtime follow a link, import or path out of the project.
- A secret that reaches a batch, a log, a report, the lock or the output.
- A model answer, an instruction file, a lock file or an installed skill that makes the runtime write something the gates should have rejected.
- A bypass of the approval step, of `undo`, or of the policy file.
- A weakness in the release, its signatures or its build workflows.

Out of scope:

- The AI provider the harness already uses, and the harness itself.
- A local account that is already compromised.
- Whether an AI agent obeys the consolidated rules.
- Findings that need the owner to approve a change they were shown in a diff.

See `docs/security/threat-model.md` for what we defend against and the tests that prove it, and `docs/security/asvs-l2.md` for the requirement map.
