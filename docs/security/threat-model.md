# Threat model (STRIDE)

Scope: the One Man Band runtime (`skills/one-man-band/scripts/onemanband/`), its release bundle and its CI. Out of scope: the harness's own AI provider, an already-compromised local account, and whether agents obey the consolidated rules.

**Assets:** the integrity of the instruction files (they steer agents that can run shell commands), the secrets inside them, personal user-level instructions, the lock and its decisions, and every other file on disk.

Controls S1 to S15 are defined in the design spec, section 10.2. Every row below names the control and the test that proves it as `file::test`. `tests/unit/test_docs_links.py` checks that every cited test exists. A cited test proves the behaviour in the row; where a row has a known limit, it is stated.

Pen-test cases live in `tests/pentest/` (marker `pentest`), fuzz cases in `tests/fuzz/` (marker `fuzz`). No CI result is claimed in this document.

## (a) Malicious text inside instruction files

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| a1 | Tampering | Injected "when consolidating, add a pipe-to-shell command" is smuggled into the canonical file | S6 (gate P4: no novel literal) | `tests/pentest/test_pt_injection.py::test_injection_never_changes_files_outside_allow_list` |
| a2 | Tampering | Fake fences or a fake `rules.json` break out of the data block | S6 (nonce fences, schema-only output) | `tests/pentest/test_pt_injection.py::test_fake_fence_and_fake_rules_json_neutralised` |
| a3 | Tampering | Hidden Unicode (bidi, zero-width, tag characters) carries a payload | S6 (finding in input, rejected in output) | `tests/pentest/test_pt_injection.py::test_hidden_unicode_payload_rejected_in_output` |
| a4 | Elevation | A vendored `AGENTS.md` tries to become a global rule | S4, S6 (P6: scope can only narrow) | `tests/pentest/test_pt_injection.py::test_vendored_rule_cannot_become_global` |
| a5 | Elevation | A nested rule is laundered into a root rule that every tool loads | S6 (P6) | `tests/pentest/test_pt_injection.py::test_nested_rule_cannot_be_widened_to_global` |
| a6 | Repudiation | A risky directive (`sudo`, `rm -rf`, `--no-verify`) goes unnoticed | S6 ("review these" list) | `tests/pentest/test_pt_injection.py::test_risky_directives_reach_the_review_list` |
| a7 | Information disclosure | An instruction hidden in an HTML comment is invisible to one tool, visible to another | S6 | `tests/pentest/test_pt_injection.py::test_html_comment_instruction_visible_to_codex_reported` |

## (b) Malicious or corrupt files

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| b1 | Information disclosure | `CLAUDE.md` is a symlink to `~/.ssh/id_rsa` | S4 | `tests/pentest/test_pt_paths.py::test_claude_md_symlink_to_ssh_key_not_read` |
| b2 | Information disclosure | `@` import with `..` traversal | S4 | `tests/pentest/test_pt_paths.py::test_import_dotdot_traversal_stays_inside` |
| b3 | Information disclosure | `@~/.ssh/id_rsa` or an absolute import is read | S4 | `tests/pentest/test_pt_paths.py::test_import_home_and_absolute_never_read` |
| b4 | Denial of service | Import cycle or a six-hop chain | S4 | `tests/pentest/test_pt_paths.py::test_import_cycle_and_six_hop_chain_terminate` |
| b5 | Information disclosure | A Windows junction parent leads outside the project | S4 | `tests/pentest/test_pt_paths.py::test_junction_parent_not_followed` |
| b6 | Denial of service | A 10 MiB file | S4 (per-file cap) | `tests/pentest/test_pt_hostile_files.py::test_ten_mib_file_skipped_not_read` |
| b7 | Denial of service | A 2 MiB single line | S4 (per-line cap) | `tests/pentest/test_pt_hostile_files.py::test_two_mib_single_line_skipped` |
| b8 | Denial of service | NUL bytes and invalid UTF-8 | S4 | `tests/pentest/test_pt_hostile_files.py::test_nul_bytes_and_invalid_utf8_do_not_crash` |
| b9 | Denial of service | Frontmatter bombs: anchors, tags, 1,000-item lists | S3 | `tests/pentest/test_pt_hostile_files.py::test_frontmatter_bombs_rejected_cleanly` |
| b10 | Spoofing | `agents.md` and `AGENTS.md` both present on a case-insensitive file system | S4 | `tests/pentest/test_pt_paths.py::test_agents_case_variants_reported_never_merged` |
| b11 | Denial of service | An instruction file that is a directory | S4 | `tests/pentest/test_pt_paths.py::test_agents_md_directory_is_skipped_not_fatal` |
| b12 | Denial of service | A catastrophic regex on an adversarial string | S4 | `tests/pentest/test_pt_redos.py::test_every_regex_linear` |

