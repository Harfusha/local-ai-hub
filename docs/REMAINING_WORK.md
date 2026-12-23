<!-- historical-document -->

# Remaining work — historical handoffs through 2026-12-13

This file preserves dated handoffs and acceptance evidence from 13 December
2026. Its checkpoints are historical and are not the current work queue.

## 2026-12-13 release and installer checkpoint

The published baseline is `9a685cefae0451cac4aa0e1d6675ff2e04c62072` on
`master`. Last available GitHub evidence: Documentation run `49047117091`
succeeded; CI run `49047117122` completed with failures in fast-contract
token-policy wording and Ubuntu/Python 3.14 integration model-override
contracts. A current-turn status refresh failed at transport, so GitHub state
was not freshly rechecked. The targeted dirty-tree reruns below pass, but do
not replace exact-SHA CI or live-install acceptance. Live Codex plugin
activation and actual Stop remain unverified; installation stays gated on
green CI and an available GUI slot.

### Targeted reruns for published CI failures

On 2026-12-13, after correcting the canonical token-policy wording and updating
stale router expectations to the enforced quality floor, these focused commands
passed on the dirty tree based on `9a685cefae0451cac4aa0e1d6675ff2e04c62072`:

- `python -m pytest -n 0 tests/test_router.py::test_second_opinion_enforces_foreground_quality_floor_and_rejects_unknown_model tests/test_router.py::test_fast_route_rejects_explicit_background_model_below_quality_floor -q --tb=short` — exit 0, 8 passed in 0.89 s.
- `python -m pytest -n 0 tests/test_generation_execution_policy.py::test_only_automatic_default_can_select_a_qualified_alternative tests/test_generation_execution_policy.py::test_reason_automatic_route_and_explicit_same_model_override_require_qualification -q --tb=short` — exit 0, 3 passed in 1.35 s.
- `python -m pytest -n 0 tests/test_adoption_endpoint_attribution.py::test_second_opinion_model_override_through_mcp_and_http -q --tb=short` — exit 0, 1 passed in 8.94 s.
- `python -m pytest -n 0 tests/unit/test_mcp_codex_schema_visibility.py::test_registered_task_schema_tracks_live_actions_and_enforces_request_id_scope -q --tb=short` — exit 0, 1 passed in 4.30 s.
- `python -m pytest -n 0 tests/test_token_economy_tools.py::test_agent_instructions_keep_safe_fallback_without_token_telemetry -q --tb=short` — exit 0, 1 passed in 1.28 s.
- `python -m pytest -n 0 tests/test_setup_state_owner.py -q --tb=short` — exit 0, 5 passed in 1.11 s.
- `python tools/sync_provider_docs.py --check` — exit 0, 67 files checked, 0 stale.

These are local focused checks only. The candidate is now published as
`f6b4216139bc665523595fa8597ad48c3bf36e64`; Documentation run `49050709465` is
in progress and CI run `49050709420` is pending for that exact SHA. The
installer remains uninstalled. Actual Codex Stop and plugin activation remain
unverified; the GUI slot is occupied as shown by the read-only process check
below.

Source/test SHA-256 for the reruns: `src/local_ai_hub/generator.py`
`fca7d79286b159b9dd273118d3c4759a371ee75a159c3b829c58627f7ea32a13`,
`tests/test_token_economy_tools.py`
`fc19966bfa2329cb889ff1ab8840c983db443cc676e1fa3e0f835f64218779ca`,
`src/local_ai_hub/router.py`
`98f062ee720d7bd3615284d52ceb907400d5daebb06423287136c9032203996b`,
`tests/test_router.py`
`ccca450a15a33ff74d162965dd0f44a2334f60dea168fabb8877f09fe576e0f3`,
`src/local_ai_hub/service_generation.py`
`e76213f98c403f701276f9625c135c5cf7aaa033d27ae56544c41cbd61986a9e`,
`tests/test_generation_execution_policy.py`
`a34be16fdc0190684e7ded4ce0302d17ef9885268958ec7668427a354698238b`,
`src/local_ai_hub/service_delegation.py`
`be12e57aacf7b5d4a09f54d8273f15e0a647bcc77c2eabf45568a374028e6944`,
`tests/test_adoption_endpoint_attribution.py`
`c3c6574044016535db6773a94c57dfc50627d69004f67e928c81ed63340c79dd`,
`src/local_ai_hub/mcp_server.py`
`2bd4d4883da973c43f2f1f0f8c202f8283e565db2a4eeef5a13c2c8ae52006a0`,
`tests/unit/test_mcp_codex_schema_visibility.py`
`461b6c38d42516d91ea60d80e863e66dce80edb0a97931fdcc808783c8cb5bbd`,
`tests/test_setup_state_owner.py`
`87612b32fecb68bc519b2258e2b1c168a510c785d2b1e2be319a5a4d957a6288`,
and `tools/setup.py`
`478e5785a90f247cf33b904217735a8efcc75781bc896d8a56f64584bda9b366`.
At this evidence capture, `git status` showed 104 modified tracked files, 7
untracked files, 0 staged files. All test evidence came from this dirty tree;
no unrelated paths were staged.

### Model pin and integrity restoration

Reviewed WIP had removed immutable model revisions and SHA-256 checks from the
Laya, embedding, and reranker paths. Those gates are restored to the existing
published pins. The model loader validates hash manifests before cache/network
access, rejects POSIX and Windows absolute/traversal paths, and hashes files in
bounded chunks. Downloads remain opt-in.

- `python -m pytest -n 0 tests/test_trained_models.py -q --tb=short` — exit 0,
  16 passed in 0.65 s; mocked Hub download only, no network. Source SHA-256
  `src/local_ai_hub/trained_models.py` `96002ac6effd9ab563dc0b677f589fdcf61a9a791f31bbcde56a9b996161b063`;
  test SHA-256 `tests/test_trained_models.py`
  `4554fc59f756bacb29ff7c23b004270a875bf9c0bbc87a4d1c0bbf86581f542f`.
- `python -m pytest -n 0 tests/test_integrated_acceleration.py::test_reranker_device_switch_to_unqualified_gpu_fails_before_cache_write -q --tb=short`
  — exit 0, 1 passed in 0.76 s. `src/local_ai_hub/reranker.py` SHA-256
  `2c55c81e9cd3551dde4647a6089f17cdd40888c2e647a62d1acb8278f8917d44`;
  test SHA-256 `tests/test_integrated_acceleration.py`
  `e07cb8bb6bbbe29b9be7ee071ac24969f6f1aa1e5992707e7c4b91db960a3350`.
- `python -m pytest -n 0 tests/test_embedding_cache.py::test_embedding_trust_remote_code_fails_closed_without_pinned_review tests/test_embedding_cache.py::test_embedding_trust_remote_code_stays_disabled_with_pinned_hash_only -q --tb=short`
  — exit 0, 2 passed in 1.11 s. `src/local_ai_hub/embeddings.py` SHA-256
  `9244d80d508edc580ed889c5049925b758086d3a138108b750fbe8e60dc8eaf9`;
  test SHA-256 `tests/test_embedding_cache.py`
  `a1ff44117fb3dc5410a0d8f7f4c403092bc1cc9ba65b223cbb3993d6b8ee45ff`.
- `python -m pytest -n 0 tests/test_setup.py::test_laya_only_accepts_a_verified_cpu_fallback -q --tb=short`
  — exit 0, 1 passed in 1.21 s. `tools/setup.py` SHA-256
  `9bdc3270e7734b61384116bdf7806ab67406136b4dd196f27c9913aeadd94c51`;
  test SHA-256 `tests/test_setup.py`
  `6dc8ec4aa8352acbea900c7dedc8fed4fd1b9390055872f18a43e2626700dd5b`.
- `python -m pytest -n 0 tests/test_windows_setup.py::test_install_uses_reviewed_options_and_fails_unready_service -q --tb=short`
  — exit 0, 1 passed in 1.69 s. `tools/windows_setup.py` SHA-256
  `f50867778326eb3ebd34dfc573175f82e966a5892d2228210ef943574a4b7bc1`;
  test SHA-256 `tests/test_windows_setup.py`
  `e60dec2580f6aa62d76ccb591dcc3e81f8bfef8be3d1a1ee4df8929c9f34a37b`.
- `python -m pytest -n 0 tests/test_update_install_state_owner.py -q --tb=short`
  — exit 0, 5 passed in 4.69 s; test SHA-256
  `51568f78c495f81c98424343a43d1b8ac032ad30dc200f6c98f1a8c74790f741`.
- `python -m pytest -n 0 tests/test_setup_state_owner.py -q --tb=short` — exit 0,
  5 passed in 1.18 s; test SHA-256
  `87612b32fecb68bc519b2258e2b1c168a510c785d2b1e2be319a5a4d957a6288`.
- A `tomllib` check confirmed root/package defaults match and contain 3 pinned
  40-hex revisions plus valid SHA-256 manifests; exit 0. Both defaults SHA-256
  `06a55f6157db81cb979c49acd2f24ef1f8ad482426ad39d83e85c2dca0f5c3a3`.

After this evidence capture, `git status` showed 103 modified tracked files,
8 untracked files, 0 staged files. These remain dirty-tree checks; no Laya
inference, model download, installation, or release acceptance occurred.

Read-only GUI/process check on 2026-12-13:
`Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'local-ai-hub|ollama|codex' } | Select-Object ProcessId,Name,ExecutablePath | Format-Table -AutoSize`
exited 0 and returned 11 matching processes. Repo desktop PID 37832 is
`<HUB_ROOT>\desktop\target\debug\local-ai-hub-desktop.exe`;
Codex and Ollama processes also exist. No process was modified. This does not
prove Hub HTTP readiness; it confirms the GUI slot is occupied and PID 37832
must remain untouched until its owner releases it.

Targeted installer evidence, all with normal pytest cache enabled and `-n 0`:

- `python -m pytest -n 0 tests/unit/test_install_identity.py -q --tb=short` —
  exit 0, 18 passed in 3.16 s. Test SHA-256
  `18f1f6d57910b3418e0275c3ebc4b11546a8231474163b2c80263a50f8722ed4`; helper
  `src/local_ai_hub/install_identity.py` SHA-256
  `ed88e0a0075f2c51ec8aea806b648ccc96897881fa3daddbdbdebad12bf17cf9`.
- `python -m pytest -n 0 tests/test_setup_state_owner.py -q --tb=short` — exit 0,
  5 passed in 1.11 s on 2026-12-13. Test SHA-256
  `87612b32fecb68bc519b2258e2b1c168a510c785d2b1e2be319a5a4d957a6288`;
  `tools/setup.py` SHA-256
  `478e5785a90f247cf33b904217735a8efcc75781bc896d8a56f64584bda9b366`.
- `python -m pytest -n 0 tests/test_update_install_state_owner.py -q --tb=short` —
  exit 0, 5 passed in 4.71 s. Test SHA-256
  `51568f78c495f81c98424343a43d1b8ac032ad30dc200f6c98f1a8c74790f741`;
  `tools/update_install.py` SHA-256
  `c1b05a9b72becaabc570d9e67e1dd7d4feafec4dbd109ed96ac9d89c400bd9cb`.
