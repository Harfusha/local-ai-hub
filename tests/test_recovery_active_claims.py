import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from local_ai_hub.resilience import RecoveryJournal


def test_sweep_preserves_live_claim_and_abandons_dead_owner(tmp_path):
    journal = RecoveryJournal(tmp_path / "state", stale_seconds=30)
    try:
        assert journal.begin("live", action="/api/work", payload={})["claimed"]
        owner = threading.Thread(target=lambda: journal.begin("orphan", action="/api/work", payload={}))
        owner.start()
        owner.join(timeout=5)
        assert not owner.is_alive()
        with closing(journal._connect()) as con:
            con.execute("UPDATE requests SET updated_at=?", (time.time() - 60,))
            con.commit()

        assert journal.mark_abandoned() == 1
        assert journal.begin("live", action="/api/work", payload={})["state"] == "running"
        assert journal.begin("orphan", action="/api/work", payload={})["state"] == "abandoned"
        journal.finish("live", True, response={"success": True})
        result = journal.wait_for(
            "live", action="/api/work", timeout_seconds=5,
            payload_fingerprint=journal.fingerprint_payload({}),
        )
        assert result["state"] == "done"
        assert journal.available
    finally:
        journal.close()


def test_sweep_preserves_queued_completion_after_owner_exits(tmp_path):
    journal = RecoveryJournal(tmp_path / "state", stale_seconds=30)
    try:
        assert journal.begin("pending", action="/api/work", payload={})["claimed"]
        with closing(journal._connect()) as con:
            con.execute("UPDATE requests SET updated_at=? WHERE request_id='pending'", (time.time() - 60,))
            con.commit()
        journal._writer_running = True
        journal.finish("pending", True, response={"success": True})
        assert journal.mark_abandoned() == 0
    finally:
        journal._writer_running = False
        journal.close()


def test_sweep_racing_with_completion_keeps_live_claims(tmp_path):
    journal = RecoveryJournal(tmp_path / "state", stale_seconds=30)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            for index in range(12):
                request_id = f"race-{index}"
                ready = threading.Barrier(2, timeout=5)

                def complete():
                    assert journal.begin(request_id, action="/api/work", payload={})["claimed"]
                    with closing(journal._connect()) as con:
                        con.execute(
                            "UPDATE requests SET updated_at=? WHERE request_id=?",
                            (time.time() - 60, request_id),
                        )
                        con.commit()
                    ready.wait()
                    journal.finish(request_id, True, response={"success": True})

                def sweep():
                    ready.wait()
                    return journal.mark_abandoned()

                completion = workers.submit(complete)
                maintenance = workers.submit(sweep)
                completion.result(timeout=10)
                assert maintenance.result(timeout=10) == 0
                result = journal.wait_for(
                    request_id, action="/api/work", timeout_seconds=5,
                    payload_fingerprint=journal.fingerprint_payload({}),
                )
                assert result["state"] == "done"
                assert journal.available
    finally:
        journal.close()
