import pytest


@pytest.mark.parametrize("category,preferred", [
    ("model_route", "fast"),
    ("context_budget", "standard"),
    ("next_step", "inspect_source"),
    ("redundant_step", "validation_still_required"),
    ("delegation", "no_delegation"),
])
def test_task_scoped_baseline_does_not_substitute_unrelated_option(category, preferred):
    from types import SimpleNamespace
    from local_ai_hub.app_laya_observation import AppLayaObservationMixin

    request = SimpleNamespace(category=DecisionCategory(category), options=("other",),
                              evidence_ids=("evidence",))
    task = SimpleNamespace(status="active", checkpoint=SimpleNamespace(evidence_ids=("evidence",)))
    derive = AppLayaObservationMixin()._derive_laya_decision_baseline
    assert derive(request, task) is None
    request.options = ("other", preferred)
    assert derive(request, task)["suggestion"] == preferred


@pytest.mark.parametrize("category,preferred", [
    ("model_route", "fast"),
    ("context_budget", "standard"),
    ("retrieval_strategy", "hybrid"),
    ("next_step", "inspect_source"),
    ("delegation", "review_only"),
    ("subagent_budget", "single_agent"),
])
def test_baseline_requires_preferred_option(category, preferred):
    from types import SimpleNamespace
    from local_ai_hub.app_laya_observation import AppLayaObservationMixin

    request = SimpleNamespace(category=DecisionCategory(category), options=("other",),
                              evidence_ids=("evidence",))
    derive = AppLayaObservationMixin()._derive_laya_decision_baseline
    assert derive(request, None) is None
    request.options = ("other", preferred)
    assert derive(request, None)["suggestion"] == preferred


from local_ai_hub.laya_decisions import (
    ContextSourceEvidence,
    DecisionCategory,
    DecisionInput,
    DecisionMode,
    DecisionRequest,
    DecisionResult,
    DecisionStatus,
    derive_watchdog_lifecycle_baseline,
    filter_available_model_route_options,
    filter_installed_model_route_options,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Authorization: Basic Zml4dHVyZTpyZWRhY3Q=\nstatus=401", "Authorization: [REDACTED]\nstatus=401"),
        ("Proxy-Authorization: Basic Zml4dHVyZTpyZWRhY3Q=", "Proxy-Authorization: [REDACTED]"),
        ("""{'password': 'fixture\"secret', 'ok': True}""", "{'password': '[REDACTED]', 'ok': True}"),
        (r'{"password": "fixture\"secret", "ok": true}', '{"password": "[REDACTED]", "ok": true}'),
    ],
    ids=["basic", "proxy-basic", "single-quoted", "escaped-json"],
)
def test_decision_input_redacts_whole_credential_in_tool_output(raw, expected):
    decision_input = DecisionInput.from_mapping({
        "state": {"gap_code": "missing_verification"},
        "training_content": {"tool_output_excerpt": raw},
    })

    assert decision_input.training_content == {"tool_output_excerpt": expected}
    assert decision_input.model_state()["raw_tool_output_excerpt"] == expected
    assert decision_input.redacted_fields == ("tool_output_excerpt",)


def test_decision_input_separates_typed_state_and_redacted_training_content():
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"gap_code": "missing_verification"},
            "training_content": {
                "task_input": "Check this token=secret-value and missing receipt.",
                "context_excerpt": "No tool ran.",
            },
        }
    )

    assert decision_input.state == {"gap_code": "missing_verification"}
    assert decision_input.model_state() == {
        "gap_code": "missing_verification",
        "raw_task_input": "Check this token=[REDACTED] and missing receipt.",
        "raw_context_excerpt": "No tool ran.",
        "training_redacted_fields": "task_input",
        "training_missing_fields": "model_response,tool_output_excerpt",
        "training_missing_reason": "multiple_raw_fields_unavailable",
    }
    assert decision_input.redacted_fields == ("task_input",)


