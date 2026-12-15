from __future__ import annotations

import threading

import pytest

from tools.desktop_smoke import (
    _is_successful_overview_read,
    _observe_successful_overview_read,
)


OVERVIEW_PATH = "/api/live/status?light=1&scope=process"
LIVE_STATUS = {"success": True, "hub_online": True, "degraded": False}


def test_overview_read_requires_exact_bridge_path_and_live_payload():
    assert _is_successful_overview_read(OVERVIEW_PATH, 200, LIVE_STATUS)


@pytest.mark.parametrize(
    "path",
    [
        "/ready",
        "/ready?light=1&scope=process",
        "/api/preprocess/projects",
        "/api/live/status",
        "/api/live/status?scope=process&light=1",
        "/api/live/status?light=1&scope=window",
    ],
)
def test_overview_read_rejects_ready_projects_and_non_bridge_queries(path):
    assert not _is_successful_overview_read(path, 200, LIVE_STATUS)


@pytest.mark.parametrize("status", [None, 0, 503])
def test_overview_read_requires_http_success(status):
    assert not _is_successful_overview_read(OVERVIEW_PATH, status, LIVE_STATUS)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"ready": True, "success": True},
        {"success": True, "hub_online": False},
        {"success": False, "hub_online": True, "outcome_unknown": True},
        {"success": False, "hub_online": True, "degraded": True},
    ],
)
def test_overview_read_rejects_ready_unknown_offline_and_unidentified_degraded_payloads(payload):
    assert not _is_successful_overview_read(OVERVIEW_PATH, 200, payload)


def test_overview_read_accepts_identifiable_degraded_bridge_response():
    payload = {
        "success": False,
        "hub_online": True,
        "degraded": True,
        "dependency_status": {"telemetry.summary": {"degraded": True}},
    }
    assert _is_successful_overview_read(OVERVIEW_PATH, 200, payload)


def test_observer_sets_refresh_only_for_verified_overview_response():
    observed = threading.Event()
    _observe_successful_overview_read(OVERVIEW_PATH, 200, observed, LIVE_STATUS)
    assert observed.is_set()
    assert observed.last_overview_read_at > 0

    observed.clear()
    _observe_successful_overview_read("/ready", 200, observed, {"success": True, "ready": True})
    assert not observed.is_set()
