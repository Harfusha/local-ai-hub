"""Canonical Inkling2 native-pack identity, using only virtual section reads.

There is no real model file, provider, or SHA verification bypass in production.
The fixture simulates a previously verified local pack/engine receipt to run the
actual bounded metadata and stat-bound receipt path without 19.6 GB of weights.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_ai_hub import basalt_identity as bi
from local_ai_hub.basalt_distribution import WINDOWS_X64_V011

PACK_SHA = "28ec70723feaa037942a02f55b9d5e898276f3e62a3b1fa083745f932a041b99"
LAYOUT_SHA = "222a6d09bfd0e8a06d55ab63e607d3f37efa81657514940661eba503f59fbb43"
PACK, ENGINE = Path("/synthetic/inkling.basalt"), Path("/synthetic/basalt.exe")


def canonical_layout():
    # Independently reproduce official converter Experts.layout_text(), without weights.
    h, ff, experts = 2304, 1152, 128
    nv = 2 * ff * (h // 64 * 36) + h * (ff // 64 * 36) + 16
    mx = 2 * ff * (h // 128 * 132) + h * (ff // 128 * 132)
    rows, offset = [], 0
    for layer in range(24):
        kind, blob = (40, nv) if layer < 20 else (46, mx)
        rows.append(f"{layer} {kind} {kind} {offset} {blob}\n")
        offset += blob * experts
    header = (f"# experts v6: layer gu_type d_type offset blob_bytes (n_expert {experts}, total {offset}); "
              "an NVFP4 blob ends in FP32 {s_gate, s_up, s_down, 0}\n")
    return (header + "".join(rows)).encode(), offset


def canonical_meta():
    return {
        "format": "basalt", "version": 2, "arch": "inkling2",
        "gguf_kv": {"general.architecture": "inkling2", "general.file_type": 40,
                    "general.quantization_version": 2, "tokenizer.ggml.pre": "inkling2",
                    "inkling2.block_count": 24, "inkling2.embedding_length": 2304,
                    "inkling2.expert_count": 128, "inkling2.expert_used_count": 8,
                    "inkling2.expert_feed_forward_length": 1152, "inkling2.loop.start": 6,
                    "inkling2.loop.end": 18, "inkling2.loop.count": 3,
                    "inkling2.attention.head_count": 24, "inkling2.attention.head_count_kv": 8,
                    "inkling2.attention.key_length": 128, "inkling2.attention.sliding_window": 1024},
        "checkpoint": {"experts_nvfp4": "official NVFP4 descriptor",
                       "experts_mxfp8": ("layers 20, 21, 22, 23: native MXFP8 (type 46: 4 UE8M0 scales + "
                                         "128 E4M3 codes per 132-byte block, codes and scales as stored)"),
                       "bf16_projections": "Q8_0 (ggml reference rounding)"},
        "dspark": {"source": "mtp.safetensors", "form": "BF16 and F32 as stored"},
        "tensors": {"dspark.markov.w1.weight": {"type": "BF16"}},
    }


class VirtualPack:
    """A virtual sparse descriptor table. Any attempt to read expert weights raises."""
    def __init__(self, *, meta=None, layout=None, omit=(), declared_experts=None, wrong_layout_sha=False):
        canonical, total = canonical_layout()
        layout = canonical if layout is None else layout
        values = {
            "meta": json.dumps(canonical_meta() if meta is None else meta).encode(),
            "tokenizer/vocab.json": b'{"a":0}',
            "tokenizer/chat_template.jinja": b"synthetic-template",
            "experts.layout": layout,
            "experts": total if declared_experts is None else declared_experts,
            "gguf": 128, "vision/mmproj": 16,
        }
        self.reads, self.data, entries = [], {}, []
        offset = bi._ALIGN
        for name, value in values.items():
            if name in omit:
                continue
            if isinstance(value, bytes):
                length = len(value)
                digest = sha256(value).digest()
                self.data[offset] = value
            else:
                length, digest = value, bytes(32)
            if name == "experts.layout" and wrong_layout_sha:
                digest = bytes(32)
            entries.append(bi._ENTRY.pack(name.encode(), offset, length, digest, 0, bytes(15)))
            offset += ((max(1, length) + bi._ALIGN - 1) // bi._ALIGN) * bi._ALIGN
        header = bi._HEADER.pack(b"BASALTMF", 2, len(entries), offset, 0, 0, bytes(6), bytes(32))
        self.data[0] = (header + b"".join(entries)).ljust(bi._HEADER_BYTES, b"\0")
        self.info = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_dev=1, st_ino=2, st_size=offset,
                                    st_mtime_ns=3, st_ctime_ns=4)
        self.identity = {"path": str(PACK), **bi._stat_key(self.info), "change_ns": 4}
        self.engine_identity = {**self.identity, "path": str(ENGINE), "inode": 3, "size_bytes": 100}
        self.pos = 0

    def fileno(self):
        return 17

    def seek(self, offset):
        self.pos = offset

    def read(self, length):
        data = self.data.get(self.pos)
        if data is None or length != len(data):
            raise AssertionError("Unexpected payload read")
        self.reads.append((self.pos, length))
        self.pos += length
        return data

    def __enter__(self):
        self.pos = 0
        return self

    def __exit__(self, *_):
        return False

    def path_identity(self, path):
        return self.engine_identity if Path(path) == ENGINE else self.identity

    def receipt(self, *, engine=False, digest=None):
        return {"schema": "basalt-verified-file/1", "verified_at_ns": 1,
                "sha256": digest or (WINDOWS_X64_V011["engine_sha256"] if engine else PACK_SHA),
                "file_identity": self.engine_identity if engine else self.identity}

    def patches(self):
        return (patch.object(bi, "_path_identity", side_effect=self.path_identity),
                patch.object(bi.os, "fstat", return_value=self.info),
                patch.object(Path, "open", return_value=self),
                patch.object(bi, "verify_basalt_file", side_effect=AssertionError("Unexpected full file hash")))

    def prepare(self, **kwargs):
        args = {"runtime_version": "0.11.0", "pack_receipt": self.receipt(),
                "engine_receipt": self.receipt(engine=True)}
        args.update(kwargs)
        return bi.prepare_basalt_identity_receipt(PACK, ENGINE, **args)


CFG = SimpleNamespace(pack=PACK, executable=ENGINE, native_profile="stable")


class InklingIdentityTests(unittest.TestCase):
    def prepared(self, fixture, **kwargs):
        a,b,c,d = fixture.patches()
        with a,b,c,d:
            return fixture.prepare(**kwargs)

    def valid(self, fixture, proof):
        with patch.object(bi, "_path_identity", side_effect=fixture.path_identity):
            return bi.valid_basalt_artifact_proof(CFG, proof)

    def test_exact_layout_and_actual_bounded_identity(self):
        layout, total = canonical_layout()
        self.assertEqual((len(layout), total, sha256(layout).hexdigest()), (799, 15_670_484_992, LAYOUT_SHA))
        fixture = VirtualPack()
        proof = self.prepared(fixture)
        self.assertEqual(proof["metadata"]["quantization"], "Basalt Inkling2:NVFP4-MX8")
        self.assertEqual(proof["metadata"]["inkling2_expert_layout_digest"], LAYOUT_SHA)
        self.assertEqual(proof["metadata"]["inkling2_loop_count"], 3)
        self.assertIsNone(proof["metadata"]["chat_protocol"])
        self.assertEqual(proof["template_source"], "embedded_chat_template_section")
        self.assertTrue(self.valid(fixture, proof))
        # Header, meta, vocab, template, exact 799B layout; no weights or native call.
        self.assertEqual(len(fixture.reads), 5)
        self.assertEqual(fixture.reads[-1][1], 799)
        fixture.reads.clear()
        self.assertTrue(self.valid(fixture, proof))
        self.assertEqual(fixture.reads, [])

    def test_no_authoritative_pack_hash_retains_unknown_not_mx8(self):
        fixture = VirtualPack()
        proof = self.prepared(fixture, pack_receipt=fixture.receipt(digest="a" * 64))
        self.assertIsNone(proof["metadata"]["quantization"])
        self.assertFalse(self.valid(fixture, proof))
        self.assertEqual(len(fixture.reads), 4)

    def test_wrong_exact_engine_or_version_before_meta_read(self):
        for kwargs in ({"runtime_version": "0.11.1"},
                       {"engine_receipt": VirtualPack().receipt(engine=True, digest="b" * 64)}):
            fixture = VirtualPack()
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, "runtime mismatch"):
                self.prepared(fixture, **kwargs)
            self.assertEqual(fixture.reads, [])

    def test_descriptor_negatives(self):
        layout,_ = canonical_layout()
        rows = layout.splitlines(keepends=True)
        for kwargs in (
            {"layout": layout.replace(b"20 46 46 ", b"20 8 8 ")},
            {"layout": layout.replace(b"20 46 46 ", b"20 40 40 ")},
            {"layout": b"".join(rows[:-1])}, {"layout": layout + rows[-1]},
            {"layout": layout.replace(b"23 46 46 14619418624 ", b"23 46 46 14619418625 ")},
            {"layout": layout + b" " * 4096}, {"wrong_layout_sha": True},
            {"omit": ("experts.layout",)}, {"omit": ("experts",)},
            {"omit": ("tokenizer/chat_template.jinja",)},
            {"omit": ("gguf",)}, {"omit": ("vision/mmproj",)}, {"declared_experts": 15_670_484_991},
        ):
            with self.subTest(kwargs=tuple(kwargs)), self.assertRaises(ValueError):
                self.prepared(VirtualPack(**kwargs))

    def test_metadata_negatives(self):
        for field, value in (("general.file_type", 8), ("general.quantization_version", True),
                             ("inkling2.loop.count", 2), ("inkling2.loop.start", 5),
                             ("inkling2.loop.end", 17), ("inkling2.block_count", 23),
                             ("inkling2.expert_count", 127), ("inkling2.embedding_length", 2305),
                             ("general.architecture", "qwen35"), ("tokenizer.ggml.pre", "unknown"),
                             ("tokenizer.chat_protocol", "inkling2")):
            meta = canonical_meta()
            meta["gguf_kv"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.prepared(VirtualPack(meta=meta))
        for field, value in (("stq", {"format": "Q4", "avg_bpw": 4.0}), ("dspark", None),
                             ("tensors", {}), ("checkpoint", {}), ("dflash2", {})):
            meta = canonical_meta()
            meta[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.prepared(VirtualPack(meta=meta))

    def test_original_published_pack_missing_prose_annotation(self):
        meta = canonical_meta()
        del meta["checkpoint"]["experts_mxfp8"]
        fixture = VirtualPack(meta=meta)
        proof = self.prepared(fixture)
        self.assertEqual(proof["metadata"]["quantization"], "Basalt Inkling2:NVFP4-MX8")
        self.assertTrue(self.valid(fixture, proof))
        # The old converter omitted prose only; actual MX8 layout remains mandatory.
        layout, _ = canonical_layout()
        fixture = VirtualPack(meta=meta, layout=layout.replace(b"20 46 46 ", b"20 8 8 "))
        with self.assertRaises(ValueError):
            self.prepared(fixture)
        for value in (None, {}, "", "MXFP8", "layers 19, 20, 21, 22: native MXFP8",
                      "layers 20, 21, 22, 23: Q8_0"):
            meta = canonical_meta()
            meta["checkpoint"]["experts_mxfp8"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.prepared(VirtualPack(meta=meta))

    def test_modified_receipt_not_qualified(self):
        fixture = VirtualPack()
        proof = self.prepared(fixture)
        for key, value in (("runtime_version", "0.11.1"), ("template_source", "other"),
                           ("template_digest", "1" * 64), ("renderer", [{}])):
            wrong = deepcopy(proof); wrong[key] = value
            with self.subTest(key=key):
                self.assertFalse(self.valid(fixture, wrong))
        for section in ("pack", "engine"):
            wrong = deepcopy(proof); wrong[section]["sha256"] = "2" * 64
            with self.subTest(section=section):
                self.assertFalse(self.valid(fixture, wrong))
        for key, value in (("architecture", "qwen35"), ("chat_protocol", "inkling2"),
                           ("inkling2_loop_count", True), ("inkling2_expert_layout_digest", "3" * 64),
                           ("quantization", "Basalt NVFP4")):
            wrong = deepcopy(proof); wrong["metadata"][key] = value
            with self.subTest(key=key):
                self.assertFalse(self.valid(fixture, wrong))
        wrong = deepcopy(proof); del wrong["metadata"]["chat_protocol"]
        self.assertFalse(self.valid(fixture, wrong))

    def test_exact_inkling_markers_cannot_fall_back_to_generic_receipt(self):
        fixture = VirtualPack()
        proof = self.prepared(fixture)
        for missing in (None, "inkling2_loop_count", "inkling2_expert_layout_digest"):
            wrong = deepcopy(proof)
            wrong["pack"]["sha256"] = "2" * 64
            wrong["metadata"]["quantization"] = "Basalt NVFP4"
            if missing is not None:
                wrong["metadata"].pop(missing, None)
            with self.subTest(missing=missing):
                self.assertFalse(self.valid(fixture, wrong))
        # One marker with a malformed value is still an Inkling receipt claim.
        for marker in ("inkling2_loop_count", "inkling2_expert_layout_digest"):
            wrong = deepcopy(proof)
            wrong["pack"]["sha256"] = "2" * 64
            wrong["metadata"]["quantization"] = "Basalt NVFP4"
            for key in ("inkling2_loop_count", "inkling2_expert_layout_digest"):
                wrong["metadata"].pop(key, None)
            wrong["metadata"][marker] = None
            with self.subTest(marker=marker):
                self.assertFalse(self.valid(fixture, wrong))

    def test_existing_stq_embedded_identity_unchanged(self):
        meta = {"gguf_kv": {"general.architecture": "qwen35"}, "stq": {"format": "STQ3", "avg_bpw": 3.0}}
        fixture = VirtualPack(meta=meta, omit=("experts.layout", "experts", "gguf", "vision/mmproj"))
        proof = self.prepared(fixture, pack_receipt=fixture.receipt(digest="a" * 64))
        self.assertEqual(proof["metadata"]["quantization"], "Basalt STQ:STQ3:avg_bpw=3.0")
        self.assertEqual(proof["template_source"], "embedded_chat_template_section")
        self.assertTrue(self.valid(fixture, proof))
        self.assertEqual(len(fixture.reads), 4)
