"""Source-only guards. These do not compile or execute the native carrier."""

import re
from pathlib import Path


SOURCE = (Path(__file__).resolve().parents[1] / "tools/nomic_vocab_only_safe.cpp").read_text(
    encoding="utf-8"
)


def test_native_carrier_never_initializes_backend_or_context():
    forbidden = (
        "llama_backend_init", "llama_backend_free", "llama_init_from_model",
        "llama_new_context_with_model", "llama_decode", "llama_encode",
        "ggml_backend_load", "ggml_backend_load_all",
    )
    for symbol in forbidden:
        assert not re.search(r"\b" + symbol + r"\s*\(", SOURCE)
    assert "ggml_backend_dev_t no_devices[] = {nullptr};" in SOURCE
    for setting in (
        "params.devices = no_devices;", "params.n_gpu_layers = 0;",
        "params.split_mode = LLAMA_SPLIT_MODE_NONE;",
        "params.load_mode = LLAMA_LOAD_MODE_NONE;",
        "params.lazy_mode = LLAMA_LAZY_MODE_OFF;", "params.vocab_only = true;",
        "params.no_alloc = true;", "params.check_tensors = false;",
        "params.use_extra_bufts = false;", "params.load_mtp = false;",
    ):
        assert setting in SOURCE


def test_abi_and_model_metadata_are_fail_closed():
    for assertion in (
        "sizeof(llama_model_params) == 80", "alignof(llama_model_params) == 8",
        "offsetof(llama_model_params, devices) == 0",
        "offsetof(llama_model_params, vocab_only) == 72",
        "offsetof(llama_model_params, no_alloc) == 76",
        "offsetof(llama_model_params, load_mtp) == 77",
    ):
        assert assertion in SOURCE
    assert "if (!default_params_match(params)) return 3;" in SOURCE
    assert "if (!model || logs.skips.load() != 1) return 3;" in SOURCE
    for expected in (
        '"general.architecture", "nomic-bert-moe"',
        '"nomic-bert-moe.context_length", "512"',
        '"tokenizer.ggml.model", "t5"',
        "llama_vocab_n_tokens(vocab) != 250048",
    ):
        assert expected in SOURCE


def test_framing_count_only_and_cleanup_before_output():
    assert "count != 80" in SOURCE
    assert 'i < 40 ? "search_document: " : "search_query: "' in SOURCE
    assert "size > 16401" in SOURCE
    assert "std::fgetc(stdin) != EOF" in SOURCE
    assert "std::numeric_limits<int32_t>::min()" in SOURCE
    assert "n < -65536" in SOURCE
    assert SOURCE.count("llama_tokenize(") == 2
    assert len(re.findall(r"tokens\.size\(\)\), true, true\)", SOURCE)) == 2
    assert "decltype(&llama_model_free)" in SOURCE
    assert "~log_guard() { llama_log_set(nullptr, nullptr); }" in SOURCE
    assert SOURCE.index("} // Model freed") < SOURCE.index("std::printf(")
    assert SOURCE.count("std::printf(") == 1
    assert 'std::printf("%d\\n", int(n))' in SOURCE
