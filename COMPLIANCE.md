# Compliance summary

A one-page summary for reviewers. Details: `docs/security/threat-model.md`, `docs/security/asvs-l2.md`, `docs/security/data-flow.md`, `SECURITY.md`.

## What it reads

Project instruction files (for example `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, rule folders) inside the project root, plus the lock. User-level and managed files only with `--user-level analyze`; by default they are listed as personal and never read. Symlinks and junctions that leave the project are reported, not followed.

## What leaves the machine

Nothing, from One Man Band itself: it has no network code. Redacted, fenced batches go to the AI provider that your harness already uses, through that harness. Those files were already sent there in every session. `preview` shows exactly what would be sent. For installed skills, only the matched paragraph of each candidate goes for labelling.

## What it writes

Only the allow-listed targets inside the project, from the hash-pinned output of a dry run, after an approval (a diff and, on a terminal, an approval code). Every change has a backup, and `undo` reverses it. Run data lives in a private temporary directory and is removed by `clean` and on failure.

## Controls

S1 no third-party dependencies. S2 no network. S3 no code-execution surface. S4 contained, read-only discovery. S5 secret redaction. S6 prompt-injection containment and output gates. S7 safe writes. S8 private run data. S9 least data. S10 supply chain. S11 no instruction text in logs. S12 disclosure documents. S13 approval is not the model's alone. S14 lock integrity. S15 skills run only on the owner's selection.

Known limit: a stored lock decision can be reused as the answer to a later question about a non-safety rule. Safety-rule drops are always asked again. See the threat model, adversary (f).

## Verify a release

Release assets: the zip, the wheel, the sdist, `SHA256SUMS`, `sbom.cdx.json`, and a `.sigstore.json` bundle for each.

```sh
sha256sum -c SHA256SUMS                                    # or: python tools/verify_release.py FILE SHA256SUMS
gh attestation verify one-man-band-<version>.zip --repo RickCiviero/one-man-band
cosign verify-blob --bundle one-man-band-<version>.zip.sigstore.json \
  --certificate-identity-regexp 'https://github.com/RickCiviero/one-man-band/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  one-man-band-<version>.zip
```

The zip is reproducible: building it again from the tag gives the same bytes (`tools/build_release.py`). No release has been published yet, so these commands have not been run against a real release.

## Admin policy

An administrator can set bounds that users cannot widen. The file is `/etc/onemanband/policy.toml` on Linux, `/Library/Application Support/onemanband/policy.toml` on macOS and `%ProgramData%\onemanband\policy.toml` on Windows.

```toml
# deny_surfaces: tools that are never read or written (a user's own list can only add to it)
deny_surfaces = ["zed", "cline"]
# user_level: off | report | analyze (the most the user may choose)
user_level = "report"
# max_batches: upper bound on batches sent to the model
max_batches = 10
# require_lossless: the plan may not drop any rule
require_lossless = true
# skill_run: off | list | run (the most the user may choose)
skill_run = "run"
```

## Run the penetration-test suite

```sh
python -m pytest -m "pentest or fuzz" -q      # the attack and fuzz cases
python tools/pentest_report.py                # renders docs/security/pentest-report.md
python -m pytest -q                           # the full suite
```

The suite runs with sockets patched to raise, so any network use fails a test.

## Pending owner action

Repository settings (`docs/security/repo-hardening.md`), the first CI run on three operating systems, the Scorecard score, live tool probes and installs on clean machines are not done yet. This document does not claim their results.
