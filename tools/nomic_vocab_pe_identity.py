"""Bounded static PE inspection. Never loads or executes the supplied bytes.

Checks declared imports and named exports only. The caller must authenticate
files and inspect every dependency separately. Dynamic loads and loader search
resolution cannot be established from these tables.
"""
from __future__ import annotations

from collections.abc import Iterable
import re
import struct

CARRIER_EXPORTS = frozenset({
    "llama_model_default_params", "llama_model_load_from_file", "llama_model_free",
    "llama_model_get_vocab", "llama_model_meta_val_str", "llama_vocab_type",
    "llama_vocab_n_tokens", "llama_vocab_bos", "llama_vocab_eos", "llama_vocab_pad",
    "llama_vocab_get_add_bos", "llama_vocab_get_add_eos", "llama_tokenize", "llama_log_set",
})
# Deny common accelerator libraries even if accidentally included in an allowlist.
_ACCELERATOR = re.compile(
    r"^(?:nvcuda|nvml|nvrtc|nvptx|cudart|cublas|cufft|curand|cusolver|cusparse|"
    r"cudnn|ggml[-_](?:cuda|vulkan|sycl|hip|openvino)|vulkan|sycl|ze_loader|"
    r"openvino|hip|rocblas|amdhip|d3d|dxcore|dxgi)", re.IGNORECASE)
_MAX_FILE = 128 * 1024 * 1024
_MAX_ENTRIES = 65536