def test_direct_decision_input_construction_uses_validation_and_redaction():
    decision_input = DecisionInput(
        state={"gap_code": "missing_verification"},
        training_content={"task_input": "Check token=fixture-secret before continuing."},
    )

    assert decision_input.training_content == {
        "task_input": "Check token=[REDACTED] before continuing.",
    }
    assert decision_input.redacted_fields == ("task_input",)
    assert decision_input.model_state()["raw_task_input"] == "Check token=[REDACTED] before continuing."


def test_direct_decision_input_construction_accepts_mapping_and_copies_values():
    from types import MappingProxyType

    state = {"gap_code": "missing_verification"}
    training_content = {"task_input": "Check token=fixture-secret before continuing."}
    decision_input = DecisionInput(
        state=MappingProxyType(state),
        training_content=MappingProxyType(training_content),
    )

    state["gap_code"] = "changed_after_construction"
    training_content["task_input"] = "changed after construction"
    assert decision_input.state == {"gap_code": "missing_verification"}
    assert decision_input.training_content == {
        "task_input": "Check token=[REDACTED] before continuing.",
    }


def test_direct_decision_input_construction_rejects_untyped_state():
    with pytest.raises(ValueError, match="typed string codes"):
        DecisionInput(
            state={"gap_code": "free text with spaces"},
            training_content={},
        )


def test_decision_input_redacts_email_and_private_key_material():
    private_key_begin = "-----BEGIN " + "PRIVATE KEY-----"
    private_key_end = "-----END " + "PRIVATE KEY-----"
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"gap_code": "unresolved_evidence_gap"},
            "training_content": {
                "task_input": "Contact alice@example.com with this key:",
                "context_excerpt": (
                    f"{private_key_begin}\\n"
                    "private-key-material\\n"
                    f"{private_key_end}"
                ),
            },
        }
    )

    model_state = decision_input.model_state()
    assert model_state["raw_task_input"] == "Contact [REDACTED] with this key:"
    assert model_state["raw_context_excerpt"] == "[REDACTED]"
    assert model_state["training_redacted_fields"] == "context_excerpt,task_input"
    assert model_state["training_missing_fields"] == "model_response,tool_output_excerpt"
    assert model_state["training_missing_reason"] == "multiple_raw_fields_unavailable"
    assert decision_input.redacted_fields == ("task_input", "context_excerpt")


_PRIVATE_KEY_BEGIN = "-----BEGIN " + "PRIVATE KEY-----"
_OPENSSH_PRIVATE_KEY_BEGIN = "-----BEGIN OPENSSH " + "PRIVATE KEY-----"


@pytest.mark.parametrize(
    "private_key_block",
    [
        f"{_PRIVATE_KEY_BEGIN}\nprivate-key-material",
        f"{_OPENSSH_PRIVATE_KEY_BEGIN}\nprivate-key-material\ntruncated",
    ],
)
def test_decision_input_redacts_unterminated_private_key_block(private_key_block):
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"gap_code": "unresolved_evidence_gap"},
            "training_content": {"task_input": f"Inspect config:\n{private_key_block}"},
        }
    )

    assert decision_input.model_state()["raw_task_input"] == "Inspect config:\n[REDACTED]"
    assert decision_input.redacted_fields == ("task_input",)


def test_decision_input_marks_missing_raw_training_fields():
    decision_input = DecisionInput.from_mapping(
        {"state": {"complexity": "heavy"}, "training_content": {"task_input": "Inspect parser."}}
    )

    assert decision_input.model_state() == {
        "complexity": "heavy",
        "raw_task_input": "Inspect parser.",
        "training_redacted_fields": "none",
        "training_missing_fields": "context_excerpt,model_response,tool_output_excerpt",
        "training_missing_reason": "multiple_raw_fields_unavailable",
    }


def test_decision_input_marks_all_general_raw_fields_unavailable():
    decision_input = DecisionInput.from_mapping(
        {"state": {"complexity": "fast"}, "training_content": {}}
    )

    assert decision_input.model_state() == {
        "complexity": "fast",
        "training_redacted_fields": "none",
        "training_missing_fields": "context_excerpt,model_response,task_input,tool_output_excerpt",
        "training_missing_reason": "all_raw_fields_unavailable",
    }


