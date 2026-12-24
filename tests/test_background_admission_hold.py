from local_ai_hub.background_admission_hold import BackgroundAdmissionHold


def test_owned_hold_expires_and_stale_owner_cannot_release_new_hold(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("local_ai_hub.background_admission_hold.time.monotonic", lambda: clock[0])
    hold = BackgroundAdmissionHold()
    assert hold.acquire(True)["status_code"] == 400
    first = hold.acquire(20)["hold_id"]
    assert hold.status() == {"success": True, "held": True, "remaining_seconds": 20.0}
    assert hold.acquire(20)["status_code"] == 409
    assert hold.release("ž")["status_code"] == 409
    clock[0] += 20
    assert not hold.active()
    second = hold.acquire(30)["hold_id"]
    assert second != first and hold.release(first)["status_code"] == 409
    assert hold.release(second)["success"] and not hold.active()
