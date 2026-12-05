"""Synthetic, test-only completion qualification for HTTP route tests."""
from __future__ import annotations

import json


def qualify_http_completion(app, *, prefix: str, suffix: str = "", max_tokens: int = 80) -> dict:
    """Install scoped synthetic evidence for this exact FIM request; no model evaluation occurs."""
    from tests.capability_evidence_support import config, evidence, sync_host_result_task_identity
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.model_capability_matrix import execution_settings_identity

    model = "small:1.5b"
    app.config.setdefault("models", {})["fast_code"] = model
    app.services.model_policy.fast_model = model
    test_config = config(
        profile=app.config.get("_hardware", {}).get("profile", "cpu"),
        models={"fast_code": model},
    )
    fast_settings = {
        **app.config.get("model_execution", {}).get("fast", {}),
        "context_tokens": 8192,
        "large_context_tokens": 8192,
        "max_context_tokens": 8192,
    }
    app.config.setdefault("model_execution", {})["fast"] = fast_settings
    test_config["model_execution"] = {"fast": fast_settings}
    app.config["_capability_host_id"] = test_config["_capability_host_id"]
    app.config["_hardware"] = test_config["_hardware"]

    prompt = f"<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>"
    payload, _ = app.services.model_policy.apply_payload(
        model,
        {"model": model, "prompt": prompt, "system": "", "stream": False,
         "keep_alive": app.config.get("ollama", {}).get("keep_alive", "-1"), "raw": True, "think": False,
         "options": {"num_predict": max_tokens, "temperature": 0.0, "num_gpu": 0, "num_thread": 1,
                     "stop": ["<|fim_prefix|>", "<|fim_suffix|>", "<|fim_middle|>",
                              "<|endoftext|>", "<|file_separator|>"]}},
        role="complete_code", input_tokens=estimate_tokens(prompt), output_tokens=max_tokens,
        background=False, preserve_explicit_think=True,
    )
    records = evidence()
    for section in ("installed", "qualifications", "host_results"):
        records[section][0].update(
            prompt_contract="qwen-fim-v1",
            execution_settings_hash=execution_settings_identity(payload),
        )
    records["qualifications"][0].update(
        task_kind="code_generation", purpose="complete_code", language="en", domain="code",
    )
    sync_host_result_task_identity(records)
    records["host_results"][0]["p95_total_ms"] = 1
    path = app.config["server"]["state_dir"]
    with open(f"{path}/model-capability-evidence.json", "w", encoding="utf-8") as evidence_file:
        json.dump(records, evidence_file)
    return records["installed"][0]