def test_decision_input_redacts_model_and_tool_outputs_for_general_decisions():
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"task_type": "code"},
            "training_content": {
                "task_input": "Inspect parser.",
                "model_response": "Authorization: Bearer abc.def",
                "tool_output_excerpt": "token=secret-value",
            },
        }
    )

    assert decision_input.model_state()["raw_model_response"] == "Authorization: [REDACTED]"
    assert decision_input.model_state()["raw_tool_output_excerpt"] == "token=[REDACTED]"
    assert decision_input.redacted_fields == ("model_response", "tool_output_excerpt")
    assert decision_input.model_state()["training_redacted_fields"] == "model_response,tool_output_excerpt"
    assert decision_input.model_state()["training_missing_fields"] == "context_excerpt"
    assert decision_input.model_state()["training_missing_reason"] == "context_excerpt_unavailable"


@pytest.mark.parametrize(
    ("secret_assignment", "redacted_assignment"),
    [
        ("AWS_SECRET_ACCESS_KEY=aws-secret", "AWS_SECRET_ACCESS_KEY=[REDACTED]"),
        ("client_secret: oauth-secret", "client_secret: [REDACTED]"),
        ("oauth_refresh_token=refresh-secret", "oauth_refresh_token=[REDACTED]"),
        ("TLS_PRIVATE_KEY=private-material", "TLS_PRIVATE_KEY=[REDACTED]"),
        ("encryption_key=key-material", "encryption_key=[REDACTED]"),
        ("clientSecret=oauth-secret", "clientSecret=[REDACTED]"),
        ("oauthRefreshToken=refresh-secret", "oauthRefreshToken=[REDACTED]"),
        ("TLSPrivateKey=private-material", "TLSPrivateKey=[REDACTED]"),
        ("session_id=runtime-session-secret", "session_id=[REDACTED]"),
        ("sessionId: 'two word session secret'", "sessionId: '[REDACTED]'"),
        ("signature=private-signature-value", "signature=[REDACTED]"),
        ('apiKey="two word secret"', 'apiKey="[REDACTED]"'),
        (f"{'pass' + 'word'}: 'two word secret'", f"{'pass' + 'word'}: '[REDACTED]'"),
    ],
)
def test_decision_input_redacts_prefixed_secret_assignment_names(secret_assignment, redacted_assignment):
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"task_type": "code"},
            "training_content": {"task_input": f"Use {secret_assignment} for local setup."},
        }
    )

    assert decision_input.model_state()["raw_task_input"] == f"Use {redacted_assignment} for local setup."
    assert decision_input.redacted_fields == ("task_input",)


@pytest.mark.parametrize(
    "cookie_header",
    [
        "Cookie: SID=secret-session; theme=dark",
        "Set-Cookie: refresh=secret-refresh; HttpOnly; Secure",
    ],
)
def test_decision_input_redacts_entire_cookie_header(cookie_header):
    decision_input = DecisionInput.from_mapping(
        {"state": {"task_type": "code"}, "training_content": {"tool_output_excerpt": cookie_header}}
    )

    assert decision_input.model_state()["raw_tool_output_excerpt"] == cookie_header.split(":", 1)[0] + ": [REDACTED]"
    assert decision_input.redacted_fields == ("tool_output_excerpt",)


def test_decision_input_redacts_complete_credential_field_with_spaces():
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"task_type": "code"},
            "training_content": {"tool_output_excerpt": "credential: private client key material"},
        }
    )

    assert decision_input.model_state()["raw_tool_output_excerpt"] == "credential: [REDACTED]"
    assert decision_input.redacted_fields == ("tool_output_excerpt",)


