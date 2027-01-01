from pathlib import Path
import re


SOURCE = Path(__file__).resolve().parents[1] / "tools" / "nomic_vocab_only_safe.cpp"


def test_carrier_accepts_only_the_ordered_v3_document_then_query_frame():
    source = SOURCE.read_text(encoding="utf-8")

    assert "if (!read_u32(count) || count != 80) return 2;" in source
    assert "size > 16401" in source
    assert "!valid_utf8(rows[i])" in source
    assert 'i < 40 ? "search_document: " : "search_query: "' in source
    assert "if (std::fgetc(stdin) != EOF || std::ferror(stdin)) return 2;" in source


def test_carrier_counts_full_tokenization_without_context_or_gpu_work():
    source = SOURCE.read_text(encoding="utf-8")

    assert "ggml_backend_dev_t no_devices[] = {nullptr};" in source
    assert "params.devices = no_devices;" in source
    assert "params.n_gpu_layers = 0;" in source
    assert "params.vocab_only = true;" in source
    assert "params.no_alloc = true;" in source
    assert "api.tokenize(vocab, row.data(), int32_t(row.size())" in source
    assert "tokens.data(), int32_t(tokens.size()), true, true" in source
    assert "if (n < 0)" in source and "tokens.resize(size_t(-n));" in source
    assert "if (n <= 0 || size_t(n) > tokens.size()) return 4;" in source
    for forbidden in (
        "ggml_backend_load_all",
        "ggml_backend_dev_by_type",
        "llama_init_from_model",
        "llama_model_create_context",
        "llama_decode",
    ):
        assert forbidden not in source


def test_carrier_publishes_only_count_lines_not_source_or_token_ids():
    source = SOURCE.read_text(encoding="utf-8")

    assert "if (counts.size() != count) return 4;" in source
    assert 'std::printf("%d\\n", int(n))' in source
    assert source.count("std::printf(") == 1
    assert not re.search(r"std::printf\([^;]*(row|token|argv\[1\])", source, re.DOTALL)
