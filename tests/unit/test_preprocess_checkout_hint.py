from local_ai_hub import preprocess_controls
from types import SimpleNamespace


def test_metadata_only_hint_does_not_hide_new_source_in_same_window(tmp_path, monkeypatch):
    root = tmp_path / ".codex" / "worktrees" / "old" / "project"
    (root / ".serena").mkdir(parents=True)
    monkeypatch.setattr(preprocess_controls, "time", SimpleNamespace(monotonic=lambda: 1))
    preprocess_controls._slot_checkout_available.cache_clear()
    assert not preprocess_controls._slot_checkout_hint(str(root))
    (root / "main.py").write_text("value = 1\n", encoding="utf-8")
    assert preprocess_controls._slot_checkout_hint(str(root))