def test_decision_input_redacts_amz_credential_parameter():
    decision_input = DecisionInput.from_mapping(
        {"state": {"task_type": "code"}, "training_content": {"task_input": "X-Amz-Credential=account/key-scope"}}
    )

    assert decision_input.model_state()["raw_task_input"] == "X-Amz-Credential=[REDACTED]"
    assert decision_input.redacted_fields == ("task_input",)


def test_decision_input_redacts_uri_userinfo_password():
    database_uri = "postgresql://" + "alice:" + "swordfish" + "@db.example.test:5432/app"
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"gap_code": "unresolved_evidence_gap"},
            "training_content": {
                "task_input": f"Check database at {database_uri}"
            },
        }
    )

    assert decision_input.model_state()["raw_task_input"] == (
        "Check database at [REDACTED]@db.example.test:5432/app"
    )
    assert decision_input.redacted_fields == ("task_input",)


@pytest.mark.parametrize(
    "secret_token",
    [
        "github_pat_" + "a" * 32,
        "glpat-" + "a" * 24,
        "xoxb-" + "a" * 28,
        "AIza" + "A" * 35,
    ],
)
def test_decision_input_redacts_common_provider_token_shapes(secret_token):
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"task_type": "code"},
            "training_content": {"tool_output_excerpt": f"credential: {secret_token}"},
        }
    )

    assert decision_input.model_state()["raw_tool_output_excerpt"] == "credential: [REDACTED]"
    assert decision_input.redacted_fields == ("tool_output_excerpt",)


def test_decision_input_redacts_unlabelled_jwt_shape():
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"task_type": "code"},
            "training_content": {"tool_output_excerpt": f"Unexpected auth response: {token}"},
        }
    )

    assert decision_input.model_state()["raw_tool_output_excerpt"] == "Unexpected auth response: [REDACTED]"
    assert decision_input.redacted_fields == ("tool_output_excerpt",)


def test_decision_input_redacts_quoted_json_secret_fields_without_breaking_json():
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"task_type": "code"},
            "training_content": {
                "task_input": 'Use {"client_secret":"oauth-secret","clientSecret":"camel-secret"} for local setup.'
            },
        }
    )

    assert decision_input.model_state()["raw_task_input"] == (
        'Use {"client_secret":"[REDACTED]","clientSecret":"[REDACTED]"} for local setup.'
    )
    assert decision_input.redacted_fields == ("task_input",)


def test_context_source_rejects_model_and_tool_output_training_content():
    with pytest.raises(ValueError, match="context source training content fields invalid"):
        ContextSourceEvidence.from_mapping(
            {
                "gap_code": "unresolved_evidence_gap",
                "source_codes": ["indexed", "artifact"],
                "freshness_codes": ["current", "current"],
                "coverage_codes": ["complete", "complete"],
                "evidence_ids": ["ev-1", "ev-2"],
                "training_content": {"model_response": "irrelevant"},
            }
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"state": {"nested": {"text": "x"}}, "training_content": {}},
        {"state": {}, "training_content": {"conversation": "not allowed"}},
        {"state": {"raw_text": "not typed"}, "training_content": {}},
        {"state": {"raw_task_input": "spoofed"}, "training_content": {}},
    ],
)
def test_decision_input_rejects_unbounded_or_aliased_content(payload):
    with pytest.raises(ValueError):
        DecisionInput.from_mapping(payload)


def test_context_source_evidence_accepts_redacted_training_content_separately():
    context = ContextSourceEvidence.from_mapping(
        {
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["indexed", "artifact", "memory"],
            "freshness_codes": ["current", "current", "stale"],
            "coverage_codes": ["complete", "complete", "complete"],
            "evidence_ids": ["ev-1", "ev-2", "ev-3"],
            "source_record_ids": [None, None, "memory-record-1"],
            "training_content": {
                "task_input": "Find the parser for token=secret-value.",
                "context_excerpt": "parser.py: parse_request validates input.",
            },
        },
    )

    assert context.decision_options == ("indexed", "artifact", "memory")
    assert context.model_input() == {
        "gap_code": "unresolved_evidence_gap",
        "source_codes": ["indexed", "artifact", "memory"],
        "freshness_codes": ["current", "current", "stale"],
        "coverage_codes": ["complete", "complete", "complete"],
        "evidence_ids": ["ev-1", "ev-2", "ev-3"],
        "raw_task_input": "Find the parser for token=[REDACTED]",
        "raw_context_excerpt": "parser.py: parse_request validates input.",
        "training_redacted_fields": "task_input",
        "training_missing_fields": "none",
        "training_missing_reason": "none",
    }
    assert context.redacted_fields == ("task_input",)


