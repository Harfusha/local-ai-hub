from types import SimpleNamespace

import pytest

from local_ai_hub.basalt_provider import BasaltProviderRouter
from local_ai_hub.resident_model_projection import resident_general_route
from tests.test_http_models_get_t18 import _resident_general_fixture as _base_resident_general_fixture


def _resident_general_fixture():
    app, router = _base_resident_general_fixture()
    app.config["basalt"]["models"]["basalt:fixture"].update(
        alias="fixture", executable="fixture.exe", python="fixture-python.exe",
    )
    return app, router


def test_installed_digest_cannot_certify_stale_resident():
    app, router = _resident_general_fixture()
    router.resident_role_inventory.return_value["models"][0].update(identity_verified=False, digest=None)
    route = resident_general_route(app)["role_projection"]
    assert route["eligible"] is False
    assert route["reason"] == "identity_unverified"
    router.model_digest.assert_not_called()
    router.execution_identity.assert_not_called()


@pytest.mark.parametrize(("missing", "reason"), [
    ("pack", "basalt_model_pack_missing"),
    ("executable", "basalt_executable_missing"),
    ("python", "basalt_python_missing"),
])
def test_general_resident_reports_missing_file_before_identity_probe(tmp_path, missing, reason):
    app, router = _resident_general_fixture()
    paths = {key: tmp_path / key for key in ("pack", "executable", "python")}
    for key, path in paths.items():
        if key != missing:
            path.write_bytes(b"fixture")
    native = SimpleNamespace(**paths)
    actual_router = SimpleNamespace(provider_for_model=lambda _: SimpleNamespace(route=SimpleNamespace(native=native)))
    router.preparation_blocker = lambda model: BasaltProviderRouter.preparation_blocker(actual_router, model)
    result = resident_general_route(app)["role_projection"]
    assert result["eligible"] is False and result["reason"] == reason and result["model"] is None
    router.model_digest.assert_not_called()
    router.inventory.assert_not_called()
    router.resident_role_inventory.assert_not_called()
    router.prepare.assert_not_called()