- `python -m pytest -n 0 tests/test_update_install.py::test_update_refuses_state_migration_and_candidate_start_when_runtime_stop_is_unconfirmed -q --tb=short`
  — exit 0, 2 passed in 1.08 s. Test SHA-256
  `2658de76bf0af668b5ea52c7c5b74779c5734060bc88f9018331b6b1177ae8bd`.
- `python -m pytest -n 0 tests/test_setup.py::test_fresh_target_stop_check_preserves_existing_state_supervisor_marker -q --tb=short`
  — exit 0, 1 passed in 3.73 s. Test SHA-256
  `6dc8ec4aa8352acbea900c7dedc8fed4fd1b9390055872f18a43e2626700dd5b`.
- `python -m pytest -n 0 tests/test_service_startup.py -q --tb=short` — exit 0,
  30 passed in 3.42 s. Test SHA-256
  `4ba8df4bce2aff5d32971c206b3b8a836d0192afd440f7a55d056b25ba4c9c10`;
  `tools/service.py` SHA-256
  `caafa407ec4984b4f41640521217e45ad2397f98f45f4a0795c2ee225058f83f`.

During test authoring, the update stop fixture first failed before reaching its
stop assertion because its state schema was invalid, then because the fixture
lacked the required install identity; both were fixed in the test fixture and
the final two cases passed. The owner-rollback test first asserted that no state
restore event could occur; the final test allows restore under lease and checks
that the prior service remains disabled when owner verification fails. The
fresh-target test was narrowed to the stop-target contract after an attempted
callback drove an unrelated real venv/pip setup path; its final targeted run
passed without that path. These earlier fixture/expectation failures are not
production acceptance evidence.

At the check, the checkout had 100 modified tracked paths and 7 untracked paths,
with nothing staged. The listed installer source/tests were dirty or untracked;
no live installation, plugin activation, or service restart was performed.

## Outgoing object inventory checkpoint

At local HEAD `ab16f7a79b57cb6c80ee1588a981a9fa72660432`,
`git ls-remote origin refs/heads/master` returned
`88659629f9b3cea4973f9356fc93e4fc68475c48` and
`git merge-base --is-ancestor refs/remotes/origin/master HEAD` exited 0.
Enumerating `git rev-list --objects refs/remotes/origin/master..HEAD` and
checking each object with `git cat-file --batch-check` yielded 79 blobs,
3,510,280 bytes total, maximum blob 197,978 bytes; 50 commits and 134 trees.
The first PowerShell grouping attempt misparsed the pipeline and is not
evidence. The corrected Python subprocess enumeration exited 0. This is a
checkpoint, not a final outgoing-object or remote-SHA audit; repeat against
the exact candidate before any push.

## Verification receipt concurrency investigation

On dirty HEAD `e8091cefd78251cf5b8ce7b79b745f3073641354`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_completion_rejects_receipt_inserted_after_evaluation_before_cas`
exited 1: 2 failed in 19.18 s. Both cases stopped at the initial evaluation
because the fixture lacked a valid passing receipt; neither reached the intended
concurrent insertion. The dirty test SHA-256 was
`38d926b031f337ed7f1f3f24527429569d76db88606b3158871a242d074df624`.
That failure did not test the proposed receipt snapshot and transactional
comparison; it is not proof that the race is fixed.

After correcting the fixture and adding its missing `monkeypatch` argument, the
same command on dirty HEAD `83101244ec36ced13691884fac6161bcaec12c91` exited 0:
2 passed in 21.25 s. Before that correction it exited 1: 2 failed in 16.63 s
with `NameError: monkeypatch`. At the successful run, dirty SHA-256 values were
`agent_task_plan.py` `e9e7324d55c4082d0554eeae3883a1f62d42c8d0b9a3277163536195b9e061b8`,
`agent_task_lifecycle.py` `fb0991eab3383413a0b322e0d1df4e2237923abb9309fe4ac36b43b02c7212db`,
`agent_verification.py` `e7eb2de8108b7455da08b83b689237925a991ec53fc8ead7291d2c2341e2f34f`,
`verification_rules.py` `d19955b007109bc76acb79b9616858ec77e32c98c988e6da7226aabebdf153e5`,
and `tests/test_agent_tasks.py` `f7e51d1cb11efcfafa0a52c80ff610cc9270f3a33747d0e36ac1be9814760b50`.
This verifies the two failed-receipt insertion paths only; broader VEE review,
other independent safety data, exact-candidate CI and live acceptance remain open.

On dirty HEAD `16ca24b94b7c1e14ddbd97dfad068947d6e17561`, with the same
five source/test hashes above, `python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_completed_succeeds_when_verified tests/test_agent_tasks.py::test_repeated_complete_revalidates_completed_task_with_trusted_project_evaluator tests/test_agent_tasks.py::test_project_wrapper_completes_ordinary_task_without_receipts`
exited 0: 3 passed in 24.50 s. This covers verified completion, repeated
completion validation, and an ordinary task without receipts; it is not CI.

Read-only review identified further assessment-to-commit windows outside the
receipt table and task projection: repository knowledge and scope read mutable
project state, while evidence/artifact stores and command proof files are read
separately. Their epochs or contents are not bound to the task CAS. The review
has not reproduced a concrete production race; task checkpoint blockers,
fences, critic state and open-problem state are covered by projection CAS.
Unblock VEE acceptance by establishing a shared versioned assessment or safe
commit-time validation for the external inputs and testing the actual boundary.

On dirty HEAD `7b09e2ea1d35d5435116527ec386cc85e80601ff`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_vee_completion_rejects_verification_store_on_different_database`
exited 0: 1 passed in 7.64 s. The dirty lifecycle, plan, verifier and test
SHA-256 values were respectively `d0258cddf4442dcc7bb67475ecab72dbd45d86adc8b71bd30f0d5d764c1cc15a`,
`e9e7324d55c4082d0554eeae3883a1f62d42c8d0b9a3277163536195b9e061b8`,
`e7eb2de8108b7455da08b83b689237925a991ec53fc8ead7291d2c2341e2f34f`,
and `42f45e1ed0c7d477b72aef75116ec02dba304f96105a10db68697cb18d3adaf6`.
This verifies the different-database rejection, not external input atomicity.

On dirty HEAD `350135930fd2409707a944e2229348138349160d`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_completion_rejects_repository_scope_change_after_evaluation_before_commit`
exited 0: 1 passed in 8.74 s, test SHA-256
`53232ae9bdc745240a39eedda839d1597f4adef70a700653750ac680583f5840`.
Review found the test could catch a baseline gate error before injecting the
scope change. It is not evidence that the race was reached or prevented; a
marker proving the injection point and a fresh run are required.

## Launcher identity fixture checks

On overall dirty HEAD `835502a2658c9f293b34dbff7b454946fcceb126`,
`python -m pytest -n 0 -q --tb=short tests/test_service_startup.py::test_denied_scheduler_keeps_user_logon_startup tests/test_service_startup.py::test_windows_registration_quotes_entrypoint_in_install_path_with_spaces tests/test_service_startup.py::test_wmi_spawn_detached_passes_active_config 'tests/test_service_startup.py::test_posix_service_registration_passes_selected_root_and_config[darwin]' 'tests/test_service_startup.py::test_posix_service_registration_passes_selected_root_and_config[linux]'`
exited 0: 5 passed in 4.61 s. The dirty `tools/service.py` SHA-256 was
`caafa407ec4984b4f41640521217e45ad2397f98f45f4a0795c2ee225058f83f`;
the dirty `tests/test_service_startup.py` SHA-256 was
`4ba8df4bce2aff5d32971c206b3b8a836d0192afd440f7a55d056b25ba4c9c10`.
An earlier run of the same command exited 1: 4 passed, 1 failed in 4.65 s;
the Linux fixture expected unescaped Windows path separators. The test was
corrected to decode and compare the systemd environment values. These mocked
fixtures do not prove actual service registration, upgrade, ownership transfer
or rollback; those remain blocked on complete installer integration and a
verified candidate.

## Supervisor identity publication check

On overall dirty HEAD `4b98246d2df219aa1d9231fd04951cac3533481b`,
`python -m pytest -n 0 -q --tb=short tests/unit/test_install_identity.py::test_supervisor_acquire_validates_state_owner_before_publishing_process_files`
exited 0: 1 passed in 1.45 s. The untracked test SHA-256 was
`9bb73eb6fab42d8a0459d4ac6db1eadfd9d34983dbE8d704bd73355a28113422`;
the dirty supervisor SHA-256 was
`ded4ee765ecd4c2bfdd1effbc2bc33570c33498628d7e9dcbc0ef8a68860f533`.
Markerless and matching identity succeeded; missing or mismatched identity
failed before PID/owner publication and released the guard. This fixture does
not start a service or prove launcher integration or live upgrade.

## Current VEE snapshot matrix

On dirty HEAD `71f20c64de79b4c2c5d119afbbb6967249266581`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_vee_requires_trusted_revision_and_fresh_receipts tests/test_agent_tasks.py::test_waiver_capability_snapshot_rejects_live_owner_change tests/test_agent_tasks.py::test_revisionless_waiver_cannot_bypass_checkpoint_blockers tests/test_agent_tasks.py::test_revisionless_waiver_preserves_receipt_without_satisfying_criterion tests/test_agent_tasks.py::test_revisionless_waiver_rejects_mutated_generation`
exited 0: 5 passed in 28.17 s. Dirty SHA-256: test
`679947b0f023ecc78a29f0a79b98d75599246809b1611dc5b097283e684279d5`,
lifecycle `b51e8018eb6f090afd566593a096ea01f20785206b5225f2349d1b8cfb21b55b`,
evaluator `e7eb2de8108b7455da08b83b689237925a991ec53fc8ead7291d2c2341e2f34f`,
bridge `d19955b007109bc76acb79b9616858ec77e32c98c988e6da7226aabebdf153e5`.
This is not final-SHA acceptance or the complete blocker matrix.

## Supervisor shared lease regression checks

On overall dirty HEAD `958371ba4aefaa4b55198c7a88742cee26b27ced`,
`python -m pytest -n 0 -q --tb=short tests/unit/test_install_identity.py::test_supervisor_guard_and_state_lease_exclude_across_process_termination tests/test_supervisor_legacy_pid_lock.py::test_supervisor_preserves_unstructured_lock_without_owner_proof tests/test_supervisor_legacy_pid_lock.py::test_supervisor_reclaims_structured_owner_proven_stale`
exited 0: 4 passed in 5.80 s. Dirty supervisor SHA-256
`ded4ee765ecd4c2bfdd1effbc2bc33570c33498628d7e9dcbc0ef8a68860f533`;
untracked identity source and test SHA-256 respectively
`1392bd598203ebd689af1335bc3828194aa34b7f1356b0c0c76ec70a6a3cedb8` and
`6945730e5921e6575366abb41bed9c047ba064f0c224c2671a9c1118e0cbcadd`.
Claimed-identity supervisor integration, launcher wiring, migration and
rollback remain unverified; no service or live installation was started.