def inspect_pe(data: bytes, *, allowed_imports: Iterable[str], required_exports: Iterable[str] = (),
               require_dll: bool = False) -> dict[str, list[str]]:
    """Return import DLL names and required named exports, or raise ValueError.

    allowed_imports is an explicit caller-owned set of permitted basenames.
    Delay imports and forwarded required exports are rejected. No file I/O.
    """
    def need(condition: object, reason: str) -> None:
        if not condition:
            raise ValueError(reason)

    need(type(data) is bytes and 64 <= len(data) <= _MAX_FILE, "invalid PE size")
    allowed = set()
    for name in allowed_imports:
        need(type(name) is str and re.fullmatch(r"[A-Za-z0-9_.-]+\.dll", name, re.I),
             "invalid import allowlist")
        need(not _ACCELERATOR.match(name), "accelerator allowlist")
        allowed.add(name.casefold())
    required = set(required_exports)
    need(all(type(n) is str and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)
             for n in required) and len(required) <= _MAX_ENTRIES, "invalid export requirements")

    def unpack(fmt: str, offset: int) -> tuple[int, ...]:
        size = struct.calcsize(fmt)
        need(0 <= offset <= len(data) - size, "truncated PE")
        return struct.unpack_from(fmt, data, offset)

    def u16(offset: int) -> int:
        return unpack("<H", offset)[0]

    def u32(offset: int) -> int:
        return unpack("<I", offset)[0]

    need(data[:2] == b"MZ", "missing DOS signature")
    pe = u32(0x3c)
    need(pe >= 64 and pe + 24 <= len(data) and data[pe:pe + 4] == b"PE\0\0",
         "missing PE signature")
    need(u16(pe + 4) == 0x8664, "not AMD64")
    if require_dll:
        need(u16(pe + 22) & 0x2002 == 0x2002, "expected executable DLL")
    count, opt_size = u16(pe + 6), u16(pe + 20)
    need(1 <= count <= 96 and opt_size >= 112 + 14 * 8, "invalid PE headers")
    opt = pe + 24
    need(opt + opt_size + count * 40 <= len(data) and u16(opt) == 0x20b,
         "not bounded PE32+")
    n_dirs = u32(opt + 108)
    need(14 <= n_dirs <= 16 and 112 + n_dirs * 8 <= opt_size, "invalid data directories")
    header_size = u32(opt + 60)
    need(opt + opt_size + count * 40 <= header_size <= len(data), "invalid header size")
    sections: list[tuple[int, int, int, int, int]] = []
    for i in range(count):
        p = opt + opt_size + 40 * i
        virtual_size, rva, raw_size, raw = unpack("<IIII", p + 8)
        flags = u32(p + 36)
        span = max(virtual_size, raw_size)
        need(span > 0 and rva >= header_size and rva + span <= 0x100000000,
             "invalid section RVA")
        if raw_size:
            need(raw >= header_size and raw + raw_size <= len(data), "invalid section raw range")
        for srva, sspan, sraw, ssize, _ in sections:
            need(rva + span <= srva or srva + sspan <= rva, "overlapping virtual sections")
            if raw_size and ssize:
                need(raw + raw_size <= sraw or sraw + ssize <= raw, "overlapping raw sections")
        sections.append((rva, span, raw, raw_size, flags))

    def locate(rva: int, size: int) -> int:
        need(rva > 0 and size > 0 and rva + size <= 0x100000000, "invalid RVA")
        if rva < header_size and rva + size <= header_size:
            return rva
        for start, span, raw, raw_size, _ in sections:
            if start <= rva and rva + size <= start + span:
                delta = rva - start
                need(delta + size <= raw_size, "RVA has no file backing")
                return raw + delta
        raise ValueError("unmapped RVA")

    def string(rva: int, limit: int = 256) -> str:
        out = bytearray()
        for i in range(limit):
            c = data[locate(rva + i, 1)]
            if c == 0:
                need(out, "empty PE string")
                return out.decode("ascii")
            need(32 <= c <= 126, "invalid PE string")
            out.append(c)
        raise ValueError("unterminated PE string")

    def directory(index: int) -> tuple[int, int]:
        if index >= n_dirs:
            return 0, 0
        rva, size = unpack("<II", opt + 112 + index * 8)
        need(bool(rva) == bool(size), "incomplete data directory")
        if rva:
            locate(rva, size)
        return rva, size

    need(directory(13) == (0, 0), "delay imports forbidden")
    imports = []
    imp_rva, imp_size = directory(1)
    if imp_rva:
        need(20 <= imp_size <= 20 * (_MAX_ENTRIES + 1), "invalid import directory size")
        terminated = False
        for offset in range(0, imp_size - 19, 20):
            fields = unpack("<IIIII", locate(imp_rva + offset, 20))
            if not any(fields):
                terminated = True
                break
            name = string(fields[3])
            need(re.fullmatch(r"[A-Za-z0-9_.-]+\.dll", name, re.I), "invalid import name")
            name = name.casefold()
            need(not _ACCELERATOR.match(name) and name in allowed, "unexpected import: " + name)
            need(name not in imports, "duplicate import")
            imports.append(name)
        need(terminated, "unterminated import directory")

    found = set()
    exp_rva, exp_size = directory(0)
    if required:
        need(exp_rva and exp_size >= 40, "missing export directory")
        p = locate(exp_rva, 40)
        funcs, names, func_table, name_table, ordinal_table = unpack("<IIIII", p + 20)
        need(0 < funcs <= _MAX_ENTRIES and 0 < names <= _MAX_ENTRIES,
             "invalid export counts")
        ft = locate(func_table, funcs * 4)
        nt = locate(name_table, names * 4)
        ot = locate(ordinal_table, names * 2)
        seen = set()
        for i in range(names):
            # MSVC-mangled exports can exceed the DLL-name bound.
            name = string(u32(nt + 4 * i), 4096)
            ordinal = u16(ot + 2 * i)
            need(ordinal < funcs and name not in seen, "invalid named export")
            seen.add(name)
            if name in required:
                target = u32(ft + ordinal * 4)
                need(target and not exp_rva <= target < exp_rva + exp_size,
                     "missing or forwarded export")
                locate(target, 1)
                need(any(start <= target < start + span and flags & 0x20000000
                         for start, span, _, _, flags in sections), "nonexecutable export")
                found.add(name)
        need(found == required, "missing required exports")
    return {"imports": sorted(imports), "verified_exports": sorted(found)}
