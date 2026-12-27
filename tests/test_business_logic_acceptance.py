import copy

import pytest

from local_ai_hub.business_logic_acceptance import (
    assess, blind_packet, collect_sources, digest, extract_candidate, review_signature_payloads,
)


def fixture():
    candidate = {"revision": "a" * 40, "cases": [
        {"case_id": "paid", "language": "en", "source": "Paid orders may ship.",
         "predictions": [{"id": "p1", "statement": "Paid orders may ship."}]},
        {"case_id": "empty", "language": "en", "source": "A display color.",
         "predictions": []},
    ]}
    gold = {"reviewed": True, "reviewer_id": "labeler", "packet_sha256": digest(blind_packet(candidate)),
            "cases": [{"case_id": "paid", "claims": [{"id": "g1", "statement": "Paid orders may ship."}]},
                      {"case_id": "empty", "claims": []}]}
    mapping = {"reviewed": True, "reviewer_id": "mapper", "candidate_sha256": digest(candidate),
               "gold_sha256": digest(gold), "cases": [
                   {"case_id": "paid", "matches": [{"gold_id": "g1", "prediction_id": "p1"}]},
                   {"case_id": "empty", "matches": []}]}
    policy = {"languages": ["en"], "min_cases_per_language": 2, "min_no_match_cases_per_language": 1,
              "min_precision": 1, "min_recall": 1, "min_no_match_accuracy": 1}
    return candidate, gold, mapping, policy


def bind_fixture_sources(root, candidate, gold, mapping):
    import hashlib

    manifest = {}
    for case in candidate["cases"]:
        content = case["source"]
        path = case["case_id"] + ".txt"
        (root / path).write_bytes(content.encode("utf-8"))
        hashes = {path: hashlib.sha256(content.encode("utf-8")).hexdigest()}
        manifest[case["case_id"]] = hashes
        case["source_sha256"] = hashes
        case["source"] = f"--- {path} (sha256 {hashes[path]}, {len(content)} characters) ---\n{content}"
    candidate["revision"] = digest({"cases": manifest})
    gold["packet_sha256"] = digest(blind_packet(candidate))
    mapping["candidate_sha256"] = digest(candidate)
    mapping["gold_sha256"] = digest(gold)


def write_reviewer_config(tmp_path, public_keys):
    path = tmp_path / "reviewers.toml"
    lines = ["[local_ai_hub]", "config_schema_version = 1", "", "[agent_state.problem_reviewers]"]
    lines.extend(f'{reviewer} = "{key}"' for reviewer, key in public_keys.items())
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_blind_review_binds_candidate_sources_and_policy():
    candidate, gold, mapping, policy = fixture()
    packet = blind_packet(candidate)
    assert "predictions" not in repr(packet)
    result = assess(candidate, gold, mapping, policy, digest(policy))
    assert result["status"] == "unverified"
    assert result["metric_status"] == "passed"
    assert result["acceptance_reasons"] == ["reviewer_authentication_unverified", "current_source_binding_unverified"]
    assert result["score"]["overall"]["precision"] == 1
    assert not result["reviewer_authentication_verified"] and not result["promotion_authorized"]
    changed = copy.deepcopy(candidate)
    changed["cases"][0]["predictions"][0]["statement"] = "Unpaid orders may ship."
    with pytest.raises(ValueError, match="candidate or gold"):
        assess(changed, gold, mapping, policy, digest(policy))
    changed = copy.deepcopy(candidate)
    changed["cases"][0]["source"] = "Different source."
    with pytest.raises(ValueError, match="source packet"):
        assess(changed, gold, mapping, policy, digest(policy))
    with pytest.raises(ValueError, match="policy digest"):
        assess(candidate, gold, mapping, policy, "0" * 64)


def test_review_and_coverage_fail_closed():
    candidate, gold, mapping, policy = fixture()
    mapping["reviewer_id"] = gold["reviewer_id"]
    with pytest.raises(ValueError, match="distinct"):
        assess(candidate, gold, mapping, policy, digest(policy))
    mapping["reviewer_id"] = "mapper"
    mapping["cases"].pop()
    with pytest.raises(ValueError, match="coverage"):
        assess(candidate, gold, mapping, policy, digest(policy))
    candidate, gold, mapping, policy = fixture()
    policy["min_cases_per_language"] = 3
    result = assess(candidate, gold, mapping, policy, digest(policy))
    assert result["status"] == "failed"
    assert "en:insufficient_cases" in result["reasons"]
    candidate, gold, mapping, policy = fixture()
    candidate["cases"][1]["source"] = candidate["cases"][0]["source"]
    with pytest.raises(ValueError, match="duplicate source"):
        blind_packet(candidate)


