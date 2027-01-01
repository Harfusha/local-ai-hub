// Source-only b13584 vocabulary preflight carrier. Build only against the pinned
// header and CPU/core libraries after separate owner identity and resource gates.
// The caller authenticates the model, DLL closure and executable before launch.
// argv[1]: authenticated GGUF path. stdin: LE u32 80, then 80 (LE u32 byte
// length, UTF-8 bytes), documents first then queries, followed by EOF.
// stdout: one count per line only on complete success. Never emit text or IDs.
#include "llama.h"
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <memory>
#include <vector>
#if defined(_WIN32)
#include <fcntl.h>
#include <io.h>
#endif

#if !defined(_WIN64) || !defined(_M_X64) && !defined(__x86_64__)
#error This carrier requires Windows AMD64.
#endif
static_assert(sizeof(void *) == 8 && sizeof(bool) == 1 && sizeof(int32_t) == 4);
static_assert(sizeof(llama_model_params) == 80 && alignof(llama_model_params) == 8);
static_assert(offsetof(llama_model_params, devices) == 0);
static_assert(offsetof(llama_model_params, tensor_buft_overrides) == 8);
static_assert(offsetof(llama_model_params, n_gpu_layers) == 16);
static_assert(offsetof(llama_model_params, split_mode) == 20);
static_assert(offsetof(llama_model_params, load_mode) == 24);
static_assert(offsetof(llama_model_params, lazy_mode) == 28);
static_assert(offsetof(llama_model_params, main_gpu) == 32);
static_assert(offsetof(llama_model_params, tensor_split) == 40);
static_assert(offsetof(llama_model_params, progress_callback) == 48);
static_assert(offsetof(llama_model_params, progress_callback_user_data) == 56);
static_assert(offsetof(llama_model_params, kv_overrides) == 64);
static_assert(offsetof(llama_model_params, vocab_only) == 72);
static_assert(offsetof(llama_model_params, check_tensors) == 73);
static_assert(offsetof(llama_model_params, use_extra_bufts) == 74);
static_assert(offsetof(llama_model_params, no_host) == 75);
static_assert(offsetof(llama_model_params, no_alloc) == 76);
static_assert(offsetof(llama_model_params, load_mtp) == 77);

namespace {
bool read_u32(uint32_t &value) {
    unsigned char b[4];
    if (std::fread(b, 1, sizeof(b), stdin) != sizeof(b)) return false;
    value = uint32_t(b[0]) | uint32_t(b[1]) << 8 |
            uint32_t(b[2]) << 16 | uint32_t(b[3]) << 24;
    return true;
}

bool valid_utf8(const std::vector<char> &s) {
    for (size_t i = 0; i < s.size();) {
        unsigned char c = static_cast<unsigned char>(s[i++]);
        if (c == 0) return false;
        if (c < 0x80) continue;
        unsigned n;
        uint32_t cp;
        if (c >= 0xc2 && c <= 0xdf) { n = 1; cp = c & 0x1f; }
        else if (c >= 0xe0 && c <= 0xef) { n = 2; cp = c & 0x0f; }
        else if (c >= 0xf0 && c <= 0xf4) { n = 3; cp = c & 7; }
        else return false;
        if (i + n > s.size()) return false;
        for (unsigned j = 0; j < n; ++j) {
            unsigned char b = static_cast<unsigned char>(s[i++]);
            if ((b & 0xc0) != 0x80) return false;
            cp = (cp << 6) | (b & 0x3f);
        }
        if ((n == 2 && cp < 0x800) || (n == 3 && cp < 0x10000) ||
            (cp >= 0xd800 && cp <= 0xdfff) || cp > 0x10ffff) return false;
    }
    return true;
}

bool has_prefix(const std::vector<char> &s, const char *prefix) {
    size_t n = std::strlen(prefix);
    return s.size() >= n && std::memcmp(s.data(), prefix, n) == 0;
}

struct log_guard {
    std::atomic<unsigned> skips{0};
    static void callback(ggml_log_level, const char *text, void *data) {
        if (text && std::strstr(text, "vocab only - skipping tensors"))
            static_cast<log_guard *>(data)->skips.fetch_add(1);
    }
    log_guard() { llama_log_set(callback, this); }
    ~log_guard() { llama_log_set(nullptr, nullptr); }
};

bool metadata_is(const llama_model *model, const char *key, const char *expected) {
    char value[128] = {};
    int32_t n = llama_model_meta_val_str(model, key, value, sizeof(value));
    return n >= 0 && size_t(n) < sizeof(value) && std::strcmp(value, expected) == 0;
}

bool default_params_match(const llama_model_params &p) {
    return !p.devices && !p.tensor_buft_overrides && p.n_gpu_layers == -1 &&
        p.split_mode == LLAMA_SPLIT_MODE_LAYER && p.load_mode == LLAMA_LOAD_MODE_AUTO &&
        p.lazy_mode == LLAMA_LAZY_MODE_AUTO && p.main_gpu == 0 && !p.tensor_split &&
        !p.progress_callback && !p.progress_callback_user_data && !p.kv_overrides &&
        !p.vocab_only && !p.check_tensors && p.use_extra_bufts && !p.no_host &&
        !p.no_alloc && !p.load_mtp;
}
} // namespace

