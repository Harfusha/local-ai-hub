import struct

import pytest

from tests.test_nomic_vocab_pe_identity import image
from tools.nomic_vocab_runtime_identity import verify_core_imports


def _libomp(second=b"PSAPI.DLL"):
    data = image()
    struct.pack_into("<H", data, 0x80 + 22, 0x2002)
    if second:
        # Extend the fixture's single kernel32 descriptor and zero terminator.
        struct.pack_into("<II", data, 0x98 + 120, 0x1400, 60)
        struct.pack_into("<IIIII", data, 0x600 + 20, 0x1500, 0, 0, 0x14A0, 0x1500)
        data[0x6A0:0x6A0 + len(second)] = second
    return data


def test_libomp_exact_imports_case_insensitive():
    assert verify_core_imports("libomp.dll", bytes(_libomp())) is None


@pytest.mark.parametrize("second", [b"nvcuda.dll", b"other.dll", b"", b"KERNEL32.dll", b"../PSAPI.DLL"])
def test_core_rejects_noncanonical_or_missing_imports(second):
    with pytest.raises(ValueError):
        verify_core_imports("libomp.dll", bytes(_libomp(second)))


@pytest.mark.parametrize("defect", ["delay_address", "delay_size", "architecture", "magic", "not_dll", "core_name"])
def test_core_rejects_unbound_image(defect):
    data = _libomp()
    name = "libomp.dll"
    if defect == "delay_address":
        struct.pack_into("<I", data, 0x98 + 112 + 13 * 8, 4096)
    elif defect == "delay_size":
        struct.pack_into("<I", data, 0x98 + 116 + 13 * 8, 32)
    elif defect == "architecture":
        struct.pack_into("<H", data, 0x84, 0x14C)
    elif defect == "magic":
        struct.pack_into("<H", data, 0x98, 0x10B)
    elif defect == "not_dll":
        struct.pack_into("<H", data, 0x80 + 22, 0x0002)
    else:
        name = "unknown.dll"
    with pytest.raises(ValueError):
        verify_core_imports(name, bytes(data))
