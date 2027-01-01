from pathlib import Path
import re


SOURCE = Path(__file__).resolve().parents[1] / "tools" / "nomic_vocab_only_safe.cpp"
REQUIRED_EXPORTS = (
    "llama_model_default_params",
    "llama_model_load_from_file",
    "llama_model_free",
    "llama_model_get_vocab",
    "llama_model_meta_val_str",
    "llama_vocab_type",
    "llama_vocab_n_tokens",
    "llama_vocab_bos",
    "llama_vocab_eos",
    "llama_vocab_pad",
    "llama_vocab_get_add_bos",
    "llama_vocab_get_add_eos",
    "llama_tokenize",
    "llama_log_set",
)


def test_carrier_loads_only_the_explicit_absolute_llama_dll_and_resolves_api():
    source = SOURCE.read_text(encoding="utf-8")

    assert "argc != 3" in source
    assert "utf8_to_wide(argv[2], llama_path)" in source
    assert "absolute_llama_path.is_absolute()" in source
    assert 'component == L".."' in source
    assert 'CompareStringOrdinal(leaf.c_str(), -1, L"llama.dll", -1, TRUE)' in source
    assert "GetFullPathNameW(" in source
    assert "CompareStringOrdinal(llama_path.c_str(), -1, canonical_buffer.data(), -1, TRUE)" in source
    assert "absolute_llama_path.relative_path()" in source
    assert "component_attributes & FILE_ATTRIBUTE_REPARSE_POINT" in source
    assert "GetFileAttributesW(llama_path.c_str())" in source
    assert "FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT" in source
    assert "LoadLibraryExW(" in source
    assert "LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32" in source
    assert "GetProcAddress(module, name)" in source
    for symbol in REQUIRED_EXPORTS:
        assert f'"{symbol}"' in source
        assert not re.search(rf"(?<![.\w]){re.escape(symbol)}\s*\(", source)


def test_carrier_keeps_the_vocab_only_no_gpu_no_context_contract():
    source = SOURCE.read_text(encoding="utf-8")

    assert "ggml_backend_dev_t no_devices[] = {nullptr}" in source
    assert "params.devices = no_devices" in source
    assert "params.n_gpu_layers = 0" in source
    assert "params.vocab_only = true" in source
    assert "params.no_alloc = true" in source
    for forbidden in (
        "ggml_backend_load_all",
        "ggml_backend_dev_by_type",
        "llama_init_from_model",
        "llama_model_create_context",
        "llama_decode",
    ):
        assert forbidden not in source
