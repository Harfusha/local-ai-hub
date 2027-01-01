import struct

import pytest

from tools.nomic_vocab_pe_identity import CARRIER_EXPORTS, inspect_pe


def image():
    b = bytearray(4096)

    def put(fmt, off, *values):
        struct.pack_into(fmt, b, off, *values)

    b[:2] = b"MZ"
    put("<I", 0x3c, 0x80)
    b[0x80:0x84] = b"PE\0\0"
    put("<HH", 0x84, 0x8664, 1)
    put("<H", 0x94, 240)
    opt = 0x98
    put("<H", opt, 0x20b)
    put("<I", opt + 60, 512)
    put("<I", opt + 108, 16)
    put("<II", opt + 112, 0x1100, 0x100)
    put("<II", opt + 120, 0x1400, 40)
    sec = opt + 240
    put("<IIII", sec + 8, 3584, 0x1000, 3584, 512)
    put("<I", sec + 36, 0x60000020)
    # RVA 0x1000 maps to file offset 512.
    names = sorted(CARRIER_EXPORTS)
    put("<IIIII", 0x300 + 20, len(names), len(names), 0x1200, 0x1240, 0x1280)
    pos = 0x700
    for i, name in enumerate(names):
        raw = name.encode() + b"\0"
        put("<I", 0x400 + 4*i, 0x1000)
        put("<I", 0x440 + 4*i, pos - 512 + 0x1000)
        put("<H", 0x480 + 2*i, i)
        b[pos:pos + len(raw)] = raw
        pos += len(raw)
    put("<IIIII", 0x600, 0x1500, 0, 0, 0x1480, 0x1500)
    b[0x680:0x68d] = b"kernel32.dll\0"
    return b


def check(b, allowed=("kernel32.dll",)):
    return inspect_pe(bytes(b), allowed_imports=allowed, required_exports=CARRIER_EXPORTS)


def test_valid_named_exports_and_import():
    result = check(image())
    assert result["imports"] == ["kernel32.dll"]
    assert set(result["verified_exports"]) == CARRIER_EXPORTS


@pytest.mark.parametrize("offset,fmt,value", [
    (0x84, "<H", 0x14c),             # x86
    (0x98, "<H", 0x10b),             # PE32
    (0x98 + 112 + 13*8, "<II", (0x1500, 32)),  # delay import
    (0x300 + 20, "<II", (65537, 65537)),
    (0x400, "<I", 0x1100),           # forwarded export
    (0x480, "<H", 65535),            # bad ordinal
    (0x600 + 12, "<I", 0xfffffff0),   # bad DLL name RVA
    (0x98 + 240 + 36, "<I", 0x40000040),  # non-executable target
])
def test_rejects_malformed_or_unsafe(offset, fmt, value):
    b = image()
    struct.pack_into(fmt, b, offset, *(value if isinstance(value, tuple) else (value,)))
    with pytest.raises(ValueError):
        check(b)


def test_rejects_unknown_and_accelerator_imports():
    b = image()
    b[0x680:0x690] = b"cudart64_13.dll\0"
    with pytest.raises(ValueError):
        check(b)
    with pytest.raises(ValueError, match="accelerator"):
        check(b, ("cudart64_13.dll",))
    with pytest.raises(ValueError):
        check(image(), ())


def test_rejects_truncated_and_missing_exports():
    with pytest.raises(ValueError):
        check(image()[:100])
    b = image()
    struct.pack_into("<II", b, 0x98 + 112, 0, 0)
    with pytest.raises(ValueError, match="missing export"):
        check(b)


def test_long_msvc_export_names_do_not_hide_required_exports():
    b = image()
    long_name = b"?" + b"x" * 400 + b"\0"
    b[0x900:0x900 + len(long_name)] = long_name
    struct.pack_into("<I", b, 0x440, 0x1000 + 0x900 - 512)
    required = {sorted(CARRIER_EXPORTS)[1]}
    result = inspect_pe(bytes(b), allowed_imports=("kernel32.dll",), required_exports=required)
    assert set(result["verified_exports"]) == required


def test_rejects_unterminated_import_directory():
    b = image()
    struct.pack_into("<II", b, 0x98 + 120, 0x1400, 20)
    with pytest.raises(ValueError, match="unterminated"):
        check(b)
