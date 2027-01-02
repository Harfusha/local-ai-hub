"""Selected local pack contracts; no model, device, downloader or owner."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from local_ai_hub import selected_stock_packs as pack
from local_ai_hub.model_release_bundle import BundleError
from local_ai_hub.model_release_candidates import _runtime, load_release_candidate, select_release_candidate

HW = "a" * 64
OTHER = "b" * 64
PROFILES = (
    "nomic-cuda-batch64-t2", "nomic-notebook-cpu-batch8-t4",
    "qwen-cuda-short-q4-dflash2-n7", "qwen-cuda-long-q4-dflash2-n7",
    "gemma-notebook-arc-ov-4096", "gemma-notebook-arc-ov-16384",
    "gemma-notebook-npu-ov-4096", "gemma-cpu-short-4k",
)


def local(profile):
    raw, sha = pack.compose_local_stock_pack(profile, hardware_fingerprint=HW)
    return raw, sha, json.loads(raw)["profile"]


def fixture_args(profile):
    _, _, value = local(profile)
    # Fictional provenance ONLY for the V2 metadata test. The local pack
    # itself never supplies these values for unknown actual provenance.
    artifacts = deepcopy(value["artifacts"])
    for member in artifacts:
        if member["repository"] is None:
            member["repository"] = "Fixture/converted"
            member["revision"] = "3" * 40
    role = value["role"]
    ctx = value["route_settings"]["context_length"]
    scope = {
        "task_kind": "embedding" if role == "embedding" else "preprocess",
        "purpose": "embedding_retrieval.query.v1" if role == "embedding" else "file_card",
        "language": "cs", "domain": "code", "modality": "embedding" if role == "embedding" else "text",
        "max_input_tokens": 512 if role == "embedding" else 11264 if ctx == 16384 else ctx - 512,
        "max_output_tokens": 0 if role == "embedding" else 3072 if ctx == 16384 else 512,
        "max_context_tokens": ctx,
    }
    provenance = {"base_repository": pack.NOMIC if role == "embedding" else "Fixture/base",
                  "base_revision": "4" * 40, "adapter_sha256": None, "conversion_sha256": None,
                  "evaluation_sha256": None, "license": "Fixture-only"}
    return {"hardware_fingerprint": HW, "release": "fixture-local-v2", "provenance": provenance,
            "artifacts": artifacts, "route": value["route_settings"], "scope": scope}


class StockPackTests(unittest.TestCase):
    def test_exact_profiles_and_distinct_runtime_closures(self):
        profiles = {key: local(key)[2] for key in PROFILES}
        for key in PROFILES:
            raw, sha, value = local(key)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), sha)
            self.assertEqual(local(key)[0], raw)
            self.assertFalse(value["activation_allowed"])
            self.assertFalse(value["production_qualified"])
            self.assertIs(json.loads(raw)["external_distribution_allowed"], False)
        cuda, cpu, short, long, arc, arc16, gemma_npu, gemma_cpu = (profiles[k] for k in PROFILES)
        self.assertEqual(cuda["artifacts"], cpu["artifacts"])
        self.assertEqual(cuda["artifacts"][0]["repository"], "nomic-ai/nomic-embed-text-v2-moe-GGUF")
        self.assertEqual(cuda["artifacts"][0]["revision"], "ffbcf4c99e5d617dda10ec8c0e9f75754b0cbb80")
        self.assertEqual(short["artifacts"], long["artifacts"])
        self.assertEqual(short["artifacts"][1]["revision"], "5253639948c42e6aeae90ed58914635125b26ff4")
        self.assertEqual(arc["artifacts"], arc16["artifacts"])
        self.assertEqual([len(x["runtime_files"]) for x in (cuda, cpu, arc, gemma_cpu)], [27, 51, 58, 51])
        self.assertEqual([sum(r[1] for r in x["runtime_files"]) for x in (cuda, cpu, arc, gemma_cpu)],
                         [835303248, 553400344, 292985128, 553400344])
        self.assertEqual([x["runtime"]["runtime_artifact_sha256"] for x in (cuda, cpu, arc)], [
            "231a45f2918c34a5d6b767777a300350d9b70766391a11b917200d8410b6709d",
            "df800bbaa81b6f1a5af1ccf295496e48d9d00c6463cd00c144bd995efd814421",
            "b0c54ccbdb5ec2921cca70981c1562b3c5614c431acd1e295f141e67eda375a0"])
        self.assertEqual(cuda["runtime"], short["runtime"])
        self.assertEqual(cpu["execution"]["native_device"], "none")
        self.assertEqual((cpu["route_settings"]["threads"], cpu["route_settings"]["threads_batch"],
                          cpu["execution"]["http_batch"]), (4, 4, 8))
        self.assertEqual(cuda["execution"]["http_batch"], 64)
        self.assertFalse(cuda["execution"]["cross_device_same_space"])
        self.assertIn("experimental_not_same_space", cpu["other_backends"].values())
        self.assertEqual(long["route_settings"]["spec_draft_n_max"], 7)
        self.assertEqual(long["route_settings"]["cache_type_k"], "q4_0")
        self.assertEqual(long["execution"]["shared_resource_upper_bound"], False)
        self.assertEqual(short["execution"]["historical_cache_prompt"], False)
        self.assertEqual(long["execution"]["historical_cache_prompt"], "explicit_per_request_boolean")
        self.assertIn("--no-cache-prompt", short["execution"]["native_args"])
        self.assertNotIn("--no-cache-prompt", long["execution"]["native_args"])
        self.assertEqual((short["execution"]["historical_request_output_cap"],
                          long["execution"]["historical_request_output_cap"]), (512, 128))
        self.assertEqual((short["execution"]["seed"], long["execution"]["seed"]), (310, 310))
        self.assertEqual(arc["runtime"]["accelerator"], "openvino")
        self.assertEqual(gemma_npu["runtime"]["accelerator"], "openvino-npu")
        self.assertEqual(gemma_npu["runtime"]["device"], "OPENVINO2")
        self.assertEqual(gemma_npu["runtime"]["revision"], "10bca5f4060f04e1841e6d40a8161a193834b123")
        self.assertEqual(gemma_npu["runtime"]["executable_sha256"],
                         "d284cfb6b771a6c07097bd85d58426ab4ebff22f102f69dc8b99d013a0cab873")
        self.assertEqual(gemma_npu["runtime_archive_sha256"],
                         "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6")
        self.assertEqual(len(gemma_npu["runtime_files"]), 79)
        self.assertEqual(gemma_npu["execution"]["process_local_env"],
                         {"GGML_OPENVINO_DEVICE": "NPU"})
        self.assertEqual(gemma_npu["execution"]["quality_status"], "accepted_unqualified")
        self.assertFalse(gemma_npu["production_qualified"])
        self.assertFalse(gemma_npu["activation_allowed"])
        self.assertFalse(arc["execution"]["ship_compiled_cache"])
        self.assertEqual(arc["execution"]["cache_files"], [])
        self.assertEqual(arc16["historical_evidence_scope"], "16384_not_native_qualified")
        self.assertEqual(gemma_cpu["runtime"]["accelerator"], "cpu")
        self.assertEqual(gemma_cpu["route_settings"]["context_length"], 4096)
        self.assertEqual(gemma_cpu["route_settings"]["gpu_layers"], 0)
        self.assertIsNone(gemma_cpu["historical_receipt_sha256"])
        self.assertEqual(gemma_cpu["selection_state"], "candidate_cpu_qualification_required")

    def test_openvino_npu_candidate_rejects_non_npu_or_other_selector(self):
        runtime = {
            "backend": "llama_cpp", "revision": "10bca5f4060f04e1841e6d40a8161a193834b123",
            "executable_sha256": "d" * 64, "runtime_artifact_sha256": "e" * 64,
            "accelerator": "openvino-npu", "device_kind": "npu", "device": "OPENVINO2",
        }
        self.assertEqual(_runtime(runtime).device, "OPENVINO2")
        for wrong in ("OPENVINO1", "NPU", "openvino:1", "openvino2:0"):
            with self.subTest(device=wrong), self.assertRaises(BundleError):
                _runtime({**runtime, "device": wrong})

    def test_local_digest_and_profile_hardware_are_not_substitutable(self):
        raw, sha, _ = local(PROFILES[0])
        for raw2, digest, profile, hardware in (
            (raw+b" ", sha, PROFILES[0], HW), (raw, OTHER, PROFILES[0], HW),
            (raw, sha, PROFILES[1], HW), (raw, sha, PROFILES[0], OTHER),
        ):
            with self.subTest(profile=profile, hardware=hardware), self.assertRaises(BundleError):
                pack._read_local(raw2, expected_sha256=digest, profile_id=profile,
                                 hardware_fingerprint=hardware)
        for profile in ("nomic-npu", "gemma-mtp", "qwen-notebook", "gemma-vulkan"):
            with self.assertRaises(BundleError):
                local(profile)
        with self.assertRaises(BundleError):
            pack.compose_local_stock_pack(PROFILES[0], hardware_fingerprint=None)

    def test_existing_v2_composition_never_qualifies_and_needs_provenance(self):
        for profile in PROFILES:
            with self.subTest(profile=profile):
                args = fixture_args(profile)
                raw, sha = pack.compose_stock_release_candidate(profile, **args)
                result = select_release_candidate(raw, expected_sha256=sha, preset_id=profile,
                                                  hardware_fingerprint=HW)
                self.assertIs(result.runnable, False)
                self.assertIs(result.promotion_allowed, False)
                self.assertIsNone(result.preset.native_receipt)
                self.assertEqual(result.preset.runtime.accelerator, local(profile)[2]["runtime"]["accelerator"])
                for key, wrong in (("hardware_fingerprint", None),
                                   ("route", {**args["route"], "fit": "on"}),
                                   ("route", {**args["route"], "unsupported_option": True})):
                    with self.assertRaises(BundleError):
                        pack.compose_stock_release_candidate(profile, **{**args, key: wrong})
                wrong = deepcopy(args)
                wrong["artifacts"][0]["size_bytes"] += 1
                with self.assertRaises(BundleError):
                    pack.compose_stock_release_candidate(profile, **wrong)
                wrong = deepcopy(args)
                wrong["artifacts"][0]["repository"] = None
                with self.assertRaises(BundleError):
                    pack.compose_stock_release_candidate(profile, **wrong)

    def test_openvino_v2_cannot_masquerade_as_arbitrary_backend_model_or_runtime(self):
        p = PROFILES[4]
        raw, sha = pack.compose_stock_release_candidate(p, **fixture_args(p))
        doc = json.loads(raw)
        for area, key, wrong in (
            ("runtime", "accelerator", "npu"), ("runtime", "device", "openvino:0"),
            ("runtime", "device_kind", "gpu"), ("runtime", "runtime_artifact_sha256", None),
            ("runtime", "runtime_artifact_sha256", OTHER), ("runtime", "revision", "0" * 40),
            ("preset", "model", "fixture:other"), ("preset", "speculation", "draft-mtp"),
            ("target", "size_bytes", 1), ("target", "repository", "Fixture/other"),
        ):
            changed = deepcopy(doc)
            pres = changed["presets"][0]
            owner = {"preset": pres, "runtime": pres["runtime"], "target": changed["artifacts"][0]}[area]
            owner[key] = wrong
            data = pack._canonical(changed)
            with self.subTest(key=key, wrong=wrong), self.assertRaises(BundleError):
                load_release_candidate(data, expected_sha256=hashlib.sha256(data).hexdigest())

    def test_real_verifier_boundary_and_split_pair_layout(self):
        profile = PROFILES[3]
        raw, sha, value = local(profile)
        # The real verifier is independently tested on small files. Here use
        # exact large stock metadata and attest its invocation, not huge files.
        fixture_root = Path.cwd() / "__stock_pack_fixture__"
        locations = {row["sha256"]: str(fixture_root / ("model" + str(i)) / row["filename"])
                     for i, row in enumerate(value["artifacts"])}
        args = dict(expected_sha256=sha, profile_id=profile, hardware_fingerprint=HW,
                    locations=locations, runtime_root=str(fixture_root / "runtime"))
        trace, verified = [], []
        def observe(root, member):
            trace.append(("observe", str(root), member.sha256))
            return (str(root), member.filename, member.sha256, member.size_bytes)
        def verify(root, members, identity):
            trace.append(("verify", str(root), len(members)))
            verified.append((str(root), tuple((m.filename, m.size_bytes, m.sha256) for m in members),
                             identity))
        with patch.object(Path, "resolve", lambda path, strict=True: path), \
                patch.object(pack, "_observe", observe), patch.object(pack, "_verify_members", verify):
            result = pack.inspect_local_stock_pack(raw, **args)
            self.assertEqual(result.layout_state, "requires_common_owned_model_directory")
            self.assertEqual(result.runtime_file_count, 27)
            self.assertEqual(result.member_count, 2)
            self.assertFalse(result.execution_ready)
            self.assertFalse(result.promotion_allowed)
            self.assertEqual(verified[-1][1], tuple(tuple(r) for r in value["runtime_files"]))
            # Both GGUFs are re-observed *after* verifying the runtime.
            self.assertEqual([x[2] for x in trace[-2:]], [m["sha256"] for m in value["artifacts"]])
            args["locations"] = {m["sha256"]: str(fixture_root / "common" / m["filename"])
                                 for m in value["artifacts"]}
            self.assertEqual(pack.inspect_local_stock_pack(raw, **args).layout_state,
                             "verified_local_references_owner_required")
            args["locations"].pop(value["artifacts"][0]["sha256"])
            with self.assertRaises(BundleError):
                pack.inspect_local_stock_pack(raw, **args)
        # Missing or unverified isn't a success receipt.
        args["locations"] = locations
        with patch.object(Path, "resolve", lambda path, strict=True: path), \
                patch.object(pack, "_observe", side_effect=OSError("missing")), \
                patch.object(pack, "_verify_members", side_effect=AssertionError("must not call")):
            with self.assertRaisesRegex(BundleError, "^stock_pack_files_unverified$"):
                pack.inspect_local_stock_pack(raw, **args)
