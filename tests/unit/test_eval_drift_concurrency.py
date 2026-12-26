import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from local_ai_hub.service_eval import eval_drift


def test_concurrent_evaluations_merge_history_after_evaluation(tmp_path):
    barrier = threading.Barrier(2)

    def evaluate(payload):
        barrier.wait(timeout=5)
        return {"success": True, "summary": {"pass_rate": 0.5}, "cases": []}

    service = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}}, eval_suite=evaluate)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda name: eval_drift(service, {"suite_name": name}), ("a", "b")))
    assert all(result["success"] for result in results)
    history = json.loads((tmp_path / "eval_history.json").read_text(encoding="utf-8"))
    assert set(history) == {"a", "b"}
