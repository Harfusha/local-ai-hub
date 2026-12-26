import ntpath
import time
from types import SimpleNamespace

from local_ai_hub import registered_operation_inventory as inventory


def test_windows_case_variation_preserves_registered_storage_identity(monkeypatch):
    registered = r"C:\Projects\Example"
    redirected = r"C:\Projects\Other"
    snapshot = SimpleNamespace(
        registered_count=2, complete=True, revision="fixture",
        rows=[SimpleNamespace(root=registered), SimpleNamespace(root=redirected)],
    )
    monkeypatch.setattr(inventory, "registered_project_roots", lambda *_a, **_kw: snapshot)
    monkeypatch.setattr(inventory, "os", SimpleNamespace(path=ntpath))
    monkeypatch.setattr(inventory, "authorized_repository_root",
                        lambda _config, root: root.lower() if root == registered else r"C:\Elsewhere")
    roots, scope = inventory._authorized_scope(
        SimpleNamespace(config={}, preprocessor=object()), deadline=time.monotonic() + 2,
    )
    assert roots == (registered,)
    assert scope["authorized_count"] == 1
    assert scope["excluded_count"] == 1
