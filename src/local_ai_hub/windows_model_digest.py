"""Stream large model files through the Windows SHA-256 provider."""
from __future__ import annotations

import ctypes
from typing import Iterator, Protocol


class _StatusFunction(Protocol):
    argtypes: tuple[type[object], ...]
    restype: type[ctypes.c_int32]

    def __call__(self, *args: object) -> int: ...


class _HashSource(Protocol):
    def readinto(self, buffer: ctypes.Array[ctypes.c_char] | memoryview, /) -> int | None: ...
    def read(self, size: int, /) -> bytes | None: ...


def _hash_blocks(
    source: _HashSource, block: ctypes.Array[ctypes.c_char], expected_size: int | None,
) -> Iterator[int]:
    """Yield the existing buffer's admitted bytes, with a single EOF witness."""
    if expected_size is not None and (type(expected_size) is not int or expected_size < 0):
        raise ValueError("Invalid model artifact size")
    remaining = expected_size
    while remaining is None or remaining > 0:
        requested = len(block) if remaining is None else min(len(block), remaining)
        buffer = block if requested == len(block) else memoryview(block).cast("B")[:requested]
        count = source.readinto(buffer)
        if count == 0:
            if remaining is None:
                break
            raise OSError("Incomplete model file read")
        if type(count) is not int or not 0 < count <= requested:
            raise OSError("Incomplete model file read")
        if remaining is not None:
            remaining -= count
        yield count
    if remaining is not None and source.read(1):
        raise OSError("Model file grew while hashing")


def sha256_stream(source: _HashSource, *, expected_size: int | None = None) -> str:
    # Use the system DLL only. Handles are pointer-sized on 64-bit Windows.
    dll = ctypes.WinDLL("bcrypt.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    handle = ctypes.c_void_p
    out_handle = ctypes.POINTER(handle)
    size = ctypes.c_uint32

    def bind(name: str, *args: type[object]) -> _StatusFunction:
        function: _StatusFunction = getattr(dll, name)
        function.argtypes = args
        function.restype = ctypes.c_int32
        return function

    def check(status: int) -> None:
        if status != 0:
            raise OSError(f"SHA-256 provider failed with NTSTATUS 0x{status & 0xffffffff:08x}")

    open_provider = bind("BCryptOpenAlgorithmProvider", out_handle, ctypes.c_wchar_p, ctypes.c_wchar_p, size)
    create = bind("BCryptCreateHash", handle, out_handle, handle, size, handle, size, size)
    update = bind("BCryptHashData", handle, handle, size, size)
    finish = bind("BCryptFinishHash", handle, handle, size, size)
    destroy = bind("BCryptDestroyHash", handle)
    close = bind("BCryptCloseAlgorithmProvider", handle, size)
    provider, digest = handle(), handle()
    check(open_provider(ctypes.byref(provider), "SHA256", None, 0))
    try:
        check(create(provider, ctypes.byref(digest), None, 0, None, 0, 0))
        try:
            block = ctypes.create_string_buffer(1024 * 1024)
            for count in _hash_blocks(source, block, expected_size):
                check(update(digest, block, count, 0))
            result = ctypes.create_string_buffer(32)
            check(finish(digest, result, len(result), 0))
            return result.raw.hex()
        finally:
            check(destroy(digest))
    finally:
        check(close(provider, 0))

