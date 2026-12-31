"""Exact, opt-in Nomic Q5 managed llama.cpp *declaration* contract.

These helpers never start a process, acquire a GPU lease, contact an endpoint,
or qualify a vector space. The caller must bind the existing managed owner,
verified preset/artifact, exact connected peer and resource lease before using
any native request. A declaration is not a launch or activation receipt.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import unicodedata
from urllib.parse import urlsplit

from .managed_routes import managed_model_names, valid_managed_alias
from .nomic_contract import (
    NOMIC_DOCUMENT_PREFIX,
    NOMIC_QUERY_PREFIX,
    NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    NOMIC_V2_MOE_MAX_SEQ_LENGTH,
    NOMIC_V2_MOE_MODEL,
    apply_nomic_prefix,
    is_nomic_v2_moe_model,
    nomic_input_protocol_id,
)

NOMIC_Q5_FILENAME = "nomic-embed-text-v2-moe.Q5_K_M.gguf"
NOMIC_Q5_SHA256 = "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"
NOMIC_HTTP_BATCH_SIZE = 64
NOMIC_CPU_HTTP_BATCH_SIZE = 8
_NOMIC_NATIVE_FLAGS = frozenset({
    "--pooling", "--embd-normalize", "--cache-ram", "--no-models-autoload",
    "--ctx-size", "--parallel", "--batch-size", "--ubatch-size", "--fit",
    "--cache-type-k", "--cache-type-v",
})


@dataclass(frozen=True)
class NomicManagedPreset:
    logical: str
    alias: str
    url: str

    # These four lines supplement the ordinary renderer's validated
    # context/parallel/batch/cache-type/fit options. Never add them globally.
    @property
    def preset_lines(self) -> tuple[str, ...]:
        return ("embedding = true", "pooling = mean",
                "embd-normalize = 2", "cache-ram = 0")

    @property
    def load_on_startup(self) -> bool:
        return False

    @property
    def router_args(self) -> tuple[str, ...]:
        # All devices, including CPU, require explicit admission before load.
        return ("--no-models-autoload",)


def _require_int(value: Any, expected: int, field: str) -> None:
    if type(value) is not int or value != expected:
        raise ValueError(f"Nomic managed {field} must be {expected}")


def managed_nomic_preset(
    logical: str, entry: dict[str, Any], settings: dict[str, Any],
    *, supported_options: frozenset[str] | None = None,
    require_capabilities: bool = False,
) -> NomicManagedPreset | None:
    """Return the exact auxiliary preset declaration or None for ordinary models.

    The native renderer must set load-on-startup=false and use router_args
    on a dedicated, separately owned embedding listener. This helper must
    not be used to replace the foreground or preprocessing owners.
    """
    if not isinstance(entry, dict) or not isinstance(settings, dict):
        raise ValueError("Invalid managed route declaration")
    if not (entry.get("embedding") is True
            or is_nomic_v2_moe_model(logical)
            or is_nomic_v2_moe_model(entry.get("model_filename"))
            or entry.get("model_sha256") == NOMIC_Q5_SHA256):
        return None
    if (logical != NOMIC_V2_MOE_MODEL or entry.get("embedding") is not True
            or entry.get("model_filename") != NOMIC_Q5_FILENAME
            or entry.get("model_sha256") != NOMIC_Q5_SHA256):
        raise ValueError("Nomic managed route must declare the exact Q5 GGUF")
    configured = settings.get("models")
    if (not isinstance(configured, dict) or configured.get(logical) != entry
            or managed_model_names(settings) != (logical,)
            or settings.get("mode") != "on"
            or settings.get("lazy_load_models") is not True
            or settings.get("managed_with_ollama") is not False
            or settings.get("fallback_to_ollama") is not False
            or settings.get("allow_cpu_fallback") is not False):
        raise ValueError("Nomic requires a dedicated, explicit managed route without fallback")
    for field in ("context_length", "batch_size", "ubatch_size"):
        _require_int(entry.get(field), NOMIC_V2_MOE_MAX_SEQ_LENGTH, field)
    _require_int(entry.get("parallel"), 1, "parallel")
    # The measured standalone run used the native F16 cache defaults,
    # whereas the generic Hub router defaults to q4_0. Do not inherit those.
    if (entry.get("fit") != "off"
            or entry.get("cache_type_k") != "f16" or entry.get("cache_type_v") != "f16"
            or entry.get("spec_type") not in (None, "none")
            or any(entry.get(key) is not None for key in (
                "mmproj_filename", "mmproj_sha256", "image_min_tokens",
                "spec_draft_model_filename", "spec_draft_model_sha256",
                "spec_draft_n_max", "n_cpu_moe", "moe_cache_mib",
                "moe_cache_cpu_share",
            ))
            or (entry.get("moe_cache_fit") is not None and entry.get("moe_cache_fit") is not False)):
        raise ValueError("Nomic managed preset must not contain alternate generation/model options")
    for key, expected in (("pooling", "mean"), ("embd_normalize", 2), ("cache_ram", 0)):
        if key in entry and (type(entry[key]) is not type(expected) or entry[key] != expected):
            raise ValueError(f"Nomic managed {key} conflicts with the exact preset")
    alias = entry.get("served_model", logical)
    url = entry.get("url")
    if not valid_managed_alias(alias) or not isinstance(url, str):
        raise ValueError("Invalid managed Nomic alias or URL")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid managed Nomic URL") from exc
    if (type(port) is not int or not 1 <= port <= 65535
            or url != f"http://127.0.0.1:{port}"):
        raise ValueError("Nomic managed URL must be a canonical IPv4 loopback endpoint")
    if require_capabilities:
        if (not isinstance(supported_options, frozenset)
                or not _NOMIC_NATIVE_FLAGS.issubset(supported_options)
                or not ({"--embedding", "--embeddings"} & supported_options)):
            raise ValueError("Managed runner has not advertised required Nomic embedding options")
    return NomicManagedPreset(logical=logical, alias=alias, url=url)


def validate_managed_nomic_space(config: dict[str, Any], preset: NomicManagedPreset, *,
                                 cpu_owner: bool = False) -> None:
    """Require one exact configured retrieval space; never perform a reindex.

    A successful declaration still needs a verified launch, matching query
    and document route identity, and a separately verified shadow index.
    """
    models = config.get("models")
    cpu = config.get("cpu_retrieval")
    if (not isinstance(preset, NomicManagedPreset) or preset.logical != NOMIC_V2_MOE_MODEL
            or not isinstance(models, dict) or not isinstance(cpu, dict)):
        raise ValueError("Nomic retrieval space is not configured")
    if cpu_owner:
        from .nomic_retrieval_config import declared_nomic_device
        if (declared_nomic_device(config) != "cpu"
                or config["nomic_cpu_retrieval"]["url"] != preset.url
                or config["llama_cpp"].get("backend") != "cpu"):
            raise ValueError("Nomic CPU requires an explicit dedicated owner")
    if (models.get("embedding") != preset.logical
            or models.get("embedding_backend") != "llama_cpp"
            or models.get("embedding_device") != ("cpu" if cpu_owner else "cuda:0")
            or models.get("embedding_url") != preset.url
            or models.get("embedding_digest") != NOMIC_Q5_SHA256
            or models.get("embedding_normalized") is not True
            or models.get("embedding_input_protocol") != nomic_input_protocol_id(
                NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM)
            # Do not let an old BGE tensor hash masquerade as this GGUF.
            or models.get("embedding_sha256") not in (None, NOMIC_Q5_SHA256)
            or models.get("embedding_revision") not in (None, "")):
        raise ValueError("Nomic retrieval space conflicts with the exact managed preset")
    _require_int(models.get("embedding_dimension"), NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM, "embedding_dimension")
    if "embedding_dimension" in cpu:
        _require_int(cpu["embedding_dimension"], NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM, "cpu embedding_dimension")
    _require_int(cpu.get("embedding_max_seq_length"), NOMIC_V2_MOE_MAX_SEQ_LENGTH, "embedding_max_seq_length")
    _require_int(cpu.get("embedding_batch_size"), NOMIC_CPU_HTTP_BATCH_SIZE if cpu_owner else NOMIC_HTTP_BATCH_SIZE,
                 "embedding_batch_size")


def managed_nomic_embedding_space(config: dict[str, Any], preset: NomicManagedPreset) -> dict[str, Any]:
    """Return the immutable vector-space identity for the exact Nomic Q5 route.

    This is configuration identity, not proof that the managed runtime is
    loaded. Callers must still validate each actual owner receipt before use.
    """
    validate_managed_nomic_space(config, preset)
    return nomic_cuda_embedding_space(preset.logical)


def nomic_cuda_embedding_space(model: str) -> dict[str, Any]:
    """Describe the CUDA space for configuration and offline evidence comparison."""
    from .cache import stable_hash

    identity = {
        "space_contract": "nomic-q5-k-m-256-normalized-v1",
        "model": model,
        "backend": "llama_cpp",
        "device": "cuda:0",
        "model_digest": NOMIC_Q5_SHA256,
        "embedding_dimension": NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
        "embedding_normalized": True,
        "embedding_input_protocol": nomic_input_protocol_id(
            NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM),
    }
    return {**identity, "embedding_space_id": stable_hash(identity)}


def nomic_wire_content(text: str, *, query: bool) -> str:
    """Canonical input shared by tokenization, embedding and receipt verification."""
    if type(query) is not bool or not isinstance(text, str):
        raise ValueError("Invalid Nomic tokenizer input")
    text = text.replace("\r\n", "\n")
    opposite = NOMIC_DOCUMENT_PREFIX if query else NOMIC_QUERY_PREFIX
    if text.startswith(opposite):
        raise ValueError("Nomic input contains the opposite task prefix")
    return apply_nomic_prefix(text, query=query)


def normalized_nomic_input(value: str) -> str:
    """Identity shared by held-out duplicate checks and historical screening."""
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


class NomicHoldoutInputs:
    """Count a normalized model input only once per role, across languages."""

    def __init__(self) -> None:
        self._seen: set[tuple[bool, str]] = set()

    def add(self, text: str, *, query: bool, language: str) -> str:
        wire = nomic_wire_content(text, query=query)
        prefix = NOMIC_QUERY_PREFIX if query else NOMIC_DOCUMENT_PREFIX
        body = normalized_nomic_input(wire.removeprefix(prefix))
        # A leading task marker in the body means the input was prefixed
        # twice, or had a noncanonical marker before wire formatting.
        markers = (NOMIC_QUERY_PREFIX.rstrip(), NOMIC_DOCUMENT_PREFIX.rstrip())
        if not body or any(body == marker or body.startswith(marker + " ") for marker in markers):
            raise ValueError("candidate_heldout_prefix_invalid")
        # Language is audit metadata. The encoder receives only the wire text.
        key = (query, body)
        if key in self._seen:
            raise ValueError("candidate_heldout_duplicate_input")
        self._seen.add(key)
        return wire


def nomic_tokenize_payload(preset: NomicManagedPreset, text: str, *, query: bool) -> dict[str, Any]:
    """Build the exact tokenizer request for the managed owner."""
    return {"model": preset.alias, "content": nomic_wire_content(text, query=query),
            "add_special": True, "parse_special": True, "with_pieces": False}


def nomic_token_count(response: Any) -> int:
    """Read native b13584 token ids, retaining genuine counts above 512.

    No endpoint or owner identity is implied by this JSON parser.
    """
    tokens = response.get("tokens") if isinstance(response, dict) else None
    if (not isinstance(tokens, list) or not tokens
            or any(type(token) is not int or not 0 <= token <= 2**31 - 1 for token in tokens)):
        raise ValueError("Invalid Nomic tokenizer response")
    return len(tokens)


def nomic_embedding_payload(
    preset: NomicManagedPreset, texts: list[str], *, query: bool,
    tokenized: list[tuple[dict[str, Any], Any]],
) -> dict[str, Any]:
    """Build one bounded batch from exact, same-input tokenizer observations.

    The caller must collect each observation under the *same* owned launch
    and resource lease and recheck them at the native send boundary. Echoed
    request fields are not proof of that ownership. This pure builder does
    not contact the server and cannot qualify or persist an embedding.
    """
    if (not isinstance(texts, list) or not 1 <= len(texts) <= NOMIC_HTTP_BATCH_SIZE
            or not isinstance(tokenized, list) or len(tokenized) != len(texts)):
        raise ValueError("Invalid Nomic embedding batch")
    inputs = []
    for text, observation in zip(texts, tokenized):
        request = nomic_tokenize_payload(preset, text, query=query)
        if (not isinstance(observation, tuple) or len(observation) != 2
                or not isinstance(observation[0], dict) or observation[0].keys() != request.keys()
                or any(type(observation[0][key]) is not type(value) or observation[0][key] != value
                       for key, value in request.items())):
            raise ValueError("Nomic tokenizer observation belongs to another input")
        if nomic_token_count(observation[1]) > NOMIC_V2_MOE_MAX_SEQ_LENGTH:
            raise ValueError("Nomic input exceeds 512 tokens; do not truncate")
        inputs.append(request["content"])
    return {"model": preset.alias, "input": inputs, "encoding_format": "float",
            "embd_normalize": 2}
