"""Stat-bound Basalt v0.11 artifact and native execution identity.

Single-file BASALTMF v2 layout follows official tools/model_file.py and
serve/engine/modelfile.py. Multipart v3 requires a future all-parts receipt.
Full weight/executable verification is explicit provisioning/qualification work;
status/dispatch observation only compares previously verified file identities.
"""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import time
from typing import Any, Callable

from .basalt_profiles import (MINICPM_PROFILE, MINICPM_REVISION, MINICPM_PACK_SHA, MINICPM_ENGINE_SHA,
                              MINICPM_META_SHA, MINICPM_TEMPLATE_SHA, MINICPM_RENDERER_SHA,
                              MINICPM_RENDERER_COUNT, MINICPM_QUANTIZATION, mini_native_ready, mini_native_reserve_mib)

_MAX_EXECUTION_PROOF_BYTES = 256 << 10
_HEADER_BYTES = 64 << 10
_ALIGN = 2 << 20
_HEADER = struct.Struct("<8sIIQBB6s32s")
_ENTRY = struct.Struct("<64sQQ32sB15s")
_TOKENIZER = ("tokenizer/vocab.json", "tokenizer/merges.txt", "tokenizer/token_type.json", "tokenizer/tokenizer.json")
_TEMPLATE = "tokenizer/chat_template.jinja"
_MAX_METADATA = 64 << 20
_MAX_TOKENIZER_TOTAL = 96 << 20
_CHUNK = 4 << 20
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_QWEN4_ENCODER_FILES = ("serve/models/qwen4.py", "serve/models/qwen4_encoding.py", "serve/models/qwen.py",
                       "serve/models/__init__.py", "serve/frontend.py", "serve/server.py")


# Official single-file v0.11.0 Inkling 2 Mini MX8 pack (docs/models/inkling2.md).
# The converter preserves mixed expert storage; file_type=40 alone is NOT
# proof that all weights are NVFP4. Reuse the already verified file receipt.
_INKLING_MX8_PACK_SHA = "28ec70723feaa037942a02f55b9d5e898276f3e62a3b1fa083745f932a041b99"
_INKLING_MX8_QUANTIZATION = "Basalt Inkling2:NVFP4-MX8"
_INKLING_MX8_EXPERT_BYTES = 15_670_484_992
_INKLING_MX8_LAYOUT_SHA = "222a6d09bfd0e8a06d55ab63e607d3f37efa81657514940661eba503f59fbb43"
_INKLING_MX8_GEOMETRY = {
    "general.file_type": 40, "general.quantization_version": 2,
    "inkling2.block_count": 24, "inkling2.embedding_length": 2304,
    "inkling2.expert_count": 128, "inkling2.expert_used_count": 8,
    "inkling2.expert_feed_forward_length": 1152, "inkling2.loop.start": 6,
    "inkling2.loop.end": 18, "inkling2.loop.count": 3,
    "inkling2.attention.head_count": 24, "inkling2.attention.head_count_kv": 8,
    "inkling2.attention.key_length": 128, "inkling2.attention.sliding_window": 1024,
}

