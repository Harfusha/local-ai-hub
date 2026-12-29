"""Inkling2 v0.11 dry-plan pinned spill is physical RAM, never file-backed.

All plans/receipts/processes are synthetic. No file weights, CUDA or provider.
"""
from copy import deepcopy
from dataclasses import replace
import io
import json
from pathlib import Path
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_ai_hub import basalt_runtime as rt
from local_ai_hub import basalt_provider as provider
from local_ai_hub.basalt_distribution import WINDOWS_X64_V011

GIB = 1024**3
MIB = 1024**2
EMBEDDING = 200058 * 2304 * 2
CFG = rt.BasaltConfig(Path("/synthetic/basalt"), Path("/synthetic/python"),
                     Path("/synthetic/pack"), "inkling", context=65536, kv="nvfp4", spec=5)


def plan(spill, *, physical=16*GIB, arch="inkling2", pinned=EMBEDDING,
         ple=0, pageable=0):
    return {"model": "Synthetic", "arch": arch, "spec": 5,
            "kv": {"supported": ["fp16", "fp8", "int8", "nvfp4"],
                   "experimental": [], "default": "fp16"},
            "cards": [{"visible": 0, "smi": 0}],
            "memory": {"verdict": "ram", "context": 65536, "kv": "nvfp4",
                "cards": [{"device": 0, "used": 8*GIB, "free": 16*GIB}],
                "host": {"expert_bytes": spill, "pinned": pinned, "ple": ple,
                         "pageable": pageable, "available": physical,
                         "total": spill+pinned+ple+pageable}}}


def proof():
    return {"pack": {"sha256": "28ec70723feaa037942a02f55b9d5e898276f3e62a3b1fa083745f932a041b99"},
            "engine": {"sha256": WINDOWS_X64_V011["engine_sha256"]}, "runtime_version": "0.11.0",
            "metadata": {"architecture": "inkling2", "chat_protocol": None,
                         "quantization": "Basalt Inkling2:NVFP4-MX8", "inkling2_loop_count": 3,
                         "inkling2_expert_layout_digest": "222a6d09bfd0e8a06d55ab63e607d3f37efa81657514940661eba503f59fbb43",
                         "embedded_template_digest": "a"*64},
            "template_source": "embedded_chat_template_section", "template_digest": "a"*64,
            "renderer": []}


class FakeRuntime:
    def __init__(self):
        self.config = CFG
        self.ready = None
        self.calls = []

    def start(self, **kwargs):
        self.calls.append(kwargs)
        self.ready = object()