def test_invalid_mapping_and_no_match_penalties():
    candidate, gold, mapping, policy = fixture()
    mapping["cases"][0]["matches"] *= 2
    with pytest.raises(ValueError, match="one-to-one"):
        assess(candidate, gold, mapping, policy, digest(policy))
    candidate, gold, mapping, policy = fixture()
    candidate["cases"][1]["predictions"] = [{"id": "p2", "statement": "A display color is required."}]
    mapping["candidate_sha256"] = digest(candidate)
    result = assess(candidate, gold, mapping, policy, digest(policy))
    assert result["status"] == "failed"
    assert "en:no_match_accuracy" in result["reasons"]


def test_configured_reviewer_signatures_authenticate_exact_blind_reviews(tmp_path):
    import base64

    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    candidate, gold, mapping, policy = fixture()
    bind_fixture_sources(tmp_path, candidate, gold, mapping)
    keys = {kind: Ed25519PrivateKey.generate() for kind in ("labeler", "mapper")}
    public_keys = {
        reviewer: base64.b64encode(key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
        for reviewer, key in keys.items()
    }
    payloads = review_signature_payloads(candidate, gold, mapping)
    signatures = {
        "gold": {"reviewer_id": "labeler", "signature": base64.b64encode(
            keys["labeler"].sign(payloads["gold"].encode("utf-8"))).decode("ascii")},
        "mapping": {"reviewer_id": "mapper", "signature": base64.b64encode(
            keys["mapper"].sign(payloads["mapping"].encode("utf-8"))).decode("ascii")},
    }
    config_path = write_reviewer_config(tmp_path, public_keys)
    result = assess(candidate, gold, mapping, policy, digest(policy), signatures, config_path, tmp_path)
    assert result["status"] == "passed"
    assert result["reviewer_authentication_verified"] and result["current_source_binding_verified"]
    unbound = assess(candidate, gold, mapping, policy, digest(policy), signatures, config_path)
    assert unbound["status"] == "unverified" and not unbound["current_source_binding_verified"]
    assert result["authenticated_reviewers"]["gold"]["payload_sha256"]
    assert not result["promotion_authorized"]
    assert result["promotion_reason"] == "offline_evaluator_does_not_authorize_promotion"

    signatures["mapping"]["signature"] = signatures["gold"]["signature"]
    with pytest.raises(ValueError, match="authentication failed"):
        assess(candidate, gold, mapping, policy, digest(policy), signatures, config_path)


def test_same_configured_key_cannot_authorize_both_review_roles(tmp_path):
    import base64

    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    candidate, gold, mapping, policy = fixture()
    key = Ed25519PrivateKey.generate()
    public_key = base64.b64encode(key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
    payloads = review_signature_payloads(candidate, gold, mapping)
    signatures = {
        "gold": {"reviewer_id": "labeler", "signature": base64.b64encode(
            key.sign(payloads["gold"].encode("utf-8"))).decode("ascii")},
        "mapping": {"reviewer_id": "mapper", "signature": base64.b64encode(
            key.sign(payloads["mapping"].encode("utf-8"))).decode("ascii")},
    }
    config_path = write_reviewer_config(tmp_path, {"labeler": public_key, "mapper": public_key})
    with pytest.raises(ValueError, match="unique 32-byte Ed25519 keys"):
        assess(candidate, gold, mapping, policy, digest(policy), signatures, config_path)


def test_authenticated_cli_uses_configured_reviewer_keys(tmp_path):
    import base64
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    candidate, gold, mapping, policy = fixture()
    bind_fixture_sources(tmp_path, candidate, gold, mapping)
    keys = {kind: Ed25519PrivateKey.generate() for kind in ("labeler", "mapper")}
    public_keys = {
        reviewer: base64.b64encode(key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode("ascii")
        for reviewer, key in keys.items()
    }
    config_path = write_reviewer_config(tmp_path, public_keys)
    payloads = review_signature_payloads(candidate, gold, mapping)
    signatures = {
        "gold": {"reviewer_id": "labeler", "signature": base64.b64encode(
            keys["labeler"].sign(payloads["gold"].encode("utf-8"))).decode("ascii")},
        "mapping": {"reviewer_id": "mapper", "signature": base64.b64encode(
            keys["mapper"].sign(payloads["mapping"].encode("utf-8"))).decode("ascii")},
    }
    env = os.environ.copy()
    source_root = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source_root + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-B", "-m", "local_ai_hub.business_logic_acceptance", "assess",
         "--policy-sha256", digest(policy), "--config", config_path, "--source-root", str(tmp_path)],
        input=json.dumps({"candidate": candidate, "gold": gold, "mapping": mapping,
                          "policy": policy, "review_signatures": signatures}),
        text=True, capture_output=True, check=False, env=env,
    )
    result = json.loads(completed.stdout)
    assert completed.returncode == 0
    assert result["status"] == "passed" and result["reviewer_authentication_verified"]
    assert not result["promotion_authorized"]


def test_extract_requires_current_citations_and_preserves_claim_identity():
    import hashlib

    source_files = {"orders.py": "if paid: ship()\n", "refunds.py": "if late: reject_refund()\n"}
    draft = {"epistemic_class": "llm_draft", "summary": "Orders ship.", "summary_evidence_ids": ["e1"],
             "rules": [{"statement": "Paid orders ship.", "evidence_ids": ["e1"]}],
             "evidence": [{"id": "e1", "freshness": "matching_source", "source": {
                 "path": "orders.py", "quote": "if paid: ship()",
                 "content_digest": hashlib.sha256(source_files["orders.py"].encode()).hexdigest(),
                 "start_line": 1, "end_line": 1}}]}
    entry = {"case_id": "orders", "language": "en", "business_logic": draft, "source_files": source_files}
    bundle = {"revision": "a" * 40, "drafts": [entry]}
    candidate = extract_candidate(bundle)
    assert len(candidate["cases"][0]["predictions"]) == 2
    packet = blind_packet(candidate)
    assert "orders.py" in packet["cases"][0]["source"]
    assert "reject_refund" in packet["cases"][0]["source"]  # Uncited source remains visible to labelers.
    assert "if late: reject_refund()\n" in packet["cases"][0]["source"]
    assert "Paid orders ship." not in repr(packet)
    assert extract_candidate(bundle) == candidate
    draft["rules"].append(dict(draft["rules"][0]))
    repeated = extract_candidate(bundle)["cases"][0]["predictions"]
    assert len(repeated) == 3
    assert len({claim["id"] for claim in repeated}) == 3
    assert repeated[1]["statement"] == repeated[2]["statement"]
    draft["rules"].pop()
    del entry["source_files"]
    with pytest.raises(ValueError, match="independently scoped"):
        extract_candidate(bundle)
    entry["source_files"] = source_files
    source_files["orders.py"] = "if unpaid: ship()\n"
    with pytest.raises(ValueError, match="digest mismatch"):
        extract_candidate(bundle)
    source_files["orders.py"] = "if paid: ship()\n"
    draft["evidence"][0]["source"]["quote"] = "if unpaid: ship()"
    with pytest.raises(ValueError, match="quote does not match"):
        extract_candidate(bundle)
    draft["evidence"][0]["source"]["quote"] = "if paid: ship()"
    draft["evidence"][0]["freshness"] = "stale"
    with pytest.raises(ValueError, match="current source"):
        extract_candidate(bundle)
    draft["evidence"][0]["freshness"] = "matching_source"
    draft["rules"][0]["evidence_ids"] = ["missing"]
    with pytest.raises(ValueError, match="current evidence"):
        extract_candidate(bundle)


def test_current_source_binding_rejects_changed_files_and_revision(tmp_path):
    from local_ai_hub.business_logic_acceptance import verify_candidate_sources

    candidate, gold, mapping, _policy = fixture()
    bind_fixture_sources(tmp_path, candidate, gold, mapping)
    assert verify_candidate_sources(candidate, tmp_path)
    (tmp_path / "paid.txt").write_text("Changed source", encoding="utf-8")
    with pytest.raises(ValueError, match="source digest mismatch"):
        verify_candidate_sources(candidate, tmp_path)
    candidate, gold, mapping, _policy = fixture()
    bind_fixture_sources(tmp_path, candidate, gold, mapping)
    candidate["revision"] = "0" * 64
    with pytest.raises(ValueError, match="revision mismatch"):
        verify_candidate_sources(candidate, tmp_path)


def test_git_revision_binding_checks_head_and_worktree(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.business_logic_acceptance import verify_candidate_sources

    candidate, gold, mapping, _policy = fixture()
    bind_fixture_sources(tmp_path, candidate, gold, mapping)
    candidate["revision"] = "a" * 40
    calls = []

    def git_head(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(stdout="a" * 40 + "\n")

    monkeypatch.setattr("local_ai_hub.business_logic_acceptance.subprocess.run", git_head)
    assert verify_candidate_sources(candidate, tmp_path)
    assert calls == [["git", "-C", str(tmp_path), "rev-parse", "--verify", "HEAD"]]
    monkeypatch.setattr("local_ai_hub.business_logic_acceptance.subprocess.run",
                        lambda *args, **kwargs: SimpleNamespace(stdout="b" * 40))
    with pytest.raises(ValueError, match="Git revision mismatch"):
        verify_candidate_sources(candidate, tmp_path)
    (tmp_path / "paid.txt").write_text("Changed source", encoding="utf-8")
    with pytest.raises(ValueError, match="source digest mismatch"):
        verify_candidate_sources(candidate, tmp_path)


def test_collect_sources_uses_only_explicit_files_and_preserves_bytes(tmp_path):
    (tmp_path / "orders.py").write_bytes(b"if paid:\r\n    ship()\r\n")
    (tmp_path / "other.py").write_text("unselected", encoding="utf-8")
    entry = {"case_id": "orders", "source_paths": ["orders.py"]}
    bundle = {"drafts": [entry]}
    result = collect_sources(bundle, tmp_path)
    assert result["drafts"][0]["source_files"] == {"orders.py": "if paid:\r\n    ship()\r\n"}
    assert "source_files" not in entry
    for paths in (["../orders.py"], ["orders.py", "orders.py"], ["missing.py"]):
        entry["source_paths"] = paths
        with pytest.raises(ValueError):
            collect_sources(bundle, tmp_path)
    entry["source_paths"] = ["large.py"]
    (tmp_path / "large.py").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="size limit"):
        collect_sources(bundle, tmp_path)


def test_collect_sources_rejects_redirected_open_and_credentials(tmp_path, monkeypatch):
    from local_ai_hub import source_slice

    root = tmp_path / "repo"
    root.mkdir()
    target = root / "orders.py"
    target.write_bytes(b"safe")
    outside = tmp_path / "outside.py"
    outside.write_bytes(b"leak")
    original_open = source_slice.os.open

    def redirect(path, flags, *args, **kwargs):
        return original_open(outside if path == target else path, flags, *args, **kwargs)

    monkeypatch.setattr(source_slice.os, "open", redirect)
    bundle = {"drafts": [{"case_id": "orders", "source_paths": ["orders.py"]}]}
    with pytest.raises(ValueError, match="unavailable"):
        collect_sources(bundle, root)
    monkeypatch.setattr(source_slice.os, "open", original_open)
    (root / ".env").write_text("TOKEN=secret", encoding="utf-8")
    bundle["drafts"][0]["source_paths"] = [".env"]
    with pytest.raises(ValueError, match="unavailable"):
        collect_sources(bundle, root)


def test_offline_cli_review_roundtrip(tmp_path):
    import hashlib
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    def run(action, value, *args):
        env = os.environ.copy()
        source_root = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = source_root + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run([sys.executable, "-B", "-m", "local_ai_hub.business_logic_acceptance", action, *args],
                              input=json.dumps(value), text=True, capture_output=True, check=False, env=env)

    candidate, gold, mapping, policy = fixture()
    source = b"if paid: ship()\r\n"
    (tmp_path / "orders.py").write_bytes(source)
    draft = {"epistemic_class": "llm_draft", "summary": "Paid orders ship.",
             "summary_evidence_ids": ["e1"], "evidence": [{"id": "e1", "freshness": "matching_source",
             "source": {"path": "orders.py", "content_digest": hashlib.sha256(source).hexdigest(),
                        "start_line": 1, "end_line": 1, "quote": "if paid: ship()"}}]}
    extracted = run("extract", {"revision": "a" * 40, "drafts": [{"case_id": "orders", "language": "en",
                    "source_paths": ["orders.py"], "business_logic": draft}]}, "--source-root", str(tmp_path))
    assert extracted.returncode == 0, extracted.stdout
    assert "if paid: ship()" in json.loads(extracted.stdout)["cases"][0]["source"]
    prepared = run("prepare", candidate)
    assert prepared.returncode == 0
    assert digest(json.loads(prepared.stdout)) == gold["packet_sha256"]
    payloads = run("signature-payloads", {"candidate": candidate, "gold": gold, "mapping": mapping})
    assert payloads.returncode == 0
    assert '"blind_reviewed":true' in json.loads(payloads.stdout)["gold"]
    hashed = run("digest", policy)
    assert json.loads(hashed.stdout)["sha256"] == digest(policy)
    bundle = dict(candidate=candidate, gold=gold, mapping=mapping, policy=policy)
    result = run("assess", bundle, "--policy-sha256", digest(policy))
    scored = json.loads(result.stdout)
    assert result.returncode == 3 and scored["status"] == "unverified"
    assert scored["metric_status"] == "passed"
    invalid = run("assess", bundle, "--policy-sha256", "0" * 64)
    assert invalid.returncode == 2 and json.loads(invalid.stdout)["status"] == "invalid"


def test_extract_from_refreshed_project_draft(tmp_path):
    import hashlib

    from local_ai_hub.preprocess_cards import _refresh_project_business_logic_freshness

    source = b"if paid:\n    ship(order)\n"
    (tmp_path / "order.py").write_bytes(source)
    draft = {"status": "generated_draft", "epistemic_class": "llm_draft",
             "summary": "Paid orders ship.", "summary_evidence_ids": ["e1"],
             "rules": [], "processes": [], "entities": [], "relationships": [],
             "evidence": [{"id": "e1", "source": {"path": "order.py",
                 "content_digest": hashlib.sha256(source).hexdigest(),
                 "start_line": 1, "end_line": 2, "quote": "if paid:\n    ship(order)"}}]}
    refreshed = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    candidate = extract_candidate({"revision": "a" * 40, "drafts": [
        {"case_id": "orders", "language": "en", "business_logic": refreshed,
         "source_files": {"order.py": source.decode("utf-8")}}]})
    assert candidate["cases"][0]["predictions"][0]["statement"] == "Paid orders ship."
    (tmp_path / "order.py").write_text("archive(order)\n", encoding="utf-8")
    stale = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert not stale["summary"]


def test_process_flow_steps_and_conditions_are_scored_once():
    import hashlib

    source = "if paid:\n    ship(order)\n"
    flow = {"entry": "check", "steps": [
        {"id": "check", "title": "Check payment", "kind": "decision"},
        {"id": "ship", "title": "Ship order", "kind": "action"}],
        "transitions": [{"from": "check", "to": "ship", "condition": "paid"}]}
    draft = {"epistemic_class": "llm_draft", "processes": [
        {"statement": "Ship paid orders", "evidence_ids": ["e1"]},
        {"statement": "Payment gates shipping", "evidence_ids": ["e1"]}],
        "evidence": [{"id": "e1", "freshness": "matching_source", "flow": flow,
            "source": {"path": "order.py", "content_digest": hashlib.sha256(source.encode()).hexdigest(),
                       "start_line": 1, "end_line": 2, "quote": source.strip()}}]}
    bundle = {"revision": "a" * 40, "drafts": [{"case_id": "orders", "language": "en",
              "business_logic": draft, "source_files": {"order.py": source}}]}
    candidate = extract_candidate(bundle)
    claims = candidate["cases"][0]["predictions"]
    assert [c["kind"] for c in claims].count("process_step") == 2
    transitions = [c for c in claims if c["kind"] == "process_transition"]
    assert len(transitions) == 1 and "paid" in transitions[0]["statement"]
    flow["transitions"][0]["condition"] = "unpaid"
    changed = extract_candidate(bundle)
    assert digest(changed) != digest(candidate)
    assert blind_packet(changed) == blind_packet(candidate)
    flow["transitions"][0]["to"] = "missing"
    with pytest.raises(ValueError, match="transition"):
        extract_candidate(bundle)


def test_source_state_machine_flow_enters_acceptance_denominators(tmp_path):
    import hashlib

    from local_ai_hub.source_business_guards import source_state_transition_processes

    source = ("def advance(state):\n"
              "    match state:\n"
              "        case 'draft':\n            return 'submitted'\n"
              "        case 'submitted':\n            return 'paid'\n"
              "        case _:\n            return 'cancelled'\n")
    path = tmp_path / "order.py"
    path.write_text(source, encoding="utf-8", newline="\n")
    source_hash = hashlib.sha256(source.encode()).hexdigest()
    fragments = source_state_transition_processes(path, source_hash)
    flow = next(f["process_flow"] for f in fragments if f["process_flow"]["steps"][0]["title"] == "Match state")
    draft = {"epistemic_class": "llm_draft", "processes": [{"statement": "Advance order", "evidence_ids": ["e"]}],
             "evidence": [{"id": "e", "freshness": "matching_source", "flow": flow,
                 "source": {"path": "order.py", "content_digest": source_hash, "quote": source.strip(),
                            "start_line": 1, "end_line": len(source.splitlines())}}]}
    claims = extract_candidate({"revision": "a" * 40, "drafts": [{"case_id": "order", "language": "en",
        "business_logic": draft, "source_files": {"order.py": source}}]})["cases"][0]["predictions"]
    assert sum(c["kind"] == "process_step" for c in claims) == len(flow["steps"])
    assert sum(c["kind"] == "process_transition" for c in claims) == len(flow["transitions"])
    assert any("'submitted'" in c["statement"] for c in claims if c["kind"] == "process_transition")
