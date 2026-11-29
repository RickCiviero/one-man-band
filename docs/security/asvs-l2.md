# OWASP ASVS 4.0.3, Level 2 mapping

One Man Band is a local command-line tool: no server, no web interface, no accounts, no sessions, no database, no network. It reads instruction files, sends redacted batches to the AI provider the user's harness already uses (through that harness, not through this code), validates the answer and writes local files.

Chapters mapped: V1, V5, V7, V8, V10, V12 and V14. The other chapters (V2 authentication, V3 session, V4 access control, V6 cryptography, V9 communications, V11 business logic, V13 API) are not mapped: they have no surface here, and V6 and V9 follow from "no network, no stored secrets of our own".

Each row is **met** (a control S1 to S15 from the design spec, section 10.2, and a test cited as `file::test`) or **N/A** (with the reason). There are no blank rows. `tests/unit/test_docs_links.py` checks the format, that every cited test exists, and that every row is one of the two.

What is NOT claimed here:

- No CI run, Scorecard score, CodeQL result or OpenSSF badge is claimed. Those are owner actions and results that do not exist before the first CI run on `main`. See "Pending owner actions" at the end.
- The ASVS requirement texts below are short paraphrases written from the 4.0.3 numbering, not the official wording. Check a row against the official ASVS 4.0.3 CSV before using it as an audit statement.