def test_context_source_training_content_limits_are_measured_in_utf8_bytes():
    payload = {
        "gap_code": "unresolved_evidence_gap",
        "source_codes": ["indexed", "artifact"],
        "freshness_codes": ["current", "current"],
        "coverage_codes": ["partial", "complete"],
        "evidence_ids": ["ev-1", "ev-2"],
        "training_content": {"task_input": "é" * 4096},
    }

    ContextSourceEvidence.from_mapping(payload)
    payload["training_content"]["task_input"] += "é"
    with pytest.raises(ValueError, match="too large"):
        ContextSourceEvidence.from_mapping(payload)


@pytest.mark.parametrize(
    "override",
    [
        {"prompt": "private text"},
        {"gap_code": "please read this source"},
        {"source_codes": ["private source text", "artifact"]},
        {"freshness_codes": ["recent-ish", "current"]},
        {"coverage_codes": ["complete", "almost-complete"]},
        {"coverage_codes": ["complete"]},
        {"source_codes": ["indexed", "indexed"]},
        {"evidence_ids": ["ev-1", "ev-1"]},
    ],
)
def test_context_source_evidence_rejects_free_text_aliases_and_invalid_codes(override):
    payload = {
        "gap_code": "unresolved_evidence_gap",
        "source_codes": ["indexed", "artifact", "memory"],
        "freshness_codes": ["current", "stale", "unknown"],
        "coverage_codes": ["complete", "complete", "incomplete"],
        "evidence_ids": ["ev-1", "ev-2", "ev-3"],
        "training_content": {},
    }
    payload.update(override)

    with pytest.raises(ValueError):
        ContextSourceEvidence.from_mapping(payload)


def test_context_source_evidence_retains_bad_source_codes_for_false_positive_measurement():
    context = ContextSourceEvidence.from_mapping(
        {
            "gap_code": "unresolved_evidence_gap",
            "source_codes": ["indexed", "artifact", "memory"],
            "freshness_codes": ["current", "stale", "current"],
            "coverage_codes": ["complete", "complete", "partial"],
            "evidence_ids": ["ev-1", "ev-2", "ev-3"],
            "source_record_ids": [None, None, "memory-record-1"],
        },
    )

    assert context.decision_options == ("indexed", "artifact", "memory")


def test_request_accepts_only_closed_categories_and_authorized_evidence_ids():
    request = DecisionRequest.from_mapping(
        {
            "category": "context_source",
            "evidence_ids": ["ev-1"],
            "options": ["indexed", "artifact", "memory"],
        },
        decision_id="dec-1",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )

    assert request.category is DecisionCategory.CONTEXT_SOURCE
    assert request.evidence_ids == ("ev-1",)
    assert request.mode is DecisionMode.ADVISORY
    assert request.provider_label == "generic_mcp"


def test_request_binds_canonical_provider_label_outside_caller_mapping():
    payload = {
        "category": "context_source", "evidence_ids": ["ev-1"], "options": ["indexed"],
    }
    request = DecisionRequest.from_mapping(
        payload,
        decision_id="dec-provider",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
        provider_label="copilot",
    )
    assert request.provider_label == "copilot"
    payload["provider_label"] = "codex"
    with pytest.raises(ValueError, match="request fields"):
        DecisionRequest.from_mapping(
            payload,
            decision_id="dec-provider",
            mode=DecisionMode.ADVISORY,
            repository_id="repo-1",
            task_id="task-1",
            session_id="session-1",
            provider_label="copilot",
        )


