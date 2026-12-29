"""Short candidate preset contract; no native runner or local model access."""
import unittest

from local_ai_hub.preprocessing_speculative_presets import (
    RUNNER_CAPABILITY, require_short_speculation_capabilities,
    short_speculation_options, short_speculation_parameters,
)

QWEN = "qwen3.5:4b-q4_K_M"
GEMMA = "gemma4:e2b-it-qat-q4_0"


class ShortSpeculationPresetTests(unittest.TestCase):
    def test_exact_paired_parameters(self):
        for logical, spec_type, n_max in (
            (QWEN, "draft-dflash2", 7), (GEMMA, "draft-mtp", 3)
        ):
            with self.subTest(logical=logical):
                entry = short_speculation_parameters(logical)
                self.assertEqual(entry["spec_type"], spec_type)
                self.assertEqual(entry["spec_draft_n_max"], n_max)
                self.assertEqual(entry["context_length"], 4096)
                self.assertEqual(entry["parallel"], 1)
                self.assertEqual(short_speculation_options(logical, entry), {
                    "spec-draft-ngl": "99", "spec-draft-type-k": "f16", "spec-draft-type-v": "f16",
                    "spec-draft-p-min": "0.0", "spec-draft-sampling": "greedy",
                    "reasoning": "off", "reasoning-budget": "0",
                })
                entry["context_length"] = 65536
                self.assertEqual(short_speculation_parameters(logical)["context_length"], 4096)

    def test_identity_and_every_exact_parameter_are_binding(self):
        for logical in (QWEN, GEMMA):
            entry = short_speculation_parameters(logical)
            for key, value in entry.items():
                with self.subTest(logical=logical, key=key):
                    changed = dict(entry)
                    changed[key] = "not-pinned" if isinstance(value, str) else True
                    with self.assertRaises(ValueError):
                        short_speculation_options(logical, changed)
                    del changed[key]
                    # A marker still exists, so missing values must fail closed.
                    with self.assertRaises(ValueError):
                        short_speculation_options(logical, changed)
            for changed in ({"parallel": True}, {"parallel": 2}, {"mmproj_filename": "x.gguf"}):
                with self.assertRaises(ValueError):
                    short_speculation_options(logical, {**entry, **changed})
        with self.assertRaises(ValueError):
            short_speculation_options("arbitrary", short_speculation_parameters(GEMMA))
        with self.assertRaises(ValueError):
            short_speculation_options(QWEN, short_speculation_parameters(GEMMA))
        with self.assertRaises(ValueError):
            short_speculation_options(GEMMA, short_speculation_parameters(QWEN))

    def test_capability_gate_requires_every_option_and_exact_runner(self):
        for logical in (QWEN, GEMMA):
            entry = short_speculation_parameters(logical)
            flags = short_speculation_options(logical, entry)
            required = frozenset({
                RUNNER_CAPABILITY, "spec-type:" + entry["spec_type"],
                "--spec-type", "--model-draft", "--spec-draft-n-max",
                "--cache-type-k", "--cache-type-v", "--flash-attn", "--parallel", "--no-models-autoload",
                *("--" + key for key in flags),
            })
            require_short_speculation_capabilities(entry, flags, required)
            for key in required:
                with self.subTest(key=key):
                    with self.assertRaises(ValueError):
                        require_short_speculation_capabilities(entry, flags, required - {key})
            for absent in (None, frozenset()):
                with self.assertRaises(ValueError):
                    require_short_speculation_capabilities(entry, flags, absent)

    def test_explicit_one_slot_not_implicit_default(self):
        for logical in (QWEN, GEMMA):
            entry = short_speculation_parameters(logical)
            del entry["parallel"]
            with self.assertRaises(ValueError):
                short_speculation_options(logical, entry)
            for invalid in (None, True, 0, 4):
                with self.assertRaises(ValueError):
                    short_speculation_options(logical, {**entry, "parallel": invalid})
            entry["parallel"] = 1
            self.assertIsNotNone(short_speculation_options(logical, entry))

    def test_existing_plain_and_embedded_mtp_or_dflash_stay_unselected(self):
        for logical in (QWEN, GEMMA, "other"):
            for entry in (
                {}, {"spec_type": "none", "context_length": 65536},
                {"spec_type": "draft-mtp", "spec_draft_n_max": 3},
                {"spec_type": "draft-dflash2", "spec_draft_model_filename": "other.gguf"},
                {"spec_type": "draft-simple", "spec_draft_model_filename": "other.gguf"},
            ):
                self.assertIsNone(short_speculation_options(logical, entry))
        with self.assertRaises(ValueError):
            short_speculation_options(GEMMA, {
                "spec_type": "draft-mtp", "spec_draft_model_filename": "other.gguf",
            })

    def test_explicit_six_profile_matrix_and_stock_runtime(self):
        for logical, profile, context, cache, n_max, batch, ubatch in (
            (QWEN, "short-q4", 4096, "q4_0", 7, 256, 128),
            (QWEN, "short-f16", 4096, "f16", 7, 256, 128),
            (QWEN, "long-q4", 65536, "q4_0", 7, 512, 512),
            (GEMMA, "short-q4", 4096, "q4_0", 4, 256, 128),
            (GEMMA, "short-f16", 4096, "f16", 3, 256, 128),
            (GEMMA, "long-q4", 65536, "q4_0", 4, 512, 512),
        ):
            with self.subTest(logical=logical, profile=profile):
                entry = short_speculation_parameters(logical, profile=profile)
                self.assertEqual(entry["preprocessing_speculative_profile"], profile)
                self.assertEqual(entry["context_length"], context)
                self.assertEqual(entry["spec_draft_n_max"], n_max)
                for key in ("cache_type_k", "cache_type_v", "spec_draft_cache_type_k",
                            "spec_draft_cache_type_v"):
                    self.assertEqual(entry[key], cache)
                self.assertEqual((entry["batch_size"], entry["ubatch_size"]), (batch, ubatch))
                self.assertEqual((entry["threads"], entry["threads_batch"]), (2, 2))
                self.assertEqual((entry["load_mode"], entry["lazy_mode"], entry["fit"]),
                                 ("mmap", "auto", "off"))
                self.assertEqual((entry["reasoning"], entry["reasoning_budget"]), ("off", 0))
                options = short_speculation_options(logical, entry)
                self.assertEqual(options["spec-draft-type-k"], cache)
                self.assertEqual(options["spec-draft-type-v"], cache)
                self.assertIs(entry["context_shift"], False)
                self.assertEqual(options["context-shift"], "false")
                entry["batch_size"] = 1024
                self.assertEqual(short_speculation_parameters(logical, profile=profile)["batch_size"], batch)

    def test_named_profiles_fail_closed_on_identity_or_runtime_changes(self):
        for logical in (QWEN, GEMMA):
            for profile in ("short-q4", "short-f16", "long-q4"):
                entry = short_speculation_parameters(logical, profile=profile)
                for key, value in entry.items():
                    with self.subTest(logical=logical, profile=profile, key=key):
                        changed = dict(entry)
                        changed[key] = (not value if type(value) is bool else
                                        "not-pinned" if isinstance(value, str) else True)
                        with self.assertRaises(ValueError):
                            short_speculation_options(logical, changed)
                        if key != "preprocessing_speculative_profile":
                            # An explicit named variant cannot omit its controls.
                            del changed[key]
                            with self.assertRaises(ValueError):
                                short_speculation_options(logical, changed)
                for conflicting in (
                    {"no_host": True}, {"no_repack": True}, {"moe_cache_fit": True},
                    {"n_cpu_moe": 1}, {"moe_cache_mib": 1}, {"moe_cache_cpu_share": 0.5},
                    {"moe_vram_reserve_mib": 2048}, {"mmproj_filename": "x.gguf"},
                ):
                    with self.assertRaises(ValueError):
                        short_speculation_options(logical, {**entry, **conflicting})
                self.assertEqual(short_speculation_options(logical, entry),
                                 short_speculation_options(logical, {
                                     **entry, "no_host": False, "no_repack": False,
                                     "moe_cache_fit": False, "n_cpu_moe": 0, "moe_cache_mib": 0,
                                 }))
                with self.assertRaises(ValueError):
                    short_speculation_options(logical, {**entry, "context_shift": True})
        for invalid in ("long-f16", "", True, None, [], {}, 0):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    short_speculation_options(QWEN, {"preprocessing_speculative_profile": invalid})
        with self.assertRaises(ValueError):
            short_speculation_options("arbitrary", {"preprocessing_speculative_profile": "short-q4"})

    def test_named_capabilities_and_no_implicit_fallback(self):
        for logical in (QWEN, GEMMA):
            for profile in ("short-q4", "short-f16", "long-q4"):
                entry = short_speculation_parameters(logical, profile=profile)
                options = short_speculation_options(logical, entry)
                required = frozenset({
                    RUNNER_CAPABILITY, "spec-type:" + entry["spec_type"],
                    "--spec-type", "--model-draft", "--spec-draft-n-max",
                    "--cache-type-k", "--cache-type-v", "--flash-attn", "--parallel",
                    "--no-models-autoload", "--ctx-size", "--n-gpu-layers", "--threads",
                    "--threads-batch", "--batch-size", "--ubatch-size", "--load-mode",
                    "--lazy-mode", "--fit", "--context-shift", "--no-context-shift",
                    *("--" + key for key in options),
                })
                require_short_speculation_capabilities(entry, options, required)
                for missing in required:
                    with self.subTest(logical=logical, profile=profile, missing=missing):
                        with self.assertRaises(ValueError):
                            require_short_speculation_capabilities(entry, options, required - {missing})
            q4 = short_speculation_parameters(logical, profile="short-q4")
            f16 = short_speculation_parameters(logical, profile="short-f16")
            with self.assertRaises(ValueError):
                short_speculation_options(logical, {
                    **q4, "preprocessing_speculative_profile": "short-f16",
                })
            with self.assertRaises(ValueError):
                short_speculation_options(logical, {
                    **f16, "preprocessing_speculative_profile": "long-q4",
                })
