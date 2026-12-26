"""Exercise the real inventory on nested, synthetic PHP roots."""

import pytest
from types import SimpleNamespace

from local_ai_hub.deterministic import DeterministicEngine


@pytest.mark.parametrize("scope, count", [("src", 4), ("src/Services/Security", 2), ("src/Security/Crypto", 1)])
def test_scoped_php_inventory_is_scanned(tmp_path, scope, count):
    for relative in (
        "src/Services/Security/Auth.php",
        "src/Services/Security/Policy.php",
        "src/Security/Crypto/Cipher.php",
        "src/Index.php",
    ):
        source = tmp_path / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("<?php\nreturn 1;\n", encoding="utf-8")
    result = DeterministicEngine().security_audit(str(tmp_path / scope))
    assert result["scanned_files"] == count
    assert result["eligible_files_total"] == count
    assert result["scan_complete"] is True
    assert result["is_clean"] is True


def test_link_only_inventory_cannot_be_clean(tmp_path):
    inventory = {"complete": True, "excluded_link_paths": 3, "_identity": {}}
    engine = SimpleNamespace(
        _root=lambda _: str(tmp_path),
        repo_tools=SimpleNamespace(security_inventory=lambda *_args, **_kwargs: ([], dict(inventory))),
    )
    result = DeterministicEngine.security_audit(engine, str(tmp_path))
    assert result["excluded_link_paths"] == 3
    assert result["scanned_files"] == 0
    assert result["eligible_files_total"] is None
    assert result["scan_complete"] is False
    assert result["is_clean"] is False
    assert result["stop_reason"] == "no_files_scanned"