@pytest.mark.parametrize(
    "override",
    [
        {"category": "decide_anything"},
        {"repository_id": ""},
        {"evidence_ids": ["ev-1", "ev-1"]},
        {"options": ["indexed", "indexed"]},
        {"transcript": "private prompt"},
        {"mode": "advisory"},
        {"repository_id": "other-repo"},
        {"task_id": "task-spoof"},
        {"session_id": "session-spoof"},
    ],
)
def test_request_rejects_aliases_raw_content_and_malformed_identity(override):
    payload = {
        "category": "context_source",
        "evidence_ids": ["ev-1"],
        "options": ["indexed", "artifact"],
    }
    payload.update(override)

    with pytest.raises(ValueError):
        DecisionRequest.from_mapping(
            payload,
            decision_id="dec-1",
            mode=DecisionMode.ADVISORY,
            repository_id="repo-1",
            task_id=None,
            session_id="session-1",
        )


def test_result_rejects_suggestion_outside_options_and_projects_metadata_only():
    request = DecisionRequest.from_mapping(
        {"category": "context_source", "evidence_ids": ["ev-2"], "options": ["indexed", "artifact"]},
        decision_id="dec-2",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id=None,
        session_id="session-1",
    )
    with pytest.raises(ValueError):
        DecisionResult.from_mapping(
            request,
            {"success": True, "status": "success", "suggestion": "memory", "reason_codes": []},
        )
    with pytest.raises(ValueError, match="outside the permitted options"):
        DecisionResult(
            request=request,
            success=True,
            status=DecisionStatus.SUCCESS,
            suggestion="stop",
            reason_codes=(),
        )

    result = DecisionResult.from_mapping(
        request,
        {"success": True, "status": "success", "suggestion": "indexed", "reason_codes": ["EVIDENCE_SUFFICIENT"]},
    )
    with pytest.raises(ValueError, match="unknown reason code"):
        DecisionResult.from_mapping(
            request,
            {"success": False, "status": "skipped", "suggestion": None,
             "reason_codes": ["MODEL_TASK_NOT_QUALIFIED"]},
        )
    metadata = result.metadata()

    assert metadata["mode"] == "advisory"
    assert metadata["category"] == "context_source"
    assert metadata["evidence_ids"] == ["ev-2"]
    assert metadata["model_estimate"] is True
    assert metadata["execution_verification"] == "NOT_VERIFIED"
    assert "raw_output" not in metadata


def test_abstention_has_no_suggestion_and_failure_is_explicit():
    request = DecisionRequest.from_mapping(
        {"category": "next_step", "evidence_ids": [], "options": ["inspect_source", "run_test"]},
        decision_id="dec-3",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-3",
        session_id="session-3",
    )
    result = DecisionResult.from_mapping(
        request,
        {"success": True, "status": "abstain", "suggestion": None, "reason_codes": ["INSUFFICIENT_EVIDENCE"]},
    )

    assert result.status is DecisionStatus.ABSTAIN
    assert result.suggestion is None
    assert result.metadata()["success"] is True


def test_request_rejects_options_outside_category_allowlist():
    with pytest.raises(ValueError, match="unsupported decision option"):
        DecisionRequest.from_mapping(
            {"category": "context_source", "evidence_ids": [], "options": ["stop", "indexed"]},
            decision_id="dec-4",
            mode=DecisionMode.ADVISORY,
            repository_id="repo-1",
            task_id=None,
            session_id="session-1",
        )


def test_abstention_is_a_result_status_not_a_decision_option():
    with pytest.raises(ValueError, match="unsupported decision option"):
        DecisionRequest.from_mapping(
            {"category": "context_source", "evidence_ids": [], "options": ["abstain"]},
            decision_id="dec-5",
            mode=DecisionMode.ADVISORY,
            repository_id="repo-1",
            task_id=None,
            session_id="session-1",
        )

    with pytest.raises(ValueError, match="unsupported decision option"):
        DecisionRequest(
            decision_id="dec-direct",
            mode=DecisionMode.ADVISORY,
            category=DecisionCategory.CONTEXT_SOURCE,
            repository_id="repo-1",
            task_id=None,
            session_id="session-direct",
            evidence_ids=(),
            options=("stop",),
        )


