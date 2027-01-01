import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from tools.nomic_vocab_runtime_identity import REQUIRED_EXPORTS, verify_core_exports


def _pe():
    pe = MagicMock()
    pe.FILE_HEADER.Machine = 0x8664
    pe.FILE_HEADER.Characteristics = 0x2002
    pe.OPTIONAL_HEADER.Magic = 0x20B
    pe.DIRECTORY_ENTRY_EXPORT = SimpleNamespace(symbols=[
        SimpleNamespace(name=name, forwarder=None, address=4096)
        for name in sorted(REQUIRED_EXPORTS)
    ])
    pe.get_section_by_rva.return_value = SimpleNamespace(Characteristics=0x60000020)
    return pe


def _module(pe):
    class PEFormatError(Exception):
        pass

    return SimpleNamespace(
        PE=MagicMock(return_value=pe),
        PEFormatError=PEFormatError,
        DIRECTORY_ENTRY={"IMAGE_DIRECTORY_ENTRY_EXPORT": 0},
    )


def test_core_exports_accept_exact_required_and_unrelated():
    assert len(REQUIRED_EXPORTS) == 14
    pe = _pe()
    pe.DIRECTORY_ENTRY_EXPORT.symbols.append(
        SimpleNamespace(name=b"unrelated", forwarder=None, address=8192)
    )
    with patch.dict(sys.modules, {"pefile": _module(pe)}):
        assert verify_core_exports(b"synthetic PE") is None


@pytest.mark.parametrize("defect", [
    "architecture", "magic", "not_dll", "missing", "duplicate",
    "forwarded", "zero_address", "nonexecutable", "missing_section", "malformed",
])
def test_core_exports_reject_invalid_image(defect):
    pe = _pe()
    module = _module(pe)
    symbols = pe.DIRECTORY_ENTRY_EXPORT.symbols
    if defect == "architecture":
        pe.FILE_HEADER.Machine = 0x14C
    elif defect == "magic":
        pe.OPTIONAL_HEADER.Magic = 0x10B
    elif defect == "not_dll":
        pe.FILE_HEADER.Characteristics = 0x0002
    elif defect == "missing":
        symbols.pop()
    elif defect == "duplicate":
        symbols.append(symbols[0])
    elif defect == "forwarded":
        symbols[0].forwarder = b"other.function"
    elif defect == "zero_address":
        symbols[0].address = 0
    elif defect == "nonexecutable":
        pe.get_section_by_rva.return_value = SimpleNamespace(Characteristics=0x40000040)
    elif defect == "missing_section":
        pe.get_section_by_rva.return_value = None
    elif defect == "malformed":
        module.PE.side_effect = module.PEFormatError("invalid image")
    with patch.dict(sys.modules, {"pefile": module}):
        with pytest.raises(ValueError):
            verify_core_exports(b"synthetic PE")
