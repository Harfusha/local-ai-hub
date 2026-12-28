import hashlib
import io
import sys

import pytest

from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.windows_model_digest import sha256_stream


@pytest.mark.skipif(sys.platform != "win32", reason="Windows system SHA-256 provider")
@pytest.mark.parametrize("size", [0, 1, 1048575, 1048576, 1048577, 8388611])
def test_native_digest_matches_hashlib(size):
    data = (bytes(range(256)) * (size // 256 + 1))[:size]
    assert sha256_stream(io.BytesIO(data)) == hashlib.sha256(data).hexdigest()


def test_large_asset_digest_changes_on_same_size_edit(tmp_path):
    path = tmp_path / "fixture.bin"
    data = b"a" * (8 * 1024 * 1024)
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert LlamaCppManagedRuntime._sha256(path) == expected
    with path.open("r+b") as output:
        output.write(b"b")
    assert LlamaCppManagedRuntime._sha256(path) != expected