def test_direct_request_rejects_duplicate_evidence_ids():
    with pytest.raises(ValueError, match="duplicate evidence_ids"):
        DecisionRequest(
            decision_id="dec-direct-duplicates",
            mode=DecisionMode.ADVISORY,
            category=DecisionCategory.CONTEXT_SOURCE,
            repository_id="repo-1",
            task_id=None,
            session_id="session-direct",
            evidence_ids=("ev-1", "ev-1"),
            options=("indexed", "artifact"),
        )


@pytest.mark.parametrize(
    ("category", "option"),
    [
        ("context_source", "abstain"),
        ("completion_gap", "verified"),
        ("redundant_step", "skip_repeat"),
        ("watchdog", "stop"),
        ("watchdog", "continue"),
    ],
)
def test_category_options_never_claim_completion_or_encode_executable_watchdog_actions(category, option):
    with pytest.raises(ValueError, match="unsupported decision option"):
        DecisionRequest.from_mapping(
            {"category": category, "evidence_ids": [], "options": [option]},
            decision_id="dec-safe-options",
            mode=DecisionMode.ADVISORY,
            repository_id="repo-1",
            task_id=None,
            session_id="session-safe-options",
        )


def test_watchdog_options_are_explicitly_non_authoritative_recommendations():
    request = DecisionRequest.from_mapping(
        {"category": "watchdog", "evidence_ids": ["ev-1"], "options": ["recommend_stop"]},
        decision_id="dec-watchdog",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )

    result = DecisionResult.from_mapping(
        request,
        {"success": True, "status": "success", "suggestion": "recommend_stop", "reason_codes": ["LOW_SIGNAL"]},
    )

    assert result.suggestion == "recommend_stop"
    assert result.metadata()["model_estimate"] is True
    assert result.metadata()["execution_verification"] == "NOT_VERIFIED"


def test_redundant_work_category_reports_signal_without_skipping_validation():
    request = DecisionRequest.from_mapping(
        {
            "category": "redundant_step",
            "evidence_ids": ["ev-1"],
            "options": ["possible_duplicate", "validation_still_required"],
        },
        decision_id="dec-duplicate",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )

    assert request.options == ("possible_duplicate", "validation_still_required")


def test_model_route_options_use_existing_hub_tiers():
    request = DecisionRequest.from_mapping(
        {"category": "model_route", "evidence_ids": ["ev-route"], "options": ["smart"]},
        decision_id="dec-route",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
    )

    assert request.options == ("smart",)


def test_model_route_options_are_intersected_with_server_verified_availability():
    assert filter_available_model_route_options(
        {"fast", "vision", "caller_injected_route"}
    ) == frozenset({"fast", "vision"})
    assert filter_available_model_route_options({"smart"}) == frozenset()


@pytest.mark.parametrize("availability", [None, "fast", 1, {}, ["fast", 1]])
def test_model_route_options_fail_closed_for_unknown_or_malformed_availability(availability):
    assert filter_available_model_route_options(availability) == frozenset()


def test_verified_model_route_options_follow_current_role_and_distinct_installed_models():
    models_by_role = {
        "fast_code": "fast-v1",
        "heavy_code": "heavy-v1",
        "reasoning": "reason-v1",
        "general": "general-v1",
    }
    installed_digests = {
        "fast-v1": "a" * 64,
        "reason-v1": "b" * 64,
        "general-v1": "c" * 64,
    }

    assert filter_installed_model_route_options(
        models_by_role, list(installed_digests), "reasoning"
    ) == frozenset({"fast", "smart", "generic"})
    assert filter_installed_model_route_options(
        models_by_role, ["fast-v1"], "fast_code"
    ) == frozenset()


