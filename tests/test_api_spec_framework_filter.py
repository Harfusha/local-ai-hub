from __future__ import annotations

import json

import pytest

from local_ai_hub.api_spec_extraction import extract_api_spec


def test_api_spec_framework_filter_selects_matching_source_files(tmp_path):
    (tmp_path / "fast_routes.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/fast')\n"
        "def fast_route(): return {}\n",
        encoding="utf-8",
    )
    (tmp_path / "flask_routes.py").write_text(
        "from flask import Flask\n"
        "app = Flask(__name__)\n"
        "@app.get('/flask')\n"
        "def flask_route(): return {}\n",
        encoding="utf-8",
    )

    fastapi = extract_api_spec(str(tmp_path), framework="FastAPI")
    flask = extract_api_spec(str(tmp_path), framework="flask")
    all_routes = extract_api_spec(str(tmp_path))

    assert fastapi["success"] is True
    assert fastapi["total_endpoints"] == 1
    assert set(fastapi["paths"]) == {"/fast"}
    assert flask["success"] is True
    assert flask["total_endpoints"] == 1
    assert set(flask["paths"]) == {"/flask"}
    assert all_routes["total_endpoints"] == 2


def test_api_spec_rejects_unsupported_framework_instead_of_ignoring_it(tmp_path):
    result = extract_api_spec(str(tmp_path), framework="not-a-framework")

    assert result["success"] is False
    assert result["error_code"] == "unsupported_framework"


def test_api_spec_rejects_non_string_framework(tmp_path):
    result = extract_api_spec(str(tmp_path), framework=42)

    assert result["success"] is False
    assert result["error_code"] == "unsupported_framework"


@pytest.mark.parametrize(
    ("relative_path", "source", "framework", "expected_path"),
    [
        (
            "server.js",
            "const express = require('express'); const app = express(); app.get('/express', handler);",
            "express",
            "/express",
        ),
        (
            "app/api/items/route.js",
            "export function GET() { return Response.json([]); }",
            "next.js",
            "/api/items",
        ),
        (
            "routes/api.php",
            "<?php use Illuminate\\Support\\Facades\\Route; Route::get('/laravel', fn() => []);",
            "laravel",
            "/laravel",
        ),
        (
            "config/routes.php",
            "<?php use Cake\\Routing\\Router; $routes->connect('/cake', ['controller' => 'Posts']);",
            "cakephp",
            "/cake",
        ),
    ],
)
def test_api_spec_framework_filter_supports_non_python_routes(
    tmp_path, relative_path, source, framework, expected_path,
):
    source_path = tmp_path / relative_path
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_text(source, encoding="utf-8")

    result = extract_api_spec(str(tmp_path), framework=framework)

    assert result["success"] is True
    assert result["total_endpoints"] == 1
    assert set(result["paths"]) == {expected_path}


def test_api_spec_openapi_filter_returns_static_document_routes(tmp_path):
    (tmp_path / "openapi.json").write_text(
        json.dumps({"paths": {"/static": {"get": {"operationId": "static_get"}}}}),
        encoding="utf-8",
    )

    result = extract_api_spec(str(tmp_path), framework="openapi")

    assert result["success"] is True
    assert result["total_endpoints"] == 1
    assert set(result["paths"]) == {"/static"}
