"""Pure Nomic managed preset and exact native token response contract."""
from copy import deepcopy

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import (
    NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256, managed_nomic_preset,
    nomic_embedding_payload, nomic_token_count, nomic_tokenize_payload, validate_managed_nomic_space,
)


def fixture():
    entry = {
        "embedding": True, "model_filename": NOMIC_Q5_FILENAME,
        "model_sha256": NOMIC_Q5_SHA256, "served_model": "nomic-screen",
        "url": "http://127.0.0.1:18776", "context_length": 512,
        "batch_size": 512, "ubatch_size": 512, "parallel": 1,
        "cache_type_k": "f16", "cache_type_v": "f16", "fit": "off",
    }
    settings = {
        "models": {NOMIC_V2_MOE_MODEL: entry}, "managed_model_logicals": [NOMIC_V2_MOE_MODEL],
        "mode": "on", "lazy_load_models": True, "managed_with_ollama": False,
        "fallback_to_ollama": False, "allow_cpu_fallback": False,
    }
    config = {
        "models": {"embedding": NOMIC_V2_MOE_MODEL, "embedding_backend": "llama_cpp",
                   "embedding_device": "cuda:0", "embedding_url": entry["url"], "embedding_digest": NOMIC_Q5_SHA256,
                   "embedding_dimension": 256, "embedding_normalized": True,
                   "embedding_input_protocol": nomic_input_protocol_id(256)},
        "cpu_retrieval": {"embedding_max_seq_length": 512, "embedding_batch_size": 64},
    }
    options = frozenset({
        "--embedding", "--pooling", "--embd-normalize", "--cache-ram",
        "--no-models-autoload", "--ctx-size", "--parallel", "--batch-size",
        "--ubatch-size", "--fit", "--cache-type-k", "--cache-type-v",
    })
    return entry, settings, config, options


def test_managed_space_identity_binds_exact_vector_protocol():
    entry, settings, config, options = fixture()
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings,
                                  supported_options=options)
    assert preset is not None
    from local_ai_hub.nomic_managed_preset import managed_nomic_embedding_space

    space = managed_nomic_embedding_space(config, preset)
    assert space["embedding_space_id"] == managed_nomic_embedding_space(config, preset)["embedding_space_id"]
    assert len(space["embedding_space_id"]) == 64
    assert space["model_digest"] == NOMIC_Q5_SHA256
    assert space["embedding_dimension"] == 256
    assert space["embedding_normalized"] is True
    assert space["embedding_input_protocol"] == nomic_input_protocol_id(256)

    incompatible = deepcopy(config)
    incompatible["models"]["embedding_device"] = "cpu"
    with pytest.raises(ValueError):
        managed_nomic_embedding_space(incompatible, preset)


def test_exact_preset_and_space_no_mutation():
    entry, settings, config, options = fixture()
    before = deepcopy((entry, settings, config))
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings,
                                  supported_options=options, require_capabilities=True)
    assert preset.preset_lines == ("embedding = true", "pooling = mean",
                                   "embd-normalize = 2", "cache-ram = 0")
    assert preset.load_on_startup is False
    assert preset.router_args == ("--no-models-autoload",)
    validate_managed_nomic_space(config, preset)
    assert (entry, settings, config) == before
    assert managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings,
        supported_options=(options - {"--embedding"}) | {"--embeddings"},
        require_capabilities=True) == preset
    # Provision-time preview is configuration only, not a native capability proof.
    assert managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings) == preset


def test_ordinary_model_unaffected_and_implicit_nomic_denied():
    assert managed_nomic_preset("qwen", {"model_filename": "qwen.gguf"}, {}) is None
    assert managed_nomic_preset("qwen", {"embedding": False}, {}) is None
    entry, settings, _, _ = fixture()
    entry.pop("embedding")
    with pytest.raises(ValueError):
        managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)


@pytest.mark.parametrize("field,value", [
    ("embedding", 1), ("embedding", False), ("model_filename", "unverified.gguf"),
    ("model_sha256", "0" * 64), ("context_length", 513), ("context_length", 512.0),
    ("context_length", "512"), ("batch_size", 64), ("ubatch_size", 256),
    ("parallel", 8), ("parallel", True), ("fit", "on"), ("cache_type_k", "q4_0"),
    ("cache_type_v", "q4_0"), ("spec_type", "draft-dspark"),
    ("spec_draft_model_filename", "draft.gguf"), ("mmproj_filename", "mmproj.gguf"),
    ("n_cpu_moe", 1), ("moe_cache_fit", 0), ("moe_cache_fit", True),
    ("pooling", "rank"), ("embd_normalize", True), ("cache_ram", False),
    ("cache_ram", 512), ("served_model", "bad\nalias"),
    ("url", "http://localhost:18776"), ("url", "http://127.0.0.1:18776/"),
    ("url", "http://127.0.0.1:18776?x=1"), ("url", "http://127.0.0.1:0"),
])
def test_bad_entry(field, value):
    entry, settings, _, _ = fixture()
    entry[field] = value
    with pytest.raises(ValueError):
        managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)