def test_installed_model_route_options_reject_invalid_inventory_and_duplicate_routes():
    models_by_role = {
        "fast_code": "same-model",
        "heavy_code": "same-model",
        "reasoning": "same-model",
        "general": "same-model",
    }

    assert filter_installed_model_route_options(
        models_by_role, [None], "fast_code"
    ) == frozenset()
    assert filter_installed_model_route_options(
        models_by_role, ["same-model"], "fast_code"
    ) == frozenset()


def test_installed_model_routes_resolve_default_tag_without_counting_alias_twice():
    roles = {"fast_code": "model", "heavy_code": "model:latest", "general": "other:1"}
    assert filter_installed_model_route_options(roles, ["model:latest"], "fast_code") == frozenset()
    assert filter_installed_model_route_options(roles, ["model:latest", "other:1"], "fast_code") == frozenset(
        {"fast", "smart", "generic"})
    assert filter_installed_model_route_options({}, [], "reasoning") == frozenset()


def test_non_success_result_requires_a_reason_code():
    request = DecisionRequest.from_mapping(
        {"category": "next_step", "evidence_ids": [], "options": ["inspect_source"]},
        decision_id="dec-4",
        mode=DecisionMode.ADVISORY,
        repository_id="repo-1",
        task_id=None,
        session_id="session-4",
    )

    with pytest.raises(ValueError):
        DecisionResult.from_mapping(
            request,
            {"success": True, "status": "abstain", "suggestion": None, "reason_codes": []},
        )
def test_context_source_memory_record_ids_are_required_and_kept_out_of_model_input():
    evidence = {
        "gap_code": "unresolved_evidence_gap",
        "source_codes": ["memory", "indexed"],
        "freshness_codes": ["current", "current"],
        "coverage_codes": ["partial", "complete"],
        "evidence_ids": ["ev-memory", "ev-indexed"],
    }

    with pytest.raises(ValueError, match="record ID"):
        ContextSourceEvidence.from_mapping(evidence)

    evidence["source_record_ids"] = ["mem_task_1", None]
    parsed = ContextSourceEvidence.from_mapping(evidence)

    assert parsed.source_record_ids == ("mem_task_1", None)
    assert "source_record_ids" not in parsed.model_input()


@pytest.mark.parametrize(
    ("status", "suggestion"),
    [
        ("draft", "recommend_continue"),
        ("planned", "recommend_continue"),
        ("active", "recommend_continue"),
        ("verifying", "recommend_continue"),
        ("blocked", "recommend_human_review"),
        ("waiting", "recommend_human_review"),
        ("failed", "recommend_human_review"),
        ("abandoned", "recommend_human_review"),
        ("completed", "recommend_stop"),
        ("cancelled", "recommend_stop"),
    ],
)
def test_watchdog_lifecycle_baseline_uses_only_linked_evidence_and_supported_option(status, suggestion):
    assert derive_watchdog_lifecycle_baseline(
        status=status,
        request_evidence_ids=("ev-unlinked", "ev-linked"),
        checkpoint_evidence_ids=("ev-linked",),
        options=("recommend_continue", "recommend_stop", "recommend_human_review"),
    ) == {
        "method": "agent_os_task_lifecycle",
        "suggestion": suggestion,
        "evidence_id": "ev-linked",
    }


def test_watchdog_lifecycle_baseline_fails_closed_on_unknown_or_unlinked_inputs():
    common = {
        "request_evidence_ids": ("ev-1",),
        "checkpoint_evidence_ids": ("ev-1",),
        "options": ("recommend_stop",),
    }
    assert derive_watchdog_lifecycle_baseline(status="unknown", **common) is None
    assert derive_watchdog_lifecycle_baseline(status="active", **common) is None
    assert derive_watchdog_lifecycle_baseline(
        status="active",
        request_evidence_ids=("ev-1",),
        checkpoint_evidence_ids=("ev-other",),
        options=("recommend_continue",),
    ) is None
