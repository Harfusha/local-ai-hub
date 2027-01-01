import hashlib
import json

import pytest

from tools.model_training.qualify_preprocessing import run_paired_preprocessing, run_preprocessing_holdout


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def fixture():
    source = "The module is named Alpha."
    case = {"id": "one", "language": "en", "phase": "cold", "source": source,
        "messages": [{"role": "user", "content": source}], "expected": {"name": "Alpha"},
        "evidence": [{"field": "name", "start": 20, "end": 25, "quote": "Alpha"}]}
    identity = {k: "a" * 64 for k in ("artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256")}
    identities = {"baseline": identity, "candidate": {**identity, "artifact_sha256": "b" * 64}}
    schema = {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}},
              "additionalProperties": False}
    return {"cases": [case], "identities": identities, "output_schema": schema,
            "admitted": lambda *_: True, "evidence_class": "synthetic-fixture"}


def test_paired_owner_never_receives_judgments_and_results_remain_inactive():
    args = fixture()
    calls = []

    def execute(prompt, arm):
        assert set(prompt) == {"id", "language", "phase", "messages"}
        calls.append(arm)
        return {"identity": args["identities"][arm], "input_sha256": digest(prompt),
            "text": '{"name":"Alpha"}' if arm == "candidate" else '{"name":"Other"}',
            "complete": True, "elapsed_ms": 100, "ttft_ms": 20, "prefill_ms": 10,
            "output_tokens": 10, "ram_bytes": 1000, "vram_bytes": 0}

    result = run_paired_preprocessing(**args, execute=execute)
    assert calls == ["baseline", "candidate"]
    assert result["metrics"]["baseline"]["required_fact_recall"] == 0
    assert result["metrics"]["candidate"]["required_fact_recall"] == 1
    assert result["metrics"]["candidate"]["by_phase"]["cold"]["cases"] == 1
    assert result["activation_eligible"] is False
    assert result["evidence_class"] == "synthetic-fixture"
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("text", ['{"name":"Alpha","name":"Other"}', '{"name":NaN}',
                                   '{"name":1e999}', 'prefix {"name":"Alpha"}'])
def test_invalid_outputs_do_not_pass(text):
    args = fixture()

    def execute(prompt, arm):
        return {"identity": args["identities"][arm], "input_sha256": digest(prompt), "text": text,
            "complete": True, "elapsed_ms": 1, "ttft_ms": 0, "prefill_ms": 0,
            "output_tokens": 1, "ram_bytes": 0, "vram_bytes": 0}

    result = run_paired_preprocessing(**args, execute=execute)
    assert result["metrics"]["candidate"]["schema_rate"] == 0


def test_rejects_bad_evidence_identity_and_admission():
    args = fixture()
    args["cases"][0]["evidence"][0]["quote"] = "wrong"
    with pytest.raises(ValueError, match="span"):
        run_paired_preprocessing(**args, execute=lambda *_: {})
    args = fixture()
    with pytest.raises(ValueError, match="identity"):
        run_paired_preprocessing(**args, execute=lambda *_: {})
    args["admitted"] = lambda *_: False
    with pytest.raises(RuntimeError, match="admission"):
        run_paired_preprocessing(**args, execute=lambda *_: pytest.fail("not admitted"))
    args["identities"]["candidate"]["hardware_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="hardware"):
        run_paired_preprocessing(**args, execute=lambda *_: {})


def test_holdout_binds_split_files_and_rejects_leakage(tmp_path):
    args = fixture()
    case = args.pop("cases")[0]
    splits = {}
    for split in ("train", "dev", "test"):
        source = f"Source {split} names Alpha."
        row = {**case, "id": split, "group_id": split, "source": source,
               "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
               "messages": [{"role": "user", "content": source}],
               "evidence": [{"field": "name", "start": len(source) - 6, "end": len(source) - 1, "quote": "Alpha"}]}
        path = tmp_path / (split + ".jsonl")
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        splits[split] = path

    def execute(prompt, arm):
        assert prompt["id"] == "test"
        return {"identity": args["identities"][arm], "input_sha256": digest(prompt),
            "text": '{"name":"Alpha"}', "complete": True, "elapsed_ms": 1, "ttft_ms": 0,
            "prefill_ms": 0, "output_tokens": 1, "ram_bytes": 0, "vram_bytes": 0}

    result = run_preprocessing_holdout(splits=splits, **args, execute=execute)
    assert result["split_manifest"]["splits"]["test"]["row_count"] == 1
    leaked = json.loads(splits["train"].read_text(encoding="utf-8"))
    leaked["group_id"] = "test"
    splits["train"].write_text(json.dumps(leaked), encoding="utf-8")
    with pytest.raises(ValueError, match="leakage"):
        run_preprocessing_holdout(splits=splits, **args, execute=execute)


def test_holdout_rejects_near_duplicate_sources_before_runtime(tmp_path):
    splits = {}
    base = "The parser reads configuration and resolves dependency paths before constructing the module graph."
    for split, source in (("train", base), ("dev", "Independent database transaction lifecycle."),
                          ("test", base + " Done.")):
        path = tmp_path / (split + ".jsonl")
        row = {"id": split, "group_id": split, "source": source,
               "source_sha256": hashlib.sha256(source.encode()).hexdigest()}
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        splits[split] = path

    with pytest.raises(ValueError, match="near-duplicate source"):
        run_preprocessing_holdout(splits=splits, execute=lambda *_: pytest.fail("runtime must not run"))


def test_missing_native_timings_remain_unknown():
    args = fixture()

    def execute(prompt, arm):
        return {"identity": args["identities"][arm], "input_sha256": digest(prompt),
            "text": '{"name":"Alpha"}', "complete": True, "elapsed_ms": 10,
            "ttft_ms": None, "prefill_ms": None, "output_tokens": 2, "ram_bytes": 100, "vram_bytes": 0}

    result = run_paired_preprocessing(**args, execute=execute)
    assert result["metrics"]["candidate"]["ttft_p50_ms"] is None
    assert result["metrics"]["candidate"]["prefill_p50_ms"] is None