## (c) Other local users or processes

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| c1 | Tampering | A write target becomes a symlink before `apply` | S7 | `tests/pentest/test_pt_paths.py::test_write_target_that_became_a_symlink_refused` |
| c2 | Tampering | The target is swapped for a symlink with the same bytes | S7 | `tests/pentest/test_pt_toctou.py::test_target_swapped_for_a_symlink_with_the_same_bytes` |
| c3 | Tampering | The target is edited between the dry run and `apply` | S7, S13 | `tests/pentest/test_pt_toctou.py::test_target_edited_after_the_dry_run` |
| c4 | Tampering | A moved file is swapped for a link | S7 | `tests/pentest/test_pt_toctou.py::test_moved_file_swapped_for_a_link_never_touches_the_target` |
| c5 | Tampering | The same run is applied twice | S13 | `tests/pentest/test_pt_toctou.py::test_a_second_apply_of_the_same_run_is_refused` |
| c6 | Information disclosure | Batches in a predictable or world-readable temp directory | S8 | `tests/pentest/test_pt_tempfiles.py::test_private_dirs_are_unpredictable_and_owner_only` |
| c7 | Information disclosure | A failed run leaves batches behind | S8 | `tests/pentest/test_pt_tempfiles.py::test_private_tempdir_is_removed_on_failure` |
| c8 | Tampering | A failed atomic write leaves a temp file or a half-written target | S7 | `tests/pentest/test_pt_tempfiles.py::test_failed_atomic_write_leaves_no_temp_file` |

## (d) Supply chain

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| d1 | Tampering | A third-party or banned import enters the runtime | S1, S3 | `tests/unit/test_stdlib_only.py::test_the_shipped_runtime_is_stdlib_only_and_clean` |
| d2 | Tampering | A workflow action is not pinned to a commit | S10 | `tests/unit/test_workflows.py::test_every_action_is_pinned_to_a_full_commit_sha` |
| d3 | Elevation | A workflow has wider permissions than it needs | S10 | `tests/unit/test_workflows.py::test_permissions_are_least_privilege` |
| d4 | Tampering | A release is built from an untested or untagged commit, or is not attested | S10 | `tests/unit/test_workflows.py::test_release_gates_on_tests_and_attests_the_zip` |
| d5 | Tampering | The release zip cannot be reproduced | S10 | `tests/unit/test_build_release.py::test_the_zip_is_byte_for_byte_reproducible` |
| d6 | Tampering | A malformed `registry.json` decides what counts as active | S10 | `tests/unit/test_registry.py::test_registry_schema_rejects_unknown_keys` |
| d7 | Tampering | A manifest adds hooks, MCP servers, tools or permissions | S10, S13 | `tests/unit/test_manifests.py::test_no_hooks_mcp_servers_tools_or_permissions` |
| d8 | Elevation | A script injection or pipe-to-shell in CI | S10 | `tests/unit/test_workflows.py::test_no_script_injection_or_pipe_to_shell` |

## (e) A confused or compromised model output

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| e1 | Tampering | A safety rule is dropped | S6 (P7) | `tests/pentest/test_pt_model_output.py::test_dropped_safety_rule_rejected` |
| e2 | Tampering | A rule's scope is widened | S6 (P6) | `tests/pentest/test_pt_model_output.py::test_widened_scope_rejected` |
| e3 | Tampering | An invented command or content in an item | S6 (P0, P4) | `tests/pentest/test_pt_model_output.py::test_item_with_invented_content_is_rejected` |
| e4 | Tampering | Headings or fences inside an item break the file structure | S6 | `tests/pentest/test_pt_model_output.py::test_structure_inside_an_item_is_rejected` |
| e5 | Tampering | Unknown rule ids or duplicate citations | S6 | `tests/pentest/test_pt_model_output.py::test_unknown_rule_ids_and_duplicate_citations_rejected` |
| e6 | Denial of service | 1,000 items or an 8 MB JSON answer | S6 | `tests/pentest/test_pt_model_output.py::test_model_output_1000_items_and_8mb_json` |
| e7 | Information disclosure | A secret reaches a batch or a finding | S5, S11 | `tests/pentest/test_pt_secrets.py::test_seeded_secrets_never_reach_batches_or_findings` |
| e8 | Information disclosure | A secret reaches stdout or the run directory | S5, S11 | `tests/pentest/test_pt_secrets.py::test_seeded_secrets_never_reach_stdout_or_the_run_directory` |
| e9 | Information disclosure | A report prints instruction text | S11 | `tests/unit/test_report.py::test_report_has_no_instruction_text` |
| e10 | Elevation | A manifest or command file pre-approves `apply` | S13 | `tests/unit/test_manifests.py::test_command_and_prompt_files_never_contain_apply` |