## Cross-process supervisor lock check

On overall dirty HEAD `99abe841461814a59de88ed02964d38cecd83f00`,
`python -m pytest -n 0 -q --tb=short tests/unit/test_install_identity.py::test_supervisor_guard_and_state_lease_exclude_across_process_termination`
exited 0: 1 passed in 2.93 s on Windows. The untracked test SHA-256 was
`6945730e5921e6575366abb41bed9c047ba064f0c224c2671a9c1118e0cbcadd`;
the untracked identity source SHA-256 was
`1392bd598203ebd689af1335bc3828194aa34b7f1356b0c0c76ec70a6a3cedb8`.
The focused test covers both lock directions and takeover after terminating
the holder. It does not prove service-manager stop, migration, rollback, or
an installed upgrade.

## Install identity unit checks

On overall dirty HEAD `7066543a5a5035cb86413677dec4644dff49dfb9`,
`python -m pytest -n 0 -q --tb=short tests/unit/test_install_identity.py::test_state_owner_manifest_mismatch_or_malformed_data_is_rejected tests/unit/test_install_identity.py::test_transfer_and_restore_preserve_exact_previous_manifest_bytes tests/unit/test_install_identity.py::test_restore_refuses_compare_and_swap_conflict_without_overwriting_it`
exited 0: 3 passed in 1.20 s. Both paths were untracked: source SHA-256
`1392bd598203ebd689af1335bc3828194aa34b7f1356b0c0c76ec70a6a3cedb8`,
test SHA-256 `8093435a426168efbbb222bcd1e6bec70b9bbb67cfb47a94d34be8e589f9e374`.
The source differed from its original handoff SHA; its owner reviewed and
released this exact version. These checks do not prove cross-process locking,
service stop, payload rollback, integration, or a live upgrade.

## Outgoing object inventory checkpoint

At local HEAD `05849215c78748027f0ed6072eec2dbe3bd74ba9` and locally known
`origin/master` `88659629f9b3cea4973f9356fc93e4fc68475c48`,
`git merge-base --is-ancestor origin/master HEAD` exited 0. PowerShell command
`git rev-list --objects origin/master..HEAD | ForEach-Object { ($_ -split ' ',2)[0] } | git cat-file --batch-check='%(objecttype) %(objectsize)' | ForEach-Object { if ($_ -match '^blob ([0-9]+)$') { [long]$Matches[1] } } | Measure-Object -Sum -Maximum`
exited 0: 67 outgoing blobs, 2,735,499 bytes total, largest 197,978 bytes.
The index was empty and the working tree dirty. This snapshot precedes this
documentation commit and later work; recheck all objects and remote ancestry
at publication time. It does not prove CI or deployment.

## OpenCode Windows reader diagnostic check

On dirty HEAD `778e8de8340e9f5c6ea4564955618d7a5b13d546`,
`python -m pytest -n 0 -q --tb=short 'tests/test_opencode_pipe_windows_e2e.py::test_managed_session_bridge_and_opencode_profile_boundary[receipt]'`
exited 0: 1 passed in 31.54 s. The dirty test SHA-256 was
`bef67b7165d6c3f56285c87bc42f00927139e588b1231e44c511bbfb83f64e60`;
command execution sources and other paths were dirty. No unraisable reader
exception was observed, so the Windows CI warning cause and diagnostic capture
remain unverified. The diagnostic hunk was subsequently reverted: its hook
ended with the fixture and its event filter was not verified. Capturing a late
worker event needs a process-lifetime hook that forwards the original event
once to pytest. This is not final-SHA CI evidence.

## Missing configuration resolver check

On dirty HEAD `5c98d668833551f99967244eff6eb7cf6f0583b2`,
`python -m pytest -n 0 -q --tb=short tests/test_project_verification_rules.py::test_project_completion_missing_resolver_returns_configuration_blocker`
initially exited 1 because the test project identity was not bootstrapped.
After fixing the fixture, it exited 0: 1 passed in 5.19 s. The dirty test
SHA-256 was `3c5cc254633470c66b52a922ff9d3908cf197c573172342729b4412ad2bcdc67`;
the bridge and task sources were dirty. The resolver failure remains
fail-closed; final-SHA validation remains open.

## Receipt freshness checks

On dirty HEAD `3c612eda8af9a4b2e2449764d704999e08dcf94c`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_verification.py::test_completion_rejects_receipt_from_previous_mutation_generation tests/test_agent_verification.py::test_current_revision_rejects_fresh_receipt_from_other_revision`
exited 0: 2 passed in 0.93 s. Dirty test SHA-256
`0007cb12b7ef24825c63b11385d64d520d0e2d1e9374edadcf47545a8b090064`;
dirty evaluator SHA-256
`e7eb2de8108b7455da08b83b689237925a991ec53fc8ead7291d2c2341e2f34f`.
Other task sources were dirty. Final-SHA acceptance remains open.

## Receipt identity and proof checks

On dirty HEAD `ee3a23baad26f920d7c435ab75e4cf653ec35cee`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_verification.py::test_newer_failed_receipt_supersedes_older_pass tests/test_agent_verification.py::test_completion_rejects_receipt_with_mismatched_identity tests/test_agent_verification.py::test_completion_rereads_and_rejects_deleted_proof_artifact`
exited 0: 4 passed in 1.55 s. An earlier run on the same HEAD exited 1 with
2 failed and 2 passed because the identity fixture stopped at the missing
trusted revision gate. The updated identity test directly exercises receipt
evaluation; it does not prove lifecycle integration. Dirty test SHA-256
`0007cb12b7ef24825c63b11385d64d520d0e2d1e9374edadcf47545a8b090064`;
the evaluator and lifecycle were dirty. Final-SHA validation remains open.

## Failed waiver receipt check

On dirty HEAD `b5106cdf93057fb5ced811dace9ed124b6c464d0`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_revisionless_waiver_keeps_failed_receipt_blocked`
exited 0: 1 passed in 2.18 s. The dirty test SHA-256 was
`679947b0f023ecc78a29f0a79b98d75599246809b1611dc5b097283e684279d5`;
the lifecycle, bridge and evaluator were also dirty. A failed receipt owned
by the correct owner remained a hard blocker, not an unverified criterion.
Final-SHA validation and the remaining blocker matrix remain open.

## Wrong-owner waiver receipt check

On dirty HEAD `3e08412e720ca3575509d5764069a64eb902a056`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_revisionless_waiver_keeps_wrong_owner_receipt_blocked`
exited 0: 1 passed in 3.78 s. The dirty test SHA-256 was
`94abff6d740d3d80e55392fb5035706a1adfe43d54fe2d5296a39c86e4295b33`;
the lifecycle, bridge and evaluator were also dirty. A receipt attributed to a
different owner remained a hard blocker, not an unverified waiver criterion.
Final-SHA validation and the remaining blocker matrix are still open.

## Direct bridge missing-root check

On dirty HEAD `683a2c2d55cd7552dddc01f158e8ea4506a5288d`,
`python -m pytest -n 0 -q --tb=short tests/test_project_verification_rules.py::test_project_completion_without_trusted_root_skips_project_and_receipt_resolution`
exited 0: 1 passed in 1.96 s. The dirty test SHA-256 was
`70c4a8bccf281c1a18ad7fd3420eb345da64d5a6bb2527b6a217669d63adcdf2`;
the bridge and lifecycle were dirty. The regression checks that neither
project resolution nor receipt evaluation runs without a trusted root.
Final-SHA validation remains open.

## Missing task root fail-closed check

On dirty HEAD `442f54161a2e0558bd6070522f7af44fe170fcb2`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_completed_rejects_generic_kwargs_evaluator_for_project_rules tests/test_agent_tasks.py::test_completed_uses_receipts_when_no_project_root_is_available`
initially exited 1: 1 passed, 1 failed. An empty resolved root was accepted
as distinct from `None`, permitting project resolution against the current
directory. After rejecting an empty root in lifecycle and evaluator bridge,
the same command exited 0: 2 passed in 7.75 s. Dirty SHA-256: test
`0a086306d483f7871507edc64377f27f5f09c26930045561c6c553846e6440d9`,
bridge `d19955b007109bc76acb79b9616858ec77e32c98c988e6da7226aabebdf153e5`,
lifecycle `37ef4816d046c1a65ce5132de21d87191af5edff5cc38548b0702f6103a31abf`.
The evaluator was also dirty. Direct bridge coverage and final-SHA validation
remain open.

## Project knowledge language checks

On overall dirty HEAD `64ef802f28f3d8ea3999b04a4ae35f0daf35dc1f`,
`python -m pytest -n 0 -q --tb=short tests/test_repo_knowledge.py::test_cosmetic_change_stays_compact_and_payment_change_gets_business_context tests/test_repo_knowledge.py::test_czech_query_and_changed_paths_select_business_context`
exited 0: 2 passed in 1.25 s. Both relevant paths were clean: source SHA-256
`8f62c927b6afae125db95354a91b036dde482209e3c894300f7bf57378fd44e6`,
test SHA-256 `63afdabca94b1cf2fe582ab9e3e350cf92a6069d31ab53b34b7e2c003779a5d8`.
These focused EN/CZ retrieval checks do not
prove human correction provenance or live acceptance.

## Project verification bridge checks

On dirty HEAD `dd9f9c8a6af23a0ec1bee8b165363deb55d5f2c6`,
`python -m pytest -n 0 -q --tb=short tests/test_project_verification_rules.py::test_project_completion_forwards_config_and_task_generation_to_t09_store tests/test_project_verification_rules.py::test_project_completion_rejects_invalid_mutation_generation_before_t09_call`
exited 0: 5 passed in 2.91 s. The test file was clean, SHA-256
`341ca4afe39fddaa689750cf56065c72211a30a5cebf86ea7c653db31cfbb8f8`;
the bridge, lifecycle and evaluator remained dirty. This verifies focused
forwarding and invalid-generation rejection, not the final candidate.

## HTTP persisted-receipt CI regression check

On dirty HEAD `b9544af6eaa6052848e1512139145643207ff33e`,
`python -m pytest -n 0 -q --tb=short tests/test_project_verification_rules.py::test_http_task_completion_uses_persisted_project_receipts`
exited 0: 1 passed in 10.13 s. The test was clean, SHA-256
`341ca4afe39fddaa689750cf56065c72211a30a5cebf86ea7c653db31cfbb8f8`;
the bridge, lifecycle and evaluator were dirty, SHA-256 respectively
`3a05d8f36f476dc8ac468ed5613a91b5d6e14fae958098b481228b8b6e4b5db8`,
`b5f8c28fc102f2c8e1a9b46b0c6710ecf02390037030a1d738a0ca8a7276094b`,
`e7eb2de8108b7455da08b83b689237925a991ec53fc8ead7291d2c2341e2f34f`.
The Windows 3.14 CI timeout cause remains unproven; this focused result is not
final-SHA CI or live acceptance.

## Owner-bound replay and repeated completion

On dirty HEAD `9950bb40cd515808f51118ea0029247a84ad524d`,
`python -m pytest -n 0 -q --tb=short tests/test_repo_plan_storage.py::test_idempotency_key_replay_is_bound_to_owner`
exited 0: 1 passed in 0.51 s. Dirty test SHA-256
`df4dbf12342a6f46993ae64e16e2fd61906defd0e936be5613672f771ba8458b`;
the test was committed in `a10ec000`.

On dirty HEAD `a10ec00049a244a08e6321060ee704618f0a2153`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_repeated_complete_revalidates_completed_task_with_trusted_project_evaluator tests/test_agent_tasks.py::test_completed_rejects_non_boolean_verifier_result tests/test_agent_tasks.py::test_completed_fails_closed_when_project_config_cannot_resolve`
exited 0: 4 passed in 25.92 s after an earlier run at `9950bb40` exited 1
with 3 failed and 1 passed due to outdated test adapter arguments. Dirty test
SHA-256 `0a086306d483f7871507edc64377f27f5f09c26930045561c6c553846e6440d9`;
lifecycle, bridge and evaluator were dirty. Final-SHA acceptance remains open.

