"""Read-only V3 token-fit planning. Never loads native code or a model."""

import argparse
import collections
import hashlib
import json
import struct
import zipfile
from pathlib import Path, PurePosixPath

RECIPE_SHA = "ae1413756c78bd086a5a9ffe86101d736814cfd7e2513dc919bbf2973e77716d"
ZIP_SHA = "5b63558a6c7046cdc032547d16044d8fc395f138a2796b5c243c77f40c66c684"
ROLE_SHA = "bb96badc5459622e3ad6f26856ed0a4f5006c10aeed7d8f23175cc84670c63d9"
ROLE_CANONICAL = "2e018ebac5261cc12e702012dfbb94b6ce21575db5de3feb7746c9c5d5969bd7"
MANIFEST_SHA = "065ce87d3f413e547bfaa828172b4b3062a1a5eb0a26c443fdc977d7e16c2580"
# SHA-256 of canonical(wire/v3-manifest.json["rows"]) in the pinned archive.
ORDERED_ROWS_SHA = "0b3168cb86471f6159be640b249b2f720fede6e115783cbc54958f8238342f2c"
HELPER_SHA = "d1471345cb4a612221f120c88e2aa95892bba2f2efbb721633e8f8bc1863f764"
MODEL_SHA = "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"
ENGINE_SHA = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"
CUDA_MANIFEST_SHA = "edd94067afd63cc66a514c60c33b8d815b4f41f70e7eb96f7482d892bc966d96"
CORE = {
    "llama.dll": [4719104, "4c533ab5ea4b755caae506f9d2a419eaf7348f05a58d6e819b4f99335a6fe335"],
    "ggml.dll": [78848, "1999c86984780da4c1bf1249c910acee43b6447f5b07eafb50eacc372f39c9fb"],
    "ggml-base.dll": [892416, "d7acc2ee21e7b66283d2ce5f490d03dedb15d4d1cc48b19675690cca2fadfd35"],
    "libomp.dll": [856064, "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40"],
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def strict_json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("nonfinite JSON value")

    return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _validated_role_frame(role, manifest):
    """Validate ordered role-only inputs and return metadata plus private frame."""
    from local_ai_hub.nomic_managed_preset import NomicHoldoutInputs

    require(type(role) is dict and set(role) == {"documents", "cases"}, "role roster")
    require(digest(canonical(role)) == ROLE_CANONICAL, "role canonical identity")
    require(type(manifest) is dict, "manifest contract")
    flags = manifest.get("flags")
    require(manifest.get("schema") == "nomic_frozen_blind_wire_manifest.v3"
            and manifest.get("model_sha256") == MODEL_SHA
            and manifest.get("runtime_expected_tag") == "b13584"
            and type(manifest.get("context_limit_tokens")) is int and manifest["context_limit_tokens"] == 512
            and type(flags) is dict and set(flags) == {"add_special", "parse_special", "with_pieces"}
            and flags["add_special"] is True and flags["parse_special"] is True and flags["with_pieces"] is False
            and manifest.get("role_only_projection_raw_sha256") == ROLE_SHA
            and manifest.get("role_only_projection_canonical_sha256") == ROLE_CANONICAL
            and type(manifest.get("native_measured_token_count")) is int and manifest["native_measured_token_count"] == 0
            and manifest.get("native_token_fit") == "UNKNOWN_NOT_RUN", "manifest contract")
    rows = []
    framed = []
    seen_ids = set()
    inputs = NomicHoldoutInputs()
    counts = collections.Counter()
    for kind, key, idkey in (("document", "documents", "document_id"), ("query", "cases", "case_id")):
        items = role[key]
        require(type(items) is list and len(items) == 40, "role count")
        require(all(type(item) is dict and set(item) == {idkey, "language", "text"}
                    and type(item[idkey]) is str and item[idkey] for item in items), "role fields")
        ids = [item[idkey] for item in items]
        require(ids == sorted(ids), "role order")
        for ordinal, item in enumerate(items, 1):
            ident, language, text = item[idkey], item["language"], item["text"]
            require(type(language) is str and language in {"cs", "en"}
                    and type(text) is str and text.strip() and "\0" not in text, "invalid role input")
            raw = text.encode("utf-8")
            require(len(raw) <= 16384, "raw byte bound")
            # Keep original spelling on the wire. Only the managed duplicate
            # key uses case folding and NFKC, independent of language tags.
            wire = inputs.add(text, query=kind == "query", language=language).encode("utf-8")
            require(1 <= len(wire) <= 16401, "wire byte bound")
            idhash = digest(ident.encode("utf-8"))
            require(idhash not in seen_ids, "duplicate ID")
            seen_ids.add(idhash)
            rows.append({"row": f"{kind}:{ordinal}", "role": kind, "language": language,
                         "id_sha256": idhash, "raw_sha256": digest(raw), "raw_utf8_bytes": len(raw),
                         "wire_sha256": digest(wire), "wire_utf8_bytes": len(wire),
                         "parser_duplicate_of": None, "wire_duplicate_of": None,
                         "token_count": None, "token_fit_status": "UNKNOWN_NOT_RUN"})
            framed.append(wire)
            counts[kind, language] += 1
    require(counts == {(kind, lang): 20 for kind in ("document", "query") for lang in ("cs", "en")},
            "language counts")
    require(type(manifest.get("rows")) is list and canonical(rows) == canonical(manifest["rows"]),
            "ordered row mismatch")
    frame = struct.pack("<I", len(framed)) + b"".join(struct.pack("<I", len(w)) + w for w in framed)
    require(type(manifest.get("frame_bytes")) is int and len(frame) == manifest["frame_bytes"]
            and digest(frame) == manifest.get("frame_sha256"), "frame identity")
    return rows, frame


def role_plan(role, manifest):
    """Return metadata only. Never include role text in reports."""
    return _validated_role_frame(role, manifest)[0]


def validate_archive(path, *, include_frame=False):
    """Validate pinned immutable archive without extraction or script execution."""
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 3_000_000, "archive path")
    data = path.read_bytes()
    require(digest(data) == ZIP_SHA, "archive digest")
    import io
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        names = [entry.filename for entry in infos]
        require(len(names) == len(set(names)) == 51, "archive roster")
        require(sum(entry.file_size for entry in infos) <= 10_000_000, "archive expansion bound")
        for entry in infos:
            name = PurePosixPath(entry.filename)
            require(not name.is_absolute() and ".." not in name.parts and "\\" not in entry.filename
                    and not entry.is_dir() and not entry.flag_bits & 1, "archive member path")
        sums = {}
        for line in archive.read("SHA256SUMS").decode("utf-8").splitlines():
            sha, name = line.split("  ", 1)
            require(name not in sums, "duplicate checksum")
            sums[name] = sha
        require(set(sums) == set(names) - {"SHA256SUMS"}, "checksum roster")
        for name, sha in sums.items():
            require(digest(archive.read(name)) == sha, "member digest")
        role_bytes = archive.read("candidate/v3-role-only-projection.json")
        manifest_bytes = archive.read("wire/v3-manifest.json")
        helper = archive.read("wire/native-tokenizer-helper.cpp")
        require(digest(role_bytes) == ROLE_SHA and digest(manifest_bytes) == MANIFEST_SHA
                and digest(helper) == HELPER_SHA, "pinned member identity")
        rows, frame = _validated_role_frame(strict_json(role_bytes), strict_json(manifest_bytes))
        # Private transport only. The CLI and reports never expose the frame.
        return (rows, frame) if include_frame else rows


