"""Read-only native CPU runtime identity, never an installer or admission grant.

llama.cpp /props describes its serving template, file, context and build. A
kernel-owned listener/child must also name that exact local GGUF. File hashes
come from bytes with stable descriptor/path stat identities, not configured
digests. GPU, split GGUF, adapters and unobservable process settings stay unknown.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
import configparser
from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path
import platform
import stat
import sys
import struct
import threading
from typing import Any, Callable
from urllib.parse import quote, urlsplit
from urllib.request import Request

from .cache import SingleFlightGroup
from .llama_cpp import _cancel_response_on_stop, _loopback_url, _open_interruptible_response, _read_response_body
from . import model_file_identity
from .monotonic_deadline import MonotonicDeadline, current_deadline

_MAX_FILE_BYTES = 64 * 1024**3
_MAX_METADATA_BYTES = 64 * 1024**2
_HASH_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_MEMORY_CACHE: OrderedDict[tuple[Any, ...], _GGUFMemoryMetadata] = OrderedDict()
_MEMORY_FLIGHTS = SingleFlightGroup(default_timeout_seconds=5)
_HASH_FLIGHTS = SingleFlightGroup(default_timeout_seconds=180)
_CACHE_LOCK = threading.Lock()
_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
_ALIASES = {"m": "model", "t": "threads", "tb": "threads-batch", "ngl": "n-gpu-layers",
            "gpu-layers": "n-gpu-layers", "c": "ctx-size", "a": "alias"}
_EXTRA_MODELS = {"lora", "lora-scaled", "lora-init-without-apply", "model-draft", "md", "mmproj", "override-kv"}


class _IdentityDeadline(MonotonicDeadline):
    def __init__(self, deadline: MonotonicDeadline, should_stop: Any):
        super().__init__(deadline=deadline.deadline)
        self.should_stop = should_stop

    def check(self, operation: str = "native identity") -> None:
        if callable(self.should_stop) and self.should_stop():
            raise InterruptedError("native identity cancelled")
        super().check(operation)


def _limit(deadline: Any, should_stop: Any = None) -> _IdentityDeadline:
    parent = current_deadline()
    candidate = (parent or MonotonicDeadline(2)) if deadline is None else (
        deadline if isinstance(deadline, MonotonicDeadline) else MonotonicDeadline(deadline=deadline))
    if parent is not None and parent.deadline < candidate.deadline:
        candidate = parent
    return _IdentityDeadline(candidate, should_stop)


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _stat_key(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _path_descriptor_key(info: os.stat_result) -> tuple[int, ...]:
    # Windows path stat and handle fstat can report different change times for the same file.
    if os.name == "nt":
        birth_time = getattr(info, "st_birthtime_ns", None)
        if sys.version_info >= (3, 12) and type(birth_time) is not int:
            raise ValueError("stable Windows file birth time is unavailable")
        change_time = info.st_ctime_ns if birth_time is None else birth_time
    else:
        change_time = info.st_ctime_ns
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, change_time)


class _AdmittedArtifactRaw(io.FileIO):
    """Keep even buffered prefetch within the admitted file extent."""

    def __init__(self, descriptor: int, extent: int):
        super().__init__(descriptor, "rb", closefd=True)
        self._extent = extent

    def readinto(self, buffer: Any) -> int | None:
        view = memoryview(buffer).cast("B")
        remaining = max(0, self._extent - self.tell())
        if not remaining:
            return 0
        return super().readinto(view[:remaining])


class _GGUFReader:
    def __init__(self, handle: Any, deadline: MonotonicDeadline, *, hash_metadata: bool = True,
                 max_bytes: int = _MAX_METADATA_BYTES):
        self.handle, self.deadline = handle, deadline
        self.digest, self.tokenizer = hashlib.sha256(), hashlib.sha256()
        self.hash_metadata = hash_metadata
        self.max_bytes = min(_MAX_METADATA_BYTES, max_bytes)
        self.position = 0
        self.capture_tokenizer = False

    def read(self, size: int, *, keep: bool = True) -> bytes:
        if size < 0 or self.position + size > self.max_bytes:
            raise ValueError("GGUF metadata exceeds the bounded reader")
        chunks = []
        while size:
            self.deadline.check("native model identity")
            chunk = self.handle.read(min(size, 1024 * 1024))
            if not chunk:
                raise ValueError("incomplete GGUF metadata")
            if self.hash_metadata:
                self.digest.update(chunk)
            if self.capture_tokenizer:
                self.tokenizer.update(chunk)
            if keep:
                chunks.append(chunk)
            self.position += len(chunk)
            size -= len(chunk)
        return b"".join(chunks)

    def integer(self, size: int = 4) -> int:
        return int.from_bytes(self.read(size), "little")

    def string(self, *, keep: bool = True, maximum: int = 1024 * 1024) -> str | None:
        length = self.integer(8)
        if length > maximum:
            raise ValueError("GGUF string exceeds its bound")
        raw = self.read(length, keep=keep)
        return raw.decode("utf-8") if keep else None

    def _skip_string_array(self, count: int) -> None:
        """Hash GGUF string entries in blocks without retaining the vocabulary."""
        buffer = b""
        cursor = 0

        def ensure(size: int) -> None:
            nonlocal buffer
            while len(buffer) - cursor < size:
                self.deadline.check("native model identity")
                remaining = self.max_bytes - self.position - len(buffer)
                if remaining <= 0:
                    raise ValueError("GGUF metadata exceeds the bounded reader")
                chunk = self.handle.read(min(64 * 1024, remaining))
                if not chunk:
                    raise ValueError("incomplete GGUF metadata")
                buffer += chunk

        def commit() -> None:
            nonlocal buffer, cursor
            if self.hash_metadata:
                self.digest.update(buffer[:cursor])
            if self.capture_tokenizer:
                self.tokenizer.update(buffer[:cursor])
            self.position += cursor
            buffer, cursor = buffer[cursor:], 0

        for index in range(count):
            if index % 1024 == 0:
                self.deadline.check("native model identity")
            ensure(8)
            length = struct.unpack_from("<Q", buffer, cursor)[0]
            cursor += 8
            if length > 1024 * 1024:
                raise ValueError("GGUF string exceeds its bound")
            ensure(length)
            cursor += length
            if cursor >= 64 * 1024:
                commit()
        commit()
        # The block read may include the following metadata key or tensor table.
        if buffer:
            self.handle.seek(-len(buffer), 1)

    def value(self, kind: int, *, keep: bool = False, depth: int = 0) -> Any:
        if kind in _SCALARS:
            code = _SCALARS[kind]
            raw = self.read(struct.calcsize(code))
            value = struct.unpack("<" + code, raw)[0]
            if kind == 7 and raw not in (b"\x00", b"\x01") or type(value) is float and not math.isfinite(value):
                raise ValueError("invalid GGUF scalar")
            return value if keep else None
        if kind == 8:
            return self.string(keep=keep)
        if kind == 9 and depth < 4:
            element, count = self.integer(), self.integer(8)
            if count > 4_000_000:
                raise ValueError("GGUF array exceeds its bound")
            if element == 8:
                self._skip_string_array(count)
            elif element in _SCALARS:
                self.read(struct.calcsize(_SCALARS[element]) * count, keep=False)
            else:
                for _ in range(count):
                    self.value(element, depth=depth + 1)
            return {"elements": count} if keep else None
        raise ValueError("unsupported GGUF metadata type")


def _file_identity(path: Path, deadline: MonotonicDeadline, *, gguf: bool, verified_digest: Callable[[Path, tuple[int, ...]], str | None] | None = None) -> dict[str, Any]:
    """Coalesce hashing of the same observed artifact across callers."""
    deadline.check("native artifact identity")
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("native model/executable must be an absolute regular local file")
    resolved = path.resolve(strict=True)
    observed = model_file_identity.model_file_stat_identity(resolved)

    class WaitBudget:
        def is_set(self) -> bool:
            deadline.check("native artifact identity wait")
            return False

    key = repr((str(resolved), gguf, observed))
    result, _ = _HASH_FLIGHTS.do(key, lambda: _read_file_identity(resolved, deadline, gguf=gguf, verified_digest=verified_digest),
                                 timeout_seconds=deadline.remaining_seconds, cancel_event=WaitBudget())
    if model_file_identity.model_file_stat_identity(resolved) != result["change_identity"]:
        raise ValueError("native artifact changed while hashing")
    deadline.check("native artifact identity")
    return dict(result)


def _read_file_identity(path: Path, deadline: MonotonicDeadline, *, gguf: bool, verified_digest: Callable[[Path, tuple[int, ...]], str | None] | None = None) -> dict[str, Any]:
    deadline.check("native artifact identity")
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("native model/executable must be an absolute regular local file")
    path = path.resolve(strict=True)
    info = path.stat()
    maximum = _MAX_FILE_BYTES if gguf else 512 * 1024**2
    if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= maximum:
        raise ValueError("native artifact size/type is unsupported")
    # Windows st_ctime is creation time. Include the native change identity so
    # restoring mtime after an in-place rewrite cannot reuse an old digest.
    change_identity = model_file_identity.model_file_stat_identity(path)
    trusted_digest = verified_digest(path, change_identity) if gguf and verified_digest else None
    if trusted_digest is not None and (type(trusted_digest) is not str or len(trusted_digest) != 64
                                       or any(c not in "0123456789abcdef" for c in trusted_digest)):
        raise ValueError("invalid verified model digest")
    cache_key = (str(path), gguf, *_stat_key(info), change_identity)
    with _CACHE_LOCK:
        cached = _HASH_CACHE.get(cache_key)
        if cached is not None:
            return dict(cached)
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    # Retain buffered GGUF metadata reads, but never let raw prefetch consume
    # a growing tail beyond the initial file size and one EOF witness byte.
    extent = info.st_size + (1 if trusted_digest is None else 0)
    with io.BufferedReader(_AdmittedArtifactRaw(descriptor, extent)) as handle:
        opened_info = os.fstat(handle.fileno())
        if _path_descriptor_key(opened_info) != _path_descriptor_key(info):
            raise ValueError("native artifact changed before reading")
        details: dict[str, Any] = {}
        digest = hashlib.sha256()
        if gguf:
            reader = _GGUFReader(handle, deadline, max_bytes=info.st_size)
            if reader.read(4) != b"GGUF" or reader.integer() not in (2, 3):
                raise ValueError("only little-endian GGUF v2/v3 is supported")
            tensors, count = reader.integer(8), reader.integer(8)
            if not 1 <= tensors <= 1_000_000 or not 1 <= count <= 8192:
                raise ValueError("invalid GGUF tensor/metadata count")
            metadata, keys = {}, set()
            for _ in range(count):
                key = reader.string(maximum=65535)
                if not key or key in keys:
                    raise ValueError("GGUF metadata keys must be unique")
                keys.add(key)
                kind = reader.integer()
                reader.capture_tokenizer = key.startswith("tokenizer.")
                if reader.capture_tokenizer:
                    reader.tokenizer.update(key.encode() + b"\x00" + struct.pack("<I", kind))
                keep = key in {"general.file_type", "general.architecture", "split.count", "tokenizer.ggml.model", "tokenizer.ggml.tokens"} or key.endswith(".context_length")
                value = reader.value(kind, keep=keep)
                if keep:
                    metadata[key] = value
                reader.capture_tokenizer = False
            architecture = metadata.get("general.architecture")
            context = metadata.get(f"{architecture}.context_length")
            file_type, vocabulary = metadata.get("general.file_type"), metadata.get("tokenizer.ggml.tokens")
            if (type(file_type) is not int or file_type < 0 or type(context) is not int or context < 1
                    or not metadata.get("tokenizer.ggml.model") or not isinstance(vocabulary, dict)
                    or vocabulary.get("elements", 0) < 1 or metadata.get("split.count", 1) != 1):
                raise ValueError("single-file model quantization, tokenizer and context metadata are required")
            details = {"quantization": f"GGUF:{file_type}", "tokenizer_digest": reader.tokenizer.hexdigest(),
                       "model_context_tokens": context}
            digest = reader.digest
        total = handle.tell()
        if not 0 <= total <= info.st_size:
            raise ValueError("native artifact changed while hashing")
        if trusted_digest is None:
            remaining = info.st_size - total
            while remaining:
                deadline.check("native artifact hashing")
                chunk = handle.read(min(1024 * 1024, remaining))
                if not chunk or len(chunk) > remaining:
                    raise ValueError("native artifact changed while hashing")
                total += len(chunk)
                remaining -= len(chunk)
                digest.update(chunk)
            deadline.check("native artifact hashing")
            if handle.read(1):
                raise ValueError("native artifact grew beyond the byte bound")
        else:
            total = info.st_size
            if verified_digest is None or verified_digest(path, change_identity) != trusted_digest:
                raise ValueError("verified model identity changed during metadata read")
        if (total != info.st_size or _stat_key(os.fstat(handle.fileno())) != _stat_key(opened_info)
                or _stat_key(path.stat()) != _stat_key(info)
                or model_file_identity.model_file_stat_identity(path) != change_identity):
            raise ValueError("native artifact changed while hashing")
    change_ns = ((change_identity[-1] - 116444736000000000) * 100
                 if os.name == "nt" else change_identity[-1])
    result = {**details, "digest": trusted_digest or digest.hexdigest(), "size_bytes": info.st_size,
              "modified_ns": max(info.st_mtime_ns, change_ns), "file_identity": _stat_key(info),
              "change_identity": change_identity}
    with _CACHE_LOCK:
        _HASH_CACHE[cache_key] = dict(result)
        while len(_HASH_CACHE) > 64:
            _HASH_CACHE.popitem(last=False)
    return result


@dataclass(frozen=True)
class _GGUFMemoryMetadata:
    size_bytes: int
    model_context: int
    layers: int
    kv_heads: int
    key_dimension: int | float
    value_dimension: int | float
    recurrent_state_bytes: int = 0

    def estimate(self, context_tokens: int, slots: int) -> dict[str, int] | None:
        if context_tokens > self.model_context:
            return None
        allocated_context = context_tokens * slots
        kv_bytes = math.ceil(allocated_context * self.layers * self.kv_heads * 2
                             * (self.key_dimension + self.value_dimension))
        state_bytes = self.recurrent_state_bytes * slots
        result = {"size_bytes": self.size_bytes, "context_tokens": context_tokens,
                  "context_slots": slots, "kv_cache_bytes": kv_bytes,
                  "required_memory_bytes": math.ceil(self.size_bytes * 1.25) + kv_bytes + state_bytes}
        if state_bytes:
            result["recurrent_state_bytes"] = state_bytes
        return result


def _read_gguf_memory_metadata(path: Path, info: os.stat_result,
                               limit: MonotonicDeadline) -> _GGUFMemoryMetadata | None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as handle:
        opened = os.fstat(handle.fileno())
        if _path_descriptor_key(opened) != _path_descriptor_key(info):
            return None
        reader = _GGUFReader(handle, limit, hash_metadata=False)
        if reader.read(4) != b"GGUF" or reader.integer() not in (2, 3):
            return None
        tensors, count = reader.integer(8), reader.integer(8)
        if not 1 <= tensors <= 1_000_000 or not 1 <= count <= 8192:
            return None
        metadata: dict[str, Any] = {}
        keys: set[str] = set()
        needed_suffixes = (
            ".context_length", ".block_count", ".embedding_length",
            ".attention.head_count", ".attention.head_count_kv",
            ".attention.key_length", ".attention.value_length",
            ".attention.key_length_swa", ".attention.value_length_swa",
            ".attention.recurrent_layers", ".full_attention_interval",
            ".ssm.conv_kernel", ".ssm.state_size", ".ssm.group_count", ".ssm.inner_size",
        )
        for _ in range(count):
            key = reader.string(maximum=65535)
            if not key or key in keys:
                return None
            keys.add(key)
            kind = reader.integer()
            keep = key in {"general.architecture", "general.file_type", "split.count"} or key.endswith(needed_suffixes)
            value = reader.value(kind, keep=keep)
            if keep:
                metadata[key] = value
        architecture = metadata.get("general.architecture")
        prefix = f"{architecture}." if isinstance(architecture, str) else ""
        # The bound below covers ordinary attention KV storage only. Hybrid
        # recurrent state and auxiliary indexers need their own memory bounds.
        qwen35 = architecture == "qwen35"
        unbounded_hybrid = any(key.startswith(prefix + feature) for key in keys for feature in (
            "attention.indexer.", "hyper_connection.", "recurrent.",
        ))
        has_ssm = any(key.startswith(prefix + "ssm.") for key in keys)
        if prefix and (unbounded_hybrid or has_ssm and not qwen35):
            return None
        model_context = metadata.get(prefix + "context_length")
        layers = metadata.get(prefix + "block_count")
        width = metadata.get(prefix + "embedding_length")
        heads = metadata.get(prefix + "attention.head_count")
        kv_heads = metadata.get(prefix + "attention.head_count_kv", heads)
        if (not prefix or type(metadata.get("general.file_type")) is not int
                or type(model_context) is not int or model_context < 1
                or type(layers) is not int or layers <= 0 or type(width) is not int or width <= 0
                or type(heads) is not int or heads <= 0 or type(kv_heads) is not int or kv_heads <= 0
                or kv_heads > heads or metadata.get("split.count", 1) != 1):
            return None
        if (_path_descriptor_key(os.fstat(handle.fileno())) != _path_descriptor_key(info)
                or _path_descriptor_key(path.stat()) != _path_descriptor_key(info)):
            return None
    # Gemma 4 and other wide/sliding-window K/V layouts require the largest
    # head dimension at each position/layer, even if the actual cache is smaller.
    default_head_dim = width / heads
    key_dims, value_dims = [default_head_dim], [default_head_dim]
    for suffix, dims in (("attention.key_length", key_dims), ("attention.key_length_swa", key_dims),
                         ("attention.value_length", value_dims), ("attention.value_length_swa", value_dims)):
        if prefix + suffix in metadata:
            dim = metadata[prefix + suffix]
            if type(dim) is not int or dim <= 0:
                return None
            dims.append(dim)
    recurrent_state_bytes = 0
    kv_layers = layers
    if qwen35:
        interval = metadata.get(prefix + "full_attention_interval")
        recurrent_layers = metadata.get(prefix + "attention.recurrent_layers")
        conv = metadata.get(prefix + "ssm.conv_kernel")
        state = metadata.get(prefix + "ssm.state_size")
        groups = metadata.get(prefix + "ssm.group_count")
        inner = metadata.get(prefix + "ssm.inner_size")
        if (type(interval) is not int or interval <= 0 or type(recurrent_layers) is not dict
                or recurrent_layers.get("elements") != layers or any(type(value) is not int or value <= 0
                for value in (conv, state, groups, inner))):
            return None
        # Qwen35 marks every interval-th layer as full attention. Bound every
        # other layer as a recurrent state, using FP32 and the larger of the
        # convolution and gated-delta state footprints. This is intentionally
        # an upper bound; it does not depend on host-specific compiled caches.
        kv_layers = (layers + interval - 1) // interval
        recurrent_count = layers - kv_layers
        recurrent_state_bytes = recurrent_count * 4 * (
            inner * state + 3 * (inner + 2 * groups * state + conv * inner)
        )
    return _GGUFMemoryMetadata(info.st_size, model_context, kv_layers, kv_heads,
                               max(key_dims), max(value_dims), recurrent_state_bytes)


def inspect_gguf_cpu_memory(
    path: Path, context_tokens: int, *, slots: int = 1, deadline: float | None = None,
) -> dict[str, int] | None:
    """Estimate RAM from bounded GGUF metadata, once per physical file identity.

    Context/slot changes only recompute the conservative FP16 KV bound. They
    do not reread or hash tokenizer metadata, load weights, or execute a model.
    """
    if (type(context_tokens) is not int or not 1 <= context_tokens <= 131072
            or type(slots) is not int or not 1 <= slots <= 64):
        return None
    try:
        limit = None if deadline is None else MonotonicDeadline(deadline=deadline)
        if limit is not None:
            limit.check("native model memory metadata")
        if not path.is_absolute() or path.is_symlink():
            return None
        path = path.resolve(strict=True)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= _MAX_FILE_BYTES:
            return None
        try:
            identity = model_file_identity.model_file_stat_identity(path)
        except model_file_identity.ModelFileChangeTimeUnavailable:
            identity = None
        if identity is not None and identity[:5] != _stat_key(info):
            return None

        # If reliable change-time metadata is unavailable, inspect the header
        # without caching rather than reuse an unverifiable stale estimate.
        if identity is None:
            limit = limit or MonotonicDeadline(5.0)
            metadata = _read_gguf_memory_metadata(path, info, limit)
        else:
            cache_key = (str(path), *identity)

            def cached_metadata() -> _GGUFMemoryMetadata | None:
                with _CACHE_LOCK:
                    cached = _MEMORY_CACHE.get(cache_key)
                    if cached is not None:
                        _MEMORY_CACHE.move_to_end(cache_key)
                    return cached

            metadata = cached_metadata()
            if metadata is None:
                limit = limit or MonotonicDeadline(5.0)

                def read_metadata() -> _GGUFMemoryMetadata | None:
                    cached = cached_metadata()
                    if cached is not None:
                        return cached
                    result = _read_gguf_memory_metadata(path, info, limit)
                    if result is None or model_file_identity.model_file_stat_identity(path) != identity:
                        return None
                    limit.check("native model memory metadata")
                    with _CACHE_LOCK:
                        _MEMORY_CACHE[cache_key] = result
                        while len(_MEMORY_CACHE) > 64:
                            _MEMORY_CACHE.popitem(last=False)
                    return result

                metadata, coalesced = _MEMORY_FLIGHTS.do(repr(cache_key), read_metadata,
                                                        timeout_seconds=limit.remaining_seconds)
                if coalesced and model_file_identity.model_file_stat_identity(path) != identity:
                    return None
        if limit is not None:
            limit.check("native model memory metadata")
        return metadata.estimate(context_tokens, slots) if metadata is not None else None
    except Exception:
        return None


def _json_get(url: str, deadline: _IdentityDeadline) -> dict[str, Any]:
    deadline.check("native server metadata")
    request = Request(url, headers={"Accept": "application/json"})
    with _open_interruptible_response(request, deadline.deadline, deadline.should_stop) as response, _cancel_response_on_stop(response, deadline.should_stop, deadline.deadline):
        raw = _read_response_body(response, deadline.deadline, deadline.should_stop, max_bytes=2 * 1024 * 1024)
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("native server metadata must be an object")
    # Check nested finite values before any identity can bind them.
    _hash(result)
    return result


def _flags(command: list[str]) -> dict[str, Any]:
    if not command or len(command) > 512 or sum(len(item) for item in command) > 65536:
        raise ValueError("native process command is unavailable or excessive")
    result, index = {}, 1
    while index < len(command):
        token = command[index]
        if not token.startswith("-"):
            raise ValueError("native process command contains ambiguous positional arguments")
        raw, separator, inline = token.lstrip("-").partition("=")
        key = _ALIASES.get(raw, raw)
        value: Any = inline if separator else True
        if not separator and index + 1 < len(command) and (not command[index + 1].startswith("-") or command[index + 1].lstrip("-").isdigit()):
            index += 1
            value = command[index]
        if key in result:
            raise ValueError("ambiguous repeated native process setting")
        result[key] = value
        index += 1
    if _EXTRA_MODELS.intersection(result):
        raise ValueError("native adapter/projector/draft/override identity is unsupported")
    return result


def _process_info(process: Any, deadline: MonotonicDeadline) -> dict[str, Any]:
    deadline.check("native process ownership")
    started, command, executable = process.create_time(), process.cmdline(), Path(process.exe())
    if not process.is_running() or not isinstance(command, list) or any(type(item) is not str for item in command):
        raise ValueError("native serving process identity unavailable")
    if executable.name.lower() not in {"llama-server", "llama-server.exe"}:
        raise ValueError("listener/child is not the observed native server executable")
    return {"process": process, "pid": process.pid, "started": started, "flags": _flags(command),
            "executable": executable, "cwd": Path(process.cwd())}


def _listener(url: str, deadline: MonotonicDeadline) -> dict[str, Any]:
    import psutil
    deadline.check("native listener ownership")
    address = urlsplit(url)
    port = address.port or (443 if address.scheme == "https" else 80)
    hosts = {"127.0.0.1", "::1"} if address.hostname == "localhost" else {address.hostname}
    owners = {connection.pid for connection in psutil.net_connections(kind="tcp")
              if connection.status == "LISTEN" and connection.pid is not None and connection.laddr
              and connection.laddr.port == port and connection.laddr.ip in hosts | {"0.0.0.0", "::"}}
    if len(owners) != 1:
        raise ValueError("native listener has no unique observable owner")
    return _process_info(psutil.Process(next(iter(owners))), deadline)


def _selected(runtime: Any, model: str) -> tuple[Any, dict[str, Any], str, str]:
    router = getattr(runtime, "llama_cpp", None)
    selected = router._entry(model) if router is not None else None
    if not selected:
        raise ValueError("native model has no explicitly configured route")
    entry, url = selected
    if not _loopback_url(url):
        raise ValueError("native route is not a direct loopback endpoint")
    alias = entry.get("served_model", model)
    if type(alias) is not str or not 1 <= len(alias) <= 512:
        raise ValueError("native served model alias is unavailable")
    return router, entry, url, alias


def _managed_model_identity(path: Path, deadline: MonotonicDeadline, managed: Any, model: str,
                            *, launched: bool) -> dict[str, Any]:
    """Reuse a managed asset receipt only for its unchanged physical file."""
    def verified_digest(candidate: Path, identity: tuple[int, ...]) -> str | None:
        proof = getattr(managed, "_verified_preset_models", {}).get(model)
        verify = getattr(managed, "launched_model_digest" if launched else "verified_preset_model_digest", None)
        if (not isinstance(proof, dict) or not callable(verify)
                or not isinstance(proof.get("path"), Path)
                or proof["path"].resolve(strict=True) != candidate or proof.get("stat") != identity):
            return None
        digest = verify(model)
        return digest if digest == proof.get("digest") else None

    return _file_identity(path, deadline, gguf=True, verified_digest=verified_digest)


def _absolute(value: Any, cwd: Path) -> Path:
    if type(value) is not str or not value or len(value) > 4096 or "\0" in value:
        raise ValueError("native model/preset path is unavailable")
    path = Path(value.strip('"'))
    return path if path.is_absolute() else cwd / path


def _cpu_settings(flags: Mapping[str, Any]) -> tuple[int, int]:
    if flags.get("device") != "none" and flags.get("n-gpu-layers") != "0":
        raise ValueError("native CPU placement is not explicitly observable")
    values = []
    for key in ("threads", "threads-batch"):
        value = flags.get(key)
        if type(value) is not str or not value.isdigit() or not 1 <= int(value) <= 256:
            raise ValueError("native CPU threads and batch threads must be explicit and bounded")
        values.append(int(value))
    return values[0], values[1]


def _matches_cpu_payload(payload: Any, threads: int, settings_hash: str | None = None) -> bool:
    if payload is None:
        return True
    options = payload.get("options") if isinstance(payload, Mapping) else None
    return (isinstance(options, Mapping) and type(options.get("num_gpu")) is int and options["num_gpu"] == 0
            and type(options.get("num_thread")) is int and options["num_thread"] == threads
            and (settings_hash is None or options.get("native_backend_settings_hash") == settings_hash))


def observe_llama_cpp_identity(runtime: Any, model: str, *, payload: Any = None, deadline: Any = None,
                               should_stop: Any = None) -> dict[str, Any] | None:
    """Observe a loaded CPU model; unavailable evidence returns no identity."""
    try:
        limit = _limit(deadline, should_stop)
        _router, _entry, url, alias = _selected(runtime, model)
        owner = _listener(url, limit)
        inventory = _json_get(url + "/models", limit).get("data")
        selected = next((row for row in inventory if isinstance(row, dict) and row.get("id") == alias), None) if isinstance(inventory, list) else None
        if not isinstance(selected, dict) or not isinstance(selected.get("status"), dict) or selected["status"].get("value") != "loaded":
            return None
        props = _json_get(url + "/props?model=" + quote(alias, safe=""), limit)
        template, build = props.get("chat_template"), props.get("build_info")
        settings = props.get("default_generation_settings")
        if (type(template) is not str or not template or type(build) is not str or not build
                or not isinstance(settings, dict) or settings.get("speculative") is not False
                or type(settings.get("n_ctx")) is not int or settings["n_ctx"] < 1
                or not isinstance(settings.get("params"), dict) or props.get("is_sleeping") is True
                or settings["params"].get("lora")):
            return None
        slots = props.get("total_slots")
        if type(slots) is not int or not 1 <= slots <= 64:
            return None
        candidates = [owner, *[_process_info(child, limit) for child in owner["process"].children(recursive=True)]]
        matched = []
        for candidate in candidates:
            flags = candidate["flags"]
            if "model" not in flags:
                continue
            if "alias" in flags and alias not in str(flags["alias"]).split(","):
                continue
            path = _absolute(flags["model"], candidate["cwd"])
            actual = _absolute(props.get("model_path"), candidate["cwd"])
            if path.resolve(strict=True) == actual.resolve(strict=True):
                matched.append((candidate, path))
        if len(matched) != 1:
            return None
        serving, path = matched[0]
        threads, batch_threads = _cpu_settings(serving["flags"])
        artifact = _managed_model_identity(path, limit, getattr(_router, "managed_runtime", None), model, launched=True)
        # A file changed after the serving process started cannot prove which
        # bytes an existing mapping loaded; require an observed new load.
        if artifact["modified_ns"] > int(serving["started"] * 1_000_000_000):
            return None
        executable = _file_identity(serving["executable"], limit, gguf=False)
        if executable["modified_ns"] > int(serving["started"] * 1_000_000_000):
            return None
        native_parameters = {key: value for key, value in settings["params"].items() if key not in {"n_predict", "max_tokens", "n_ctx"}}
        process_parameters = {key: value for key, value in serving["flags"].items()
                              if key not in {"model", "alias", "host", "port", "ctx-size", "n-predict"}}
        settings_hash = _hash({"adapter_contract": "llama-cpp-openai-v1", "default_generation_parameters": native_parameters,
                              "process_parameters": process_parameters})
        if not _matches_cpu_payload(payload, max(threads, batch_threads), settings_hash):
            return None
        if payload is not None:
            context = payload.get("options", {}).get("num_ctx")
            if type(context) is not int or not 1 <= context <= min(settings["n_ctx"], artifact["model_context_tokens"]):
                return None
        if (not serving["process"].is_running() or serving["process"].create_time() != serving["started"]
                or _stat_key(path.stat()) != artifact["file_identity"]
                or model_file_identity.model_file_stat_identity(path) != artifact["change_identity"]
                or model_file_identity.model_file_stat_identity(serving["executable"]) != executable["change_identity"]):
            return None
        return {"model": model, "model_digest": artifact["digest"], "provider": "llama.cpp-cpu",
                "quantization": artifact["quantization"], "tokenizer_digest": artifact["tokenizer_digest"],
                "template_digest": hashlib.sha256(template.encode()).hexdigest(),
                "runtime_version": build + ":sha256:" + executable["digest"],
                "device": "cpu:" + platform.machine(), "device_kind": "cpu",
                "cpu_threads": max(threads, batch_threads), "native_threads": threads, "native_batch_threads": batch_threads,
                "provider_settings_hash": settings_hash,
                "max_context_tokens": min(settings["n_ctx"], artifact["model_context_tokens"]),
                "provider_max_context_tokens": settings["n_ctx"], "allocated_context_tokens": settings["n_ctx"] * slots,
                "context_slots": slots,
                "size_bytes": artifact["size_bytes"],
                "endpoint_url": url, "served_model": alias, "model_path": str(path.resolve()),
                "process_id": serving["pid"], "process_started": serving["started"], "identity_source": "native_props_owned_process_and_hashed_gguf"}
    except Exception:
        # psutil access/ownership failures and metadata/version differences are
        # unknown, never configured-name or zero-memory CPU fallbacks.
        return None


def verify_llama_cpp_cpu_load_plan(runtime: Any, model: str, *, payload: Any, deadline: Any = None,
                                   should_stop: Any = None) -> dict[str, Any] | None:
    """Check actual managed CPU preset before a load, without starting anything.

    This is resource intent only. The loaded process and final sampler identity
    must still pass observe_llama_cpp_identity before any generation.
    """
    try:
        limit = _limit(deadline, should_stop)
        router, _entry, url, alias = _selected(runtime, model)
        managed = getattr(router, "managed_runtime", None)
        if managed is None:
            return None
        owner = _listener(url, limit)
        preset = _absolute(owner["flags"].get("models-preset"), owner["cwd"])
        expected_preset = Path(managed.runtime_dir) / "hub.models.ini"
        if preset.resolve(strict=True) != expected_preset.resolve(strict=True) or preset.is_symlink():
            return None
        if not owner["executable"].resolve(strict=True).is_relative_to(Path(managed.runtime_dir).resolve(strict=True)):
            return None
        with Path(managed.pid_path).open("r", encoding="ascii") as handle:
            if handle.read(64).strip() != str(owner["pid"]):
                return None
        with preset.open("rb") as handle:
            raw = handle.read(262145)
        if len(raw) > 262144 or preset.stat().st_mtime > owner["started"]:
            return None
        parsed = configparser.ConfigParser(interpolation=None, strict=True)
        parsed.read_string("[__root__]\n" + raw.decode("utf-8"))
        if alias not in parsed or "*" not in parsed:
            return None
        fields = {**dict(parsed["*"]), **dict(parsed[alias])}
        path = _absolute(fields.get("model"), owner["cwd"])
        model_path = path.resolve(strict=True)
        serving_processes = []
        for candidate in [owner, *[_process_info(child, limit) for child in owner["process"].children(recursive=True)]]:
            flags = candidate["flags"]
            if "model" not in flags or "alias" in flags and alias not in str(flags["alias"]).split(","):
                continue
            if _absolute(flags["model"], candidate["cwd"]).resolve(strict=True) == model_path:
                serving_processes.append(candidate)
        if len(serving_processes) != 1:
            return None
        serving_flags = serving_processes[0]["flags"]
        # MoE placement is part of the actual serving settings. A managed
        # preset alone proves intent; require the child process to expose the
        # same bounded values before treating its load plan as usable.
        for key, maximum in (("n-cpu-moe", 999), ("moe-cache-mib", 262_144),
                             ("batch-size", 131_072), ("ubatch-size", 131_072),
                             ("spec-draft-n-max", 256)):
            expected = fields.get(key)
            if expected is None:
                continue
            actual = serving_flags.get(key)
            if (type(expected) is not str or not expected.isdigit() or int(expected) > maximum
                    or actual != expected):
                return None
        for key, allowed in (
            ("load-mode", {"auto", "none", "mmap", "mlock", "mmap+mlock", "dio"}),
            ("lazy-mode", {"auto", "on", "off"}),
            ("cache-type-k", {"q4_0", "q4_1", "iq4_nl"}),
            ("cache-type-v", {"q4_0", "q4_1", "iq4_nl"}),
            ("spec-type", {
                "none", "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash",
                "draft-dflash2", "draft-dspark",
                "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache",
            }),
        ):
            expected = fields.get(key)
            if expected is not None and (expected not in allowed or serving_flags.get(key) != expected):
                return None
        expected_no_repack = fields.get("no-repack")
        if expected_no_repack is not None and (
            expected_no_repack.lower() != "true" or serving_flags.get("no-repack") is not True
        ):
            return None
        if (_EXTRA_MODELS.intersection(fields) or fields.get("device") != "none"
                or fields.get("n-gpu-layers") != "0" or owner["flags"].get("device") != "none"):
            return None
        threads, batch_threads = _cpu_settings(fields)
        if not _matches_cpu_payload(payload, max(threads, batch_threads)):
            return None
        inventory = _json_get(url + "/models", limit).get("data")
        if not isinstance(inventory, list) or not any(isinstance(row, dict) and row.get("id") == alias for row in inventory):
            return None
        for row in inventory:
            state = row.get("status", {}).get("value") if isinstance(row, dict) and isinstance(row.get("status"), dict) else None
            if state not in {"loaded", "unloaded", "loading"} or row.get("id") != alias and state != "unloaded":
                return None
        if _entry.get("model_dir") is None:
            if not path.resolve(strict=True).is_relative_to(Path(managed.model_dir).resolve(strict=True)):
                return None
        elif (path.is_symlink() or path.name != _entry.get("model_filename")
              or path.resolve(strict=True).parent != managed._route_model_dir(_entry)):
            return None
        artifact = _managed_model_identity(path, limit, managed, model, launched=False)
        executable = _file_identity(owner["executable"], limit, gguf=False)
        if executable["modified_ns"] > int(owner["started"] * 1_000_000_000):
            return None
        props = _json_get(url + "/props?model=" + quote(alias, safe=""), limit)
        settings = props.get("default_generation_settings")
        build = props.get("build_info")
        if (not isinstance(settings, dict) or type(settings.get("params")) is not dict
                or not isinstance(build, str) or not build or settings.get("speculative") is not False):
            return None
        native_parameters = {key: value for key, value in settings["params"].items()
                             if key not in {"n_predict", "max_tokens", "n_ctx"}}
        process_parameters = {key: value for key, value in serving_flags.items()
                              if key not in {"model", "alias", "host", "port", "ctx-size", "n-predict"}}
        provider_settings_hash = _hash({
            "adapter_contract": "llama-cpp-openai-v1",
            "default_generation_parameters": native_parameters,
            "process_parameters": process_parameters,
        })
        runtime_version = build + ":sha256:" + executable["digest"]
        context = fields.get("ctx-size")
        if type(context) is not str or not context.isdigit() or int(context) < 1:
            return None
        slots = fields.get("parallel")
        if type(slots) is not str or not slots.isdigit() or not 1 <= int(slots) <= 64 or int(context) < int(slots):
            return None
        return {"model": model, "model_digest": artifact["digest"], "provider": "llama.cpp-cpu",
                "device_kind": "cpu", "device": "cpu:" + platform.machine(),
                "runtime_version": runtime_version, "provider_settings_hash": provider_settings_hash,
                "cpu_threads": max(threads, batch_threads),
                "max_context_tokens": min(int(context) // int(slots), artifact["model_context_tokens"]),
                "allocated_context_tokens": int(context), "context_slots": int(slots),
                "endpoint_url": url, "served_model": alias, "model_path": str(path.resolve()),
                "identity_source": "owned_managed_cpu_load_plan", "semantic_qualified": False}
    except Exception:
        return None


def managed_cpu_execution_resource(runtime: Any, model: str, payload: dict[str, Any], *,
                                   deadline: Any = None, should_stop: Any = None) -> dict[str, Any] | None:
    """Build admission for an explicitly managed CPU route and this exact payload."""
    from .model_capability_matrix import execution_settings_identity

    options = payload.get("options")
    if (not isinstance(options, dict) or type(options.get("num_gpu")) is not int
            or options["num_gpu"] != 0 or type(options.get("num_ctx")) is not int):
        return None
    # Resolve the current owned preset first. The caller may not know its
    # thread count yet; validate any supplied settings against that plan below.
    plan = verify_llama_cpp_cpu_load_plan(runtime, model, payload=None,
                                          deadline=deadline, should_stop=should_stop)
    estimator = getattr(runtime, "cpu_memory_estimate_for_model", None)
    if not isinstance(plan, dict):
        return None
    estimate = estimator(model, options["num_ctx"], deadline=deadline) if callable(estimator) else None
    required = estimate.get("required_memory_bytes") if isinstance(estimate, dict) else None
    if (type(required) is not int or required <= 0
            or plan.get("provider") != "llama.cpp-cpu" or plan.get("device_kind") != "cpu"
            or plan.get("model") != model or type(plan.get("cpu_threads")) is not int
            or type(plan.get("max_context_tokens")) is not int or options["num_ctx"] > plan["max_context_tokens"]
            or not isinstance(plan.get("provider_settings_hash"), str)):
        return None
    if ("num_thread" in options and (type(options["num_thread"]) is not int
                                      or options["num_thread"] != plan["cpu_threads"])
            or "native_backend_settings_hash" in options
            and options["native_backend_settings_hash"] != plan["provider_settings_hash"]):
        return None
    options["num_thread"] = plan["cpu_threads"]
    options["native_backend_settings_hash"] = plan["provider_settings_hash"]
    return {"route_kind": "managed_native_cpu", "model": model, "provider": plan["provider"],
            "device_kind": "cpu", "model_digest": plan["model_digest"], "device": plan["device"],
            "runtime_version": plan["runtime_version"], "provider_settings_hash": plan["provider_settings_hash"],
            "required_memory_bytes": required, "cpu_threads": plan["cpu_threads"],
            "execution_settings_hash": execution_settings_identity(payload), "payload": payload}