def _inkling_mx8_layout_identity(meta: Mapping[str, Any], sections: Mapping[str, Any],
                                read_section: Callable[[str, int], tuple[bytes, str]]) -> str:
    """Bind the official converter's actual mixed expert layout and DSpark geometry."""
    kv = meta["gguf_kv"]
    checkpoint = meta.get("checkpoint")
    tensors = meta.get("tensors")
    if (meta.get("arch") != "inkling2" or meta.get("format") != "basalt"
            or type(meta.get("version")) is not int or meta["version"] != 2 or "stq" in meta
            or kv.get("general.architecture") != "inkling2"
            or kv.get("tokenizer.ggml.pre") != "inkling2" or "tokenizer.chat_protocol" in kv
            or any(type(kv.get(key)) is not int or kv[key] != value
                   for key, value in _INKLING_MX8_GEOMETRY.items())
            or not isinstance(checkpoint, Mapping)
            or checkpoint.get("bf16_projections") != "Q8_0 (ggml reference rounding)"
            or not isinstance(checkpoint.get("experts_nvfp4"), str) or not checkpoint["experts_nvfp4"]
            # The original published v0.5.6 converter accidentally omitted
            # this prose annotation for native MXFP8; the exact file and layout
            # hashes above/below remain mandatory. If present, it must agree.
            or ("experts_mxfp8" in checkpoint and checkpoint["experts_mxfp8"] != (
                "layers 20, 21, 22, 23: native MXFP8 (type 46: 4 UE8M0 scales + "
                "128 E4M3 codes per 132-byte block, codes and scales as stored)"))
            or meta.get("dspark") != {"source": "mtp.safetensors", "form": "BF16 and F32 as stored"}
            or "dflash2" in meta or not isinstance(tensors, Mapping)
            or "dspark.markov.w1.weight" not in tensors
            or any(name not in sections for name in ("experts", "experts.layout", "gguf", "vision/mmproj", _TEMPLATE))
            or sections["experts"][1] != _INKLING_MX8_EXPERT_BYTES
            or sections["gguf"][1] <= 0 or sections["vision/mmproj"][1] <= 0):
        raise ValueError("Official Inkling2 MX8 metadata mismatch")
    _, digest = read_section("experts.layout", 4096)
    # The bounded reader recomputes the digest from the section, not the header.
    if digest != _INKLING_MX8_LAYOUT_SHA:
        raise ValueError("Official Inkling2 MX8 expert layout mismatch")
    return digest


def _inkling_mx8_receipt_matches(proof: Mapping[str, Any]) -> bool:
    from .basalt_distribution import WINDOWS_X64_V011
    metadata = proof["metadata"]
    return (proof["pack"]["sha256"] == _INKLING_MX8_PACK_SHA
            and proof["engine"]["sha256"] == WINDOWS_X64_V011["engine_sha256"]
            and proof.get("runtime_version") == WINDOWS_X64_V011["version"]
            and metadata.get("architecture") == "inkling2"
            and "chat_protocol" in metadata and metadata["chat_protocol"] is None
            and metadata.get("quantization") == _INKLING_MX8_QUANTIZATION
            and type(metadata.get("inkling2_loop_count")) is int and metadata["inkling2_loop_count"] == 3
            and metadata.get("inkling2_expert_layout_digest") == _INKLING_MX8_LAYOUT_SHA
            and proof.get("template_source") == "embedded_chat_template_section"
            and proof.get("renderer") == []
            and proof.get("template_digest") == metadata.get("embedded_template_digest"))


@lru_cache(maxsize=256)
def _sha256_json(content: str) -> str:
    # Only canonical metadata enters this cache, never model file contents.
    return hashlib.sha256(content.encode()).hexdigest()


def _hash(value: Any) -> str:
    content = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return _sha256_json(content)


def _stat_key(value: Any) -> dict[str, int]:
    if not stat.S_ISREG(value.st_mode):
        raise ValueError("Basalt identity requires a regular file")
    return {"device": value.st_dev, "inode": value.st_ino, "size_bytes": value.st_size,
            "mtime_ns": value.st_mtime_ns, "creation_or_change_ns": getattr(value, "st_birthtime_ns", value.st_ctime_ns)}


