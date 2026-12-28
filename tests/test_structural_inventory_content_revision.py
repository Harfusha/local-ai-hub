import os

from local_ai_hub import structural_inventory_revision as inventory


def revision(root, path=None):
    return inventory.source_inventory_revision(
        root, "function", path, set(), is_symlink_or_reparse_point=lambda p: p.is_symlink(),
    )


def test_revision_changes_on_same_size_rewrite_with_restored_mtime(tmp_path):
    source = tmp_path / "sample.php"
    source.write_bytes(b"function alpha() {}")
    original = source.stat()
    before = revision(tmp_path)
    exact_before = revision(tmp_path, source)
    source.write_bytes(b"function bravo() {}")
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert source.stat().st_size == original.st_size
    assert source.stat().st_mtime_ns == original.st_mtime_ns
    assert before and revision(tmp_path) != before
    assert exact_before and revision(tmp_path, source) != exact_before


def test_revision_fails_closed_when_source_or_inventory_exceeds_limit(tmp_path, monkeypatch):
    (tmp_path / "a.php").write_bytes(b"12345")
    (tmp_path / "b.php").write_bytes(b"67890")
    monkeypatch.setattr(inventory, "_MAX_SOURCE_BYTES", 4)
    assert revision(tmp_path) is None
    monkeypatch.setattr(inventory, "_MAX_SOURCE_BYTES", 8)
    monkeypatch.setattr(inventory, "_MAX_INVENTORY_BYTES", 9)
    assert revision(tmp_path) is None


def test_revision_rejects_replaced_file_before_open(tmp_path, monkeypatch):
    source = tmp_path / "sample.php"
    replacement = tmp_path / "replacement.txt"
    source.write_bytes(b"original")
    replacement.write_bytes(b"modified")
    original_open = os.open

    def replace_before_open(path, flags, *args, **kwargs):
        if path == source:
            os.replace(replacement, source)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(inventory.os, "open", replace_before_open)
    assert revision(tmp_path, source) is None