int main(int argc, char **argv) {
    if (argc != 2 || !argv[1][0]) return 2;
#if defined(_WIN32)
    if (_setmode(_fileno(stdin), _O_BINARY) < 0) return 2;
#endif
    try {
        uint32_t count;
        if (!read_u32(count) || count != 80) return 2;
        std::vector<std::vector<char>> rows(count);
        for (uint32_t i = 0; i < count; ++i) {
            uint32_t size;
            if (!read_u32(size) || size < 1 || size > 16401) return 2;
            rows[i].resize(size);
            if (std::fread(rows[i].data(), 1, size, stdin) != size ||
                !valid_utf8(rows[i]) ||
                !has_prefix(rows[i], i < 40 ? "search_document: " : "search_query: "))
                return 2;
        }
        if (std::fgetc(stdin) != EOF || std::ferror(stdin)) return 2;
        std::vector<int32_t> counts;
        counts.reserve(count);
        {
            log_guard logs;
            llama_model_params params = llama_model_default_params();
            if (!default_params_match(params)) return 3;
            ggml_backend_dev_t no_devices[] = {nullptr};
            params.devices = no_devices;
            params.n_gpu_layers = 0;
            params.split_mode = LLAMA_SPLIT_MODE_NONE;
            params.load_mode = LLAMA_LOAD_MODE_NONE;
            params.lazy_mode = LLAMA_LAZY_MODE_OFF;
            params.vocab_only = true;
            params.no_alloc = true;
            params.check_tensors = false;
            params.use_extra_bufts = false;
            params.load_mtp = false;
            // b13584 permits vocab_only without backend initialization.
            std::unique_ptr<llama_model, decltype(&llama_model_free)> model(
                llama_model_load_from_file(argv[1], params), &llama_model_free);
            if (!model || logs.skips.load() != 1) return 3;
            if (!metadata_is(model.get(), "general.architecture", "nomic-bert-moe") ||
                !metadata_is(model.get(), "nomic-bert-moe.context_length", "512") ||
                !metadata_is(model.get(), "tokenizer.ggml.model", "t5")) return 3;
            const llama_vocab *vocab = llama_model_get_vocab(model.get());
            if (!vocab || llama_vocab_type(vocab) != LLAMA_VOCAB_TYPE_UGM ||
                llama_vocab_n_tokens(vocab) != 250048 || llama_vocab_bos(vocab) != 0 ||
                llama_vocab_eos(vocab) != 2 || llama_vocab_pad(vocab) != 1 ||
                !llama_vocab_get_add_bos(vocab) || !llama_vocab_get_add_eos(vocab)) return 3;
            for (const auto &row : rows) {
                std::vector<llama_token> tokens(1024);
                int32_t n = llama_tokenize(vocab, row.data(), int32_t(row.size()),
                                           tokens.data(), int32_t(tokens.size()), true, true);
                if (n < 0) {
                    if (n == std::numeric_limits<int32_t>::min() || n < -65536) return 4;
                    tokens.resize(size_t(-n));
                    n = llama_tokenize(vocab, row.data(), int32_t(row.size()),
                                       tokens.data(), int32_t(tokens.size()), true, true);
                }
                if (n <= 0 || size_t(n) > tokens.size()) return 4;
                for (int32_t j = 0; j < n; ++j)
                    if (tokens[size_t(j)] < 0 || tokens[size_t(j)] >= 250048) return 4;
                if (tokens.front() != 0 || tokens[size_t(n - 1)] != 2) return 4;
                counts.push_back(n);
            }
        } // Model freed and log callback restored before publishing counts.
        if (counts.size() != count) return 4;
        for (int32_t n : counts) if (std::printf("%d\n", int(n)) < 0) return 5;
        return std::fflush(stdout) == 0 ? 0 : 5;
    } catch (...) {
        return 6;
    }
}
