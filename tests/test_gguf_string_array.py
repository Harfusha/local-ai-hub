import io
import struct

import pytest

from local_ai_hub.backend_execution_identity import _GGUFReader
from local_ai_hub.monotonic_deadline import MonotonicDeadline


@pytest.mark.parametrize("strings", [[], [b""], [b"x" * 70000, b"abc"],
                                      [str(i).encode() for i in range(12000)]])
@pytest.mark.parametrize("capture", [False, True])
def test_block_string_array_matches_scalar_reader(strings, capture):
    encoded = struct.pack("<IQ", 8, len(strings)) + b"".join(
        struct.pack("<Q", len(value)) + value for value in strings)
    suffix = b"next metadata"
    fast = _GGUFReader(io.BytesIO(encoded + suffix), MonotonicDeadline.from_timeout(10))
    slow = _GGUFReader(io.BytesIO(encoded + suffix), MonotonicDeadline.from_timeout(10))
    fast.capture_tokenizer = slow.capture_tokenizer = capture
    assert fast.value(9, keep=True) == {"elements": len(strings)}
    assert slow.integer() == 8 and slow.integer(8) == len(strings)
    for _ in strings:
        slow.value(8)
    assert fast.position == slow.position == len(encoded)
    assert fast.digest.digest() == slow.digest.digest()
    assert fast.tokenizer.digest() == slow.tokenizer.digest()
    assert fast.read(len(suffix)) == slow.read(len(suffix)) == suffix


@pytest.mark.parametrize("data", [
    struct.pack("<IQ", 8, 1) + struct.pack("<Q", 1024 * 1024 + 1),
    struct.pack("<IQ", 8, 1) + struct.pack("<Q", 5) + b"ab",
])
def test_block_string_array_rejects_invalid_data(data):
    reader = _GGUFReader(io.BytesIO(data), MonotonicDeadline.from_timeout(10))
    with pytest.raises(ValueError):
        reader.value(9)