@pytest.mark.parametrize("field,value", [
    ("mode", "auto"), ("lazy_load_models", 1), ("managed_with_ollama", True),
    ("fallback_to_ollama", True), ("allow_cpu_fallback", 0),
    ("managed_model_logicals", []), ("managed_model_logicals", [NOMIC_V2_MOE_MODEL, "other"]),
])
def test_bad_managed_scope(field, value):
    entry, settings, _, _ = fixture()
    settings[field] = value
    with pytest.raises(ValueError):
        managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)


def test_wrong_logical_and_every_missing_native_flag():
    entry, settings, _, options = fixture()
    with pytest.raises(ValueError):
        managed_nomic_preset("other", entry, settings)
    for option in options:
        with pytest.raises(ValueError):
            managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings,
                                  supported_options=options - {option}, require_capabilities=True)
    with pytest.raises(ValueError):
        managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings, require_capabilities=True)


@pytest.mark.parametrize("section,field,value", [
    ("models", "embedding", "old"), ("models", "embedding_backend", "auto"),
    ("models", "embedding_url", "http://127.0.0.1:18775"),
    ("models", "embedding_digest", "0" * 64),
    ("models", "embedding_dimension", 384), ("models", "embedding_dimension", 256.0),
    ("models", "embedding_normalized", 1), ("models", "embedding_input_protocol", "legacy"),
    ("models", "embedding_sha256", "0" * 64), ("models", "embedding_revision", "old"),
    ("cpu_retrieval", "embedding_dimension", 384),
    ("cpu_retrieval", "embedding_max_seq_length", 513),
    ("cpu_retrieval", "embedding_batch_size", 8),
    ("cpu_retrieval", "embedding_batch_size", 64.0),
])
def test_bad_retrieval_contract(section, field, value):
    entry, settings, config, _ = fixture()
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
    config[section][field] = value
    with pytest.raises(ValueError):
        validate_managed_nomic_space(config, preset)


@pytest.mark.parametrize("query,text,want", [
    (True, "hledat", "search_query: hledat"),
    (False, "dokument", "search_document: dokument"),
    (True, "search_query: x", "search_query: x"),
    (False, "search_document: x", "search_document: x"),
    (False, "a\r\nb", "search_document: a\nb"),
])
def test_native_exact_tokenizer_shape(query, text, want):
    entry, settings, _, _ = fixture()
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
    assert nomic_tokenize_payload(preset, text, query=query) == {
        "model": preset.alias, "content": want, "add_special": True,
        "parse_special": True, "with_pieces": False,
    }


@pytest.mark.parametrize("query,text", [
    (False, "search_query: x"), (True, "search_document: x"), (1, "x"), (True, 123),
])
def test_bad_tokenize_role(query, text):
    entry, settings, _, _ = fixture()
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
    with pytest.raises(ValueError):
        nomic_tokenize_payload(preset, text, query=query)


@pytest.mark.parametrize("count", [1, 511, 512, 513, 794])
def test_tokenizer_preserves_actual_overlength(count):
    assert nomic_token_count({"tokens": [0] * count}) == count
    assert nomic_token_count({"tokens": [2**31 - 1] * count}) == count


@pytest.mark.parametrize("response", [
    {}, [], {"tokens": []}, {"tokens": [True]}, {"tokens": [-1]},
    {"tokens": [1.0]}, {"tokens": [2**31]}, {"tokens": [2**70]}, {"tokens": ["1"]}, {"tokens": [{"id": 1}]}, {"tokens": None},
])
def test_bad_tokenizer_receipt(response):
    with pytest.raises(ValueError):
        nomic_token_count(response)


@pytest.mark.parametrize("size", [1, 16, 64])
def test_exact_batch_payload(size):
    entry, settings, _, _ = fixture()
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
    texts = [f"doc {i}" for i in range(size)]
    observations = [(nomic_tokenize_payload(preset, text, query=False), {"tokens": [0] * 512})
                    for text in texts]
    want = {"model": preset.alias, "input": ["search_document: " + t for t in texts],
            "encoding_format": "float", "embd_normalize": 2}
    assert nomic_embedding_payload(preset, texts, query=False, tokenized=observations) == want


def test_bad_batch_and_overlength_never_produce_request():
    entry, settings, _, _ = fixture()
    preset = managed_nomic_preset(NOMIC_V2_MOE_MODEL, entry, settings)
    obs = (nomic_tokenize_payload(preset, "x", query=True), {"tokens": [1]})
    for texts, observations in (
        ([], []), (["x"] * 65, [obs] * 65), (["x"], []),
        (["other"], [obs]), (["x"], [(obs[0], {"tokens": [0] * 513})]),
        (["x"], [({**obs[0], "add_special": 1}, obs[1])]),
        (["x"], [(obs[0], {"tokens": [True]})]),
        (["x"], [(obs[0], {"tokens": [2**31]})]),
    ):
        with pytest.raises(ValueError):
            nomic_embedding_payload(preset, texts, query=True, tokenized=observations)
