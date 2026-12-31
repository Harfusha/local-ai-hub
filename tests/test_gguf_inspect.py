from pathlib import Path
import struct

import pytest

from tools.model_training.gguf_inspect import inspect_gguf, verify_gguf_quantization


def write_gguf(path: Path, kind: int, *, nomic: bool = False) -> None:
    def string(value):
        raw = value.encode()
        return struct.pack("<Q", len(raw)) + raw

    widths = {2: 18 * 8, 12: 144, 13: 176, 14: 210, 0: 256 * 4}
    extra = string("nomic-bert-moe.embedding_length") + struct.pack("<II", 4, 768) if nomic else b""
    header = (b"GGUF" + struct.pack("<IQQ", 3, 1, 3 if nomic else 2)
              + string("general.architecture") + struct.pack("<I", 8) + string("nomic-bert-moe" if nomic else "fixture")
              + string("tokenizer.ggml.tokens") + struct.pack("<IIQ", 9, 8, 2) + string("a") + string("b")
              + extra + string("blk.0.attn_q.weight") + struct.pack("<IQQIQ", 2, 256, 1, kind, 0))
    path.write_bytes(header + bytes((-len(header)) % 32) + bytes(widths[kind]))


@pytest.mark.parametrize("kind,target", [(2, "Q4_0"), (12, "Q4_K_M"), (13, "Q5_K_M")])
def test_inspects_real_header_and_tensor_bounds(tmp_path, kind, target):
    path = tmp_path / "model.gguf"
    write_gguf(path, kind)
    report = verify_gguf_quantization(path, target)
    assert report["decoder_types"] == {str(kind): 1}
    assert report["metadata"]["general.architecture"] == "fixture"
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError, match="truncated"):
        inspect_gguf(path)


def test_rejects_mislabeled_and_magic_only(tmp_path):
    path = tmp_path / "model.gguf"
    write_gguf(path, 0)
    with pytest.raises(ValueError, match="tensor types"):
        verify_gguf_quantization(path, "Q4_0")
    path.write_bytes(b"GGUF")
    with pytest.raises(ValueError):
        inspect_gguf(path)