| Req | Status | Control, test or reason |
|---|---|---|
| V1.1.1 | met | S12: the threat model and this map are tracked in the repository; `tests/unit/test_docs_links.py::test_the_security_documents_exist` |
| V1.1.2 | met | S12: threat modelling is done per adversary (a to g); `tests/unit/test_docs_links.py::test_threat_model_rows_have_a_control_and_a_test` |
| V1.1.3 | N/A | no user stories or product backlog; the design spec carries the security requirements and section 10.2 lists them as controls |
| V1.1.4 | met | S12: trust boundaries are drawn in `docs/security/data-flow.md`; `tests/unit/test_docs_links.py::test_the_security_documents_exist` |
| V1.1.5 | met | S12: the architecture and the data flow are documented; `tests/unit/test_docs_links.py::test_the_security_documents_exist` |
| V1.1.6 | met | S4, S7: one module (`safe_io`) is the only path to read and write files; `tests/unit/test_safe_io.py::test_contained_rejects_dotdot_and_abs` |
| V1.1.7 | met | S10: static analysis (CodeQL, semgrep, bandit, gitleaks) is a required workflow; `tests/unit/test_workflows.py::test_security_workflow_runs_every_scanner` |
| V1.2.1 | N/A | no server components and no operating-system accounts of its own; it runs as the invoking user |
| V1.2.2 | N/A | no communication between components; it makes no network calls (S2) |
| V1.2.3 | N/A | no authentication: a local CLI |
| V1.2.4 | N/A | no authentication pathways |
| V1.4.1 | met | S7, S13: the only enforcement point for writes is `apply`, and it writes only the hash-pinned output of the dry run; `tests/unit/test_route.py::test_apply_aborts_if_the_validated_inputs_changed` |
| V1.4.4 | met | S4: one containment check is used for every path; `tests/unit/test_safe_io.py::test_atomic_write_rejects_path_outside_root` |
| V1.4.5 | N/A | no attribute- or role-based access control: the operating system's file permissions are the only authorisation |
| V1.5.1 | met | S6: input and output requirements are the schemas (`rules.json`, `plan.json`); `tests/unit/test_schema_rules.py::test_valid_document_passes` |
| V1.5.2 | met | S3: no `pickle`, `marshal` or YAML library; JSON only; `tests/unit/test_stdlib_only.py::test_yaml_is_a_banned_module_by_name` |
| V1.5.3 | met | S6: validation happens locally in the runtime, never trusting the model; `tests/pentest/test_pt_model_output.py::test_extra_keys_and_wrong_types_rejected` |
| V1.5.4 | met | S6, S7: the emitter escapes Markdown, YAML and TOML at the point of output; `tests/unit/test_emit.py::test_md_escape_neutralises_markup_and_newlines` |
| V1.6.1 | N/A | the runtime holds no cryptographic keys and uses no cryptography |
| V1.6.2 | N/A | no keys, so no key vault |
| V1.6.3 | N/A | no keys to replace |
| V1.6.4 | N/A | no keys or secrets of its own; secrets found in user files are redacted (S5) |
| V1.7.1 | met | S11: logs and reports use one format of ids, counts and paths; `tests/unit/test_report.py::test_report_has_no_instruction_text` |
| V1.7.2 | N/A | no logs are transmitted: it makes no network calls (S2) |
| V1.8.1 | met | S5, S9: secrets and user-level content are classified and handled separately; `tests/unit/test_redact.py::test_every_rule_has_a_fixture` |
| V1.8.2 | met | S5, S9: each class has its own protection (redaction, opt-in analysis); `tests/unit/test_analyze.py::test_cli_analyze_and_preview` |
| V1.9.1 | N/A | no network communication; the provider call is made by the harness, not by this code |
| V1.9.2 | N/A | no TLS used by this code |
| V1.10.1 | met | S10: commit signing is a branch-protection setting; the commands are in `docs/security/repo-hardening.md` (pending owner action); the signed release is `tests/unit/test_workflows.py::test_release_gates_on_tests_and_attests_the_zip` |
| V1.11.1 | met | S7, S13: the ten-step flow is documented and tested in order; `tests/e2e/test_skill_protocol.py::test_ten_steps_in_order` |
| V1.11.2 | met | S13: `apply` happens only in step 10 and only once per run; `tests/pentest/test_pt_toctou.py::test_a_second_apply_of_the_same_run_is_refused` |
| V1.11.3 | N/A | no anti-automation concern: a local single-user tool |
| V1.12.1 | N/A | no file uploads |
| V1.12.2 | N/A | no files served to users |
| V1.14.1 | met | S1, S15: the runtime is one stdlib package, and installed skills are never executed by it; `tests/pentest/test_pt_skills.py::test_the_runtime_has_no_execution_surface` |
| V1.14.2 | met | S10: the release zip is attested and signed with Sigstore; `tests/unit/test_workflows.py::test_release_gates_on_tests_and_attests_the_zip` |
| V1.14.3 | met | S10: the build runs a dependency audit; `tests/unit/test_workflows.py::test_security_workflow_runs_every_scanner` |
| V1.14.4 | met | S10: the release build is a script and is reproducible; `tests/unit/test_build_release.py::test_the_zip_is_byte_for_byte_reproducible` |
| V1.14.5 | N/A | no deployment; it runs in the user's own process with the user's own rights (see V14.2.6) |
| V1.14.6 | N/A | no client-side technology |
| V5.1.1 | N/A | no HTTP parameters |
| V5.1.2 | met | S6, S14: unknown keys are rejected, so extra fields cannot be bound; `tests/unit/test_settings.py::test_unknown_keys_rejected` |
| V5.1.3 | met | S6: positive validation against a schema; `tests/unit/test_schema_rules.py::test_valid_document_passes` |
| V5.1.4 | met | S6, S14: structured data is strongly typed and validated; `tests/pentest/test_pt_model_output.py::test_extra_keys_and_wrong_types_rejected` |
| V5.1.5 | N/A | no redirects |
| V5.2.1 | N/A | no HTML is produced or rendered |
| V5.2.2 | met | S6: unstructured model text is screened and escaped before it is written; `tests/unit/test_schema_rules.py::test_screen_free_text_rejects` |
| V5.2.3 | N/A | no mail systems |
| V5.2.4 | met | S3: no `eval`, `exec` or dynamic code; a semgrep rule and a test enforce it; `tests/unit/test_stdlib_only.py::test_planted_violations_are_caught` |
| V5.2.5 | N/A | no template engine |
| V5.2.6 | N/A | no server-side requests (S2) |
| V5.2.7 | N/A | no SVG is processed |
| V5.2.8 | met | S3, S15: no scripting engine; skill text is data and never run; `tests/pentest/test_pt_skills.py::test_the_runtime_has_no_execution_surface` |
| V5.3.1 | met | S6, S7: output is encoded for its context (Markdown, JSON, TOML); `tests/unit/test_emit.py::test_toml_roundtrip_hostile` |
| V5.3.2 | met | S7: encoding, EOL and BOM are preserved on write; `tests/unit/test_safe_io.py::test_atomic_write_preserves_crlf_and_bom` |
| V5.3.3 | N/A | no browser output, so no XSS |
| V5.3.4 | N/A | no database |
| V5.3.5 | N/A | no database, so no SQL injection |
| V5.3.6 | N/A | no JavaScript is generated |
| V5.3.7 | N/A | no LDAP |
| V5.3.8 | met | S3: no `subprocess`, `os.system` or shell, so no OS command injection; `tests/unit/test_stdlib_only.py::test_the_shipped_runtime_is_stdlib_only_and_clean` |
| V5.3.9 | met | S4: imports and paths cannot leave the project; `tests/pentest/test_pt_paths.py::test_import_dotdot_traversal_stays_inside` |
| V5.3.10 | N/A | no XPath or XML queries |
| V5.4.1 | N/A | memory-safe language (Python) |
| V5.4.2 | N/A | no format-string interfaces to native code |
| V5.4.3 | N/A | no fixed-width integer arithmetic |
| V5.5.1 | met | S3: no serialized objects; JSON only; `tests/unit/test_stdlib_only.py::test_yaml_is_a_banned_module_by_name` |
| V5.5.2 | N/A | no XML parser |
| V5.5.3 | met | S3: untrusted data is never deserialized to objects; `tests/pentest/test_pt_hostile_files.py::test_frontmatter_bombs_rejected_cleanly` |
| V5.5.4 | met | S3: JSON is parsed with the standard parser only, never evaluated; `tests/unit/test_safe_io.py::test_load_json_bad_inputs` |
| V7.1.1 | met | S5, S11: credentials are never logged; `tests/pentest/test_pt_secrets.py::test_seeded_secrets_never_reach_stdout_or_the_run_directory` |
| V7.1.2 | met | S11: no instruction text or personal data in logs, errors or reports; `tests/unit/test_schema_rules.py::test_errors_never_echo_text` |
| V7.1.3 | met | S6, S11: security-relevant events (secrets, hidden Unicode, links, risky directives) are findings with ids and places; `tests/unit/test_findings.py::test_every_code_the_runtime_emits_is_declared` |
| V7.1.4 | met | S11: each finding carries a code, a path and a line; `tests/unit/test_findings.py::test_every_code_the_runtime_emits_is_declared` |
| V7.2.1 | N/A | no authentication decisions |
| V7.2.2 | N/A | no access-control layer; a refused write is a finding (see V1.4.1) |
| V7.3.1 | met | S11: output is single-line and escaped, so a file cannot inject a log line; `tests/unit/test_emit.py::test_emitted_scalars_are_single_line` |
| V7.3.3 | met | S8: run data is in a private directory with mode 0600 files; `tests/unit/test_route.py::test_record_file_mode_0600` |
| V7.3.4 | N/A | no timestamps are used for security decisions, and no log service |
| V7.4.1 | met | S11: error messages are generic and never echo input; `tests/unit/test_schema_rules.py::test_errors_never_echo_text` |
| V7.4.2 | met | S7: errors are caught, the write is rolled back, and nothing is left half-done; `tests/unit/test_route.py::test_apply_rolls_back_on_midway_failure` |
| V7.4.3 | met | S11: the CLI turns an unexpected value error into a clean message and exit code; `tests/unit/test_route.py::test_render_prints_a_clean_error_for_a_non_validation_value_error` |
| V8.1.1 | met | S8: no sensitive data is cached beyond the private run directory, which `clean` removes; `tests/e2e/test_scan_cli.py::test_clean_deletes_the_batches_and_nothing_else` |
| V8.1.2 | N/A | no client-side cache |
| V8.1.3 | met | S6, S9: the model answer and the number of batches are capped; `tests/e2e/test_scan_cli.py::test_batches_gate_exit_4` |
| V8.1.4 | N/A | no server-side anomaly detection; the cost and batch gates are the only limit (see V8.1.3) |
| V8.1.5 | met | S7: every write is preceded by a backup of the file it changes; `tests/unit/test_route.py::test_undo_restores_moves_and_writes` |
| V8.1.6 | met | S7: restoring from the backup is tested byte for byte; `tests/unit/test_skillpass.py::test_undo_is_byte_exact` |
| V8.2.1 | N/A | no HTTP responses |
| V8.2.2 | N/A | no browser storage |
| V8.2.3 | N/A | no authenticated client data |
| V8.3.1 | N/A | no URLs or HTTP requests carry data |
| V8.3.2 | met | S8: the owner can remove all run data with `clean`, and `undo` restores files; `tests/e2e/test_scan_cli.py::test_clean_deletes_only_in_a_folder_a_scan_wrote` |
| V8.3.3 | met | S12: the data flow is stated in `COMPLIANCE.md` and `docs/security/data-flow.md`; `tests/unit/test_docs_links.py::test_the_security_documents_exist` |
| V8.3.4 | met | S5, S9: sensitive data (secrets, user-level files) is identified and controlled; `tests/pentest/test_pt_secrets.py::test_seeded_secrets_never_reach_batches_or_findings` |
| V8.3.5 | N/A | no audit log of data access: a local tool; the run record lists what was read |
| V8.3.6 | N/A | Python gives no reliable control over memory overwrite; the data is the user's own files |
| V8.3.7 | N/A | no data at rest of its own beyond the run directory (S8); it uses no cryptography |
| V8.3.8 | met | S8: the retention is the life of the run; `clean` and failure delete it; `tests/pentest/test_pt_tempfiles.py::test_private_tempdir_is_removed_on_failure` |
| V10.1.1 | met | S10: CodeQL, semgrep and bandit scan the code on every change; `tests/unit/test_workflows.py::test_security_workflow_runs_every_scanner` |
| V10.2.1 | met | S1, S2: no network and no third-party code, so no phone-home; `tests/unit/test_smoke.py::test_no_network_guard_active` |
| V10.2.2 | met | S10: manifests ask for no hooks, MCP servers, tools or permissions; `tests/unit/test_manifests.py::test_no_hooks_mcp_servers_tools_or_permissions` |
| V10.3.1 | N/A | no auto-update: the user installs a release; the checks are listed in `COMPLIANCE.md` |
| V10.3.2 | met | S10: the release zip is reproducible, attested and signed; `tests/unit/test_build_release.py::test_checksums_file_matches` |
| V10.3.3 | N/A | no subdomains or DNS |
| V12.1.1 | met | S4: a per-file size cap (1 MiB) and a per-line cap; `tests/pentest/test_pt_hostile_files.py::test_ten_mib_file_skipped_not_read` |
| V12.1.2 | N/A | no compressed input is read; the release zip is only built, never extracted by the runtime |
| V12.1.3 | met | S4: a cap on the number of instruction files read; `tests/unit/test_discover.py::test_more_files_than_the_cap_are_skipped_and_said` |
| V12.2.1 | met | S4: a file is accepted by name and then read as text, and NUL bytes and bad UTF-8 are handled; `tests/pentest/test_pt_hostile_files.py::test_nul_bytes_and_invalid_utf8_do_not_crash` |
| V12.3.1 | met | S4, S7: file names and paths are validated against traversal; `tests/unit/test_safe_io.py::test_contained_rejects_dotdot_and_abs` |
| V12.3.2 | met | S4: a path cannot lead to a local file outside the project; `tests/pentest/test_pt_paths.py::test_claude_md_symlink_to_ssh_key_not_read` |
| V12.3.3 | met | S3: file names never reach a shell, because there is none; `tests/pentest/test_pt_skills.py::test_the_runtime_has_no_execution_surface` |
| V12.3.4 | N/A | no downloads served to a browser |
| V12.3.5 | met | S3, S15: untrusted files are never executed; `tests/pentest/test_pt_skills.py::test_unselected_skill_never_runs` |
| V12.3.6 | met | S1, S3: no code is included from untrusted sources; `tests/unit/test_stdlib_only.py::test_planted_violations_are_caught` |
| V12.4.1 | N/A | no web root |
| V12.4.2 | N/A | no file uploads to scan; secrets in files are found by S5 |
| V12.5.1 | N/A | no files served for download |
| V12.5.2 | N/A | no uploaded files that a server could execute |
| V12.6.1 | N/A | no server-side requests (S2) |
| V14.1.1 | met | S10: the build is a script with pinned actions and a hash-locked dev requirements file; `tests/unit/test_workflows.py::test_every_action_is_pinned_to_a_full_commit_sha` |
| V14.1.2 | N/A | no compiled code |
| V14.1.3 | N/A | no server configuration |
| V14.1.4 | met | S10: the release is rebuilt from a tag by one script; `tests/unit/test_build_release.py::test_the_zip_is_byte_for_byte_reproducible` |
| V14.1.5 | N/A | no deployed configuration to check; the owner verifies a release (see `COMPLIANCE.md`) |
| V14.2.1 | met | S10: dependabot covers Actions and pip, and an audit job runs; `tests/unit/test_workflows.py::test_dependabot_covers_actions_and_pip` |
| V14.2.2 | met | S1: no unneeded features or dependencies; `tests/unit/test_stdlib_only.py::test_the_shipped_runtime_is_stdlib_only_and_clean` |
| V14.2.3 | N/A | no CDN-served assets |
| V14.2.4 | met | S1, S10: there are no runtime dependencies; build actions come from pinned commits; `tests/unit/test_workflows.py::test_every_action_is_pinned_to_a_full_commit_sha` |
| V14.2.5 | met | S10: an SBOM is built and published with each release; `tests/unit/test_workflows.py::test_release_gates_on_tests_and_attests_the_zip` |
| V14.2.6 | met | S1, S3, S15: attack surface is reduced by design: no network, no execution, no dependencies; `tests/pentest/test_pt_skills.py::test_the_runtime_has_no_execution_surface` |
| V14.3.1 | N/A | no web error messages |
| V14.3.2 | N/A | no debug mode that exposes data; errors never echo input (V7.4.1) |
| V14.3.3 | N/A | no HTTP headers |
| V14.4.1 | N/A | no HTTP responses |
| V14.4.2 | N/A | no HTTP responses |
| V14.4.3 | N/A | no web content, so no CSP |
| V14.4.4 | N/A | no HTTP responses |
| V14.4.5 | N/A | no HTTPS server |
| V14.4.6 | N/A | no HTTP responses |
| V14.4.7 | N/A | no web content to embed |
| V14.5.1 | N/A | no HTTP methods |
| V14.5.2 | N/A | no browser origin |
| V14.5.3 | N/A | no CORS |
| V14.5.4 | N/A | no trusted proxy |

## Pending owner actions

These need the repository owner and are not done or verified by the code in this repository:

- Branch protection on `main`, signed commits, private vulnerability reporting, secret scanning with push protection and the tag ruleset (`docs/security/repo-hardening.md`). Record the date here when done.
- The first green CI run on three operating systems, the CodeQL and semgrep results, and a Scorecard score. The Scorecard target is 8 or more; each check below 8 will be listed here with its reason once there is a score.
- The OpenSSF Best Practices badge.
- Live tool probes (`tests/resolvers/test_probe_oracles.py`) and installs on clean machines.