def plan(recipe_path, archive_path):
    require(recipe_path.is_file() and not recipe_path.is_symlink()
            and recipe_path.stat().st_size <= 100_000, "recipe path")
    raw = recipe_path.read_bytes()
    require(digest(raw) == RECIPE_SHA, "recipe digest")
    recipe = strict_json(raw.decode("utf-8-sig").encode())
    identity = recipe["identity"]
    require(identity["sha256"] == MODEL_SHA and identity["engineSha256"] == ENGINE_SHA
            and identity["runtime"] == "b13584" and identity["coreDlls"] == CORE
            and identity["cudaHistoricalSource"]["currentProductionRawManifestPin"] == CUDA_MANIFEST_SHA
            and recipe["carrier"]["abi"].startswith("Windows AMD64 MS ABI"), "recipe identity")
    rows = validate_archive(archive_path)
    return {"schema": "nomic_vocab_preflight_plan.v1", "status": "HOLD",
            "reason": "fresh_runtime_model_abi_and_resource_admission_not_observed",
            "recipe_sha256": RECIPE_SHA, "archive_sha256": ZIP_SHA,
            "manifest_sha256": MANIFEST_SHA, "helper_sha256": HELPER_SHA,
            "expected_model_sha256": MODEL_SHA, "expected_engine_sha256": ENGINE_SHA,
            "expected_cuda_manifest_sha256": CUDA_MANIFEST_SHA, "expected_core": CORE,
            "pinned_helper_execution_allowed": False,
            "pinned_helper_blockers": ["runtime_identity_not_bound_to_helper_launch",
                                       "windows_loader_resolution_unverified",
                                       "fresh_resource_admission_not_observed"],
            "rows": rows, "native_executed": False, "qualification": False,
            "activation_allowed": False}


def project_count_output(raw, rows):
    """Parse carrier stdout as untrusted counts. This does not authenticate execution."""
    require(type(raw) is bytes and 0 < len(raw) <= 560 and type(rows) is list and len(rows) == 80,
            "count output bounds")
    # Carrier stdout is positional only. Bind it to the exact snapshot used
    # for the frozen frame, even if the caller changed rows after validation.
    snapshot = canonical(rows)
    require(digest(snapshot) == ORDERED_ROWS_SHA, "ordered count identity mismatch")
    rows = strict_json(snapshot)
    separator = b"\r\n" if b"\r\n" in raw else b"\n"
    require(raw.endswith(separator), "count output terminator")
    lines = raw[:-len(separator)].split(separator)
    require(len(lines) == 80, "count output roster")
    result = []
    for line, row in zip(lines, rows):
        require(1 <= len(line) <= 5 and line.isdigit() and not line.startswith(b"0"), "invalid count")
        count = int(line)
        require(1 <= count <= 65536, "count out of bounds")
        result.append({"id_sha256": row["id_sha256"], "role": row["role"], "language": row["language"],
                       "token_count": count, "over512": count > 512})
    return {"schema": "nomic_vocab_count_projection.v1", "status": "UNAUTHENTICATED_COUNTS",
            "model_sha256": MODEL_SHA, "manifest_sha256": MANIFEST_SHA,
            "rows": result, "max_tokens": max(row["token_count"] for row in result),
            "over512_count": sum(row["over512"] for row in result),
            "qualification": False, "activation_allowed": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = plan(args.recipe, args.archive)
    except (ValueError, KeyError, TypeError, OSError, zipfile.BadZipFile):
        parser.exit(1, "HOLD: input identity or structure invalid\n")
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