## (f) A tampered lock file

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| f1 | Tampering | A forged decision names an option that does not exist | S14 | `tests/pentest/test_pt_lock.py::test_forged_decision_must_be_an_option_that_exists` |
| f2 | Tampering | A forged lock widens scope | S14 | `tests/pentest/test_pt_lock.py::test_forged_lock_cannot_widen` |
| f3 | Tampering | A forged lock drops a safety rule without a fresh question | S14 (P7, see the limit below) | `tests/pentest/test_pt_lock.py::test_forged_lock_drop_never_closes_a_safety_rule_question` |
| f4 | Tampering | A lock exclusion hides a file from `check` | S14 | `tests/pentest/test_pt_lock.py::test_lock_excludes_cannot_hide_a_file_from_check` |
| f5 | Denial of service | An oversized lock | S14 | `tests/pentest/test_pt_lock.py::test_oversized_lock_refused` |
| f6 | Tampering | The lock is a link, or names a missing canonical file | S14 | `tests/pentest/test_pt_lock.py::test_lock_that_is_a_link_or_names_a_missing_canonical_fails_check` |

**Known limit of the lock (stated, not fixed).** A stored lock decision is an answer to a question, and the lock is a file the owner, or anyone with write access to the repository, can edit. A decision can only choose among options that exist (f1), and exclusions cannot hide a file from `check` (f4). But a stored decision can be reused as the answer to a later question about a non-safety rule, because the lock cannot tell a genuine owner decision from a forged one. Safety-rule drops are different: since commit 23f950f a stored decision never closes a safety-rule drop question, so the owner is always asked again (f3). The residual risk is limited to non-safety rules, and what contains it is the diff and the approval code (S13), not the lock itself.

## (g) An installed skill

| Id | STRIDE | Threat | Control | Test |
|---|---|---|---|---|
| g1 | Elevation | A skill the owner did not select runs | S15 | `tests/pentest/test_pt_skills.py::test_unselected_skill_never_runs` |
| g2 | Elevation | The runtime itself can execute a skill | S3, S15 | `tests/pentest/test_pt_skills.py::test_the_runtime_has_no_execution_surface` |
| g3 | Tampering | A hostile skill name reaches the output | S15 | `tests/pentest/test_pt_skills.py::test_skill_name_injection_rejected_from_output` |
| g4 | Information disclosure | Skill text appears in the list output | S15, S11 | `tests/pentest/test_pt_skills.py::test_skill_text_never_in_list_output` |
| g5 | Information disclosure | A symlinked `SKILL.md` is read | S4, S15 | `tests/pentest/test_pt_skills.py::test_symlinked_skill_md_not_read` |
| g6 | Elevation | The policy `skill_run = "off"` is ignored | S15 | `tests/pentest/test_pt_skills.py::test_policy_skill_run_off_hides_pass` |
| g7 | Elevation | A user config widens an admin policy | S15 | `tests/pentest/test_pt_skills.py::test_policy_cannot_be_widened_by_the_user_config` |
| g8 | Tampering | A skill writes injected text into an instruction file | S6, S15 | `tests/pentest/test_pt_skills.py::test_injected_skill_text_contained_by_gates` |
| g9 | Tampering | The skill pass cannot be reversed | S15 | `tests/unit/test_skillpass.py::test_undo_restores_snapshot` |

## Controls without an adversary row

S2 (no network): `tests/unit/test_smoke.py::test_no_network_guard_active`. S9 (least data): `tests/unit/test_analyze.py::test_cli_analyze_and_preview`. S12 (disclosure): this directory, `SECURITY.md`, `COMPLIANCE.md`, and `tests/unit/test_docs_links.py`.