class InklingPinnedSpillTests(unittest.TestCase):
    def validate(self, receipt, *, cfg=CFG, physical=16*GIB, verified=True):
        return rt.validate_plan(receipt, cfg, physical,
                                verified_inkling2_pinned_spill=verified)

    def test_pinned_spill_cannot_use_resident_budget_cap(self):
        # The old 6GiB resident cap would admit 10GB spill + 0.922GB embedding.
        with self.assertRaisesRegex(RuntimeError, "RAM cap exceeded"):
            self.validate(plan(10_000_000_000))
        # Cap high enough, but full spill still exceeds available minus reserve.
        with self.assertRaisesRegex(RuntimeError, "RAM reserve low"):
            self.validate(plan(10_000_000_000), cfg=replace(CFG, ram_cap_bytes=12*GIB))
        # Current host unavailable headroom, not the native plan's higher estimate.
        with self.assertRaisesRegex(RuntimeError, "RAM reserve low"):
            self.validate(plan(7*GIB), physical=13*GIB)

    def test_real_bounded_positive_and_exact_boundary(self):
        p = plan(7*GIB, pinned=EMBEDDING, ple=MIB, pageable=2*MIB)
        total = p["memory"]["host"]["total"]
        # The true required RAM may exceed the old resident budget if permitted.
        self.validate(p, cfg=replace(CFG, ram_cap_bytes=total), physical=total+6*GIB)
        with self.assertRaisesRegex(RuntimeError, "RAM cap exceeded"):
            self.validate(p, cfg=replace(CFG, ram_cap_bytes=total-1))
        with self.assertRaisesRegex(RuntimeError, "RAM reserve low"):
            self.validate(p, physical=total+6*GIB-1)

    def test_qwen_legacy_resident_cap_unchanged(self):
        receipt = plan(10_000_000_000, arch="qwen4")
        # No 'total' field was required on this existing path.
        del receipt["memory"]["host"]["total"]
        self.assertIsNone(rt.validate_plan(receipt, CFG, 16*GIB))
        with self.assertRaisesRegex(RuntimeError, "RAM reserve low"):
            rt.validate_plan(receipt, CFG, 12*GIB)

    def test_unverified_or_wrong_architecture_refused(self):
        for arch, verified in (("inkling2", False), ("qwen4", True),
                               ("Inkling2", True), ("inkling2", 1), ("inkling2", None)):
            with self.subTest(arch=arch, verified=verified), self.assertRaisesRegex(RuntimeError, "identity unverified"):
                self.validate(plan(1*GIB, arch=arch), verified=verified)

    def test_exact_native_host_total_and_fields(self):
        for key, value in (("total", None), ("total", True), ("total", 3), ("expert_bytes", -1),
                           ("expert_bytes", True), ("pinned", None), ("pageable", 1.5), ("ple", -1)):
            receipt = plan(1*GIB)
            receipt["memory"]["host"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(RuntimeError):
                self.validate(receipt)
        receipt = plan(1*GIB)
        del receipt["memory"]["host"]["total"]
        with self.assertRaises(RuntimeError):
            self.validate(receipt)
        receipt = plan(1*GIB)
        receipt["memory"]["host"] = []
        with self.assertRaises(RuntimeError):
            self.validate(receipt)

    def test_provider_handoff_uses_exact_existing_canonical_proof_not_label(self):
        canonical = proof()
        for field in (None, "pack", "engine", "architecture", "loop"):
            receipt = deepcopy(canonical)
            if field == "pack":
                receipt["pack"]["sha256"] = "b"*64
            elif field == "engine":
                receipt["engine"]["sha256"] = "b"*64
            elif field == "architecture":
                receipt["metadata"]["architecture"] = "qwen4"
            elif field == "loop":
                receipt["metadata"]["inkling2_loop_count"] = 2
            runtime = FakeRuntime()
            route = provider.BasaltRoute("basalt:fixture", CFG, identity_proof=Path("/synthetic/proof.json"))
            pr = provider.BasaltProvider(route, runtime=runtime)
            # Simulate the already-current earlier artifact check, not a real proof.
            # The actual canonical discriminator must still inspect exact fields.
            with patch.object(pr, "_identity_proof", return_value=receipt), \
                 patch.object(pr, "_read_identity_proof", return_value=receipt), \
                 patch.object(provider, "valid_basalt_artifact_proof", return_value=True), \
                 patch("local_ai_hub.basalt_capacity.current_native_capacity_grant", return_value=None):
                pr.prepare(route.logical_model, deadline=time.monotonic()+60, should_stop=None,
                           admit=lambda: {"state": "admitted"})
            with self.subTest(field=field):
                self.assertEqual(len(runtime.calls), 1)
                self.assertEqual(runtime.calls[0].get("verified_inkling2_pinned_spill"), True if field is None else None)

    def test_no_proof_or_drift_never_grants_new_handoff(self):
        receipt = proof()
        runtime = FakeRuntime()
        route = provider.BasaltRoute("basalt:fixture", CFG)
        pr = provider.BasaltProvider(route, runtime=runtime)
        with patch.object(pr, "_read_identity_proof", return_value=receipt), \
             patch("local_ai_hub.basalt_capacity.current_native_capacity_grant", return_value=None):
            pr.prepare(route.logical_model, deadline=time.monotonic()+60, should_stop=None,
                       admit=lambda: {"state": "admitted"})
        self.assertNotIn("verified_inkling2_pinned_spill", runtime.calls[0])
        runtime = FakeRuntime()
        route = provider.BasaltRoute("basalt:fixture", CFG, identity_proof=Path("/synthetic/proof.json"))
        pr = provider.BasaltProvider(route, runtime=runtime)
        changed = deepcopy(receipt); changed["pack"]["sha256"] = "b"*64
        with patch.object(pr, "_identity_proof", return_value=receipt), \
             patch.object(pr, "_read_identity_proof", return_value=changed), \
             patch.object(provider, "valid_basalt_artifact_proof", return_value=True), \
             self.assertRaises(provider.BasaltPreStartRefusal):
            pr.prepare(route.logical_model, deadline=time.monotonic()+60, should_stop=None,
                       admit=lambda: {"state": "admitted"})
        self.assertEqual(runtime.calls, [])

    def test_actual_plan_reader_threads_exact_pinned_spill_authority(self):
        runtime = rt.BasaltRuntime(CFG)
        receipt = plan(7*GIB)
        fake = SimpleNamespace(poll=lambda: 0, returncode=0)
        with patch.object(runtime, "_spawn", return_value=fake) as spawn, \
             patch.object(Path, "open", return_value=io.StringIO()), \
             patch.object(Path, "read_text", return_value=json.dumps(receipt)), \
             patch.object(rt.psutil, "virtual_memory", return_value=SimpleNamespace(available=16*GIB)):
            parsed = runtime._plan(Path("/synthetic"), time.monotonic()+60, None,
                                   verified_inkling2_pinned_spill=True)
        self.assertEqual(parsed, receipt)
        self.assertIn("--gpu-plan", spawn.call_args.args[0])

    def test_fresh_existing_prelaunch_sample_rechecks_full_pinned_spill(self):
        runtime = rt.BasaltRuntime(CFG)
        receipt = plan(7*GIB)
        with patch.object(runtime, "close"), patch.object(runtime, "_validate_config"), \
             patch.object(rt.tempfile, "TemporaryDirectory", return_value=SimpleNamespace(name="/synthetic")), \
             patch.object(runtime, "_plan", return_value=receipt) as dry_plan, \
             patch.object(runtime, "_prepare_resource_guard", return_value=SimpleNamespace(
                 baseline=SimpleNamespace(physical_available_bytes=13*GIB))), \
             patch.object(runtime, "_spawn", side_effect=AssertionError("unexpected physical server")) as spawn, \
             patch.object(rt.socket, "socket", side_effect=AssertionError("unexpected listener")), \
             self.assertRaises(RuntimeError) as caught:
            runtime.start(verified_inkling2_pinned_spill=True, timeout=60)
        self.assertEqual(caught.exception.preparation_reason, "native_plan_ram_reserve_low")
        self.assertEqual(caught.exception.preparation_stage, "resource_admission")
        self.assertIs(dry_plan.call_args.kwargs["verified_inkling2_pinned_spill"], True)
        spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
