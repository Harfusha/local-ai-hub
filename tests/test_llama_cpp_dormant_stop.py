"""Read-only dormant lazy CUDA ownership: no native process or network."""
from __future__ import annotations

import contextlib
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import llama_cpp_runtime as module
from local_ai_hub import ollama as ollama_module


URL = "http://127.0.0.1:12438"
NATIVE = 8123
SUPERVISOR = 8122


class DormantStopTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name).resolve()
        self.runtime = object.__new__(module.LlamaCppManagedRuntime)
        self.runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {
            "mode": "on", "backend": "cuda", "lazy_load_models": True,
            "fallback_to_ollama": False, "allow_cpu_fallback": False,
            "managed_with_ollama": False, "managed_model_logicals": ["candidate"],
            "models": {"candidate": {"url": URL, "model_filename": "candidate.gguf",
                                     "model_sha256": "a" * 64}},
        }}
        self.runtime.llama_config = self.runtime.config["llama_cpp"]
        self.runtime.state_dir = self.state
        self.runtime.runtime_dir = self.state / "runtime" / "llama.cpp-fixture"
        self.runtime.pid_path = self.state / "llama.cpp.managed.pid"
        self.runtime._lock = threading.RLock()
        self.runtime._configured_routes = lambda: (12438, [("alias", "candidate")])
        for name in ("_managed_process", "_managed_process_identity", "_managed_device",
                     "_recovery_process", "_owned_startup_generation", "_preprocessing_igpu",
                     "_preprocessing_cuda", "_preprocessing_cpu"):
            setattr(self.runtime, name, None)
        self.runtime._startup_attempted = False
        self.runtime._startup_cleanup_confirmed = False
        self.bound = []
        self.alive = {NATIVE: False, SUPERVISOR: False}
        self.bind_hook = lambda: None
        owner = self

        class Probe:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False
            def setsockopt(self, *_):
                pass
            def bind(self, address):
                owner.bound.append(address)
                owner.bind_hook()

        fake_socket = SimpleNamespace(AF_INET=socket.AF_INET, SOCK_STREAM=socket.SOCK_STREAM,
                                      SOL_SOCKET=socket.SOL_SOCKET, SO_EXCLUSIVEADDRUSE=1,
                                      socket=lambda *_: Probe())
        for patcher in (
            patch.object(module, "socket", fake_socket),
            patch.object(module, "process_is_alive", lambda pid: self.alive.get(pid)),
            patch.object(module, "pid_alive", lambda pid: self.alive.get(pid) is not False),
            patch.object(module, "terminate_tree", side_effect=AssertionError("no termination allowed")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def receipt(self, kind):
        identity_type = {"win32": "windows_creation_filetime_100ns",
                         "linux": "linux_proc_starttime_ticks",
                         "darwin": "darwin_proc_bsdinfo_start_time_usec"}[sys.platform]
        owner = {"pid": SUPERVISOR, "executable": str(self.state / "python.exe"),
                 "creation_identity": 10, "creation_identity_type": identity_type,
                 "state_dir": str(self.state), "role": "supervisor"}
        native = {"pid": NATIVE, "executable": str(self.runtime.runtime_dir / "llama-server.exe"),
                  "creation_identity": 20, "creation_identity_type": identity_type}
        r = {"supervisor": owner, "native": native, "device": "CUDA0", "url": URL}
        if kind == "vision-owner":
            r["preset"] = {"route": "a" * 64, "preset_sha256": "b" * 64,
                           "preset_stat": [1, 2, 3, 4, 5, 6],
                           "assets": {key: {"filename": key + ".gguf", "sha256": "c" * 64,
                                             "stat": [1, 2, 3, 4, 5]}
                                      for key in ("model_filename", "mmproj_filename")}}
        else:
            r.update(schema_version=1, artifacts={"route": "a" * 64, "preset_sha256": "b" * 64,
                                                   "executable_stat": [1, 2, 3, 4, 5]})
            if kind == "residency":
                r["models"] = {"candidate": {"alias": "alias", "digest": "c" * 64,
                                             "stat": [1, 2, 3, 4, 5, 6]}}
        return r

    def write(self, kind, value=None):
        path = self.state / f"llama.cpp.{kind}.json"
        data = json.dumps(self.receipt(kind) if value is None else value).encode()
        path.write_bytes(data)
        return path, data

    def test_absence_is_success_and_does_not_change_inventory(self):
        (self.state / "llama.cpp.managed-mode").write_text("CUDA0")
        self.assertTrue(self.runtime.stop())
        self.assertIsNotNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.assertEqual(self.bound, [("127.0.0.1", 12438)] * 2)

    def test_terminal_receipts_allow_inventory_and_stop_without_changing_bytes(self):
        rows = [self.write("residency"), self.write("vision-owner")]
        self.assertTrue(self.runtime.stop())
        self.assertEqual(self.bound, [("127.0.0.1", 12438)])
        self.assertIsNotNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        rows.append(self.write("inventory-owner"))
        self.assertIsNotNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.assertEqual(self.bound, [("127.0.0.1", 12438)] * 3)
        for path, data in rows:
            self.assertEqual(path.read_bytes(), data)

    def test_each_recorded_live_or_unknown_process_fails_closed(self):
        self.write("vision-owner")
        for pid in (NATIVE, SUPERVISOR):
            for value in (True, None):
                with self.subTest(pid=pid, value=value):
                    self.alive[pid] = value
                    self.assertFalse(self.runtime.stop())
                    self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
                    self.alive[pid] = False
        self.assertEqual(self.bound, [])

    def test_wrong_or_malformed_historical_receipt_fails_closed(self):
        cases = []
        for field, value in (("url", "http://127.0.0.1:11434"), ("device", "none"), ("preset", {})):
            r = self.receipt("vision-owner"); r[field] = value; cases.append(r)
        for group, field, value in (
            ("native", "pid", True), ("native", "pid", SUPERVISOR),
            ("native", "creation_identity", 1), ("native", "creation_identity_type", "unknown"),
            ("native", "executable", str(self.state / "foreign" / "llama-server.exe")),
            ("supervisor", "role", "hub"), ("supervisor", "state_dir", str(self.state / "foreign")),
            ("supervisor", "executable", str(self.state / "foreign.exe")),
            ("supervisor", "command", False), ("supervisor", "unexpected", {}),
            ("native", "command", {}), ("native", "unexpected", None),
            ("native", "command", ""), ("supervisor", "command", ""),
        ):
            r = self.receipt("vision-owner"); r[group][field] = value; cases.append(r)
        for key in ("preset_stat", "asset_stat"):
            r = self.receipt("vision-owner")
            if key == "preset_stat":
                r["preset"]["preset_stat"] = [0] * 6
            else:
                r["preset"]["assets"]["model_filename"]["stat"] = [0] * 5
            cases.append(r)
        # A nonzero timestamp is not an asset size.
        r = self.receipt("vision-owner")
        r["preset"]["assets"]["model_filename"]["stat"] = [0, 1, 2, 3, 4]
        cases.append(r)
        r = self.receipt("vision-owner")
        r["preset"]["preset_stat"] = [1, 2, 0, 4, 5, 6]
        cases.append(r)
        for index, value in enumerate(cases):
            with self.subTest(index=index):
                path, data = self.write("vision-owner", value)
                self.assertFalse(self.runtime.stop())
                self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
                self.assertEqual(path.read_bytes(), data)
        path, _ = self.write("vision-owner")
        for raw in (b"{", b'{"device":"CUDA0","device":"CUDA0"}', b"x" * 65537):
            path.write_bytes(raw)
            self.assertFalse(self.runtime.stop())
            self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
            self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.bound, [])

    def test_optional_producer_command_is_typed_and_supported(self):
        r = self.receipt("vision-owner")
        r["native"]["command"] = "llama-server"
        r["supervisor"]["command"] = "python"
        self.write("vision-owner", r)
        self.assertTrue(self.runtime.stop())

    def test_linked_or_unavailable_metadata_is_not_absence(self):
        path, data = self.write("residency")
        original_lstat = Path.lstat
        def unavailable(value):
            if value == path:
                raise PermissionError("fixture")
            return original_lstat(value)
        with patch.object(Path, "lstat", unavailable):
            self.assertFalse(self.runtime.stop())
            self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.assertEqual(path.read_bytes(), data)
        path.unlink()
        target, original = self.write("vision-owner")
        try:
            path.symlink_to(target)
        except (OSError, NotImplementedError):
            return  # Nonprivileged Windows cannot always create a test symlink.
        self.assertFalse(self.runtime.stop())
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.assertTrue(path.is_symlink())
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.bound, [])

    def test_race_busy_and_live_state_do_not_claim_dormant(self):
        path, data = self.write("residency")
        self.bind_hook = lambda: path.write_bytes(data + b" ")
        self.assertFalse(self.runtime.stop())
        path.write_bytes(data)
        self.bind_hook = lambda: self.alive.__setitem__(NATIVE, True)
        self.assertFalse(self.runtime.stop())
        self.alive[NATIVE] = False
        self.bind_hook = lambda: (_ for _ in ()).throw(OSError("busy"))
        self.assertFalse(self.runtime.stop())
        self.bind_hook = lambda: None
        self.runtime._managed_process = SimpleNamespace(pid=NATIVE)
        self.assertFalse(self.runtime.stop())
        self.runtime._managed_process = None
        self.runtime._startup_attempted = True
        self.assertFalse(self.runtime.stop())

    def test_terminal_inventory_rechecks_each_marker_and_socket_fence(self):
        residency, original = self.write("residency")
        vision, vision_bytes = self.write("vision-owner")
        self.bind_hook = lambda: residency.write_bytes(original + b" ")
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        residency.write_bytes(original)
        self.bind_hook = lambda: self.alive.__setitem__(NATIVE, True)
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.alive[NATIVE] = False
        self.bind_hook = lambda: (_ for _ in ()).throw(OSError("busy"))
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.bind_hook = lambda: None
        self.runtime._startup_attempted = True
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.runtime._startup_attempted = False
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(
            URL, ("candidate",), should_stop=lambda: True))
        self.runtime.pid_path.write_text(str(NATIVE))
        self.assertIsNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.runtime.pid_path.unlink()
        self.assertIsNotNone(self.runtime.dormant_inventory_observed_at(URL, ("candidate",)))
        self.assertEqual(residency.read_bytes(), original)
        self.assertEqual(vision.read_bytes(), vision_bytes)

    def test_active_pid_marker_and_wrong_route_still_refuse(self):
        self.runtime.pid_path.write_text(str(NATIVE))
        self.alive[NATIVE] = True
        self.assertFalse(self.runtime.stop())
        self.assertEqual(self.runtime.pid_path.read_text(), str(NATIVE))
        self.runtime.pid_path.unlink()
        self.runtime.llama_config["managed_with_ollama"] = True
        self.assertFalse(self.runtime.stop())
        self.assertEqual(self.bound, [])

    def test_external_ollama_is_never_contacted_and_old_owned_pid_cleanup_preserved(self):
        self.write("residency")
        self.write("vision-owner")
        runtime = object.__new__(ollama_module.OllamaRuntime)
        runtime.config = self.runtime.config
        runtime.llama_cpp_managed = self.runtime
        runtime._meta_cache = {}; runtime._meta_cache_at = {}
        runtime._ensure_lock = threading.RLock()
        runtime._managed_process = None
        runtime.managed_owner_path = self.state / "ollama.owner.json"
        runtime.managed_pid_path = self.state / "ollama.managed.pid"
        runtime.managed_lock_path = self.state / "ollama.managed.lock"
        runtime.state_dir = self.state
        runtime.managed_name = "ollama"
        runtime.managed_pid_path.write_text("8124")
        runtime.managed_lock_path.write_text("x")

        @contextlib.contextmanager
        def lock(_):
            yield True

        with patch.object(ollama_module, "managed_process_lock", lock), patch.object(
            ollama_module, "pid_alive", return_value=False
        ), patch.object(
            ollama_module, "terminate_job_object", side_effect=AssertionError("no foreign stop")
        ), patch.object(
            runtime, "request", side_effect=AssertionError("no external request")
        ):
            self.assertTrue(runtime.stop_managed_server())
        self.assertFalse(runtime.managed_pid_path.exists())
        self.assertTrue(runtime.managed_lock_path.exists())


if __name__ == "__main__":
    unittest.main()
