from __future__ import annotations

import pytest

import hashlib
import io
import socket
import threading
import time
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, llama_cpp_backend_selection, llama_cpp_managed_selected
from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.inference_route import scoped_required_inference_device
from local_ai_hub.ollama import OllamaRuntime


class LlamaCppRuntimeTests(unittest.TestCase):
    def _prepared_fallback(self, runtime):
        port, _ = runtime.llama_cpp_managed._port_and_url()
        probe = socket.socket()
        try:
            probe.bind(("127.0.0.1", port))
            probe.close()
        except OSError:
            probe.close()
            free_probe = socket.socket()
            free_probe.bind(("127.0.0.1", 0))
            free_port = free_probe.getsockname()[1]
            free_probe.close()
            port_patch = patch.object(
                runtime.llama_cpp_managed,
                "_port_and_url",
                return_value=(free_port, f"http://127.0.0.1:{free_port}"),
            )
            port_patch.start()
            self.addCleanup(port_patch.stop)
            if "candidate" in runtime.config.get("llama_cpp", {}).get("models", {}):
                runtime.config["llama_cpp"]["models"]["candidate"]["url"] = f"http://127.0.0.1:{free_port}"
        guard = runtime._reserve_mixed_cuda_endpoint()
        self.assertIsNotNone(guard)
        runtime._mixed_fallback_guard = guard
        runtime._mixed_fallback_model = "candidate"
        runtime._mixed_fallback_admitted = True
        self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")

    def test_mixed_route_uses_cuda_only_for_explicit_model(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            calls = []
            def llama_request(endpoint, payload, callback, **kwargs):
                calls.append(payload["model"])
                return {"message": {"content": "CUDA"}, "done": True}
            runtime.llama_cpp = SimpleNamespace(request_stream=llama_request)
            ready = {"complete": True, "models": [{"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=ready),
                  patch.object(runtime.llama_cpp_managed, "status", return_value={"mode": "CUDA0"})):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertEqual(result["message"]["content"], "CUDA")
            self.assertEqual(result["_lah_provider"], "llama.cpp-cuda")
            self.assertEqual(calls, ["candidate"])

    def test_mixed_runtime_wires_managed_owner_to_router(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"},
                                         "other": {"url": "http://127.0.0.1:12438"}}},
            })
            self.assertIs(runtime.llama_cpp.managed_runtime, runtime.llama_cpp_managed)
            self.assertTrue(runtime.llama_cpp.supports_model("candidate"))
            self.assertFalse(runtime.llama_cpp.supports_model("other"))
            self.assertIsNone(runtime.llama_cpp._entry("other"))
            self.assertTrue(runtime.supports_post_unload_admission("candidate"))
            with patch.object(runtime.llama_cpp_managed, "is_online", return_value=True):
                status = runtime.llama_cpp_managed.status()
            self.assertTrue(status["selected"])
            self.assertTrue(status["online"])
            runtime.config["llama_cpp"]["fallback_to_ollama"] = False
            with patch.object(runtime, "is_online", return_value=True):
                self.assertTrue(runtime.ensure_running())

    def test_mixed_inventory_reports_only_selected_logical_model(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {"mode": "on", "managed_with_ollama": True,
            "managed_model_logical": "candidate", "models": {
                "candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4-alias"},
                "other": {"url": "http://127.0.0.1:12438", "served_model": "other-alias"},
            }}}, managed_runtime=SimpleNamespace(status=lambda: {"mode": "CUDA0"}))
        with patch.object(router, "_model_info", return_value={"fp4-alias": {"status": {"value": "loaded"}}}):
            snapshot = router.loaded_model_inventory()
        self.assertTrue(snapshot["complete"])
        self.assertEqual(snapshot["models"][0]["name"], "candidate")
        self.assertEqual(snapshot["models"][0]["backend"], "llama.cpp-cuda")
        self.assertEqual(snapshot["models"][0]["served_model"], "fp4-alias")
        self.assertNotIn("other", snapshot["endpoint_status"])

    def test_mixed_fallback_never_replays_partial_cuda_output(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            def partial(_endpoint, _payload, callback, **kwargs):
                callback("partial")
                return {"_lah_backend_unavailable": "interrupted", "error": "interrupted"}
            runtime.llama_cpp = SimpleNamespace(request_stream=partial)
            ready = {"complete": True, "models": [{"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=ready),
                  patch("local_ai_hub.ollama.urlopen") as opener):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, lambda _: None, timeout=10)
            opener.assert_not_called()
            self.assertTrue(result.get("_lah_partial_response"))
            self.assertIn("error", result)

    def test_mixed_fallback_uses_ollama_only_when_explicitly_enabled(self):
        from local_ai_hub.ollama import OllamaRuntime

        for fallback, expected in ((True, "ollama"), (False, "error")):
            with self.subTest(fallback=fallback), tempfile.TemporaryDirectory() as temp:
                probe = socket.socket()
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
                probe.close()
                runtime = OllamaRuntime({
                    "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                    "ollama": {"enabled": True, "request_attempts": 1},
                    "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "fallback_to_ollama": fallback, "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
                })
                runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: None)
                if fallback:
                    self._prepared_fallback(runtime)
                with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": 131072}]}),
                      patch("local_ai_hub.ollama.socket.create_connection", side_effect=ConnectionRefusedError),
                      patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"message":{"content":"ok"},"done":true}\n')) as opener):
                    result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
                self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
                if expected == "ollama":
                    self.assertEqual(result["message"]["content"], "ok")
                    self.assertEqual(result["_lah_provider"], "ollama")
                    self.assertTrue(opener.called)
                else:
                    self.assertIn("error", result)
                    opener.assert_not_called()

    def test_mixed_route_does_not_replay_cancelled_or_unknown_outcomes(self):
        from local_ai_hub.ollama import OllamaRuntime

        for flag in ("timed_out", "preempted", "cancelled", "outcome_unknown"):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as temp:
                runtime = OllamaRuntime({
                    "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                    "ollama": {"enabled": True},
                    "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
                })
                runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"_lah_backend_unavailable": "failed", flag: True})
                ready = {"complete": True, "models": [{"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}
                with (patch.object(runtime, "loaded_model_inventory", return_value=ready),
                      patch("local_ai_hub.ollama.urlopen") as opener):
                    result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
                self.assertTrue(result.get(flag))
                opener.assert_not_called()

    def test_mixed_fallback_does_not_load_ollama_while_cuda_process_is_alive(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"_lah_backend_unavailable": "unhealthy"})
            with (patch.object(runtime.llama_cpp_managed, "_managed_pid_alive", return_value=True),
                  patch("local_ai_hub.ollama.urlopen") as opener):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            opener.assert_not_called()
            self.assertIn("error", result)

    def test_mixed_fallback_holds_cuda_port_until_ollama_unload_confirmed(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            probe = socket.socket()
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"_lah_backend_unavailable": "offline"})
            self._prepared_fallback(runtime)
            def ollama_response(*_args, **_kwargs):
                other = socket.socket()
                try:
                    with self.assertRaises(OSError):
                        other.bind(("127.0.0.1", port))
                finally:
                    other.close()
                return io.BytesIO(b'{"message":{"content":"fallback"},"done":true}\n')
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": 131072}]}),
                  patch("local_ai_hub.ollama.urlopen", side_effect=ollama_response)):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertEqual(result["message"]["content"], "fallback")
            after = socket.socket()
            try:
                with self.assertRaises(OSError):
                    after.bind(("127.0.0.1", port))
                with (patch.object(runtime, "_request_stream_tracked", return_value={"done_reason": "unload"}),
                      patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []})):
                    self.assertTrue(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
                after.bind(("127.0.0.1", port))
            finally:
                after.close()

    def test_mixed_generation_refuses_cuda_when_ollama_model_is_also_resident(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"done": True})
            inventory = {"complete": True, "models": [{"name": "candidate", "backend": "ollama"},
                         {"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438"}]}
            with patch.object(runtime, "loaded_model_inventory", return_value=inventory):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)

    def test_mixed_fallback_timeout_retains_residency_guard(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            probe = socket.socket()
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
            probe.close()
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "fallback_to_ollama": True,
                              "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: None)
            self._prepared_fallback(runtime)
            self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": 131072}]}),
                  patch("local_ai_hub.ollama.urlopen", side_effect=TimeoutError("unknown outcome")) as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_called_once()
            self.assertIsNotNone(runtime._mixed_fallback_guard, result)
            with socket.socket() as other:
                with self.assertRaises(OSError):
                    other.bind(("127.0.0.1", port))

    def test_mixed_fallback_does_not_infer_without_admitted_preparation(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_mixed_fallback_rejects_unloaded_previously_admitted_model(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            self._prepared_fallback(runtime)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_mixed_fallback_rejects_resident_model_with_insufficient_context(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            self._prepared_fallback(runtime)
            snapshot = {"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": 128}]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=snapshot),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=1)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_legacy_load_contract_maps_to_prepare_model_admission(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            with (patch.object(runtime, "loaded_model_inventory") as inventory,
                  patch.object(runtime.llama_cpp, "ensure_model") as load):
                with self.assertRaises(ModelPreparationAdmissionRejected) as rejected:
                    runtime.prepare_model("candidate")
            self.assertEqual(rejected.exception.admission["reason"], "mixed_vram_admission_required")
            inventory.assert_not_called()
            load.assert_not_called()

    def test_mixed_cuda_rejects_context_smaller_than_execution_profile(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "context_length": 512}}},
            })
            with (patch.object(runtime.llama_cpp_managed, "ensure_running", return_value=True),
                  patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True) as load):
                with self.assertRaises(ModelPreparationAdmissionRejected) as rejected:
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            self.assertEqual(rejected.exception.admission["reason"], "mixed_cuda_context_insufficient")
            load.assert_not_called()

    def test_uncertain_fallback_preparation_keeps_cuda_guard(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False}),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", side_effect=TimeoutError("unknown outcome"))):
                with self.assertRaises(TimeoutError):
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            self.assertFalse(guard.closed)
            self.assertIs(runtime._mixed_fallback_guard, guard)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch("local_ai_hub.ollama.urlopen") as request):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertIn("error", result)
            request.assert_not_called()

    def test_fallback_resize_keeps_guard_during_confirmed_unload(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            self.addCleanup(runtime._release_mixed_fallback_guard, "candidate")
            def prepare(*_args, **_kwargs):
                with patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}):
                    self.assertTrue(runtime._confirm_mixed_fallback_unloaded("candidate", should_stop=None, deadline=None))
                self.assertFalse(guard.closed)
                return []
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False}),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", side_effect=prepare)):
                self.assertEqual(runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"}), [])

    def test_mixed_preparation_lock_respects_deadline(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            results = []
            def prepare():
                try:
                    runtime.prepare_model("candidate", deadline=time.monotonic() + 0.1)
                except Exception as exc:
                    results.append(exc)
            with runtime._mixed_provider_lock:
                thread = threading.Thread(target=prepare)
                thread.start()
                thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(results), 1)
            self.assertIsInstance(results[0], TimeoutError)
            self.assertTrue(getattr(results[0], "operation_not_started", False))

    def test_mixed_fallback_can_reuse_ollama_when_cuda_is_stopped(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"done": True})
            inventory = {"complete": True, "models": [{"name": "candidate", "backend": "ollama", "context_length": 131072}]}
            self._prepared_fallback(runtime)
            with (patch.object(runtime, "loaded_model_inventory", return_value=inventory),
                  patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"message":{"content":"fallback"},"done":true}\n'))):
                result = runtime.request_stream("/api/chat", {"model": "candidate", "messages": []}, None, timeout=10)
            self.assertEqual(result["message"]["content"], "fallback")
            runtime._release_mixed_fallback_guard("candidate")

    def test_mixed_inventory_unloads_ollama_row_on_ollama_backend(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True, "request_attempts": 1},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"error": "wrong backend"})
            with patch("local_ai_hub.ollama.urlopen", return_value=io.BytesIO(b'{"done":true,"done_reason":"unload"}\n')) as opener:
                self.assertTrue(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
            self.assertTrue(opener.called)
            runtime.config["ollama"]["enabled"] = False
            with patch("local_ai_hub.ollama.urlopen") as opener:
                self.assertFalse(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
            opener.assert_not_called()

    def test_fallback_guard_stays_held_until_unload_is_verified(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            runtime._mixed_fallback_guard, runtime._mixed_fallback_model = guard, "candidate"
            with (patch.object(runtime, "_request_stream_tracked", return_value={"done_reason": "unload"}),
                  patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [{"name": "candidate", "backend": "ollama"}]})):
                self.assertFalse(runtime.unload_inventory_model({"name": "candidate", "backend": "ollama"}))
            self.assertFalse(guard.closed)
            runtime._release_mixed_fallback_guard("candidate")

    def test_mixed_inventory_unloads_configured_cuda_alias_by_its_logical_name(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4-alias"}}},
            })
            row = {"name": "candidate", "served_model": "fp4-alias", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438"}
            with patch.object(runtime.llama_cpp, "unload_model", return_value=True) as unload:
                self.assertTrue(runtime.unload_inventory_model(row))
            self.assertEqual(unload.call_args.args[0], "fp4-alias")
            with patch.object(runtime.llama_cpp, "unload_model", return_value=True) as unload:
                self.assertFalse(runtime.unload_inventory_model({**row, "endpoint_url": "http://127.0.0.1:12439"}))
            unload.assert_not_called()

    def test_mixed_preparation_unloads_other_backend_then_checks_admission(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4", "context_length": 131072}}},
            })
            events = []
            row = {"name": "candidate", "backend": "ollama", "endpoint_id": "http://127.0.0.1:11434"}
            selected_row = {"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}
            snapshots = [{"complete": True, "models": [row]}, {"complete": True, "models": []}, {"complete": True, "models": [selected_row]}]
            with (patch.object(runtime.llama_cpp_managed, "ensure_running", return_value=True),
                  patch.object(runtime, "loaded_model_inventory", side_effect=snapshots),
                  patch.object(runtime, "unload_inventory_model", side_effect=lambda *_a, **_kw: events.append("unload") or True),
                  patch.object(runtime.llama_cpp, "ensure_model", side_effect=lambda *_a, **_kw: events.append("load") or True)):
                evicted = runtime.prepare_model("candidate", post_unload_admission=lambda: events.append("admit") or {"state": "admitted"})
            self.assertEqual(events, ["unload", "admit", "load"])
            self.assertEqual(evicted, ["candidate"])

    def test_mixed_preparation_rejects_cpu_fallback_for_cuda_route(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            snapshots = [{"complete": True, "models": []}, {"complete": True, "models": [
                {"name": "candidate", "backend": "llama.cpp-cpu", "endpoint_url": "http://127.0.0.1:12438", "status": "loaded"}]}]
            with (patch.object(runtime, "loaded_model_inventory", side_effect=snapshots),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True)):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate")

    def test_mixed_preparation_does_not_load_when_managed_server_is_cpu_only(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            with (patch.object(runtime.llama_cpp_managed, "status", return_value={"online": True, "mode": "none"}),
                  patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True) as load):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate")
            load.assert_not_called()

    def test_mixed_preparation_never_loads_when_unload_is_unconfirmed(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}}},
            })
            row = {"name": "other", "backend": "ollama", "endpoint_id": "http://127.0.0.1:11434"}
            snapshot = {"complete": True, "models": [row]}
            with (patch.object(runtime, "loaded_model_inventory", return_value=snapshot),
                  patch.object(runtime, "unload_inventory_model", return_value=True),
                  patch.object(runtime.llama_cpp, "ensure_model") as load):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            load.assert_not_called()

    def test_mixed_preparation_rejects_unadmitted_loading_model(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected, OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            row = {"name": "candidate", "backend": "llama.cpp-cuda", "endpoint_url": "http://127.0.0.1:12438", "status": "loading"}
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": [row]}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=True) as load):
                with self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"})
            load.assert_not_called()

    def test_mixed_preparation_falls_back_only_with_reserved_cuda_endpoint(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True,
                              "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(closed=False)
            guard.close = lambda: setattr(guard, "closed", True)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": False}),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", return_value=["other"]) as fallback):
                self.assertEqual(runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"}), ["other"])
            self.assertTrue(fallback.called)
            self.assertFalse(guard.closed)
            runtime._release_mixed_fallback_guard("candidate")
            self.assertTrue(guard.closed)

    def test_mixed_fallback_preparation_unloads_conflicts_and_checks_admission(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True}, "models": {"fast_code": "candidate"},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
            })
            guard = SimpleNamespace(close=lambda: None)
            events = []
            other = {"name": "other", "backend": "ollama", "context_length": 4096}
            snapshots = [{"complete": False}, {"complete": True, "models": [other]}, {"complete": True, "models": []}]
            with (patch.object(runtime.llama_cpp_managed, "ensure_running", return_value=True),
                  patch.object(runtime, "loaded_model_inventory", side_effect=snapshots),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "ensure_running", return_value=True),
                  patch.object(runtime, "unload_inventory_model", side_effect=lambda *_a, **_kw: events.append("unload") or True),
                  patch.object(runtime, "_request_stream_tracked", side_effect=lambda *_a, **kw: events.append("load" if kw.get("force_ollama") else "wrong") or {"done": True})):
                result = runtime.prepare_model("candidate", post_unload_admission=lambda: events.append("admit") or {"state": "admitted"})
            self.assertEqual(events, ["unload", "admit", "load"])
            self.assertEqual(result, ["other"])

    def test_mixed_failed_cuda_load_can_fall_back_after_owner_is_gone(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": True},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "fallback_to_ollama": True, "models": {"candidate": {"url": "http://127.0.0.1:12438", "context_length": 131072}}},
            })
            guard = SimpleNamespace(close=lambda: None)
            with (patch.object(runtime, "loaded_model_inventory", return_value={"complete": True, "models": []}),
                  patch.object(runtime.llama_cpp, "ensure_model", return_value=False),
                  patch.object(runtime, "_reserve_mixed_cuda_endpoint", return_value=guard),
                  patch.object(runtime, "_prepare_ollama_fallback", return_value=[]) as fallback):
                self.assertEqual(runtime.prepare_model("candidate", post_unload_admission=lambda: {"state": "admitted"}), [])
            self.assertTrue(fallback.called)
            runtime._release_mixed_fallback_guard("candidate")

    def test_custom_model_selects_only_explicit_route_among_merged_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "models": {"fast_code": "default"},
                "llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "models": {
                    "default": {"url": "http://127.0.0.1:12438", "served_model": "default-alias"},
                    "candidate": {"url": "http://127.0.0.1:12439", "served_model": "candidate-alias"},
                }},
            })
            self.assertEqual(runtime._configured_routes(), (12439, [("candidate-alias", "candidate")]))
            self.assertEqual(runtime._default_alias(), "candidate-alias")
            runtime._write_preset()
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[candidate-alias]", preset)
            self.assertIn("load-on-startup = true", preset)
            self.assertNotIn("[default-alias]", preset)

    def test_cpu_route_is_guaranteed_only_when_managed_start_has_no_gpu_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime._intel_windows_gpu_available = lambda: False
            self.assertEqual(runtime.guaranteed_cpu_device(), "none")
            self.assertEqual([device for device, _ in runtime.device_attempts()], ["none"])

            runtime._intel_windows_gpu_available = lambda: True
            self.assertIsNone(runtime.guaranteed_cpu_device())
            self.assertEqual([device for device, _ in runtime.device_attempts()], ["SYCL0", "none"])

    def test_cpu_route_reconnect_rejects_changed_device_policy_before_provision(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime._intel_windows_gpu_available = lambda: False
            self.assertEqual(runtime.guaranteed_cpu_device(), "none")
            runtime._intel_windows_gpu_available = lambda: True
            with scoped_required_inference_device("none"), patch.object(runtime, "provision") as provision:
                self.assertFalse(runtime.ensure_running())
            provision.assert_not_called()

    def test_ollama_runtime_exposes_cpu_route_only_for_mapped_managed_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            self.assertEqual(runtime.cpu_route_device_for_model("cpu-model"), "none")
            self.assertIsNone(runtime.cpu_route_device_for_model("unmapped"))
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: True
            self.assertIsNone(runtime.cpu_route_device_for_model("cpu-model"))

    def test_cpu_route_is_rejected_if_actual_managed_process_device_differs(self):
        with tempfile.TemporaryDirectory() as temp:
            config = {
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            }
            managed = LlamaCppManagedRuntime(config)
            managed._intel_windows_gpu_available = lambda: False
            managed.current_device = lambda: "SYCL0"
            router = LlamaCppRouter(config, managed_runtime=managed)
            router.ensure_model = lambda *_args, **_kwargs: True
            self.assertEqual(router.cpu_route_device_for_model("cpu-model"), "none")
            with scoped_required_inference_device("none"), patch(
                "local_ai_hub.llama_cpp.urlopen",
            ) as urlopen:
                result = router.request_stream(
                    "/api/chat", {"model": "cpu-model", "messages": []}, None, timeout=1.0,
                )
            self.assertEqual(result["_lah_backend_unavailable"], "required CPU backend/device changed")
            self.assertTrue(result["request_not_sent"])
            urlopen.assert_not_called()

    def test_admitted_cpu_route_cannot_fallback_to_ollama(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {"cpu-model": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            with scoped_required_inference_device("none"), patch("local_ai_hub.ollama.urlopen") as urlopen:
                result = runtime._request_stream_impl(
                    "/api/chat", {"model": "cpu-model", "messages": []}, None,
                    timeout=1.0, force_ollama=True,
                )
            self.assertEqual(result["error_code"], "inference_route_changed")
            self.assertTrue(result["request_not_sent"])
            urlopen.assert_not_called()

    def test_mixed_managed_server_starts_without_loading_gpu_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}}},
            })
            runtime._write_preset(device="CUDA0")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[fp4]", preset)
            self.assertIn("load-on-startup = false", preset)
            self.assertNotIn("load-on-startup = true", preset)
            self.assertEqual([device for device, _timeout in runtime._device_attempts(False)], ["CUDA0"])

    def test_mixed_readiness_accepts_unloaded_configured_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                              "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                              "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}}},
            })
            data = b'{"data":[{"id":"fp4","status":{"value":"unloaded"}}]}'
            with patch("local_ai_hub.llama_cpp_runtime.urlopen", side_effect=lambda *args, **kwargs: io.BytesIO(data)):
                self.assertTrue(runtime._ready("http://127.0.0.1:12438", 1, SimpleNamespace(poll=lambda: None)))

    def test_managed_start_does_not_spawn_after_cancellation_during_provision(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": {"mode": "on"}})
            cancelled = [False]
            def provision():
                cancelled[0] = True
                return runtime.runtime_dir / "llama-server.exe"
            with (patch.object(runtime, "is_online", return_value=False),
                  patch.object(runtime, "provision", side_effect=provision),
                  patch("local_ai_hub.llama_cpp_runtime.popen_managed") as popen):
                self.assertFalse(runtime.ensure_running(should_stop=lambda: cancelled[0]))
            popen.assert_not_called()

    def test_mixed_start_does_not_provision_while_fallback_reserves_port(self):
        with tempfile.TemporaryDirectory() as temp:
            port_guard = socket.socket()
            port_guard.bind(("127.0.0.1", 0))
            port_guard.listen(1)
            port = port_guard.getsockname()[1]
            try:
                runtime = LlamaCppManagedRuntime({
                    "server": {"state_dir": temp},
                    "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                                  "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate",
                                  "models": {"candidate": {"url": f"http://127.0.0.1:{port}"}}},
                })
                with (patch.object(runtime, "is_online", return_value=False),
                      patch.object(runtime, "provision") as provision):
                    self.assertFalse(runtime.ensure_running())
                provision.assert_not_called()
            finally:
                port_guard.close()

    def test_custom_model_selector_fails_closed_for_invalid_or_unknown_values(self):
        for value in (None, [], "", " candidate", "missing"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                runtime = LlamaCppManagedRuntime({
                    "server": {"state_dir": temp},
                    "llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": value,
                                  "models": {"candidate": {"url": "http://127.0.0.1:12438"}}},
                })
                with self.assertRaisesRegex(ValueError, "managed_model_logical"):
                    runtime._configured_routes()

    def test_managed_cuda_response_reports_cuda_provider(self):
        from local_ai_hub.ollama import OllamaRuntime

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "backend": "cuda"},
            })
            runtime.llama_cpp = SimpleNamespace(request_stream=lambda *args, **kwargs: {"done": True})
            with patch.object(runtime.llama_cpp_managed, "status", return_value={"mode": "CUDA0"}):
                self.assertEqual(runtime._llama_version_label(), "llama.cpp CUDA")
                response = runtime.request_stream("/api/chat", {"model": "test"}, None, timeout=10)
            self.assertEqual(response["_lah_provider"], "llama.cpp-cuda")

    def test_custom_model_cannot_be_served_under_multiple_logical_model_names(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_sha256": "a" * 64, "models": {
                    "first": {"url": "http://127.0.0.1:12438", "served_model": "first"},
                    "second": {"url": "http://127.0.0.1:12438", "served_model": "second"},
                }},
            })
            with self.assertRaisesRegex(ValueError, "one logical model"):
                runtime._write_preset()

    def test_config_validation_rejects_invalid_cuda_backend_and_model_digest(self):
        from local_ai_hub.config import ConfigError, validate_config

        def canonical(config):
            return {"local_ai_hub": {"config_schema_version": 1}, **config}

        validate_config(canonical({"llama_cpp": {"backend": "cuda", "managed_model_sha256": "a" * 64}}))
        for invalid in ([], None, "CUDA", "bogus"):
            with self.subTest(backend=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {"backend": invalid}}))
        for invalid in (False, None, "A" * 64, "a" * 63, "z" * 64):
            with self.subTest(digest=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {"managed_model_sha256": invalid}}))

        route = {"candidate": {"url": "http://127.0.0.1:12438"}}
        validate_config(canonical({"llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "models": route}}))
        for invalid in (None, "", " candidate", "missing", [], "vision-vl"):
            with self.subTest(logical=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"llama_cpp": {"managed_model_sha256": "a" * 64, "managed_model_logical": invalid, "models": route}}))
        with self.assertRaises(ConfigError):
            validate_config(canonical({"llama_cpp": {"managed_model_logical": "candidate", "models": route}}))
        valid_mixed = {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                       "managed_model_sha256": "a" * 64, "managed_model_logical": "candidate", "models": route}
        validate_config(canonical({"ollama": {"enabled": True}, "llama_cpp": valid_mixed}))
        for invalid in (None, "true", 1):
            with self.subTest(mixed=invalid), self.assertRaises(ConfigError):
                validate_config(canonical({"ollama": {"enabled": True}, "llama_cpp": {**valid_mixed, "managed_with_ollama": invalid}}))
        for key, value in (("mode", "auto"), ("backend", "auto"), ("managed_model_logical", None)):
            with self.subTest(key=key), self.assertRaises(ConfigError):
                validate_config(canonical({"ollama": {"enabled": True}, "llama_cpp": {**valid_mixed, key: value}}))
        with self.assertRaises(ConfigError):
            validate_config(canonical({"ollama": {"enabled": True}, "smart_ollama": {"enabled": True}, "llama_cpp": valid_mixed}))

    def test_custom_managed_model_requires_matching_existing_file_without_downloading_default(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
        ):
            model_bytes = b"local candidate"
            digest = hashlib.sha256(model_bytes).hexdigest()
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_filename": "candidate.gguf", "managed_model_sha256": digest},
            })
            runtime.runtime_dir.mkdir(parents=True)
            runtime.model_dir.mkdir(parents=True)
            binary = runtime.runtime_dir / "llama-server"
            binary.write_bytes(b"server")
            _, asset_digest, _ = runtime.runtime_asset()
            (runtime.runtime_dir / ".runtime-sha256").write_text(asset_digest, encoding="utf-8")
            with patch.object(runtime, "_download") as download:
                with self.assertRaisesRegex(RuntimeError, "managed model"):
                    runtime.provision()
                runtime.model_path.write_bytes(b"wrong")
                with self.assertRaisesRegex(RuntimeError, "managed model"):
                    runtime.provision()
                runtime.model_path.write_bytes(model_bytes)
                self.assertEqual(runtime.provision(), binary)
            download.assert_not_called()

    def test_custom_model_refuses_symlink(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
        ):
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"managed_model_filename": "candidate.gguf", "managed_model_sha256": "a" * 64},
            })
            runtime.runtime_dir.mkdir(parents=True)
            (runtime.runtime_dir / "llama-server").write_bytes(b"server")
            (runtime.runtime_dir / ".runtime-sha256").write_text(runtime.runtime_asset()[1], encoding="utf-8")
            original_is_symlink = Path.is_symlink
            with patch.object(
                Path, "is_symlink",
                lambda candidate: candidate == runtime.model_path or original_is_symlink(candidate),
            ):
                with self.assertRaisesRegex(RuntimeError, "managed model.*link"):
                    runtime.provision()

    def test_cuda_rejects_unsupported_host_and_invalid_backend(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({"server": {"state_dir": temp}, "llama_cpp": {"backend": "cuda"}})
            with patch.object(runtime, "_host_platform", return_value=("win32", "amd64")):
                with self.assertRaisesRegex(RuntimeError, "detected NVIDIA GPU"):
                    runtime.provision()
            for invalid in ([], None, "CUDA", "other"):
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "backend"):
                    LlamaCppManagedRuntime({"llama_cpp": {"backend": invalid}})

    def test_explicit_cuda_provision_installs_both_verified_archives_in_separate_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"backend": "cuda"},
                "_hardware": {"gpus": [{"vendor": "nvidia"}]},
            })
            archives = {}
            for name, member, payload in (
                ("cuda-server.zip", "llama-server.exe", b"server"),
                ("cuda-libs.zip", "cudart64_13.dll", b"runtime"),
            ):
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as bundle:
                    bundle.writestr(member, payload)
                archives[name] = data.getvalue()
            specs = tuple((name, hashlib.sha256(data).hexdigest(), "zip") for name, data in archives.items())
            runtime.model_path.parent.mkdir(parents=True)
            runtime.model_path.write_bytes(b"model")

            def download(url, destination, expected_sha256, max_bytes, timeout):
                data = archives[Path(destination).name]
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected_sha256)
                destination.write_bytes(data)

            with (
                patch.object(runtime, "_host_platform", return_value=("win32", "amd64")),
                patch("local_ai_hub.llama_cpp_runtime.CUDA_WINDOWS_X64", specs),
                patch("local_ai_hub.llama_cpp_runtime.MODEL_SHA256", hashlib.sha256(b"model").hexdigest()),
                patch.object(runtime, "_download", side_effect=download),
            ):
                binary = runtime.provision()
            self.assertEqual(binary.read_bytes(), b"server")
            self.assertEqual((binary.parent / "cudart64_13.dll").read_bytes(), b"runtime")
            self.assertIn("cuda", runtime.runtime_dir.name)
            self.assertEqual(runtime._device_attempts(False)[0][0], "CUDA0")
            (binary.parent / "cudart64_13.dll").unlink()
            with (
                patch.object(runtime, "_host_platform", return_value=("win32", "amd64")),
                patch("local_ai_hub.llama_cpp_runtime.CUDA_WINDOWS_X64", specs),
                patch("local_ai_hub.llama_cpp_runtime.MODEL_SHA256", hashlib.sha256(b"model").hexdigest()),
                patch.object(runtime, "_download", side_effect=download),
            ):
                runtime.provision()
            self.assertEqual((binary.parent / "cudart64_13.dll").read_bytes(), b"runtime")

    def test_cuda_provision_omits_cpu_variants_not_enabled_by_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"backend": "cuda"},
                "_hardware": {"gpus": [{"vendor": "nvidia"}]},
            })
            archives = {}
            for name, members in (
                ("cuda-server.zip", {
                    "llama-server.exe": b"server",
                    "ggml-cpu-x64.dll": b"generic",
                    "ggml-cpu-haswell.dll": b"avx2",
                    "ggml-cpu-alderlake.dll": b"avx-vnni",
                    "ggml-cpu-zen4.dll": b"avx512",
                }),
                ("cuda-libs.zip", {"cudart64_13.dll": b"runtime"}),
            ):
                data = io.BytesIO()
                with zipfile.ZipFile(data, "w") as bundle:
                    for member, payload in members.items():
                        bundle.writestr(member, payload)
                archives[name] = data.getvalue()
            specs = tuple((name, hashlib.sha256(data).hexdigest(), "zip") for name, data in archives.items())
            runtime.model_path.parent.mkdir(parents=True)
            runtime.model_path.write_bytes(b"model")

            def download(_url, destination, expected_sha256, _max_bytes, timeout):
                data = archives[Path(destination).name]
                self.assertEqual(hashlib.sha256(data).hexdigest(), expected_sha256)
                destination.write_bytes(data)

            with (
                patch.object(runtime, "_host_platform", return_value=("win32", "amd64")),
                patch("local_ai_hub.llama_cpp_runtime.CUDA_WINDOWS_X64", specs),
                patch("local_ai_hub.llama_cpp_runtime.MODEL_SHA256", hashlib.sha256(b"model").hexdigest()),
                patch("local_ai_hub.llama_cpp_runtime._windows_avx512f_available", return_value=False),
                patch.object(runtime, "_download", side_effect=download),
            ):
                binary = runtime.provision()
                self.assertEqual((binary.parent / "ggml-cpu-x64.dll").read_bytes(), b"generic")
                self.assertEqual((binary.parent / "ggml-cpu-haswell.dll").read_bytes(), b"avx2")
                self.assertFalse((binary.parent / "ggml-cpu-alderlake.dll").exists())
                self.assertFalse((binary.parent / "ggml-cpu-zen4.dll").exists())

                (binary.parent / "ggml-cpu-zen4.dll").write_bytes(b"stale installed variant")
                runtime.provision()
                self.assertFalse((binary.parent / "ggml-cpu-zen4.dll").exists())

    def test_backend_selection_is_explicit_and_ollama_has_precedence(self):
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": True}, "llama_cpp": {"mode": "on"}}), "ollama")
        self.assertFalse(llama_cpp_managed_selected({"ollama": {"enabled": True}, "llama_cpp": {"mode": "on"}}))
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}}), "llama.cpp (managed)")
        self.assertTrue(llama_cpp_managed_selected({"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}}))
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": False}, "llama_cpp": {"mode": "auto"}}), "llama.cpp (external, auto-detect)")
        self.assertEqual(llama_cpp_backend_selection({"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}), "disabled")

    def test_runtime_assets_are_pinned_and_unsupported_platforms_fail(self):
        self.assertEqual(LlamaCppManagedRuntime.runtime_asset("win32", "amd64")[0], "llama-b10964-bin-win-cpu-x64.zip")
        self.assertEqual(LlamaCppManagedRuntime.runtime_asset("darwin", "arm64")[0], "llama-b10964-bin-macos-arm64.tar.gz")
        with self.assertRaisesRegex(RuntimeError, "not supported"):
            LlamaCppManagedRuntime.runtime_asset("freebsd", "x86_64")
        with (
            patch.object(LlamaCppManagedRuntime, "_host_platform", return_value=("linux", "x86_64")),
            patch("local_ai_hub.llama_cpp_runtime.platform.freedesktop_os_release", return_value={"ID": "debian"}),
            self.assertRaisesRegex(RuntimeError, "requires Ubuntu"),
        ):
            LlamaCppManagedRuntime.runtime_asset()

    def test_download_requires_expected_sha256_and_removes_partial_files(self):
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp) / "artifact.bin"
            payload = b"verified runtime bytes"
            with patch("local_ai_hub.llama_cpp_runtime.urlopen", return_value=io.BytesIO(payload)):
                LlamaCppManagedRuntime._download("https://example.invalid/artifact", destination, hashlib.sha256(payload).hexdigest(), 100, 1)
            self.assertEqual(destination.read_bytes(), payload)
            destination.unlink()
            with patch("local_ai_hub.llama_cpp_runtime.urlopen", return_value=io.BytesIO(payload)):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    LlamaCppManagedRuntime._download("https://example.invalid/artifact", destination, "0" * 64, 100, 1)
            self.assertFalse(destination.exists())
            self.assertFalse(destination.with_name(destination.name + ".part").exists())

    def test_archive_extraction_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            archive = Path(temp) / "malicious.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../outside.txt", "bad")
            with self.assertRaisesRegex(RuntimeError, "Unsafe path"):
                LlamaCppManagedRuntime._extract(archive, Path(temp) / "extract", "zip")
            self.assertFalse((Path(temp) / "outside.txt").exists())

    def test_preset_maps_configured_text_aliases_to_verified_default_model(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "models": {"fast_code": "qwen2.5-coder:1.5b"},
                "llama_cpp": {"models": {
                    "qwen2.5-coder:1.5b": {"served_model": "hub-qwen-15", "url": "http://127.0.0.1:12438"},
                    "qwen2.5-coder:3b": {"served_model": "hub-qwen-3", "url": "http://127.0.0.1:12438"},
                    "qwen3-vl:4b": {"served_model": "hub-qwen-vl", "url": "http://127.0.0.1:12438"},
                }},
            })
            runtime._write_preset()
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("[hub-qwen-15]", preset)
            self.assertIn("[hub-qwen-3]", preset)
            self.assertNotIn("[hub-qwen-vl]", preset)
            model_path = runtime.model_path.resolve().as_posix()
            self.assertIn(f"model = {model_path}", preset)
            self.assertNotIn(f'model = "{model_path}"', preset)
            self.assertIn("load-on-startup = true", preset)
            self.assertIn("load-on-startup = false", preset)
            runtime._write_preset(device="SYCL0")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn(
                "[*]\nn-gpu-layers = 99\ndevice = SYCL0\n"
                "cache-type-k = q4_0\ncache-type-v = q4_0\nmodels-max = 1",
                preset,
            )
            runtime._write_preset(device="none")
            preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
            self.assertIn("device = none", preset)

    def test_vision_route_requires_explicit_feature_and_model_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "features": {"local_vision": True},
                "models": {"vision": "qwen3-vl:4b"},
                "llama_cpp": {"models": {
                    "qwen2.5-coder:1.5b": {"served_model": "hub-qwen-15"},
                    "qwen3-vl:4b": {"served_model": "hub-qwen-vl"},
                }},
            })

            _port, routes = runtime._configured_routes()

            self.assertIn(("hub-qwen-vl", "qwen3-vl:4b"), routes)
            self.assertIn(("hub-qwen-15", "qwen2.5-coder:1.5b"), routes)

    def test_intel_start_retries_on_cpu_after_sycl_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "_hardware": {"gpus": [{"vendor": "Intel", "name": "Intel Arc"}]},
                "models": {"fast_code": "qwen2.5-coder:1.5b"},
                "llama_cpp": {"mode": "on", "startup_timeout_seconds": 3, "models": {
                    "qwen2.5-coder:1.5b": {"served_model": "hub-qwen-15", "url": "http://127.0.0.1:12438"},
                }},
            })
            processes = []

            class FakeProc:
                def __init__(self, pid):
                    self.pid = pid
                    self.wait_calls = 0

                def poll(self):
                    return None

                def wait(self, timeout=None):
                    self.wait_calls += 1
                    return -9

            def fake_popen(*_args, **_kwargs):
                process = FakeProc(42 + len(processes))
                processes.append(process)
                return process

            with (
                patch.object(runtime, "is_online", return_value=False),
                patch.object(runtime, "provision", return_value=runtime.runtime_dir / "bin" / "llama-server.exe"),
                patch.object(runtime, "_find_server", return_value=runtime.runtime_dir / "bin" / "llama-server.exe"),
                patch.object(runtime, "_device_attempts", return_value=[("SYCL0", 0.1), ("none", 0.1)]),
                patch.object(runtime, "_write_preset") as write_preset,
                patch.object(runtime, "_ready", side_effect=[False, True]),
                patch("local_ai_hub.llama_cpp_runtime.popen_managed", side_effect=fake_popen) as popen,
                patch("local_ai_hub.llama_cpp_runtime.read_process_identity", return_value={"creation_identity": 7}),
                patch("local_ai_hub.llama_cpp_runtime.find_listening_pid", side_effect=lambda _port: 43),
                patch("local_ai_hub.llama_cpp_runtime.terminate_tree", return_value=True),
            ):
                self.assertTrue(runtime.ensure_running())
            self.assertEqual(popen.call_count, 2)
            self.assertEqual(popen.call_args_list[0].args[0][-1], "SYCL0")
            self.assertEqual(popen.call_args_list[0].kwargs["env"]["GGML_SYCL_ENABLE_VMM"], "0")
            self.assertEqual(popen.call_args_list[1].args[0][-1], "none")
            self.assertNotIn("env", popen.call_args_list[1].kwargs)
            self.assertEqual(write_preset.call_args_list, [call(device="SYCL0"), call(device="none")])
            self.assertEqual(processes[0].wait_calls, 1)
            self.assertEqual(runtime.mode_path.read_text(encoding="utf-8"), "none")

    def test_intel_sycl_attempt_uses_bounded_configured_startup_window(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"startup_timeout_seconds": 240},
            })
            self.assertEqual(runtime._device_attempts(True), [("SYCL0", 180.0), ("none", 240.0)])
            self.assertEqual(runtime._device_attempts(False), [("none", 240.0)])

            runtime.llama_config["startup_timeout_seconds"] = 90
            self.assertEqual(runtime._device_attempts(True), [("SYCL0", 90.0), ("none", 90.0)])

    def test_openvino_intel_gpu_inventory_enables_sycl_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {"startup_timeout_seconds": 240},
                "_hardware": {
                    "gpus": [],
                    "openvino_gpu_devices": [{
                        "vendor": "intel",
                        "device": "GPU",
                        "name": "Intel(R) Arc(TM) Graphics (iGPU)",
                    }],
                },
            })
            with patch("local_ai_hub.llama_cpp_runtime.os.name", "nt"):
                intel_gpu = runtime._intel_windows_gpu_available()
            self.assertTrue(intel_gpu)
            self.assertEqual(runtime._device_attempts(intel_gpu), [("SYCL0", 180.0), ("none", 240.0)])

    def test_install_and_update_guidance_share_provider_selection_policy(self):
        for relative in ("docs/INSTALLATION.md", "docs/OPERATIONS.md", "docs/INSTALL_PROMPT.md", "docs/UPDATE_PROMPT.md", "docs/LLAMA_CPP_SYCL.md"):
            guidance = (ROOT / relative).read_text(encoding="utf-8").lower()
            self.assertIn('llama_cpp.mode = "on"', guidance, relative)
            self.assertIn('"auto"', guidance, relative)
            self.assertNotIn("never installs or starts llama.cpp automatically", guidance, relative)


    def test_ensure_model_aborts_when_cancel_check_raises(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }})

        def cancel_check():
            raise RuntimeError("cancel state unavailable")

        with patch.object(router, "_healthy", return_value=False) as health:
            self.assertFalse(router.ensure_model("candidate", timeout=1, should_stop=cancel_check))
        health.assert_not_called()

    def test_request_stream_preempts_when_cancel_check_raises(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }})

        def cancel_check():
            raise RuntimeError("cancel state unavailable")

        with patch.object(router, "ensure_model", return_value=False) as load:
            result = router.request_stream(
                "/api/chat", {"model": "candidate", "messages": []}, None,
                timeout=1, should_stop=cancel_check,
            )
        self.assertTrue(result.get("preempted"))
        load.assert_not_called()

    def test_unload_model_preserves_recovery_state_when_cancel_check_raises(self):
        from local_ai_hub.llama_cpp import LlamaCppRouter

        router = LlamaCppRouter({"llama_cpp": {
            "mode": "on",
            "models": {"candidate": {"url": "http://127.0.0.1:12438", "served_model": "fp4"}},
        }})
        recovery = {"served_model": "fp4", "recovery_original_alias": "original"}
        details = {"model": "candidate"}
        router._active_recoveries["candidate"] = recovery
        router._models["__loaded_details__"] = details

        def cancel_check():
            raise RuntimeError("cancel state unavailable")

        with patch.object(router, "_unload_model_once", return_value=False) as unload:
            self.assertFalse(router.unload_model(
                "candidate", should_stop=cancel_check, deadline=time.monotonic() + 1,
            ))
        unload.assert_not_called()
        self.assertIs(router._active_recoveries["candidate"], recovery)
        self.assertIs(router._models["__loaded_details__"], details)

    def test_cpu_route_rejects_earlier_model_entry_on_different_port(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {
                        "first": {"url": "http://127.0.0.1:12438"},
                        "second": {"url": "http://127.0.0.1:12439"},
                    },
                },
            })
            process = SimpleNamespace(pid=8123, poll=lambda: None)
            expected_process_identity = {"creation_identity": 991}
            runtime._managed_process = process
            runtime._managed_process_identity = expected_process_identity
            runtime._managed_device = "none"
            runtime.pid_path.parent.mkdir(parents=True, exist_ok=True)
            runtime.pid_path.write_text(str(process.pid), encoding="utf-8")
            runtime.mode_path.write_text("none", encoding="utf-8")
            runtime._intel_windows_gpu_available = lambda: False
            identity = (process.pid, expected_process_identity["creation_identity"])
            with patch("local_ai_hub.llama_cpp_runtime.read_process_identity", return_value=expected_process_identity), patch(
                "local_ai_hub.llama_cpp_runtime.find_listening_pid",
                side_effect=lambda port: process.pid if port == 12439 else 7777,
            ):
                self.assertFalse(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12438/v1/chat/completions", ("127.0.0.1", 12439),
                ))
                self.assertFalse(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12439/v1/chat/completions", ("127.0.0.1", 12438),
                ))
                self.assertFalse(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12439/v1/chat/completions", ("::1", 12439),
                ))
                self.assertTrue(runtime.verify_inference_endpoint(
                    identity, "none", "http://127.0.0.1:12439/v1/chat/completions", ("127.0.0.1", 12439),
                ))

    def test_prepare_rejects_model_on_foreign_port_before_any_request(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected

        with tempfile.TemporaryDirectory() as temp:
            foreign_listener = socket.socket()
            foreign_listener.bind(("127.0.0.1", 0))
            foreign_listener.listen(1)
            foreign_listener.settimeout(0.2)
            foreign_port = foreign_listener.getsockname()[1]
            with socket.socket() as managed_probe:
                managed_probe.bind(("127.0.0.1", 0))
                managed_port = managed_probe.getsockname()[1]
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto",
                    "models": {
                        "first": {"url": f"http://127.0.0.1:{foreign_port}"},
                        "second": {"url": f"http://127.0.0.1:{managed_port}"},
                    },
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            try:
                with scoped_required_inference_device("none"), self.assertRaises(ModelPreparationAdmissionRejected):
                    runtime.prepare_model("first", unload_others=False, deadline=time.monotonic() + 1.0)
                with self.assertRaises(socket.timeout):
                    foreign_listener.accept()
            finally:
                foreign_listener.close()

    def test_cpu_prepare_does_not_fall_back_to_ollama_when_managed_load_fails(self):
        from local_ai_hub.ollama import ModelPreparationAdmissionRejected

        with tempfile.TemporaryDirectory() as temp:
            runtime = OllamaRuntime({
                "server": {"state_dir": temp, "ollama_url": "http://127.0.0.1:11434"},
                "ollama": {"enabled": False},
                "llama_cpp": {
                    "mode": "on", "backend": "auto", "fallback_to_ollama": True,
                    "models": {"candidate": {"url": "http://127.0.0.1:12438"}},
                },
            })
            runtime.llama_cpp_managed._intel_windows_gpu_available = lambda: False
            with scoped_required_inference_device("none"), patch.object(
                runtime.llama_cpp, "ensure_model", return_value=False,
            ) as load, patch.object(runtime, "ensure_running") as ensure_ollama:
                with self.assertRaises(ModelPreparationAdmissionRejected) as exc:
                    runtime.prepare_model("candidate", deadline=time.monotonic() + 1.0)
            self.assertEqual(exc.exception.admission["reason"], "inference_route_unavailable")
            load.assert_called_once()
            ensure_ollama.assert_not_called()

    def test_normal_managed_gpu_start_does_not_require_cpu_route_identity_probe(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {
                    "mode": "on", "backend": "cuda", "managed_with_ollama": True,
                    "models": {"candidate": {"url": "http://127.0.0.1:12438"}},
                },
            })
            process = SimpleNamespace(pid=43, poll=lambda: None)
            with (
                patch.object(runtime, "is_online", return_value=False),
                patch.object(runtime, "provision", return_value=runtime.runtime_dir),
                patch.object(runtime, "_find_server", return_value=runtime.runtime_dir / "llama-server.exe"),
                patch.object(runtime, "_ready", return_value=True),
                patch("local_ai_hub.llama_cpp_runtime.popen_managed", return_value=process),
                patch("local_ai_hub.llama_cpp_runtime.read_process_identity", return_value=None),
                patch("local_ai_hub.llama_cpp_runtime.find_listening_pid", return_value=None),
            ):
                self.assertTrue(runtime.ensure_running())
            self.assertEqual(runtime.mode_path.read_text(encoding="utf-8"), "CUDA0")
            self.assertIs(runtime._managed_process, process)

    def test_cpu_route_rejects_changed_listener_before_sending(self):
        from contextlib import contextmanager
        from urllib.request import Request
        from local_ai_hub.llama_cpp import _ManagedInferenceRouteViolation, _open_managed_route_response

        class FakeRuntime:
            @contextmanager
            def inference_route_guard(self, _device, *, deadline, should_stop=None):
                yield {"identity": (1, 2), "stable": True}

            def verify_inference_endpoint(self, _identity, _device, _url, peer):
                return False

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        received: list[bytes] = []

        def accept_and_read():
            conn, _address = listener.accept()
            with conn:
                received.append(conn.recv(4096))

        worker = threading.Thread(target=accept_and_read, daemon=True)
        worker.start()
        try:
            request = Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=b"payload")
            with scoped_required_inference_device("none"), pytest.raises(_ManagedInferenceRouteViolation) as exc:
                with _open_managed_route_response(FakeRuntime(), request, time.monotonic() + 2, None):
                    self.fail("route verification must reject the socket before sending")
            self.assertFalse(exc.value.request_sent)
        finally:
            listener.close()
            worker.join(timeout=1)
        self.assertEqual(received, [b""])

    def test_cpu_route_rejects_http_proxy_peer_before_sending(self):
        from urllib.request import Request
        from local_ai_hub.llama_cpp import _ManagedInferenceRouteViolation, _open_managed_route_response

        with tempfile.TemporaryDirectory() as temp:
            proxy_listener = socket.socket()
            proxy_listener.bind(("127.0.0.1", 0))
            proxy_listener.listen(1)
            proxy_listener.settimeout(1)
            proxy_port = proxy_listener.getsockname()[1]
            with socket.socket() as managed_probe:
                managed_probe.bind(("127.0.0.1", 0))
                managed_port = managed_probe.getsockname()[1]
            runtime = LlamaCppManagedRuntime({
                "server": {"state_dir": temp},
                "llama_cpp": {
                    "mode": "on", "models": {
                        "candidate": {"url": f"http://127.0.0.1:{managed_port}"},
                    },
                },
            })
            process = SimpleNamespace(pid=9123, poll=lambda: None)
            process_identity = {"creation_identity": 991}
            runtime._managed_process = process
            runtime._managed_process_identity = process_identity
            runtime._managed_device = "none"
            runtime.pid_path.write_text(str(process.pid), encoding="utf-8")
            runtime.mode_path.write_text("none", encoding="utf-8")
            received: list[bytes] = []

            def accept_and_read():
                try:
                    conn, _address = proxy_listener.accept()
                except socket.timeout:
                    received.append(b"no connection")
                    return
                with conn:
                    received.append(conn.recv(4096))

            worker = threading.Thread(target=accept_and_read, daemon=True)
            worker.start()
            try:
                req = Request(f"http://127.0.0.1:{managed_port}/models/load", data=b"payload")
                with patch("local_ai_hub.llama_cpp._http_proxy_for_url", return_value=("127.0.0.1", proxy_port, None)), patch(
                    "local_ai_hub.llama_cpp_runtime.read_process_identity", return_value=process_identity,
                ), patch(
                    "local_ai_hub.llama_cpp_runtime.find_listening_pid", return_value=process.pid,
                ), scoped_required_inference_device("none"), pytest.raises(_ManagedInferenceRouteViolation) as exc:
                    with _open_managed_route_response(runtime, req, time.monotonic() + 2, None):
                        self.fail("proxy must be rejected before request bytes are sent")
                self.assertFalse(exc.value.request_sent)
            finally:
                worker.join(timeout=1.5)
                proxy_listener.close()
            self.assertEqual(received, [b"no connection"])

    def test_cpu_route_redirect_violation_retains_first_send_state(self):
        from contextlib import contextmanager
        from urllib.parse import urlsplit
        from urllib.request import Request
        from local_ai_hub.llama_cpp import (
            _ManagedInferenceRouteViolation,
            _open_managed_route_response,
        )

        @contextmanager
        def fake_guard(_device, *, deadline, should_stop=None):
            yield {"identity": (1, 2), "stable": True}

        class FakeRuntime:
            inference_route_guard = staticmethod(fake_guard)

            @staticmethod
            def verify_inference_endpoint(_identity, _device, url, peer):
                return urlsplit(url).port == 12345 and peer[1] == 12345

        @contextmanager
        def redirecting_transport(request, deadline, should_stop, *, before_send=None):
            assert before_send is not None
            before_send("http://127.0.0.1:12345/v1/chat/completions", ("127.0.0.1", 12345))
            before_send("http://127.0.0.1:12346/v1/chat/completions", ("127.0.0.1", 12346))
            yield None

        req = Request("http://127.0.0.1:12345/v1/chat/completions", data=b"payload")
        with patch("local_ai_hub.llama_cpp._open_interruptible_response", redirecting_transport), scoped_required_inference_device("none"), pytest.raises(
            _ManagedInferenceRouteViolation,
        ) as exc:
            with _open_managed_route_response(FakeRuntime(), req, time.monotonic() + 1, None):
                self.fail("redirect to an unverified endpoint must be rejected")
        self.assertTrue(exc.value.request_sent)

    def test_cpu_route_recovery_attempt_inherits_prior_send_state(self):
        from contextlib import contextmanager
        from urllib.request import Request
        from local_ai_hub.llama_cpp import (
            _MANAGED_ROUTE_SEND_STATE,
            _ManagedInferenceRouteViolation,
            LlamaCppRouter,
            _open_managed_route_response,
        )

        class FakeRuntime:
            @staticmethod
            @contextmanager
            def inference_route_guard(_device, *, deadline, should_stop=None):
                yield None

            @staticmethod
            def recovery_entry(_model):
                return {"served_model": "reduced", "context_length": 2048,
                        "recovery_original_context": 4096}

        router = LlamaCppRouter({
            "llama_cpp": {"mode": "on", "models": {
                "candidate": {"url": "http://127.0.0.1:12438", "context_length": 4096},
            }},
        }, managed_runtime=FakeRuntime())
        calls = 0

        def attempt(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            state = _MANAGED_ROUTE_SEND_STATE.get()
            assert isinstance(state, dict)
            if calls == 1:
                state["request_sent"] = True
                return {"error": "out of memory"}
            assert state["request_sent"] is True
            try:
                with _open_managed_route_response(
                    router.managed_runtime,
                    Request("http://127.0.0.1:12438/v1/chat/completions", data=b"retry"),
                    time.monotonic() + 1, None,
                ):
                    pass
            except _ManagedInferenceRouteViolation as exc:
                return {"request_not_sent": not exc.request_sent,
                        "outcome_unknown": exc.request_sent}
            raise AssertionError("recovery should fail closed before sending")

        with scoped_required_inference_device("none"), patch.object(
            router, "_request_stream_once", side_effect=attempt,
        ), patch.object(router, "_quiesce_for_recovery", return_value=True), patch(
            "local_ai_hub.llama_cpp.fit_recovered_context",
            return_value=({"model": "candidate", "messages": []}, {"recovered": True}),
        ):
            result = router.request_stream(
                "/api/chat", {"model": "candidate", "messages": []}, None, timeout=1,
            )
        self.assertEqual(calls, 2)
        self.assertFalse(result["request_not_sent"])
        self.assertTrue(result["outcome_unknown"])


if __name__ == "__main__":
    unittest.main()


def test_managed_server_discovery_respects_target_platform_and_rejects_symlinks(tmp_path):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}})
    runtime.runtime_dir.mkdir(parents=True)
    win_binary = runtime.runtime_dir / "llama-server.exe"
    linux_binary = runtime.runtime_dir / "llama-server"
    win_binary.write_bytes(b"windows server")
    linux_binary.write_bytes(b"linux server")
    with patch.object(runtime, "_host_platform", return_value=("win32", "amd64")):
        assert runtime._find_server(runtime.runtime_dir) == win_binary
    with patch.object(runtime, "_host_platform", return_value=("linux", "x86_64")):
        assert runtime._find_server(runtime.runtime_dir) == linux_binary
    link = tmp_path / "symlink-bin"
    link.mkdir()
    target = tmp_path / "external"
    target.write_bytes(b"external payload")
    try:
        (link / "llama-server").symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is unavailable on this platform")
    with patch.object(runtime, "_host_platform", return_value=("linux", "x86_64")):
        assert runtime._find_server(link) is None