def read_basalt_execution_proof(path: Path) -> dict[str, Any] | None:
    """Read one current bounded UTF-8 receipt, never an unbounded mutable EOF."""
    try:
        before = _stat_key(path.stat())
        size = before["size_bytes"]
        if not 0 <= size <= _MAX_EXECUTION_PROOF_BYTES or before["inode"] <= 0:
            return None
        # Keep the existing symlink-following configured-read policy, but bind
        # the opened regular file to that observed target. Nonblocking open
        # refuses a POSIX FIFO replacement without waiting on a writer.
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0))
        try:
            if _stat_key(os.fstat(descriptor)) != before:
                return None
            raw = bytearray()
            while len(raw) <= size:
                chunk = os.read(descriptor, size + 1 - len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
            if (len(raw) != size or _stat_key(os.fstat(descriptor)) != before
                    or _stat_key(path.stat()) != before):
                return None
        finally:
            os.close(descriptor)
        proof = json.loads(raw.decode("utf-8"))
        return proof if isinstance(proof, dict) and proof.get("schema") == "basalt-execution-proof/1" else None
    except (OSError, ValueError, TypeError, RecursionError):
        return None


def _path_identity(path: Path | str) -> dict[str, Any]:
    from .model_file_identity import model_file_stat_identity

    resolved = Path(path).resolve(strict=True)
    # Windows birth time does not change on an in-place rewrite. Include the
    # native change time so restoring mtime cannot preserve an obsolete proof.
    change_time = model_file_stat_identity(resolved)[-1]
    return {"path": str(resolved), **_stat_key(resolved.stat()), "change_ns": change_time}


def verify_basalt_file(path: Path | str, *, expected_sha256: str | None = None,
                       deadline: float | None = None, should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Explicit streaming hash. Call only at provisioning or qualification, not status."""
    before = _path_identity(path)
    if expected_sha256 is not None and (not isinstance(expected_sha256, str) or not _SHA.fullmatch(expected_sha256)):
        raise ValueError("Invalid expected Basalt file SHA-256")
    digest = hashlib.sha256()
    def check_deadline() -> None:
        if should_stop and should_stop():
            raise InterruptedError("Basalt identity verification cancelled")
        if deadline is not None and time.monotonic() >= deadline:
            raise TimeoutError("Basalt identity verification timeout")

    # Hash only the bytes authorized by the exact initial file observation.
    # Raw reads avoid prefetching data beyond the admitted size if it grows.
    with Path(before["path"]).open("rb", buffering=0) as handle:
        opened = _stat_key(os.fstat(handle.fileno()))
        if any(before[key] != value for key, value in opened.items()):
            raise ValueError("Basalt file changed before hashing")
        remaining = before["size_bytes"]
        while remaining:
            check_deadline()
            chunk = handle.read(min(_CHUNK, remaining))
            if not chunk or len(chunk) > remaining:
                raise ValueError("Basalt file changed during hashing")
            digest.update(chunk)
            remaining -= len(chunk)
        check_deadline()
        if handle.read(1) or _stat_key(os.fstat(handle.fileno())) != opened:
            raise ValueError("Basalt file changed during hashing")
    if _path_identity(path) != before:
        raise ValueError("Basalt file identity changed during hashing")
    actual = digest.hexdigest()
    if expected_sha256 is not None and actual != expected_sha256:
        raise ValueError("Basalt file SHA-256 mismatch")
    return {"schema": "basalt-verified-file/1", "file_identity": before, "sha256": actual,
            "verified_at_ns": time.time_ns()}


def valid_basalt_file_receipt(path: Path | str, receipt: Any) -> bool:
    """Cheap stat-only check of an already locally produced receipt."""
    try:
        return (isinstance(receipt, Mapping) and receipt.get("schema") == "basalt-verified-file/1"
                and isinstance(receipt.get("sha256"), str) and _SHA.fullmatch(receipt["sha256"]) is not None
                and type(receipt.get("verified_at_ns")) is int and receipt["verified_at_ns"] > 0
                and receipt.get("file_identity") == _path_identity(path))
    except (OSError, ValueError, TypeError):
        return False


def read_basalt_pack_metadata(path: Path | str, *, verified_pack_sha256: str | None = None) -> dict[str, Any]:
    """Read bounded real section bytes; optional digest is from prior full verification."""
    import os
    before = _path_identity(path)
    with Path(before["path"]).open("rb") as handle:
        opened = _stat_key(os.fstat(handle.fileno()))
        if any(before[key] != value for key,value in opened.items()):
            raise ValueError("Basalt pack changed before section read")
        head = handle.read(_HEADER_BYTES)
        if len(head) != _HEADER_BYTES:
            raise ValueError("Truncated Basalt header")
        magic, version, count, size, part, extras, _, _ = _HEADER.unpack_from(head)
        if magic != b"BASALTMF" or version != 2 or part != 0 or extras != 0:
            raise ValueError("Only verified single-file Basalt v2 packs supported")
        if size != opened["size_bytes"] or not 1 <= count <= (_HEADER_BYTES-_HEADER.size)//_ENTRY.size:
            raise ValueError("Invalid Basalt pack size or section count")
        sections = {}
        spans = []
        for index in range(count):
            raw, offset, length, digest, section_part, _ = _ENTRY.unpack_from(head, _HEADER.size+index*_ENTRY.size)
            if b"\0" not in raw:
                raise ValueError("Invalid Basalt section name")
            name = raw.split(b"\0", 1)[0].decode("utf-8")
            if (not name or name in sections or section_part != 0 or offset < _ALIGN or offset % _ALIGN
                    or offset > size or length > size-offset):
                raise ValueError("Invalid Basalt section bounds or identity")
            sections[name] = (offset,length,digest)
            if length:
                spans.append((offset,offset+length))
        spans.sort()
        if any(a[1] > b[0] for a,b in zip(spans,spans[1:])):
            raise ValueError("Overlapping Basalt sections")
        def section(name: str, cap: int) -> tuple[bytes,str]:
            offset,length,expected = sections[name]
            if not 0 < length <= cap:
                raise ValueError("Basalt identity section exceeds bounded read")
            handle.seek(offset); data=handle.read(length)
            actual=hashlib.sha256(data).digest()
            if len(data)!=length or actual!=expected:
                raise ValueError("Basalt section SHA-256 mismatch")
            return data,actual.hex()
        if "meta" not in sections or "tokenizer/vocab.json" not in sections:
            raise ValueError("Basalt tokenizer or meta section missing")
        metadata_bytes, meta_sha=section("meta",_MAX_METADATA)
        meta=json.loads(metadata_bytes)
        if not isinstance(meta,dict):
            raise ValueError("Invalid Basalt meta object")
        kv=meta.get("gguf_kv")
        if not isinstance(kv,dict) or not isinstance(kv.get("general.architecture"),str):
            raise ValueError("Missing native architecture")
        tokenizer_names=[name for name in _TOKENIZER if name in sections]
        if sum(sections[name][1] for name in tokenizer_names)>_MAX_TOKENIZER_TOTAL:
            raise ValueError("Basalt tokenizer exceeds bounded read")
        tokenizer={name:section(name,_MAX_TOKENIZER_TOTAL)[1] for name in tokenizer_names}
        template_sha=section(_TEMPLATE,8<<20)[1] if _TEMPLATE in sections else None
        stq=meta.get("stq")
        quantization=None
        if isinstance(stq,dict) and isinstance(stq.get("format"),str) and type(stq.get("avg_bpw")) in (int,float) and math.isfinite(stq["avg_bpw"]):
            quantization=f"Basalt STQ:{stq['format']}:avg_bpw={stq['avg_bpw']}"
        protocol=kv.get("tokenizer.chat_protocol") or (
            kv.get("tokenizer.ggml.pre") if kv.get("tokenizer.ggml.pre") in {"qwen4", "minicpm5"} else None)
        if (kv["general.architecture"] == protocol == "minicpm5" and stq is None
                and meta_sha == MINICPM_META_SHA and template_sha == MINICPM_TEMPLATE_SHA):
            quantization=MINICPM_QUANTIZATION
        extra = {}
        if verified_pack_sha256 == _INKLING_MX8_PACK_SHA:
            if template_sha is None:
                raise ValueError("Official Inkling2 MX8 chat template missing")
            layout_digest = _inkling_mx8_layout_identity(meta, sections, section)
            quantization = _INKLING_MX8_QUANTIZATION
            extra = {"inkling2_loop_count": 3, "inkling2_expert_layout_digest": layout_digest}
        if _stat_key(os.fstat(handle.fileno()))!=opened or _path_identity(path)!=before:
            raise ValueError("Basalt pack changed during section read")
        return {"file_identity":before,"meta_sha256":meta_sha,"architecture":kv["general.architecture"],
                "chat_protocol":protocol,"tokenizer_digest":_hash(tokenizer),"tokenizer_sections":tokenizer,
                "embedded_template_digest":template_sha,"quantization":quantization, **extra}


def _mini_renderer_names(root: Path) -> list[str]:
    # The pinned fork has Python and template/static resources in serve/. Exact
    # membership matters: a new importable file must not bypass renderer identity.
    files: list[Path] = []
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    def observe(path: Path, *, directory: bool = False, regular: bool = False) -> None:
        # lstat observes type and size together. On Windows it does not
        # follow name-surrogate reparse points (including junctions); reject
        # reported reparse attributes/tags as well as ordinary symlinks.
        info = path.lstat()
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & reparse
                or getattr(info, "st_reparse_tag", 0)):
            raise ValueError("MiniCPM fork renderer cannot contain symlinks or junctions")
        if not directory and stat.S_ISREG(info.st_mode):
            if info.st_size > 8 << 20:
                raise ValueError("MiniCPM fork renderer tree mismatch")
            files.append(path)
        elif regular or not stat.S_ISDIR(info.st_mode):
            raise ValueError("MiniCPM fork renderer tree mismatch")

    serve = root / "serve"
    observe(serve, directory=True)
    for path in serve.rglob("*"):
        if "__pycache__" not in path.parts:
            observe(path)
    observe(root / "pyproject.toml", regular=True)
    observe(root / "uv.lock", regular=True)
    if len(files) != MINICPM_RENDERER_COUNT:
        raise ValueError("MiniCPM fork renderer tree mismatch")
    return sorted(p.relative_to(root).as_posix() for p in files)


def _mini_renderer_digest(names: list[str], renderer: list[dict[str, Any]], embedded: str) -> str:
    source_digest = _hash({name: r["sha256"] for name, r in zip(names, renderer, strict=True)})
    if source_digest != MINICPM_RENDERER_SHA or embedded != MINICPM_TEMPLATE_SHA:
        raise ValueError("MiniCPM fork renderer digest mismatch")
    return _hash({"source": source_digest, "embedded": embedded, "profile": MINICPM_PROFILE})


def valid_minicpm_identity_proof(cfg: Any, proof: Any) -> bool:
    """Stat-only prelaunch and dispatch fence specific to the pinned experimental fork."""
    try:
        if (proof.get("schema") != "basalt-execution-proof/1" or proof.get("native_profile") != MINICPM_PROFILE
                or proof.get("runtime_version") != MINICPM_REVISION
                or proof["pack"]["sha256"] != MINICPM_PACK_SHA or proof["engine"]["sha256"] != MINICPM_ENGINE_SHA
                or not valid_basalt_file_receipt(cfg.pack, proof["pack"])
                or not valid_basalt_file_receipt(cfg.executable, proof["engine"])):
            return False
        metadata = proof["metadata"]
        if (metadata["file_identity"] != proof["pack"]["file_identity"]
                or metadata["meta_sha256"] != MINICPM_META_SHA or metadata["architecture"] != "minicpm5"
                or metadata["chat_protocol"] != "minicpm5" or metadata["quantization"] != MINICPM_QUANTIZATION
                or proof["template_source"] != "native_minicpm5_encoder_source_bundle"):
            return False
        root = Path(cfg.executable).resolve().parent.parent
        names = _mini_renderer_names(root)
        renderer = proof["renderer"]
        return (len(renderer) == len(names)
                and all(valid_basalt_file_receipt(root / name,r) for name,r in zip(names,renderer,strict=True))
                and proof["template_digest"] == _mini_renderer_digest(names, renderer, metadata["embedded_template_digest"]))
    except (AttributeError, OSError, TypeError, ValueError, KeyError):
        return False


def prepare_basalt_identity_receipt(pack: Path | str, executable: Path | str, *, runtime_version: str,
                                    pack_receipt: Any = None, engine_receipt: Any = None,
                                    renderer_receipts: Any = None,
                                    expected_pack_sha256: str | None = None, deadline: float | None = None,
                                    should_stop: Callable[[],bool] | None = None,
                                    native_profile: str = "stable") -> dict[str, Any]:
    """Explicit qualification binding actual file digests to real tokenizer/template bytes."""
    if not isinstance(runtime_version,str) or not runtime_version.strip():
        raise ValueError("Known Basalt runtime version required")
    if native_profile == MINICPM_PROFILE:
        if runtime_version != MINICPM_REVISION or expected_pack_sha256 not in (None, MINICPM_PACK_SHA):
            raise ValueError("MiniCPM fork revision or pack mismatch")
        expected_pack_sha256 = MINICPM_PACK_SHA
    elif native_profile != "stable":
        raise ValueError("Unknown Basalt native profile")
    if not valid_basalt_file_receipt(pack,pack_receipt):
        pack_receipt=verify_basalt_file(pack,expected_sha256=expected_pack_sha256,deadline=deadline,should_stop=should_stop)
    elif expected_pack_sha256 is not None and pack_receipt["sha256"]!=expected_pack_sha256:
        raise ValueError("Basalt pack proof does not match expected digest")
    if not valid_basalt_file_receipt(executable,engine_receipt):
        engine_receipt=verify_basalt_file(executable,deadline=deadline,should_stop=should_stop)
    if pack_receipt["sha256"] == _INKLING_MX8_PACK_SHA:
        from .basalt_distribution import WINDOWS_X64_V011
        if (native_profile != "stable" or runtime_version != WINDOWS_X64_V011["version"]
                or engine_receipt["sha256"] != WINDOWS_X64_V011["engine_sha256"]):
            raise ValueError("Official Inkling2 MX8 runtime mismatch")
        metadata=read_basalt_pack_metadata(pack, verified_pack_sha256=pack_receipt["sha256"])
    else:
        metadata=read_basalt_pack_metadata(pack)
    if metadata["file_identity"]!=pack_receipt["file_identity"]:
        raise ValueError("Basalt pack changed between hash and section read")
    renderer=[]
    def renderer_receipt(path: Path, index: int) -> dict[str, Any]:
        prior = (renderer_receipts[index] if isinstance(renderer_receipts, list)
                 and index < len(renderer_receipts) else None)
        if isinstance(prior, dict) and valid_basalt_file_receipt(path, prior):
            return prior
        return verify_basalt_file(path, deadline=deadline, should_stop=should_stop)

    if native_profile == MINICPM_PROFILE:
        if (engine_receipt["sha256"] != MINICPM_ENGINE_SHA or metadata["quantization"] != MINICPM_QUANTIZATION
                or metadata["architecture"] != "minicpm5" or metadata["chat_protocol"] != "minicpm5"):
            raise ValueError("Exact MiniCPM native pack/engine required")
        root = Path(executable).resolve().parent.parent
        names = _mini_renderer_names(root)
        renderer = [renderer_receipt(root / name, index) for index, name in enumerate(names)]
        if _mini_renderer_names(root) != names or not all(valid_basalt_file_receipt(root / name,r) for name,r in zip(names,renderer,strict=True)):
            raise ValueError("MiniCPM fork renderer changed during qualification")
        template_digest = _mini_renderer_digest(names, renderer, metadata["embedded_template_digest"])
        template_source = "native_minicpm5_encoder_source_bundle"
    elif metadata["chat_protocol"]=="qwen4":
        # Qwen4's v0.11 dialect ignores the embedded template; actual Python encoder is the template.
        runtime_root=Path(executable).resolve().parent.parent
        for index, name in enumerate(_QWEN4_ENCODER_FILES):
            path=runtime_root/name
            if path.stat().st_size>8<<20:
                raise ValueError("Basalt encoder source exceeds bounded read")
            renderer.append(renderer_receipt(path, index))
        if not all(valid_basalt_file_receipt(runtime_root / name, receipt)
                   for name, receipt in zip(_QWEN4_ENCODER_FILES, renderer, strict=True)):
            raise ValueError("Basalt encoder changed during qualification")
        template_digest=_hash({name:receipt["sha256"] for name,receipt in zip(_QWEN4_ENCODER_FILES,renderer,strict=True)})
        template_source="native_qwen4_encoder_source_bundle"
    elif (metadata["embedded_template_digest"] and metadata["architecture"] not in {"deepseek41", "mistral5", "ernie55"}
          and metadata["architecture"] in {"gemma4", "glm5next", "glm5-next", "hy4flash", "hy_v4_flash", "museglimmer", "inkling2", "qwen35", "qwen35moe"}):
        template_digest=metadata["embedded_template_digest"]
        template_source="embedded_chat_template_section"
    else:
        raise ValueError("Basalt effective chat template source unverified")
    if not valid_basalt_file_receipt(pack,pack_receipt) or not valid_basalt_file_receipt(executable,engine_receipt):
        raise ValueError("Basalt artifact changed during qualification")
    return {"schema":"basalt-execution-proof/1","pack":pack_receipt,"engine":engine_receipt,
            "metadata":metadata,"renderer":renderer,"template_digest":template_digest,
            "template_source":template_source,"runtime_version":runtime_version,
            **({"native_profile": native_profile} if native_profile != "stable" else {})}


def valid_basalt_artifact_proof(cfg: Any, proof: Any) -> bool:
    """Validate file and renderer receipts without reopening model contents."""
    try:
        if not isinstance(proof, Mapping) or proof.get("schema") != "basalt-execution-proof/1":
            return False
        if getattr(cfg, "native_profile", "stable") == MINICPM_PROFILE:
            return valid_minicpm_identity_proof(cfg, proof)
        if proof.get("native_profile", "stable") != "stable":
            return False
        if not valid_basalt_file_receipt(cfg.pack, proof.get("pack")) or not valid_basalt_file_receipt(cfg.executable, proof.get("engine")):
            return False
        metadata = proof["metadata"]
        if (metadata["file_identity"] != proof["pack"]["file_identity"] or not metadata.get("quantization")
                or not all(isinstance(d, str) and _SHA.fullmatch(d) for d in
                           (metadata["tokenizer_digest"], proof["template_digest"]))):
            return False
        if (proof["pack"]["sha256"] == _INKLING_MX8_PACK_SHA
                or metadata.get("quantization") == _INKLING_MX8_QUANTIZATION
                or "inkling2_loop_count" in metadata
                or "inkling2_expert_layout_digest" in metadata):
            return _inkling_mx8_receipt_matches(proof)
        if proof.get("template_source") == "native_qwen4_encoder_source_bundle":
            renderer = proof["renderer"]
            root = Path(cfg.executable).resolve().parent.parent
            if len(renderer) != len(_QWEN4_ENCODER_FILES):
                return False
            if not all(valid_basalt_file_receipt(root / name, receipt)
                       for name, receipt in zip(_QWEN4_ENCODER_FILES, renderer, strict=True)):
                return False
            return bool(proof["template_digest"] == _hash({name: receipt["sha256"] for name, receipt in
                                                          zip(_QWEN4_ENCODER_FILES, renderer, strict=True)}))
        return (proof.get("template_source") == "embedded_chat_template_section"
                and proof["template_digest"] == metadata.get("embedded_template_digest"))
    except (AttributeError, KeyError, TypeError, ValueError, OSError):
        return False


def observe_basalt_identity(route: Any, ready: Any, proof: Any) -> dict[str, Any] | None:
    """Bind exact native readiness to prior local artifact proof; stat-only hot path."""
    try:
        if ready is None or not valid_basalt_artifact_proof(route.native, proof):
            return None
        cfg=route.native
        metadata=proof["metadata"]
        native_profile = getattr(cfg, "native_profile", "stable")
        health, model, plan=ready.health,ready.model,ready.plan
        cards=plan["cards"];memory=plan["memory"]
        if (ready.alias!=cfg.alias or ready.architecture!=metadata["architecture"] or ready.context!=cfg.context
                or ready.gpu_index!=cfg.gpu_index or health.get("loaded") is not True or health.get("model")!=cfg.alias
                or model.get("id")!=cfg.alias or model.get("owned_by")!="basalt" or model.get("context_length")!=cfg.context
                or model.get("status",{}).get("value")!="loaded" or memory.get("context")!=cfg.context or memory.get("kv")!=cfg.kv
                or plan.get("spec")!=cfg.spec or plan.get("arch")!=ready.architecture or plan.get("model")!=ready.native_model
                or model.get("basalt",{}).get("gpu_ids")!=[0] or model.get("basalt",{}).get("kv")!=cfg.kv
                or len(cards)!=1 or cards[0].get("smi")!=cfg.gpu_index or not cards[0].get("name")):
            return None
        settings={"context":cfg.context,"kv":cfg.kv,"spec":cfg.spec,"gpu_index":cfg.gpu_index,
                  "resident_budget_gib":cfg.resident_budget_gib,"ram_cap_bytes":cfg.ram_cap_bytes,
                  "vram_cap_bytes":cfg.vram_cap_bytes,"physical_ram_reserve_mib":cfg.physical_ram_reserve_mib,
                  "commit_reserve_mib":cfg.commit_reserve_mib,
                  "ram_reserve_mib":cfg.ram_reserve_mib if cfg.native_profile == MINICPM_PROFILE else cfg.physical_ram_reserve_mib,
                  "vram_reserve_mib":cfg.vram_reserve_mib,"vision":cfg.vision}
        if cfg.prefill_chunk_tokens is not None:
            if getattr(ready, "prefill_chunk_tokens", None) != cfg.prefill_chunk_tokens: return None
            settings["prefill_chunk_tokens"] = cfg.prefill_chunk_tokens
        if native_profile == MINICPM_PROFILE:
            if not mini_native_ready(health, model): return None
            settings.update(native_profile=native_profile, placement_mode="automatic", suffix_draft=0,
                            native_vram_reserve_mib=mini_native_reserve_mib(cfg.context), thinking_mode="boolean")
        return {"model":route.logical_model,"model_digest":proof["pack"]["sha256"],"provider":"basalt-cuda",
                "quantization":metadata["quantization"],"tokenizer_digest":metadata["tokenizer_digest"],
                "template_digest":proof["template_digest"],"template_source":proof["template_source"],
                "runtime_version":f"basalt:{proof['runtime_version']}:sha256:{proof['engine']['sha256']}",
                "provider_settings_hash":_hash(settings),"provider_settings":settings,
                "device":f"cuda:{cfg.gpu_index}:{cards[0]['name']}","device_kind":"gpu",
                "max_context_tokens":cfg.context,"provider_max_context_tokens":cfg.context,
                "size_bytes":proof["pack"]["file_identity"]["size_bytes"],"served_model":cfg.alias,
                "native_model":ready.native_model,"identity_source":"basalt_native_ready_stat_bound_artifact_proof",
                "identity_verified":True,"physical_qualification":False}
    except (AttributeError,KeyError,ValueError,TypeError,OSError,IndexError):
        return None
