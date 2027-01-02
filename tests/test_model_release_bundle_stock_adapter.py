from __future__ import annotations

import hashlib
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from local_ai_hub.model_release_bundle import (
    BundleMember,
    BundlePreset,
    ModelReleaseBundle,
    managed_route_settings_digest,
)
from local_ai_hub.model_release_bundle_stock_adapter import (
    BundleStockBinding,
    BundleStockBindingError,
    bind_bundle_preset_to_stock_plan,
    current_stock_bundle_route,
    stage_bound_preprocessing_bundle,
    stage_bound_stock_bundle,
)
from local_ai_hub.selected_pack_installer import PackMember, PortableStockPack


class BundleStockAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hardware = "c" * 64
        self.model = BundleMember(
            "preprocess.gguf", "a" * 64, 123, "model", "example/model", "b" * 40,
        )
        self.route = {
            "model_filename": self.model.filename,
            "model_sha256": self.model.sha256,
            "context_length": 2048,
        }
        self.preset = BundlePreset(
            preset_id="preprocess-preset", role="preprocessing", model="stock-preprocess",
            model_filename=self.model.filename, draft_filename=None,
            hardware_fingerprint=self.hardware, runtime_version="llama.cpp:sha256:" + "d" * 64,
            device="cpu", route_settings_sha256=managed_route_settings_digest(self.route),
            identity=(("model_digest", self.model.sha256),), task_kind="embedding", purpose="preprocessing", language="und",
            domain="general", modality="text", receipt_id="receipt-1",
            dataset_sha256="e" * 64, max_input_tokens=1024, max_output_tokens=1,
            max_context_tokens=2048,
        )
        self.bundle = ModelReleaseBundle(
            manifest_sha256="f" * 64, release="release-1", provenance=(),
            members=(self.model,), presets=(self.preset,),
        )
        manifest = {
            "profile_id": "stock-preprocess", "role": "preprocessing",
            "model": "stock-preprocess", "runtime_revision": self.preset.runtime_version,
            "members": [{
                "kind": "model", "name": self.model.filename,
                "size_bytes": self.model.size_bytes, "sha256": self.model.sha256,
            }],
            "route_settings": {},
        }
        raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        self.pack = PortableStockPack(
            manifest_sha256=hashlib.sha256(raw).hexdigest(), profile_id="stock-preprocess",
            capability_id="cpu-x64", members=(PackMember(
                "model", self.model.filename, self.model.size_bytes, self.model.sha256,
            ),), route={}, manifest_bytes=raw,
        )
        payload = {
            "schema": "hub-qualified-stock-install-plan/1", "role": "preprocessing",
            "profile_id": self.pack.profile_id, "manifest_sha256": self.pack.manifest_sha256,
            "qualified_version": "qualified-1", "actual_capability": {"backend": "cpu"},
            "install_eligibility_status": "eligible",
            "runtime_qualification_status": "not_established", "runtime_ready": False,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self.plan = {
            **payload, "plan_sha256": digest,
            "install_authorized": False, "activation_authorized": False,
        }

    def bind(self):
        return bind_bundle_preset_to_stock_plan(
            self.bundle, preset_id=self.preset.preset_id,
            hardware_fingerprint=self.hardware, current_route=self.route,
            stock_plan=self.plan, stock_pack=self.pack,
        )

    def test_exact_nomic_embedding_role_binds_when_plan_is_qualified(self) -> None:
        from local_ai_hub.selected_stock_packs import RECIPE_MANIFESTS

        self.assertEqual(
            RECIPE_MANIFESTS["nomic-notebook-cpu-batch8-t4"].selection_state,
            "preferred_native_reference",
        )
        preset = replace(self.preset, preset_id="nomic-preset", role="embedding",
                         model="stock-embedding", purpose="embedding")
        bundle = replace(self.bundle, presets=(preset,))
        manifest = json.loads(self.pack.manifest_bytes)
        manifest.update(profile_id="stock-embedding", role="embedding", model=preset.model)
        raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        pack = PortableStockPack(
            hashlib.sha256(raw).hexdigest(), "stock-embedding", self.pack.capability_id,
            self.pack.members, self.pack.route, raw,
        )
        payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload.update(role="embedding", profile_id=pack.profile_id, manifest_sha256=pack.manifest_sha256)
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        plan = {**payload, "plan_sha256": digest, "install_authorized": False, "activation_authorized": False}

        result = bind_bundle_preset_to_stock_plan(
            bundle, preset_id=preset.preset_id, hardware_fingerprint=self.hardware,
            current_route=self.route, stock_plan=plan, stock_pack=pack,
        )

        self.assertEqual(result.role, "embedding")
        self.assertEqual(result.profile_id, pack.profile_id)
        self.assertEqual(result.members, (self.model,))
        self.assertFalse(result.activation_allowed)
        self.assertFalse(result.staging_authorized)

    def test_partial_vision_candidate_cannot_bind(self) -> None:
        from local_ai_hub.selected_stock_packs import RECIPE_MANIFESTS

        self.assertEqual(
            RECIPE_MANIFESTS["qwen-vision-nvfp4-b13584-cuda"].selection_state,
            "candidate_partial_quality_gap",
        )
        preset = replace(self.preset, role="vision", model="qwen-vision")
        bundle = replace(self.bundle, presets=(preset,))
        plan_payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized", "qualified_version"}
        }
        plan_payload["role"] = "vision"
        digest = hashlib.sha256(
            json.dumps(plan_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        plan = {**plan_payload, "plan_sha256": digest,
                "install_authorized": False, "activation_authorized": False}

        with self.assertRaisesRegex(BundleStockBindingError, "stock_plan_qualification_missing"):
            bind_bundle_preset_to_stock_plan(
                bundle, preset_id=preset.preset_id, hardware_fingerprint=self.hardware,
                current_route=self.route, stock_plan=plan, stock_pack=self.pack,
            )

    def test_candidate_hold_profiles_still_require_qualified_plan_evidence(self) -> None:
        from local_ai_hub.selected_stock_packs import RECIPE_MANIFESTS

        expected_states = {
            "qwen-cuda-short-q4-dflash2-n7": "preferred_candidate_exclusive_owner_hold",
            "qwen-cuda-long-q4-dflash2-n7": "preferred_candidate_exclusive_owner_hold",
            "gemma-notebook-arc-ov-4096": "preferred_candidate_managed_owner_hold",
            "gemma-notebook-arc-ov-16384": "preferred_candidate_managed_owner_hold",
            "gemma-cpu-short-4k": "candidate_cpu_qualification_required",
        }
        self.assertEqual(
            {profile: RECIPE_MANIFESTS[profile].selection_state for profile in expected_states},
            expected_states,
        )
        payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload.pop("qualified_version")
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        plan = {**payload, "plan_sha256": digest, "install_authorized": False, "activation_authorized": False}

        with self.assertRaisesRegex(BundleStockBindingError, "stock_plan_qualification_missing"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id, hardware_fingerprint=self.hardware,
                current_route=self.route, stock_plan=plan, stock_pack=self.pack,
            )

    def test_exact_preprocessing_bundle_returns_inert_stock_handoff(self) -> None:
        result = self.bind()
        self.assertEqual(result.stock_manifest_sha256, self.pack.manifest_sha256)
        self.assertEqual(result.stock_plan_sha256, self.plan["plan_sha256"])
        self.assertEqual(result.members, (self.model,))
        self.assertFalse(result.activation_allowed)
        self.assertFalse(result.staging_authorized)

    def test_selected_foreground_roles_resolve_their_exact_current_routes(self) -> None:
        for role in ("fast_code", "general", "max"):
            with self.subTest(role=role):
                model_id = f"selected-{role}"
                preset = replace(self.preset, role=role, model=model_id)
                bundle = replace(self.bundle, presets=(preset,))
                route = {**self.route, "model_filename": self.model.filename}
                config = {
                    "models": {role: model_id},
                    "llama_cpp": {"mode": "on", "models": {model_id: route}},
                }

                actual_preset, actual_route = current_stock_bundle_route(config, bundle, preset.preset_id)

                self.assertEqual(actual_preset, preset)
                self.assertEqual(actual_route, route)

    def test_foreground_bundle_route_cannot_borrow_another_role(self) -> None:
        preset = replace(self.preset, role="fast_code", model="selected-fast")
        bundle = replace(self.bundle, presets=(preset,))
        config = {
            "models": {"general": "selected-fast"},
            "llama_cpp": {"mode": "on", "models": {"selected-fast": self.route}},
        }

        with self.assertRaisesRegex(BundleStockBindingError, "bundle_stock_current_route_unavailable"):
            current_stock_bundle_route(config, bundle, preset.preset_id)

    def test_route_change_rejects_binding(self) -> None:
        changed = {**self.route, "context_length": 4096}
        with self.assertRaisesRegex(BundleStockBindingError, "bundle_stock_route_mismatch"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=self.hardware, current_route=changed,
                stock_plan=self.plan, stock_pack=self.pack,
            )

    def test_model_digest_mismatch_rejects_binding(self) -> None:
        altered = PackMember("model", self.model.filename, 123, "9" * 64)
        manifest = json.loads(self.pack.manifest_bytes)
        manifest["members"] = [{
            "kind": "model", "name": altered.name,
            "size_bytes": altered.size_bytes, "sha256": altered.sha256,
        }]
        raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
        bad_pack = PortableStockPack(
            hashlib.sha256(raw).hexdigest(), self.pack.profile_id, self.pack.capability_id,
            (altered,), self.pack.route, raw,
        )
        changed_payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        changed_payload["manifest_sha256"] = bad_pack.manifest_sha256
        changed_plan_digest = hashlib.sha256(
            json.dumps(changed_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        changed_plan = {
            **changed_payload, "plan_sha256": changed_plan_digest,
            "install_authorized": False, "activation_authorized": False,
        }
        with self.assertRaisesRegex(BundleStockBindingError, "bundle_stock_member_mismatch"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=self.hardware, current_route=self.route,
                stock_plan=changed_plan, stock_pack=bad_pack,
            )

    def test_pack_object_must_match_its_pinned_manifest(self) -> None:
        altered = PackMember("model", self.model.filename, 123, "9" * 64)
        bad_pack = PortableStockPack(
            self.pack.manifest_sha256, self.pack.profile_id, self.pack.capability_id,
            (altered,), self.pack.route, self.pack.manifest_bytes,
        )
        with self.assertRaisesRegex(BundleStockBindingError, "stock_manifest_pack_mismatch"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=self.hardware, current_route=self.route,
                stock_plan=self.plan, stock_pack=bad_pack,
            )

    def test_plan_mutation_rejects_binding(self) -> None:
        changed = {**self.plan, "qualified_version": "qualified-2"}
        with self.assertRaisesRegex(BundleStockBindingError, "stock_plan_invalid"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=self.hardware, current_route=self.route,
                stock_plan=changed, stock_pack=self.pack,
            )

    def test_current_embedding_bundle_route_uses_embedding_model_slot(self) -> None:
        preset = replace(self.preset, role="embedding", model="stock-embedding")
        bundle = replace(self.bundle, presets=(preset,))
        route = {"model_filename": self.model.filename, "model_sha256": self.model.sha256}
        config = {
            "models": {"embedding": "stock-embedding"},
            "llama_cpp": {"mode": "on", "models": {"stock-embedding": route}},
        }

        actual_preset, actual_route = current_stock_bundle_route(config, bundle, preset.preset_id)

        self.assertIs(actual_preset, preset)
        self.assertIs(actual_route, route)

    def test_embedding_bundle_staging_reuses_role_qualified_owner(self) -> None:
        from local_ai_hub import recipe_stock_installation, recipe_stock_staging, selected_pack_installer

        preset = replace(self.preset, role="embedding", model="stock-embedding")
        bundle = replace(self.bundle, presets=(preset,))
        calls = {}

        def plan_local(_state, role, **_kwargs):
            calls["planned_role"] = role
            return {"plan": {"plan_sha256": "9" * 64, "profile_id": "stock-embedding"}}

        def stage_local(_state, role, **kwargs):
            calls["staged_role"] = role
            calls["stage_kwargs"] = kwargs
            return {"stage_id": "stage-embedding"}

        with patch.object(recipe_stock_installation, "plan_local_qualified_stock_installation", plan_local), \
             patch.object(recipe_stock_staging, "stage_local_qualified_stock_recipe", stage_local), \
             patch.object(selected_pack_installer, "compose_portable_stock_pack", lambda _profile: object()), \
             patch("local_ai_hub.model_release_bundle_stock_adapter.bind_bundle_preset_to_stock_plan",
                   return_value=BundleStockBinding(
                       bundle_manifest_sha256=bundle.manifest_sha256, preset_id=preset.preset_id,
                       role="embedding", profile_id="stock-embedding", stock_plan_sha256="9" * 64,
                       stock_manifest_sha256="8" * 64, qualification_version="qualified-1",
                       producer_hardware_fingerprint=self.hardware, target_hardware_fingerprint=self.hardware,
                       members=(self.model,), route_settings_sha256="7" * 64,
                       install_eligibility_status="eligible", runtime_qualification_status="not_established",
                       runtime_ready=False,
                   )):
            result = stage_bound_stock_bundle(
                bundle, preset_id=preset.preset_id, hardware_fingerprint=self.hardware,
                current_route=self.route, expected_plan_sha256="9" * 64,
                state=object(), artifact_store_root=object(), model_root=object(), runtime_root=object(),
                staging_authorized=True,
            )

        self.assertEqual(calls["planned_role"], "embedding")
        self.assertEqual(calls["staged_role"], "embedding")
        self.assertEqual(result["stage_receipt"]["stage_id"], "stage-embedding")
        self.assertFalse(result["activation_allowed"])

    def test_other_bundle_roles_are_not_guessed(self) -> None:
        other = replace(self.preset, role="primary")
        bundle = ModelReleaseBundle(
            self.bundle.manifest_sha256, self.bundle.release, self.bundle.provenance,
            self.bundle.members, (other,),
        )
        with self.assertRaisesRegex(BundleStockBindingError, "bundle_stock_role_mismatch"):
            bind_bundle_preset_to_stock_plan(
                bundle, preset_id=other.preset_id, hardware_fingerprint=self.hardware,
                current_route=self.route, stock_plan=self.plan, stock_pack=self.pack,
            )

    def test_hardware_fingerprint_must_match_exactly(self) -> None:
        with self.assertRaisesRegex(BundleStockBindingError, "bundle_hardware_mismatch"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint="1" * 64, current_route=self.route,
                stock_plan=self.plan, stock_pack=self.pack,
            )

    def test_portable_qualification_allows_same_capability_hardware(self) -> None:
        payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload["qualified_portable_requirements"] = {
            "os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
            "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 8 * 1024 ** 3,
        }
        payload["target_hardware_fingerprint"] = "1" * 64
        payload["portable_hardware_evidence"] = {
            "static_capabilities": {
                "os": "windows", "architecture": "x86_64", "cpu_isa_flags": ["avx", "avx2"],
                "logical_cpu_threads": 8, "installed_physical_ram_bytes": 16 * 1024 ** 3,
            },
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        plan = {**payload, "plan_sha256": digest,
                "install_authorized": False, "activation_authorized": False}

        result = bind_bundle_preset_to_stock_plan(
            self.bundle, preset_id=self.preset.preset_id,
            hardware_fingerprint="1" * 64, current_route=self.route,
            stock_plan=plan, stock_pack=self.pack,
        )

        self.assertEqual(result.members, (self.model,))
        self.assertEqual(result.producer_hardware_fingerprint, self.hardware)
        self.assertEqual(result.target_hardware_fingerprint, "1" * 64)
        self.assertEqual(result.install_eligibility_status, "eligible")
        self.assertEqual(result.runtime_qualification_status, "not_established")
        self.assertFalse(result.runtime_ready)
        self.assertFalse(result.activation_allowed)

    def test_binding_rejects_unproven_runtime_ready_claim(self) -> None:
        payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload["runtime_ready"] = True
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        plan = {**payload, "plan_sha256": digest,
                "install_authorized": False, "activation_authorized": False}
        with self.assertRaisesRegex(BundleStockBindingError, "runtime_status_invalid"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=self.hardware, current_route=self.route,
                stock_plan=plan, stock_pack=self.pack,
            )

    def test_portable_qualification_still_rejects_missing_required_isa(self) -> None:
        payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload["qualified_portable_requirements"] = {
            "os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
            "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 8 * 1024 ** 3,
        }
        payload["target_hardware_fingerprint"] = "1" * 64
        payload["portable_hardware_evidence"] = {
            "static_capabilities": {
                "os": "windows", "architecture": "x86_64", "cpu_isa_flags": ["avx"],
                "logical_cpu_threads": 8, "installed_physical_ram_bytes": 16 * 1024 ** 3,
            },
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        plan = {**payload, "plan_sha256": digest,
                "install_authorized": False, "activation_authorized": False}

        with self.assertRaisesRegex(BundleStockBindingError, "bundle_hardware_mismatch"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint="1" * 64, current_route=self.route,
                stock_plan=plan, stock_pack=self.pack,
            )

    def test_stage_wrapper_uses_existing_stock_owner_and_keeps_activation_false(self) -> None:
        fake_receipt = {"stage_id": "stage-1", "activation_allowed": False}
        with (
            patch(
                "local_ai_hub.recipe_stock_installation.plan_local_qualified_stock_installation",
                return_value={"plan": self.plan},
            ) as planner,
            patch(
                "local_ai_hub.selected_pack_installer.compose_portable_stock_pack",
                return_value=self.pack,
            ),
            patch(
                "local_ai_hub.recipe_stock_staging.stage_local_qualified_stock_recipe",
                return_value=fake_receipt,
            ) as stock_stage,
        ):
            result = stage_bound_preprocessing_bundle(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=self.hardware, current_route=self.route,
                expected_plan_sha256=self.plan["plan_sha256"],
                state="state", artifact_store_root="cas", model_root="models",
                runtime_root="runtime", staging_authorized=True,
                downloads_authorized=False,
            )

        planner.assert_called_once()
        self.assertEqual(stock_stage.call_args.args[1], "preprocessing")
        self.assertEqual(
            stock_stage.call_args.kwargs["expected_plan_sha256"], self.plan["plan_sha256"],
        )
        self.assertFalse(result["activation_allowed"])
        self.assertEqual(result["stage_receipt"], fake_receipt)


    def test_portable_stock_plan_binds_across_hardware_fingerprints(self) -> None:
        target_hardware = "1" * 64
        requirements = {
            "os": "windows",
            "architecture": "amd64",
            "isa_features": ["avx2"],
            "minimum_logical_cores": 2,
            "minimum_physical_ram_bytes": 4_000_000_000,
        }
        portable_evidence = {
            "static_capabilities": {
                "os": "windows",
                "architecture": "amd64",
                "cpu_isa_flags": ["avx2", "sse4_2"],
                "logical_cpu_threads": 8,
                "installed_physical_ram_bytes": 16_000_000_000,
            },
        }
        payload = {
            key: value for key, value in self.plan.items()
            if key not in {"plan_sha256", "install_authorized", "activation_authorized"}
        }
        payload.update(
            target_hardware_fingerprint=target_hardware,
            qualified_portable_requirements=requirements,
            portable_hardware_evidence=portable_evidence,
        )
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        plan = {
            **payload, "plan_sha256": digest,
            "install_authorized": False, "activation_authorized": False,
        }

        result = bind_bundle_preset_to_stock_plan(
            self.bundle, preset_id=self.preset.preset_id,
            hardware_fingerprint=target_hardware, current_route=self.route,
            stock_plan=plan, stock_pack=self.pack,
        )
        self.assertEqual(result.preset_id, self.preset.preset_id)
        self.assertEqual(result.stock_plan_sha256, digest)

        mismatched_payload = {
            **payload,
            "portable_hardware_evidence": {
                "static_capabilities": {
                    **portable_evidence["static_capabilities"],
                    "cpu_isa_flags": ["sse4_2"],
                },
            },
        }
        mismatched_digest = hashlib.sha256(
            json.dumps(mismatched_payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        mismatched_plan = {
            **mismatched_payload, "plan_sha256": mismatched_digest,
            "install_authorized": False, "activation_authorized": False,
        }
        with self.assertRaisesRegex(BundleStockBindingError, "bundle_hardware_mismatch"):
            bind_bundle_preset_to_stock_plan(
                self.bundle, preset_id=self.preset.preset_id,
                hardware_fingerprint=target_hardware, current_route=self.route,
                stock_plan=mismatched_plan, stock_pack=self.pack,
            )


if __name__ == "__main__":
    unittest.main()