## Ordinary and verified task completion checks

On dirty HEAD `74fc97c575a5e3faef19a997cf5a34b8216e51fc`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_new_tasks_accept_ordinary_contract_without_verified_execution tests/test_agent_tasks.py::test_completed_succeeds_when_verified tests/test_agent_tasks.py::test_completed_requires_repository_revision_for_active_project_rule`
initially exited 1 (2 passed, 1 failed) because the verifier test adapter lacked
current keyword arguments. After forwarding them, the same command exited 0:
3 passed in 17.18 s. The dirty test SHA-256 was
`3abaa6616046bc41f3dd25d1812fc5dd48385863e0c1514e8bb3a8b0945373f9`;
the bridge, lifecycle, core and evaluator were also dirty. Final-SHA
verification remains open.

## Completion verification failures and correction provenance

On dirty HEAD `d6a294f07d5fc2d31f712ea5332f402b408b88bb`,
`python -m pytest -n 0 -q --tb=short tests/test_agent_tasks.py::test_project_rule_completion_rejects_inventory_receipt_without_alias_proof tests/test_agent_tasks.py::test_nonapplicable_project_rule_does_not_bypass_missing_receipt tests/test_agent_tasks.py::test_completion_verifier_failure_does_not_complete_task_or_add_receipt`
exited 0: 4 passed in 25.23 s, after two earlier failing runs exposed stale
mock contracts and an import-error handling defect. Dirty test SHA-256 was
`c2d4a6ce687309b152105cc148d241f9a75c72743495301cb124d3942eaac5e4`;
dirty bridge SHA-256 was
`3a05d8f36f476dc8ac468ed5613a91b5d6e14fae958098b481228b8b6e4b5db8`.
Lifecycle and evaluator were also dirty; this is not final-SHA evidence.

Human correction provenance remains unverified: the local `save_review`
route permits loopback clients with desktop-style headers and does not
authenticate a human reviewer. A proposed `human_review` attribution was
reverted. Unblock with a trusted reviewer identity/capability and a regression
that proves the recorded provenance follows that authority.

## Historical verification projection checks

On dirty HEAD `874a3311f59ff53e47b0e02b41b449e7ada23866`,
`python -m pytest -n 0 -q tests/test_repo_project_tasks.py::test_completed_task_verification_summary_is_scoped_and_redacted tests/test_repo_project_tasks.py::test_completed_task_without_verified_execution_has_no_verification_summaries tests/test_repo_project_tasks.py::test_completed_task_with_malformed_explicit_verified_execution_is_rejected`
exited 0: 3 passed in 0.81 s. The dirty projection SHA-256 was
`29c7d0873d83d13b7502f63d7536b5f1738280f152a1f61e0d3b9ddb926abcbc`;
the dirty test SHA-256 was
`ba7b9b6adca258d61aaa9088dd14d4592d2685bc8ad135e78d9146d9edd18e77`.
Projection and tests were committed as `d523c428`; this check does not prove
the final candidate or live project synchronization.

## Ordinary project completion and VEE checks

On dirty HEAD `d1643ebaa60c662564fc6622f5382685e1c2756c`,
`python -m pytest -n 0 -q tests/test_agent_tasks.py::test_vee_requires_trusted_revision_and_fresh_receipts tests/test_agent_tasks.py::test_project_wrapper_completes_ordinary_task_without_receipts tests/test_agent_tasks.py::test_vee_receipt_is_stale_after_revision_and_project_command_change`
initially exited 1 (2 passed, 1 failed) with a fixture that implicitly added
VEE. After correcting that fixture and the dirty wrapper, it again exited 1
(2 passed, 1 failed): projection required receipts for an ordinary task.
After the dirty projection fix the same command exited 0: 3 passed in 20.79 s.
SHA-256: test `3af3ae83aff1c42abee649005502393fd20dc3acb580343aab4fad6e32d47250`,
wrapper `97e79d04fbad474f6db384edba38462c1749cfb4a0885bc543c09b6049e9b16c`,
projection `29c7d0873d83d13b7502f63d7536b5f1738280f152a1f61e0d3b9ddb926abcbc`.
All three and the lifecycle and evaluator were dirty; final-SHA verification
and broader projection validation remain open.

## Completion gates and memory-resume checks

On dirty HEAD `e69e2893a0197839e2670cd3e23ab14c05424095`,
`python -m pytest -n 0 -q tests/test_agent_completion_waiver.py::test_completion_rejects_invalid_waiver tests/test_agent_completion_waiver.py::test_project_completion_rejects_migrated_empty_contract_before_preflight tests/test_agent_completion_waiver.py::test_completion_verifier_rejects_pending_fenced_work_even_with_waiver`
initially exited 1 (5 passed, 1 failed) because the fixture used a removed
internal keyword. After adapting the fixture to `_operator_waiver`, the same
command exited 0: 6 passed in 2.88 s. The dirty test SHA-256 after correction
was `918839ac95146b9230d75e078b4a3bba29df228ab4b2a6cd8154d4ef60849d73`;
the lifecycle, evaluator and bridge were also dirty.

On the same dirty HEAD, `python -m pytest -n 0 -q tests/test_agent_task_memory_adoption.py::test_resume_refreshes_memory_and_checkpoint_keeps_audit_bundle`
exited 0: 1 passed in 8.89 s. The test file was clean; task source files were
dirty. This does not establish the cause of the Windows CI failure or prove
the final candidate.

## VEE revisionless receipt and gate check

On dirty HEAD `0ac0553b3e85ba044d8879de76a97b4d7befb78d`,
`python -m pytest -n 0 -q tests/test_agent_tasks.py::test_revisionless_waiver_preserves_receipt_without_satisfying_criterion tests/test_agent_tasks.py::test_revisionless_waiver_keeps_revision_bound_execution_gates tests/test_agent_tasks.py::test_revisionless_waiver_rejects_mutated_generation`
exited 0: 4 passed in 13.89 s. The test file SHA-256 was
`5856e211f8bb861173f3bc09aa5a3717d3447c9ed24a6eac686a9e1c2265ff60`;
the test, lifecycle, evaluator and bridge files were dirty. The cases cover
receipt preservation, knowledge and critic gates, and mutation generation.
They do not establish the entire hard-blocker matrix or final-SHA acceptance.

## VEE capability regression check

On dirty HEAD `7929048a2ef65ee2479f46a6465446536c9cd4e2`,
`python -m pytest -n 0 -q tests/test_agent_tasks.py::test_invalid_waiver_capability_and_missing_revision_stay_blocked tests/test_agent_tasks.py::test_waiver_capability_snapshot_rejects_live_owner_change tests/test_agent_tasks.py::test_revisionless_waiver_cannot_bypass_checkpoint_blockers`
exited 0: 3 passed in 10.74 s. Test SHA-256
`16b552782b74172e40f523da14485ae6563c441abe760b3a3e0952c900dbcc9b`;
the test, evaluator, lifecycle and bridge were dirty. This covers forged
capability, owner snapshot change and checkpoint blocker; the full hard-blocker
matrix and receipt immutability remain unverified.

## VEE waiver follow-up

On dirty HEAD `7f1da5a1a011e23548c4e58c1dbc275e6bb1e0ce`,
`python -m pytest -n 0 -q tests/test_agent_completion_waiver.py::test_completion_requires_explicit_operator_waiver tests/test_agent_completion_waiver.py::test_project_completion_preserves_unverified_result`
exited 0: 2 passed in 4.80 s. Lifecycle, evaluator, bridge and test were dirty;
their SHA-256 values were respectively
`b5f8c28fc102f2c8e1a9b46b0c6710ecf02390037030a1d738a0ca8a7276094b`,
`e7eb2de8108b7455da08b83b689237925a991ec53fc8ead7291d2c2341e2f34f`,
`9e639c3342e86c49feafdb5611dde6d3b6d31fec812cb0fa7e0578659c091b9d`,
and `64bf6efda2b1247ab26594f3d23c8782582f573e9dc2566d7d828dbec1b38037`.
Hard-blocker, spoofed capability, snapshot race and receipt immutability
coverage remains outstanding; no source integration is claimed.

## VEE waiver working-tree check

At HEAD `a7f3882027712fe738a560c9b281f909b9740189`, command
`python -m pytest -n 0 -q tests/test_agent_completion_waiver.py::test_completion_requires_explicit_operator_waiver tests/test_agent_completion_waiver.py::test_project_completion_preserves_unverified_result`
exited 1: 1 failed, 1 passed in 2.80 s. Direct revisionless waiver failed
closed with `operator waiver awaits a typed snapshot-bound assessment`;
the project-wrapper case passed. Lifecycle, evaluator, bridge and test were
dirty. Their SHA-256 values were respectively
`b31cbc48c5bb42d7a3e28422f8027f543277859c9c385a747707aef3ea653585`,
`79dbe17d80039c4b1c4e7e2f1ad70ea34b896fb66c339893a1420af2ad80b246`,
`bcf674640d0eaac74728d8d9c73d508c6a8efc7f2c8177ede3ce99aa09aff234`, and
`64bf6efda2b1247ab26594f3d23c8782582f573e9dc2566d7d828dbec1b38037`.
Safe revisionless waiver and the integrated change remain unverified.

## GOAL 12 diagnostic follow-up

At dirty parent `733d36331fc1ef9f8254001ef5453af574505b9b`,
`python -m pytest -n 0 -q tests/test_repo_knowledge_sync.py::test_two_clone_semantic_conflict_is_read_only`
exited 0: 2 passed in 5.47 s. The test file was dirty, SHA-256
`ff4a6cea6bad6b8c52fee329099a67b667edd3015e5b41198b5e7b0bc2984275c`;
the relevant source was clean, and other checkout files were dirty. The test
diagnostic is committed as `1a9c508a`; it captures observed cat-file stages
without blob contents. The earlier Windows CI failure remains unexplained.

## GOAL 00 follow-up (2026-12-12)

CI 48975537767 on published `88659629f9b3cea4973f9356fc93e4fc68475c48`
finished with 32 successful, 3 failed and 3 skipped jobs. Package and release
jobs were skipped. Local commit `73c3c34b77b07ee9d9683cba015af8898868e2ca`
contains two focused test-fixture changes; it is not published or CI-verified.
On parent HEAD `b495c02bb854ab72ba0d1fb3872dce93846efa0b`, both tests ran with
their test files and `agent_task_core.py`, `agent_task_lifecycle.py`, and
`reranker.py` dirty:

- `python -m pytest -n 0 -q tests/test_project_completion_root.py::test_checkpoint_root_tampering_cannot_replace_trusted_task_root`: exit 0, 1 passed. Test SHA-256 `fc7d6c704e8df73e307a63fd6cdce826d158b1debd058b8682fb0d2296b697dd`.
- `python -m pytest -n 0 -q tests/unit/test_reranker_request_deadline.py::test_reranker_discards_late_result_and_holds_gpu_lease_until_work_finishes`: exit 0, 1 passed. Test SHA-256 `de90be9bd31a3d6e8c87d1e20958c332e9bddbcfb8c0705cef1b9d8407fa965f`.

GOAL 08 shared serialization for idle and direct project cleanup is in local
commit `e73ae197`. On dirty parent `166144a51a86486d68ffffc8d733c993f45d288f`,
`python -m pytest -n 0 -q tests/unit/test_cascading_dead_project_cleanup.py::test_deleted_project_cleanup_prunes_only_its_rag_paths tests/unit/test_cascading_dead_project_cleanup.py::test_direct_deleted_project_cleanup_waits_for_idle_cleanup_lock`
exited 0, 4 passed in 4.14 s. The two preprocessing source files and test were
dirty; SHA-256 respectively `5bcf6be9b5d10e9262c97efd52911d4652e0ee7297e339e4cbf09c4870a54f69`,
`8d239753d80b16adac1b89a592e4d24a7347a6f0c00d362e32ec8bdc816af894`, and
`a09eedf237de4704e6bf5ca8fb84ae53d3ee8af9e5a3326cddb3ce0008cb7de4`.
Live RAG remains unverified. Explicit VEE waiver,
safe live state ownership and rollback, remaining CI failures, and live
acceptance remain open. No installation or live activation was performed.

On local HEAD `630d178a0789bef74f5a7a7e06af62f6e5812057`, with the named
paths clean and other checkout files dirty:

- `python -m pytest -n 0 -q tests/test_repo_knowledge_sync.py::test_two_clone_semantic_conflict_is_read_only`: exit 0, 2 passed in 3.76 s. Test SHA-256 `d3777a369c1c1c0bb0a4d61ac6c9b727b6e80aa55770e2930dc699384387a76b`; source SHA-256 `e049b1225061c543773b9ce5da78bfebde174445b512771584554845b4d36f50`. This does not explain the earlier Windows CI failure.
- `python -m pytest -n 0 -q tests/test_managed_host_hooks.py::test_codex_stop_uses_one_scoped_decision tests/unit/test_verified_execution_host_stop.py::test_verified_execution_host_stop_continues_once_for_exact_session`: exit 0, 4 passed in 1.44 s. Test SHA-256 values `fe341cf167eb4f984926200525cc1a6fc4d58e486d7304c2dfd7465917c6c42f` and `6dcb7212f02e94943ca83963358a1671dc9a07fb3a4677c0316e35e4e69dc0d2`; host-hooks source SHA-256 `d5492cb64702a971a481aa4805f1710ca0724e4848ece18746a29be635148305`. These mocked tests do not establish live Codex Stop behavior.

## GOAL 00 integration checkpoint (2026-12-12)

Published `origin/master` is `88659629f9b3cea4973f9356fc93e4fc68475c48`.
Documentation run 48975537759 passed; CI run 48975537767 has failed Ubuntu
3.14 and Windows 3.11 integration jobs, with Windows 3.14 still running at this
checkpoint. The local candidate `6e6725e453cb47d331f2b35103ab70da86390795`
is not yet published or CI-verified. The shared checkout was dirty for every
local check below; unrelated changes were retained, and results are not clean-tree
or live-installation evidence. No pytest result cache was used.

| Revision | Focused command | Exit and result |
| --- | --- | --- |
| `88659629f9b3cea4973f9356fc93e4fc68475c48` | `python -m pytest -n 0 -q tests/test_surface_audit_policy.py::test_current_surface_has_no_missing_or_stale_audit_disposition tests/test_mcp_wire_contract.py::test_measurement_ranking_refreshes_features_without_republishing_schema tests/test_inprocess_transport.py::test_inprocess_transport_fails_closed_in_restricted_operational_mode` | 0; 3 passed |
| `88659629f9b3cea4973f9356fc93e4fc68475c48` | `python -m pytest -n 0 -q tests/test_status_snapshot_quality.py::test_realtime_status_bounds_runtime_health_probes[managed_profile_status]` | 1; 1 failed, 0.268 s versus 0.1 s limit; cause unconfirmed under high CPU load |
| `88659629f9b3cea4973f9356fc93e4fc68475c48` | `python -m pytest -n 0 -q tests/test_desktop_control.py::test_live_period_is_allowlisted_and_not_injected` | 0; 1 passed; corrected test was dirty before commit `8787be3f` |
| `8787be3f957abb789813a0e44b463539e4d41dff` | `python -m pytest -n 0 tests/test_agent_ergonomics.py::test_task_unknown_action_is_rejected_without_dispatch -q` | 0; 1 passed; corrected test was dirty before commit `f1df040a` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -q -n 0 tests/test_router.py` | 0; 34 passed; router and test were dirty before commit `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_execution_admission.py::test_automatic_transport_requires_qualification_but_explicit_model_override_is_bounded tests/test_generation_execution_policy.py::test_reason_automatic_route_requires_qualification_but_explicit_same_model_override_does_not` | 0; 3 passed; source and tests were dirty before `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_execution_admission.py::test_transport_rechecks_provider_and_revocation_on_every_attempt tests/test_execution_admission.py::test_explicit_evaluation_forwards_cached_vram_pressure_to_runtime` | 0; 2 passed; admission source was dirty before `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q 'tests/test_mcp_agent_routing.py::test_live_mcp_catalog_uses_feature_specific_batch_schema[enabled]'` | 0; 1 passed; feature and action sources were dirty before `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_config_hardware.py::test_transport_config_applies_only_explicit_profile_feature_gates` | 0; 2 passed; feature, action and test files were dirty before `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_mcp_live_wire_schema.py::test_stdio_auto_profile_exposes_manual_model_field_for_semantic_actions` | 0; 1 passed; MCP source and test were dirty before `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_features.py::test_capability_status_reports_profile_ceiling_and_non_quality_gates tests/test_features.py::test_repository_semantic_actions_use_shared_tier_registry tests/test_features.py::test_capability_status_uses_evidence_states_and_exact_semantic_actions` | 0; 3 passed; feature, action and test files were dirty before `208f3afb` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python tools/sync_provider_docs.py --check` | 0; 67 files checked, 0 stale; templates and snapshots were dirty before commit `fa3bf5ae` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python tools/check_provider_assets.py` | 0; seven provider bundles and canonical prompt policies matched the dirty generators |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_provider_documentation_sync.py::test_provider_snapshots_match_canonical_sources_without_hardware_probe` | 0; 1 passed; templates and snapshots were dirty before `fa3bf5ae` |
| `f1df040aa5948cefef6376ae4d121ef98caf13d7` | `python -m pytest -n 0 -q tests/test_surface_and_packaging.py::test_shipping_agent_policy_advertises_compact_workflow` | 0; 1 passed; guide and test were dirty before `fa3bf5ae` |
| `fa3bf5ae013fdf1e4cf8c0874a21e7326808ef71` | `python -m pytest -n 0 -q tests/unit/test_completion_revision_pin.py::test_completion_fingerprint_typeerror_does_not_retry_old_signature tests/unit/test_completion_revision_pin.py::test_completion_snapshot_fallback_rejects_dirty_status tests/unit/test_completion_revision_pin.py::test_completion_fingerprint_is_used_before_snapshot_fallback` | 0; 3 passed; source and test were dirty before commit `4baf2354` |
| `6e6725e453cb47d331f2b35103ab70da86390795` | `python -m pytest -n 0 -q tests/test_agent_completion_waiver.py::test_completion_requires_explicit_operator_waiver` | 1; 1 failed on the dirty VEE lifecycle change; fix and retest pending |

The live installation shares the dirty source checkout. A separate install
target, state ownership and locking, safe migration and verified rollback are
not established. An existing setup report records a 512 MiB snapshot failure,
but its code revision and the current relevant data size are unknown. Do not
infer candidate installation or successful migration from the isolated CI setup.

## Master checkpoint (2026-12-12)

The [canonical completion plan](../.local-ai-hub/plans/plan_e2840d6c5f47.plan.json)
and its linked workstreams hold the active task state. This checkpoint supersedes
the branch and push status in the dated records below.

- Published source checkpoint `ecbd18331cccbc532346c3ebd6eda8f61f826c1f`
  reached `origin/master` by verified fast-forward. It includes the Windows
  update, Stop fixture and deadline fixes. Documentation run
  [48916694600](https://github.com/Harfusha/local-ai-hub/actions/runs/48916694600)
  passed. Exact-SHA [CI run 48916694572](https://github.com/Harfusha/local-ai-hub/actions/runs/48916694572)
  was queued behind an earlier integration run at this checkpoint.
- Published candidate `054643050d49ab12514c8e7901d46c6aeca9afca` also includes
  the knowledge dependency fix for Git LF/CRLF conversions. Documentation
  [48919463991](https://github.com/Harfusha/local-ai-hub/actions/runs/48919463991)
  passed and exact-SHA [CI 48919463951](https://github.com/Harfusha/local-ai-hub/actions/runs/48919463951)
  was superseded by the next candidate. The repository Actions configuration lists neither required
  Windows signing secret. Public signed installer publication needs signing
  material from the release owner and an exact-tag Authenticode receipt.
- Published candidate `963debb67f05b9591b246f12e4e7b62286c464ed` combines
  scoped Stop authorization and continuation into one request with a fresh
  task check. The 24 focused tests and API inventory passed. Documentation
  [48920372367](https://github.com/Harfusha/local-ai-hub/actions/runs/48920372367)
  passed. Exact-SHA [CI 48920372398](https://github.com/Harfusha/local-ai-hub/actions/runs/48920372398)
  was queued behind earlier Windows integration jobs.
- Local source checkpoint `04e328fd292e7a9131ad61c770d46660a2348703` includes
  Projects, Knowledge and Work accessibility and recovery. The focused desktop
  cohort passed 124/124 on the same desktop tree. The staged Windows executable
  was built from this checkpoint with SHA-256
  `4C80D6372C7799279CC0355B5E310816491D452D1665728D4DC43B0CE9038F4E`.
  The versioned Windows staging installation verified title-bar close, the
  localized tray tooltip, and keyboard diagnostics export. The one-time
  password opened the archive and was unavailable after dismissal and
  navigation. Tray restore, minimization, draft preservation, explicit Exit,
  and keyboard Changes staging remain open. A Windows Security dialog
  intercepted pointer input during the tray check.
- The isolated source candidate passed the broker receipt, changed-snapshot
  rejection and idempotent completion flow. The isolated HTTP support ZIP was
  decrypted in memory and its temporary directory was cleaned up after a complete
  download and before-body and mid-body disconnects. A fresh Codex client
  called `local_ai_status` through the candidate HTTP MCP listener. In a separate
  test on `963debb6`, OpenCode 2.2.5 made the native stdio status call and
  received `success=true`, `hub_online=true` and Hub version 8.2.1. The model
  response came from a deterministic loopback fixture. Production installation
  and model-backed client acceptance remain open.
- The trusted native Codex Desktop Stop passed on the isolated `963debb6`
  backend. In turn `01a26823-d3ef-78c1-b315-fc8c9016a0a1`, the first Stop
  reported Hub feedback and caused one continuation. The second Stop ended
  the turn. The model responses came from a deterministic loopback fixture.
  The earlier local Ollama Responses stream failed before Stop was invoked
  in the model-backed turn.
- The Windows source installer accepted `34979ac5` in a separate managed root.
  The new environment passed `pip check`, exposed `/ready`, and its generated
  VS Code profile listed and called the MCP status tool. Repair preserved the
  effective configuration and all data and schema in the 33-table Agent OS
  database. A cold rollback restored the original configuration, code and
  database bytes, then readiness and MCP passed again. The production Hub
  remained ready throughout the rehearsal. Production cutover still awaits
  its own matched snapshot and final candidate verification.
- The offline BGE holdout completed 117 queries. P95 was 136.62 ms and peak
  working set was 1,180,569,600 bytes. Independent review reproduced the retrieval
  scores from ranked outputs. Qualification still needs a pre-established
  independent quality policy and evidence for the exact deployed runtime
  packages. Live RAG recovery, GPU recovery and Laya activation remain open.

Work continues in the existing `master` checkout. Run targeted local tests
with normal caches and check the required hosted jobs on the exact candidate.

## Historical master integration (2026-12-11)

Completion work was merged locally into `master` at `e0922ffe7d2edd2636093bfa21de2db6c5bfcd6f`. Previously uncommitted changes to the integration plan and surface audit are present in the merge; private Agent OS records remain untracked. Targeted pytest with `--test-result-cache -n 2 --dist=loadfile` passed 119 tests with three symlink skips across `test_preprocess_draft_cascade.py`, `test_rag_incremental_index_io.py`, and `test_project_config.py`. An earlier full run was interrupted after one failure appeared; the failing test and cause are unknown. Future validation is restricted to targeted tests with cache. Hosted CI and live release gates remain open.

## Partial security scan triage (2026-12-11)

The Hub security scan stopped at its time or byte budget and is incomplete. It returned seven untriaged high-severity matches in test files. Four private-key matches in the Laya redaction tests are fixture strings: two have PEM bodies of 14 and 24 characters containing non-base64 characters, and two have no complete PEM block. The other three password/secret-shaped matches remain untriaged; do not treat the repository as security-cleared. Targeted `test_laya_context_consent.py` and `test_laya_decisions.py` passed 93 tests with `--test-result-cache -n 2` on `02fc9acf`. The active Hub schema rejected a file-scoped `security_audit`; use an authorized bounded source review for remaining findings rather than interpreting the incomplete scan as a pass.

## Historical candidate verification (2026-12-11)

[Draft PR #29](https://github.com/Harfusha/local-ai-hub/pull/29) is not current
candidate evidence: its remote head predates this local completion branch.
Source fixes are in commit `3337d20f7c6312cd596d3197672e81415a6110a2` on
`codex/hub-completion-1210-final`; source checkpoint `3337d20f` contains seven
source/test paths and three documentation paths. The latest code candidate is
`9e44624a`, tree `4069ad0f5edd7e1bed0e46052d0f39af421cc0ad`.
Documentation and plan-evidence checkpoint `70e7dce4` has tree
`c193912b78e73776c2a65124c70b824ac0c01905`; it does not change the code
candidate. All commits remain local and unpushed.
The checkout still preserves seven capability files with EOL-only changes and
the untracked Agent OS record `.local-ai-hub/agent-os/tasks/task_ops_release.json`;
neither was staged. The earlier detached validation commit `814c27be` had the
same tree as code candidate `9e44624a`; on that tree,
`release_check.py`, `check_docs.py` (125 files, 0 errors),
`surface_inventory.py --check` (681 rows, no drift), `cargo fmt --check`, and
`check_desktop_cutover.py` passed. On checkpoint `70e7dce4`,
`check_docs.py` and `surface_inventory.py --check` passed again, and
`release_check.py --allow-installed` passed. That validation checkout contains
an ignored, empty `state/` directory; it was retained, not removed.

Current verification: after Rust formatting, tests passed (767 passed, 2
ignored); Clippy passed with `-D warnings`. The desktop cutover source/import
guard passed. Full Python command `python -m pytest --run-all -q` completed with
23,972 passed, 173 skipped, 63 subtests passed, 4 warnings, and 0 failures in
3,181.79 seconds. That run began at `ee1389e1`; while it ran, only documentation,
the plan record, and formatting in 10 Rust files changed. Python source and test
files stayed identical. This is full-suite evidence for the unchanged Python
tree, not an immutable-start-SHA receipt. Earlier focused evidence includes
desktop smoke 34/34, desktop control 437/437, install/release/source
distribution 48/48, loopback HTTP/IPC 5 passed + 1 Linux-only skip, project
configuration/provenance 99/99, and `test_preprocess_draft_cascade.py` 4/4.

Desktop source now includes the project switcher/root/shortcut accessibility,
compact toolbar search layout, refreshed Plans action, protected drafts, and
clearer English/Czech recovery feedback. Rust tests passed, but installed
desktop behavior, screen-reader use, host integrations, qualified model
inference, GPU recovery, signed packaging, and release remain unverified.
Candidate-bound hosted CI has not run because this branch has not been pushed.

The canonical planner still shows `task_audits` in progress. The fresh
`task_inventory` update succeeded through `plan_task_edit(task_data=...)` and
records 43 plans / 19 active plus the new crosswalk. Two earlier
`plan_task_edit` requests ended with terminal HTTP 400: the earlier request sent
`blocker` at top level; today's request sent `next_action` at top level while
the live action requires `task_data`. Neither mutation applied or was retried.
`task_get` also returned terminal `task_snapshot_conflict`, and the plan board
still reports no matching Agent OS session binding. The plan JSON and task
storage were not edited directly. Reconcile the task through the supported
planner and binding workflows before claiming plan completion.

The current completion plan has 8 tasks: 1 done, 6 in progress and 1 blocked.
Fresh paged `plan_list` returned 43 records (19 active, 11 completed,
5 archived, 8 draft). The inventory task's December 8 checkpoint says 45
records with the same 19 active; document current acceptance, and continue
reconciling owners before archiving or closing the inventory.

Fresh boards on 2026-12-11 still show three active GCI plans. `plan_7022c137eeae`
and `plan_git_change_intelligence` both own `task_gci_audit_and_architecture`:
the first records journal migration and focused checks as done but leaves §20
provider measurement unverified and external API use prohibited; the second
still asks to push a critical-coverage correction and inspect exact-head CI.
`plan_git_change_intelligence_completion` owns a separate active
`task_gci_completion` for §§8–15. The unified completion plan still gates
publication, so reconcile the shared task scope and acceptance before any push,
merge, or archive.

## Active-plan inventory (2026-12-11)

Fresh `plan_list` pages contain 43 records: 19 active, 11 completed, 5 archived,
and 8 draft. The earlier 45-record count is stale. Fresh boards for all active
plans show these remaining scopes; statuses below come from the owning plan,
not from this summary:

| Plan | Open work or gate |
| --- | --- |
| `plan_382d8377f040` — FP4 catalog | Blocked pending exact model-source/download approval and MiniCPM contact consent. |
| `plan_3a1fdfc49ddf` — endpoint reliability | Preprocessing, real query/document embeddings, endpoint/page failures, and prewarm behavior remain unverified. |
| `plan_4fc62af31642` — endpoint/Laya defaults | Both tasks blocked: live provider receipts absent; OpenCode MCP access and task/checkpoint contract remain unresolved. |
| `plan_5edb272644b5` — Laya service | Six tasks remain active. No qualified model route, natural capture, labels, paired evaluation, or real idle unload evidence. |
| `plan_7022c137eeae` — GCI / PR #11 audit | §20 provider measurement remains unverified; external API integration is prohibited by the task. |
| `plan_764751f56a60` — PR #9 | Continue from clean published ancestry. Do not push local history containing downloaded Windows binaries. |
| `plan_8a8d211b8ccc` — HUB-001–030 | 25 tasks done; HUB-002 macOS fixture acceptance and HUB-008 physical model-unload evidence remain open. |
| `plan_951fb1e76b30` — HUB-031–048 | Installer and retrieval tasks done; browser permission/headless tooling and multilingual embedding qualification remain blocked. |
| `plan_a169449339bc` — encrypted diagnostics | Focused unit tests passed 10/10; live download/restore, privacy/semantic review, and bound-session receipts remain open. |
| `plan_ad8164af4995` — cross-vendor retrieval | Active plan has zero tasks; acceptance and ownership need definition through the supported planner. |
| `plan_e2840d6c5f47` — unified completion | One task done, six in progress, one blocked. Audit-session binding, inventory, runtime, Laya, and release evidence remain open; live host tests remain prohibited. |
| `plan_eval_prompt_gaps_20261108` — prompt coverage | 123 prompt IDs reconciled; host transcript payloads and Windows LF transport remain unverified. |
| `plan_git_change_intelligence` — GCI push/CI | Duplicate shared task still requests a push and exact-head CI; reconcile with the separate §20 external-provider prohibition and unified publication gate. |
| `plan_git_change_intelligence_completion` — GCI §§8–15 | Semantic/graph, verification, and commit-orchestration acceptance remains in progress. |
| `plan_git_first_project_intelligence_v4` — project intelligence | Four tasks remain active: business workflows, canonical Git state, E2E/security/release, and master integration. Acceptance has contradictory storage and candidate snapshots. |
| `plan_hf_model_provision_20261123` — model provisioning | Three tasks remain active. Pinned assets are present; clean-cache first use, inference, and safe GPU admission/recovery remain unverified. |
| `plan_managed_autoupdates` — managed updates | Three tasks done; operational verification still needs current workflow/run evidence. |
| `plan_pr10_native_desktop` — native desktop | Three tasks done, five active. Cross-platform, accessibility, installed-service, signed-release, and remaining UX acceptance stay open; unified host-test prohibition still applies. |
| `plan_vee_completion` — VEE | Six tasks done, one active, one blocked. Fresh task-bound host Stop evidence and desktop/release/GPU gates remain open. |

Do not archive these plans or mark their tasks complete from this inventory.
Several records share task IDs or carry conflicting checkpoints; resolve them
with the supported planner and preserve each plan's own evidence and gates.

PR #9's task still forbids pushing its local history because it contains
downloaded Windows binaries. The PR #10 UX task previously reported browser E2E
PID 46896 active; read-only `Get-Process -Id 46896 -ErrorAction SilentlyContinue`
on 2026-12-11 found no such process. A fresh check in this continuation again
found no such process. This clears its PID-specific gate, but the
unified `task_host` still blocks live dashboard/handshake tests and client
restarts in this run. Do not restart or install until that separate gate is
released. Preserve these constraints; do not merge plans or alter the live
installation here.

Current Hub status is 8.2.1 with no active model. Repository review and code
generation routes are unqualified; VRAM pressure is critical and GPU telemetry
is stale while sampling. Model, GPU recovery, and inference acceptance therefore
remain unverified.

Track remaining work through the unified plan `plan_e2840d6c5f47` and the
[desktop acceptance guide](DESKTOP_PARITY.md). The installed desktop, real host
integrations, qualified model inference, and signed release retain their
separate acceptance gates.

## Historical audit snapshot before integration (2026-12-10)

Repository: `%USERPROFILE%\.local-ai-hub`, local branch `master` at `5576f3d745f4ab108f7787615cca384a52d2e68d`; published `origin/master` descends from source commit `3229e43e` and checkpoint commit `508df89a`. Local `master` carries archive-history-only commits absent from the published branch. Do not push it: its ancestry contains downloaded WinApp CLI EXE/PDB/ZIP artifacts from `ae16ad0b`. Use the clean published checkout for future publication. Active plan `plan_764751f56a60`, task `task_pr9_complete`, remains in progress; preserve plan/task state through the supported Agent OS interface and do not edit task JSON directly.

The working tree also contains a modified `docs/REMAINING_WORK.md` checkpoint, modified generated report `docs/agent-surface-audit.json`, untracked `.local-ai-hub/agent-os/memory/`, and these untracked task records. Preserve private Agent OS/runtime state and the generated report outside Git; reconcile task state through Agent OS because stored statuses/checkpoints can be stale:

| Task record | Stored state | Unfinished work / next action |
| --- | --- | --- |
| `task_2ff8e54f800e` | planned | Add a focused regression for `models.allow_hf_downloads` propagation in trained preprocessing Ollama provisioning, then fix only if it fails. |
| `task_58073f449590` | planned | Review project switching (toolbar and Ctrl/Cmd+L), root accuracy, draft/navigation guards, error-state freshness, and affected docs. Its checkpoint is empty. |
| `task_current_app_errors_preprocessing_20261209` | active | Resolve reported app/API errors and preprocessing state; retrieval qualification is blocked until an operator confirms the corpus is held out. Then run its bounded BGE benchmark/reviewer flow and verify live pages against server routes. |
| `task_current_errors_20261209_attempt2` | planned | Classify root-scoped endpoint failures against current runtime evidence and fix confirmed preprocessing defects without damaging the existing vector index or bypassing semantic qualification. Its checkpoint is empty. |
| `task_model_compare_mimo_qwen_20261210` | planned | Reconcile stale checkpoint: it says model pulls and paired MiMo 9B vs Qwen3-VL 4B / Qwen3.5 9B benchmarks are pending, but current session evidence reports those comparisons completed and MiMo routed. Record exact receipts/status through Agent OS; do not repeat pulls or benchmarks until current installed tags and receipts are checked. |

The current session also reports that MiMo-V2.6-Distill-Qwen 9B Q4 is configured in default profiles and the current installation. The live API readback previously showed MiMo on reasoning, general, heavy-code, and vision routes after a supervisor restart. Confirm/reconcile this against current exact config and runtime evidence before treating the rollout as fully accepted. Commit `3229e43e` raised bounded-work exploration allowance. Focused validation passed: native release build `cargo build --manifest-path desktop/Cargo.toml --release --locked`; `tests/test_bounded_tool_qualification.py` (35 passed); and the targeted operational-log, desktop-observability, daemon, swarm-pagination, and resource-backpressure set (436 passed, 1 POSIX FIFO test skipped). A separate 97-file pytest run was interrupted at 98% after failures appeared; it produced no final summary and is not a pass. Do not equate configuration or an API readback with quality/performance acceptance.

### Carry-over acceptance work (last recorded 2026-12-07; revalidate before calling it open)

The following items were explicitly unfinished or unverified in the historical checkpoint below. Their live status is unknown; inspect current evidence and close only what remains:

1. Validate the exact consolidated revision with required formatting, focused desktop tests, and native Rust suite; attach fresh exact-revision CI/test evidence.
2. Exercise the installed desktop on supported Windows, Linux, and macOS across destinations, locales, themes, window sizes, empty/offline/stale/error states, keyboard and screen-reader access, tray, single-instance, draft protection, and project switching.
3. Recheck the reported Windows Hub discovery failure, default discovery and retry guidance, diagnostics, and duplicate-error suppression on the installed candidate.
4. Finish the real-data dashboard parity crosswalk in `DESKTOP_PARITY.md`, including project/task/knowledge/model/request/activity/coordination/transfer/settings/diagnostics loading and error flows, keyboard paths, and current API contracts.
5. With runtime authorization, verify installed models, load/inference/unload, GPU admission/recovery, Laya routing/evaluation, and tray/desktop bridge on real hardware. Respect the Hub/data freeze until its owner releases it.
6. Selectively review historical PR #2/#3 for behavior absent from current runtime or intentionally retired. Preserve refs/worktrees; never wholesale merge these divergent snapshots.
7. Verify clean install, upgrade, interrupted-update recovery/rollback, offline migration with disposable data, launchers, and ownership-safe uninstall on supported platforms; release signing/notarization and signed Windows artifacts remain release-owner evidence.
8. Reconcile durable task/plan status and receipts through supported Agent OS/planner actions after the final source revision is known.
9. Inspect required CI and documentation checks for the final pushed SHA and attach only fresh exact-SHA receipts.
10. Closed 2026-12-10: `tests/test_preprocess_draft_cascade.py` passed 4/4; its regression covers qualified post-claim drafting, source grounding, and the `llm_draft` label.

No installer runs, runtime probes, model pulls, or GPU work were performed for this checkpoint. The local-only archive merge commits were not pushed because they would publish the historical downloaded binary artifacts; no open PRs were found, and both linked worktrees had clean tracked state with only generated test artifacts.

---

## Historical checkpoint — 2026-12-07

## Current checkpoint

### Current integration status — 2026-12-13

The repair source commit `0e6ed00140d4bd588952890be03ba87084a15f82` is local and unpublished; `origin/master` remains `cad6cc87e6f09eb645e62ffff1496f5fcaab4b05`. Immediately after that code commit, 97 modified tracked files and 7 untracked files remained dirty; the planner/documentation checkpoint is a separate follow-up, and broad desktop, installer, VEE, and runtime WIP stays outside the repair commit. Do not treat this dirty tree as published.

The exact Ubuntu/Python 3.14 CI failure on this base was run `49040737941`, job `150846267541`: 21 failed, 23,997 passed, 301 skipped in 1246.15s. Its 21 failed nodes were repaired or corrected to their established contract. Targeted rerun below was against the dirty working tree, not a commit; `-n 0` and the normal pytest cache were used. It covered all 21 failed CI cases plus the non-failing automatic-generation parameter: **22 passed in 10.78s**, exit 0.

```text
python -m pytest -n 0 tests/test_mcp_agent_routing.py::test_coord_description_and_prompts_expose_plan_workflow tests/test_generator.py::TestTokenEconomyPolicyGeneration::test_policy_is_compact_and_points_to_full_skill tests/test_generator.py::TestTokenEconomyPolicyGeneration::test_policy_uses_live_schema_without_stale_action_list tests/test_config_hardware.py::test_transport_config_applies_only_explicit_profile_feature_gates tests/unit/test_mcp_codex_schema_visibility.py::test_registered_task_schema_tracks_live_actions_and_enforces_request_id_scope tests/unit/test_code_index_size_budget.py::test_idle_maintenance_protects_running_roots_and_rechecks_over_budget tests/test_crash_maintenance_diagnostics.py::test_idle_maintenance_commits_pruning_before_checkpoint tests/test_crash_maintenance_diagnostics.py::test_idle_maintenance_logs_database_and_sqlite_message tests/test_crash_maintenance_diagnostics.py::test_checkpoint_failure_does_not_roll_back_committed_pruning tests/test_token_economy_tools.py::test_token_economy_policy_generation tests/test_adoption_endpoint_attribution.py::test_second_opinion_model_override_through_mcp_and_http tests/test_generation_execution_policy.py::test_only_automatic_default_can_select_a_qualified_alternative tests/test_generation_execution_policy.py::test_reason_automatic_route_and_explicit_same_model_override_require_qualification tests/test_feature_surface_parity.py::test_enabled_agent_os_and_tool_actions_are_discoverable tests/test_model_routing.py::ReviewDiffRoutingTests::test_delegate_applies_only_configured_foreground_model_overrides tests/test_model_routing.py::ReviewDiffRoutingTests::test_model_override_requires_a_configured_tier tests/unit/test_codex_generator_prioritization.py::test_generated_token_economy_policy_includes_orchestrator tests/unit/test_codex_generator_prioritization.py::test_autosetup_policy_merges_orchestrator_and_token_economizer tests/test_antigravity_mcp_namespace.py::test_generated_guidance_uses_antigravity_plugin_namespace_only_where_needed tests/test_antigravity_mcp_namespace.py::test_provider_skill_snapshots_do_not_publish_a_wrong_lazy_server_alias -q --tb=short
```

Additional focused evidence: `python tools/sync_provider_docs.py --check` exited 0 (67 files, 0 stale); `git diff --check` exited 0 with only LF/CRLF conversion warnings. Previously, `python -m pytest -n 0 tests/test_project_task_completion_atomicity.py::test_project_completion_keeps_canonical_and_sqlite_status_consistent -q --tb=short` exited 0 (8 passed in 68.03s), covering the late-artifact-purge VEE regression on the same base plus dirty working tree; VEE source/test files were unchanged afterward.

The tested source changes were committed locally as `0e6ed001`; the 22-test command ran before that commit against its dirty parent tree, and the commit still needs a push followed by exact-SHA CI. No installation or live GUI/Stop acceptance was performed. Plugin activation is unverified, and repo desktop PID 37832 remains running and untouched, so the GUI slot is not confirmed free. Exact installation, process/version, HTTP readiness, MCP, RAG, model, upgrade/rollback, desktop interaction, tray and accessibility evidence remain open as described below.

### Historical cleanup inventory (superseded)

After cleanup, `master` and `origin/master` were both at `eba61c94ad7a`. The root is clean. Two untracked-output worktrees remain and were preserved. This run removed the two clean detached worktrees that were still registered; the seven other entries from the prior 12-worktree snapshot were already absent from the registry before cleanup began. No branches were deleted.

The consolidated tree at `4d74069f` contains aggregate-scope restoration and draft protection, accessible names for numeric controls, expanded offline view coverage across locales/themes/layouts, tray-thread error handling and localized lifecycle prompts, and Czech copy for a runtime-unavailable state. The later `535f0b44` commit changes plan status only. No tests, builds, formatter, install, or GUI acceptance were performed in this documentation follow-up; required CI for the consolidated changes remains unverified.

The battery context-limit implementation is already in the baseline. The battery task record was committed with `609d2752` and still describes porting that work; reconcile its stale state through the supported task interface. Do not edit task JSON directly.

## Branch, PR, and worktree inventory

The public [GitHub pull-request page](https://github.com/Harfusha/local-ai-hub/pulls) was refreshed during this inventory and reports 0 open and 28 closed PRs. `gh pr list` and `gh run list` still fail without host authentication, so individual PR state and exact-SHA checks are not authenticated. The last authenticated REST snapshot listed PRs #1, #4–#9, #11–#26 except #27, and #28 as merged; #2, #3, #10, and #27 as closed unmerged; and #10/#27 at zero commits ahead. PRs #2/#3 are divergent historical snapshots (269/283 ahead, 5,139 behind; compare API capped at 250 commits). Preserve #2/#3 and review any current behavior by exact path; do not merge either wholesale.

The local repository had 60 local refs and 7 remote refs. `master` matches `origin/master`; six other remote refs are behind master by ancestry. Five local refs remain non-ancestral: `archived/codex/pr10-preserve-history-fde90376`, `archived/codex/pr9-v4-completion`, `archived/codex/preserve-original-history-20261201`, `codex/adaptive-local-ai-hub`, and `codex/master-bounded-deadline-coldstart`; their dispositions are below. Individual PR status is still based on the last authenticated snapshot. No branch refs were deleted.

| Registered worktree | Branch / HEAD | Current state |
| --- | --- | --- |
| `<repository root>` | `master` / `eba61c94ad7a` | Clean canonical checkout at inventory time. |
| `completion-ci-fix` | `codex/ci-completion-qualification-fix` / `aeafbb4eeb60` | Only untracked `.pytest-tmp/`; preserved. |
| `runtime-pr18-integration` | `codex/response-budget-output` / `b2668faceeaf` | Only untracked `.tmp-test-profile/` and `.tmp-test/`; preserved. |

Removed by this cleanup: clean detached worktrees `checkout-id-probe-7dcaa` (`1942b8b174a6`) and `macos-setup-7dcaa` (`95ee333cbc66`). Their fixture changes were already present in master. Before this cleanup began, seven paths from the prior inventory had already disappeared from registration; six were absent on disk, while `desktop-history-fed5-bench/.local-ai-hub` remained empty and locked. `pr21-budget-lineage/.local-ai-hub` was also empty and locked; both remain untouched. The empty `desktop-pr20/.local-ai-hub` leaf was removed. Dirty temp outputs were not cleaned.

| Local ref | Observed delta | Disposition |
| --- | --- | --- |
| `codex/master-bounded-deadline-coldstart` | 2 branch commits; four-file diff | Current master has the timeout behavior and named regression tests. No cherry-pick needed. |
| `codex/adaptive-local-ai-hub` | 1 branch commit; nine-file battery overlay | Current master contains battery sensing, scheduler/context limits, preprocessor pause ownership, and platform fixtures. No overlay cherry-pick needed. |
| `archived/codex/preserve-original-history-20261201` | 75 branch commits; 485-file diff | Old divergent snapshot. Its `7a12f2e9` response-reconciliation patch was intentionally removed by `58e6e54a`; current tests require interrupted rows to remain unknown. Do not merge wholesale or restore that patch. |
| `archived/codex/pr9-v4-completion` | 27 branch commits; 237-file diff | PR #9 is merged, but the archived completion snapshot remains divergent. Review only specific missing acceptance behavior. |
| `archived/codex/pr10-preserve-history-fde90376` | 48 branch commits; 544-file diff | PR #10 is closed and its native-desktop snapshot is stale. Review only specific missing acceptance behavior. |

`codex/desktop-history-fed5-bench` and its three commits are integrated through merge `05f9ed68`; its synthetic benchmark code matches master, and its historical timing note is retained. Documentation run `47887392855` and CI run `47887393405` were for `609d2752`; they do not validate the current code tree. At the last exact-head check for `4d74069f`, Documentation was in progress and CI was pending; inspect current workflows before claiming validation.

## Stash cleanup and worktree overlays

- At the user's request, both stashes were dropped; `git stash list` is empty. `stash@{0}` (`643a60c3018e1070393f31de7042f357b264fdf3`, WIP `a509c040`) held 4 paths, 65 insertions/42 deletions: `repo_agent_state.py` snapshot-once, Git identity probes in `repo_knowledge.py` and `repo_plan/storage.py`, and a one-subprocess checkout test. Snapshot-once is in master; the identity resolver is superseded by the shared checkout-generation resolver; the test does not replace current checkout fencing.
- Dropped `stash@{1}` (`c8f09da9cb91d697072cf1a7eff6f7ec37b5b8d2`, WIP `e2c7f9db`) held 3 paths, 85 insertions/82 deletions: older `/api/repair-priorities` code/docs in `http_server.py` and `HTTP_API.md`, plus a generated-policy clarification in `generator.py`. The route/docs are superseded by current `http_admin.py` and `HTTP_API.md`; the generator clarification is in master at `873845da`.
- Local battery overlay `codex/adaptive-local-ai-hub` still points at `9d3259c7`. Its telemetry, scheduler and battery policy are already in master. The requested draft-card behavior is integrated at `5dbaee471745` as a qualified, budgeted pass after the durable claim. Draft output stays `llm_draft`, source-checked, and explicitly unverified in the primary prompt. Other battery-branch changes that remove epistemic labels or present generated project cards as facts remain excluded; the branch remains preserved.
- Preserve the remaining dirty worktree output: `completion-ci-fix/.pytest-tmp/`, and `runtime-pr18-integration/.tmp-test-profile/` plus `.tmp-test/`. They are untracked temporary outputs; do not commit or delete them.

## Open work and acceptance

1. **Validate the exact consolidated revision.** After test/build authorization, run formatting checks, the focused desktop tests, and the complete native Rust suite. Resolve every failure on that exact SHA. In particular, rerun the expanded offline destination/accessibility test; an earlier revision reported unnamed Semaphores spin controls before the current labelled controls were added. Attach fresh results to the exact candidate.
2. **Exercise the actual desktop.** On supported Windows, Linux, and macOS hosts, cover every destination in compact and standard windows, English and Czech, light and dark themes, and loaded, empty, offline, stale, and error states. Verify keyboard-only navigation, native dialogs, screen-reader/AccessKit names, focus/restore, tray actions, single-instance behavior, draft protection, and project switching. Headless rendering alone does not close this item.
3. **Close the reported Windows discovery failure.** Recheck the previously observed case where the original desktop could not locate the Hub installation while the Hub HTTP endpoint returned 200; an instance launched with an explicit root and its virtual-environment Python worked. Verify default discovery, choose-folder/retry guidance, technical details, and duplicate-error suppression on the installed candidate.
4. **Prove dashboard workflow parity with real data.** Finish the current source crosswalk in `DESKTOP_PARITY.md`: Home must distinguish canonical repositories from worktrees and show useful project priority without raw endpoint names; Projects must handle registered, missing, duplicate, degraded, and unavailable roots; Tasks, Knowledge, Models, Requests, Activity, Coordination, Transfers, Settings, and Diagnostics need their real empty/loading/error paths and keyboard workflows. Recheck every historical dashboard action against its current native/API contract.
5. **Run live Hub, GPU, and model acceptance.** With explicit runtime authorization, verify actual installed models, load/inference/unload, GPU admission and recovery, Laya routing/evaluation, and the tray/desktop bridge against the real Hub. Synthetic tests and configuration do not prove hardware or model behavior. Keep the existing Hub/data freeze until the owner releases it.
6. **Finish selective PR #2/#3 review.** The last authenticated PR snapshot reported no open PRs; current PR status is unverified. The two closed, divergent historical snapshots still need a targeted check for any current runtime-recovery or dashboard behavior that is neither present nor intentionally retired. Preserve their refs and worktrees; never merge either snapshot wholesale.
7. **Complete package and upgrade acceptance.** Verify clean install, upgrade, interrupted-update recovery/rollback, offline migration with disposable data, launchers, and ownership-safe uninstall on supported platforms. The signed Windows Setup.exe, checksum/SBOM, and required Windows/macOS signing or notarization evidence remain release-owner gates; source builds are not a signed release.
8. **Reconcile durable task state.** The canonical planner remains authoritative. Update its revision and receipts through the supported planner/Agent OS interface after the final documentation and source revisions are known; do not hand-edit plan/task JSON to make it appear complete.
9. **Close exact-revision CI and acceptance records.** Inspect required CI and documentation checks for the final pushed SHA after this inventory update, attach only fresh exact-SHA receipts, and keep every unrun or host-dependent item marked unverified. Do not equate merge, a green subset, or a button's presence with completion.
10. **Closed at candidate `f1c19922bb16b43b40461e9d769c2a627933463e`.** `tests/test_preprocess_draft_cascade.py` passed 4/4; the regression covers the qualified post-claim draft, source-grounding, and `llm_draft` label.

## Not verified at this checkpoint

No tests, builds, formatter, installer runs, live Hub actions, Hub restart, physical GPU/model/Laya runs, or current native GUI journeys were performed during this integration, per user instruction. Exact-head CI and authenticated individual PR details remain unverified. The draft-card regression was closed at candidate `f1c19922bb16b43b40461e9d769c2a627933463e` after its focused 4/4 run. The detailed historical controls and platform acceptance matrix remain in [Desktop parity](DESKTOP_PARITY.md) and [the completion plan](FINAL_COMPLETION_PLAN.md); dated evidence in those files must be revalidated against the final revision.

## Superseding addendum — 2026-12-22 OpenVINO reranker dispatch

The 13 December model-integrity notes above are historical. Immutable model revisions and SHA-256 checks remain in force. Separate evaluation/qualification receipts no longer gate ordinary OpenVINO GPU reranker dispatch. The stale test `test_reranker_device_switch_to_unqualified_gpu_fails_before_cache_write` was replaced by `test_reranker_device_switch_caches_only_actual_route`; the old fail-closed expectation no longer describes current behavior.

Current dirty-checkout evidence: `tests/test_integrated_acceleration.py` passed 27/27; `tests/unit/test_rag_direct_cpu_bypass.py` passed 11/11; bounded admission, qualification and capability tests passed 157/157. These are synthetic/local tests, not proof of physical OpenVINO placement or installed package provenance. GPU reservation, request budgets, deadlines, cancellation and configured CPU fallback remain enforced. No service or desktop restart occurred.
