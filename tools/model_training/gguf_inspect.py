"""Bounded, weight-free inspection of little-endian GGUF v3 tensor types."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import struct

# GGML block size and serialized bytes per block, from ggml.h / ggml-quants.h.
_TYPES = {0: (1, 4), 1: (1, 2), 2: (32, 18), 3: (32, 20), 6: (32, 22),
          7: (32, 24), 8: (32, 34), 10: (256, 84), 11: (256, 110),
          12: (256, 144), 13: (256, 176), 14: (256, 210), 30: (1, 2)}
_SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?",
            10: "Q", 11: "q", 12: "d"}
_DECODER = re.compile(r"blk\.\d+\.(?:attn_(?:q|k|v|qkv|output)|ffn_(?:gate|up|down)(?:_exps)?)\.weight\Z")


def inspect_gguf(path: Path) -> dict:
    size = path.stat().st_size
    with path.open("rb") as stream:
        limit = min(size, 512 * 1024 * 1024)

        def read(n: int) -> bytes:
            if n < 0 or stream.tell() + n > limit:
                raise ValueError("GGUF header exceeds bounds")
            data = stream.read(n)
            if len(data) != n:
                raise ValueError("truncated GGUF header")
            return data

        def unpack(fmt: str):
            return struct.unpack("<" + fmt, read(struct.calcsize("<" + fmt)))[0]

        def string(*, retain: bool = True) -> str | None:
            length = unpack("Q")
            if length > 16 * 1024 * 1024:
                raise ValueError("GGUF string exceeds bounds")
            data = read(length)
            if not retain:
                return None
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("invalid GGUF string") from exc

        def value(kind: int, *, retain: bool = False):
            if kind in _SCALARS:
                return unpack(_SCALARS[kind])
            if kind == 8:
                return string(retain=retain)
            if kind != 9:
                raise ValueError("unknown GGUF metadata type")
            element, count = unpack("I"), unpack("Q")
            if count > 4_000_000 or element == 9:
                raise ValueError("invalid GGUF array")
            if element in _SCALARS:
                read(count * struct.calcsize("<" + _SCALARS[element]))
            elif element == 8:
                for _ in range(count):
                    string(retain=False)
            else:
                raise ValueError("unknown GGUF array type")
            return None

        if read(4) != b"GGUF" or unpack("I") != 3:
            raise ValueError("expected little-endian GGUF v3")
        tensor_count, kv_count = unpack("Q"), unpack("Q")
        if not 1 <= tensor_count <= 200_000 or kv_count > 100_000:
            raise ValueError("invalid GGUF entry counts")
        metadata, keys = {}, set()
        wanted = {"general.architecture", "general.alignment", "general.file_type", "split.count",
                  "nomic-bert-moe.embedding_length"}
        for _ in range(kv_count):
            key = string()
            if not key or "\0" in key or key in keys:
                raise ValueError("invalid or duplicate GGUF metadata key")
            keys.add(key)
            kind = unpack("I")
            result = value(kind, retain=key in wanted)
            if key in wanted:
                metadata[key] = result
        alignment = metadata.get("general.alignment", 32)
        if type(metadata.get("general.architecture")) is not str or not metadata["general.architecture"].strip():
            raise ValueError("GGUF architecture is missing")
        if type(alignment) is not int or alignment < 1 or alignment > 4096 or alignment & (alignment - 1):
            raise ValueError("invalid GGUF alignment")
        if metadata.get("split.count", 1) != 1:
            raise ValueError("split GGUF requires a separate multi-file verifier")
        tensors, names = [], set()
        for _ in range(tensor_count):
            name, dimensions = string(), unpack("I")
            if not name or "\0" in name or name in names or not 1 <= dimensions <= 4:
                raise ValueError("invalid GGUF tensor name or dimensions")
            names.add(name)
            shape = [unpack("Q") for _ in range(dimensions)]
            kind, offset = unpack("I"), unpack("Q")
            if kind not in _TYPES or not all(0 < dim <= 2**40 for dim in shape):
                raise ValueError("unsupported GGUF tensor type or shape")
            block, width = _TYPES[kind]
            if shape[0] % block or offset % alignment:
                raise ValueError("invalid GGUF tensor block or offset alignment")
            tensors.append((name, kind, offset, math.prod(shape) // block * width))
        data_start = (stream.tell() + alignment - 1) // alignment * alignment
        end = 0
        for _, _, offset, length in sorted(tensors, key=lambda row: row[2]):
            if offset < end or data_start + offset + length > size:
                raise ValueError("overlapping or truncated GGUF tensor data")
            end = offset + length
    return {"metadata": metadata, "tensor_count": tensor_count,
            "tensor_types": dict(sorted(Counter(str(row[1]) for row in tensors).items())),
            "decoder_types": dict(sorted(Counter(str(kind) for name, kind, _, _ in tensors if _DECODER.fullmatch(name)).items()))}


def verify_gguf_quantization(path: Path, target: str) -> dict:
    report = inspect_gguf(path)
    allowed, required = {"Q4_0": ({"2"}, "2"), "Q4_K_M": ({"12", "14"}, "12"),
                         "Q5_K_M": ({"13", "14"}, "13")}[target]
    actual = set(report["decoder_types"])
    if not actual or not actual <= allowed or required not in actual:
        raise ValueError(f"GGUF decoder tensor types do not match {target}: {sorted(actual)}")
    return {"target": target, "scope": "named-decoder-projections", **report}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--target", choices=("Q4_0", "Q4_K_M", "Q5_K_M"), required=True)
    args = parser.parse_args()
    print(json.dumps(verify_gguf_quantization(args.path, args.target), sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
