"""Automated Hugging Face Hub model publisher for Local AI Hub fine-tuned models.

Handles:
- Safety validation (preventing dataset/source leakage).
- Automatic Model Card generation with benchmark before/after metrics.
- Uploading LoRA adapters (Qwen / Transformers) and Laya checkpoints.
- Single run or matrix batch publishing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .artifact_identity import PUBLISH_ARTIFACT_ALLOWLIST, artifact_bundle_sha256, artifact_sha256_map, sha256_file

logger = logging.getLogger(__name__)

# File patterns strictly excluded from public repository uploads
FORBIDDEN_UPLOAD_PATTERNS = [
    "*.jsonl",
    "*.lock",
    "*.tmp",
    "*.bak",
    "data/*",
    "data",
    "*.dataset-manifest.json",
    "*train*.jsonl",
    "*eval*.jsonl",
    "*benchmark-cases*.json",
]

# Staged exports may contain only public model identity, never local filesystem paths.
_LOCAL_EXPORT_PATH_RE = re.compile(
    r"(?i)(?:\b[A-Z]:[\/]|\\\\[^\/\s]+[\/]|(?<![:\w/])/(?:home|users|root|tmp|private|mnt|workspace|workspaces|var|opt|data|appdata|programdata|repos|projects)/)[^\s\"'<>;,)]*"
)


def _sha256(path: Path) -> str:
    return sha256_file(path)


def _load_publish_approval(
    run_path: Path, artifact_dir: Path, *, repo_id: str, private: bool,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    training_path = artifact_dir / "training_run.json"
    if not training_path.is_file() and (run_path / "training_run.json").is_file():
        training_path = run_path / "training_run.json"
    approval_path = run_path / "publish_approval.json"
    qualification_path = run_path / "qualification.json"
    if not training_path.is_file() or not approval_path.is_file() or not qualification_path.is_file():
        raise ValueError("publishing needs training_run.json, qualification.json, and operator-authored publish_approval.json")
    if training_path.is_symlink() or qualification_path.is_symlink() or approval_path.is_symlink():
        raise ValueError("training and qualification receipts must be regular local files")
    try:
        training = json.loads(training_path.read_text(encoding="utf-8"))
        qualification = json.loads(qualification_path.read_text(encoding="utf-8"))
        approval = json.loads(approval_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read publication identity or approval: {exc}") from exc
    if not isinstance(training, dict) or not isinstance(qualification, dict) or not isinstance(approval, dict):
        raise ValueError("training receipt, qualification manifest, and publication approval must be JSON objects")
    if set(approval) != {
        "schema_version", "approved", "training_run_sha256", "qualification_sha256",
        "qualification_id", "visibility", "repo_id", "base_model", "base_revision",
        "public_base_model", "license", "artifact_sha256",
    }:
        raise ValueError("publication approval fields do not match the reviewed contract")
    if approval.get("schema_version") != 1 or approval.get("approved") is not True:
        raise ValueError("publication approval must use schema_version 1 and approved=true")
    if approval.get("training_run_sha256") != _sha256(training_path):
        raise ValueError("publication approval training_run_sha256 must match the exact training receipt")
    if qualification_path.is_symlink() or approval.get("qualification_sha256") != _sha256(qualification_path):
        raise ValueError("publication approval qualification_sha256 must match the exact local qualification manifest")
    if (
        qualification.get("schema_version") != 2
        or qualification.get("recommendation") != "shadow_candidate"
        or qualification.get("activation") != "not_performed"
    ):
        raise ValueError("qualification manifest does not authorize shadow-candidate distribution")
    qualification_id = qualification.get("qualification_id")
    unsigned_qualification = {key: value for key, value in qualification.items() if key != "qualification_id"}
    expected_qualification_id = hashlib.sha256(
        json.dumps(unsigned_qualification, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if qualification_id != expected_qualification_id:
        raise ValueError("qualification_id does not match qualification manifest contents")
    checks = qualification.get("checks")
    if not isinstance(checks, dict) or not checks or any(value is not True for value in checks.values()):
        raise ValueError("qualification manifest does not contain passing checks")
    thresholds = _public_numeric_map(qualification.get("thresholds"), "thresholds")
    baseline = qualification.get("baseline")
    candidate = qualification.get("candidate")
    _public_numeric_map(baseline.get("metrics") if isinstance(baseline, dict) else None, "baseline metrics")
    _public_numeric_map(candidate.get("metrics") if isinstance(candidate, dict) else None, "candidate metrics")
    if not thresholds or set(checks) != set(thresholds):
        raise ValueError("qualification manifest checks do not match its thresholds")
    dataset = qualification.get("dataset")
    if not isinstance(dataset, dict) or not isinstance(dataset.get("sha256"), str) or not re.fullmatch(r"[a-fA-F0-9]{64}", dataset["sha256"]):
        raise ValueError("qualification manifest needs exact dataset SHA-256 provenance")
    if approval.get("qualification_id") != qualification.get("qualification_id"):
        raise ValueError("publication approval qualification_id does not match qualification manifest")
    if not isinstance(approval.get("qualification_id"), str) or not approval["qualification_id"].strip():
        raise ValueError("publication approval needs a qualification_id")
    expected_visibility = "private" if private else "public"
    if approval.get("visibility") != expected_visibility:
        raise ValueError(f"publication approval visibility must be {expected_visibility}")
    if approval.get("repo_id") != repo_id:
        raise ValueError("publication approval repo_id must match the exact destination repository")
    base_model = training.get("base_model")
    base_revision = training.get("resolved_model_revision") or training.get("base_revision")
    if not isinstance(base_model, str) or not base_model.strip() or not isinstance(base_revision, str) or not base_revision.strip():
        raise ValueError("training receipt needs exact base_model and resolved base revision")
    if not re.fullmatch(r"[A-Fa-f0-9]{7,64}", base_revision):
        raise ValueError("resolved base revision must be an exact hexadecimal commit ID")
    if approval.get("base_model") != base_model or approval.get("base_revision") != base_revision:
        raise ValueError("publication approval base identity does not match training receipt")
    public_base_model = approval.get("public_base_model")
    if not isinstance(public_base_model, str) or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", public_base_model):
        raise ValueError("publication approval needs a public owner/repository base model ID")
    license_id = approval.get("license")
    if not isinstance(license_id, str) or not re.fullmatch(r"[A-Za-z0-9.+-]{2,64}", license_id):
        raise ValueError("publication approval needs an explicit SPDX license identifier")
    files = artifact_sha256_map(artifact_dir)
    approved_files = approval.get("artifact_sha256")
    if not isinstance(approved_files, dict) or approved_files != files:
        raise ValueError("publication approval artifact_sha256 must exactly match current allowlisted files")
    if qualification.get("candidate_artifacts") != files:
        raise ValueError("qualification manifest candidate_artifacts do not match current allowlisted files")
    candidate = qualification.get("candidate")
    candidate_model = candidate.get("model") if isinstance(candidate, dict) else None
    candidate_digest = candidate_model.get("artifact_sha256") if isinstance(candidate_model, dict) else None
    bundle_digest = artifact_bundle_sha256(files)
    if (
        qualification.get("candidate_artifact_bundle_sha256") != bundle_digest
        or not isinstance(candidate_digest, str)
        or (candidate_digest.lower() not in files.values() and candidate_digest.lower() != bundle_digest)
    ):
        raise ValueError("qualification candidate model identity does not match current allowlisted files")
    if qualification.get("training_run_sha256") != _sha256(training_path):
        raise ValueError("qualification manifest does not bind the exact training receipt")
    if qualification.get("base_model") != base_model or qualification.get("base_revision") != base_revision:
        raise ValueError("qualification manifest base identity does not match training receipt")
    provenance = qualification.get("provenance")
    provenance_keys = {
        "training_run_sha256", "candidate_artifact_bundle_sha256", "baseline_report_sha256",
        "candidate_report_sha256", "base_model", "base_revision", "evidence_class",
    }
    if (not isinstance(provenance, dict) or set(provenance) != provenance_keys
            or provenance.get("training_run_sha256") != _sha256(training_path)
            or provenance.get("candidate_artifact_bundle_sha256") != bundle_digest
            or provenance.get("base_model") != base_model
            or provenance.get("base_revision") != base_revision
            or provenance.get("evidence_class") not in {
                "operator-reviewed-local", "synthetic-fixture", "unverified",
            }
            or any(not isinstance(provenance.get(key), str)
                   or re.fullmatch(r"[a-fA-F0-9]{64}", provenance[key]) is None
                   for key in ("baseline_report_sha256", "candidate_report_sha256"))):
        raise ValueError("qualification manifest provenance does not bind exact inputs")
    approval["license"] = license_id
    return training, approval, qualification


def _redact_model_metadata(value: Any, public_base_model: str) -> Any:
    if isinstance(value, dict):
        return {
            key: public_base_model if key in {"name_or_path", "_name_or_path", "base_model_name_or_path"} else _redact_model_metadata(item, public_base_model)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_model_metadata(item, public_base_model) for item in value]
    return value


def _safe_public_token(value: Any) -> str | None:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:+-]{1,80}", value):
        return value
    return None


def _public_numeric_map(value: Any, label: str) -> dict[str, int | float]:
    if not isinstance(value, dict):
        raise ValueError(f"qualification {label} must be a metrics object")
    result: dict[str, int | float] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:@+-]{1,100}", key):
            raise ValueError(f"qualification {label} has an unsafe metric name")
        if item is None:
            continue
        if type(item) not in {int, float} or not math.isfinite(item):
            raise ValueError(f"qualification {label} must contain only finite numbers")
        result[key] = item
    return result


def resolve_hf_token(explicit_token: str | None = None) -> str:
    """Resolve Hugging Face API token from argument, environment, or local cache."""
    if explicit_token and explicit_token.strip():
        return explicit_token.strip()

    env_token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    try:
        from huggingface_hub import get_token

        cached_token = get_token()
        if cached_token and cached_token.strip():
            return cached_token.strip()
    except Exception:
        pass

    raise RuntimeError(
        "Hugging Face token not found.\n"
        "To authenticate, please do one of the following:\n"
        "  1. Run 'huggingface-cli login' in terminal\n"
        "  2. Set environment variable: $env:HF_TOKEN = 'hf_...'\n"
        "  3. Pass --token flag"
    )


def generate_model_card(
    run_dir: Path | str,
    repo_id: str,
    is_laya: bool = False,
    *,
    license_id: str | None = None,
    base_model_id: str | None = None,
    qualification: dict[str, Any] | None = None,
) -> str:
    """Generate a clean, informative Hugging Face Model Card (README.md)."""
    p = Path(run_dir)
    after_report_path = p / "benchmark-after.json"
    before_report_path = p / "benchmark-before.json"
    training_run_path = (p / "adapter" / "training_run.json") if (p / "adapter" / "training_run.json").exists() else (p / "training-run.json")
    if not training_run_path.exists() and (p / "training_run.json").exists():
        training_run_path = p / "training_run.json"

    after_data = json.loads(after_report_path.read_text(encoding="utf-8")) if qualification is None and after_report_path.exists() else {}
    before_data = json.loads(before_report_path.read_text(encoding="utf-8")) if qualification is None and before_report_path.exists() else {}
    train_data = json.loads(training_run_path.read_text(encoding="utf-8")) if training_run_path.exists() else {}

    base_model = base_model_id or train_data.get("base_model")
    if not isinstance(base_model, str) or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", base_model):
        raise ValueError("model card needs an exact public owner/repository base model ID")
    if not isinstance(license_id, str) or not license_id.strip():
        raise ValueError("model card needs explicit license from publication approval")
    if is_laya:
        raise ValueError("Publishing retired neural Decision models is no longer supported")
    task_type = _safe_public_token(train_data.get("task_type"))
    if not task_type:
        raise ValueError("model card needs exact task_type from training receipt")
    if task_type == "decision_model":
        raise ValueError("Publishing retired neural Decision models is no longer supported")
    if task_type == "preprocess_card":
        raise ValueError("Publishing retired preprocessing fine-tuned models is no longer supported")

    lines = [
        "---",
        f"license: {license_id}",
        f"base_model: {base_model}",
        f"pipeline_tag: {'text-classification' if is_laya else 'text-generation'}",
        "tags:",
        "  - local-ai-hub",
        "  - code",
        f"  - {'laya' if is_laya else 'lora'}",
        "---",
        "",
        f"# {repo_id}",
        "",
        "Fine-tuned model trained by [Local AI Hub](https://github.com/local-ai-hub) for local repository intelligence.",
        "",
        "## Model Details",
        f"- **Base Model:** `{base_model}`",
        f"- **Task Type:** `{task_type}`",
        f"- **Architecture:** {'Laya ModernBERT router' if is_laya else 'Transformers PEFT LoRA adapter'}",
        f"- **License:** {license_id}",
        "",
    ]

    if train_data:
        hardware = train_data.get("gpu")
        hardware = hardware if isinstance(hardware, str) and re.fullmatch(r"[A-Za-z0-9 .()+_-]{1,120}", hardware) else "not disclosed"
        quantization = _safe_public_token(train_data.get("quantization")) or "not disclosed"
        epochs_value = train_data.get("epochs")
        epochs = epochs_value if type(epochs_value) in {int, float} else (
            len(epochs_value) if isinstance(epochs_value, list) else "N/A"
        )
        elapsed_value = train_data.get("elapsed_seconds")
        elapsed_seconds = elapsed_value if type(elapsed_value) in {int, float} else "N/A"
        lines.extend([
            "## Training Details",
            f"- **Epochs:** {epochs}",
            f"- **Quantization:** {quantization}",
            f"- **GPU / Hardware:** {hardware}",
            f"- **Elapsed Seconds:** {elapsed_seconds}",
            "",
        ])

    if qualification is not None:
        after_summary = qualification.get("candidate", {}).get("metrics", {})
        before_summary = qualification.get("baseline", {}).get("metrics", {})
    else:
        after_summary = after_data.get("summary", {})
        before_summary = before_data.get("summary", {}).get("base", {}) if "base" in before_data.get("summary", {}) else before_data.get("summary", {})

    if after_summary or before_summary:
        lines.extend([
            "## Benchmark Results (Paired Evaluation)",
            "",
            "| Metric | Baseline (Before) | Candidate (After) | Delta |",
            "|---|---|---|---|",
        ])
        keys = sorted(set(list(before_summary.keys()) + list(after_summary.keys())))
        for k in keys:
            if re.fullmatch(r"[A-Za-z0-9_.:@+-]{1,100}", str(k)) and (
                isinstance(before_summary.get(k), (int, float)) or isinstance(after_summary.get(k), (int, float))
            ):
                v_before = before_summary.get(k, "N/A")
                v_after = after_summary.get(k, "N/A")
                delta_str = "N/A"
                if isinstance(v_before, (int, float)) and isinstance(v_after, (int, float)):
                    d = v_after - v_before
                    delta_str = f"{d:+.4f}" if isinstance(d, float) else f"{d:+d}"
                    v_before = f"{v_before:.4f}" if isinstance(v_before, float) else str(v_before)
                    v_after = f"{v_after:.4f}" if isinstance(v_after, float) else str(v_after)
                lines.append(f"| `{k}` | {v_before} | {v_after} | {delta_str} |")
        lines.append("")

    lines.extend([
        "## How to Use with Local AI Hub",
        "",
        "### Automatic download:",
        "```bash",
        f"python tools/download_hf_model.py --repo {repo_id}",
        "```",
        "",
    ])
    if is_laya:
        lines.extend([
            "### In `~/.local-ai-hub/config.toml`:",
            "```toml",
            "[laya.runtime]",
            f'checkpoint_path = "{repo_id}"',
            "```",
            "",
        ])
    else:
        lines.extend(["Use the adapter with its matching base model in the intended task environment.", "The Hub does not infer a runtime role from an arbitrary adapter.", ""])

    return "\n".join(lines)


def publish_run_to_hf(
    run_dir: Path | str,
    repo_id: str,
    *,
    token: str | None = None,
    private: bool = True,
    commit_message: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Publish a single fine-tuned model run (adapter or Laya checkpoint) to Hugging Face."""
    run_path = Path(run_dir).resolve()
    if not run_path.exists():
        raise FileNotFoundError(f"Run directory not found: {run_path}")
    if not isinstance(repo_id, str) or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repo_id):
        raise ValueError("repo_id must be an exact public owner/repository ID")

    # Determine artifact directory
    is_laya = False
    if (run_path / "checkpoint").exists() and (run_path / "checkpoint").is_dir():
        artifact_dir = run_path / "checkpoint"
        is_laya = True
    elif (run_path / "adapter").exists() and (run_path / "adapter").is_dir():
        artifact_dir = run_path / "adapter"
    elif any(run_path.glob("*.safetensors")):
        artifact_dir = run_path
    else:
        raise ValueError(f"No model artifacts (adapter/ or checkpoint/ or .safetensors) found in {run_path}")
    if artifact_dir.is_symlink() or (
        hasattr(artifact_dir, "is_junction") and artifact_dir.is_junction()
    ):
        raise ValueError("model artifact directory must not be a symlink or junction")

    receipt_path = artifact_dir / "training_run.json"
    if not receipt_path.is_file() and (run_path / "training_run.json").is_file():
        receipt_path = run_path / "training_run.json"
    if receipt_path.is_file():
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("training_run.json is invalid") from exc
        if isinstance(receipt, dict):
            if receipt.get("task_type") == "preprocess_card":
                raise ValueError("Publishing retired preprocessing fine-tuned models is no longer supported")
            if is_laya or receipt.get("task_type") == "decision_model":
                raise ValueError("Publishing retired neural Decision models is no longer supported")

    training, approval, qualification = _load_publish_approval(run_path, artifact_dir, repo_id=repo_id, private=private)
    qualification_provenance = qualification.get("provenance")
    evidence_class = (
        qualification_provenance.get("evidence_class")
        if isinstance(qualification_provenance, dict)
        else None
    )
    dataset = qualification["dataset"]
    baseline_metrics = _public_numeric_map(qualification["baseline"]["metrics"], "baseline metrics")
    candidate_metrics = _public_numeric_map(qualification["candidate"]["metrics"], "candidate metrics")
    thresholds = _public_numeric_map(qualification["thresholds"], "thresholds")
    public_keys = (
        "schema", "name", "task_type", "base_model", "base_revision", "resolved_model_revision",
        "run_manifest_sha256", "train_sha256", "evaluation_sha256", "quantization",
        "quantization_format", "torch", "transformers", "peft", "seed", "epochs", "elapsed_seconds",
    )
    public_record = {key: training[key] for key in public_keys if key in training}
    public_record["schema"] = "local-ai-hub-finetune-public-v1"
    public_record["name"] = _safe_public_token(run_path.name) or "trained-model"
    public_record["task_type"] = _safe_public_token(training.get("task_type")) or "unspecified"
    for key in ("quantization", "quantization_format", "torch", "transformers", "peft"):
        value = public_record.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._:+-]{1,80}", value):
            public_record.pop(key, None)
    for key in ("seed", "epochs", "elapsed_seconds"):
        value = public_record.get(key)
        if type(value) not in {int, float}:
            public_record.pop(key, None)
    for key in ("run_manifest_sha256", "train_sha256", "evaluation_sha256"):
        value = public_record.get(key)
        if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
            public_record.pop(key, None)
    public_record["base_model"] = approval["public_base_model"]
    public_record["base_revision"] = approval["base_revision"]
    public_record["resolved_model_revision"] = approval["base_revision"]
    public_record["qualification_id"] = approval["qualification_id"]
    public_record["candidate_model_sha256"] = qualification["candidate"]["model"]["artifact_sha256"]
    public_record["qualified_artifact_sha256"] = approval["artifact_sha256"]
    public_record["training_run_sha256"] = approval["training_run_sha256"]
    public_record["license"] = approval["license"]
    public_record["qualification_sha256"] = approval["qualification_sha256"]
    public_record["qualification_recommendation"] = qualification["recommendation"]
    public_record["dataset_sha256"] = dataset["sha256"]
    public_record["baseline_metrics"] = baseline_metrics
    public_record["candidate_metrics"] = candidate_metrics
    public_record["qualification_thresholds"] = thresholds
    public_record["qualification_checks"] = qualification["checks"]
    card = generate_model_card(
        run_path,
        repo_id,
        is_laya=is_laya,
        license_id=approval["license"],
        base_model_id=approval["public_base_model"],
        qualification=qualification,
    )

    with tempfile.TemporaryDirectory(prefix="local-ai-hub-publish-") as temporary_dir:
        stage = Path(temporary_dir)
        sources = [source for source in artifact_dir.iterdir()
                   if source.is_file() and source.name in PUBLISH_ARTIFACT_ALLOWLIST]
        if {source.name for source in sources} != set(approval["artifact_sha256"]):
            raise ValueError("allowlisted artifacts changed after approval")
        for source in sources:
            if source.is_symlink():
                raise ValueError("allowlisted model artifacts must not be symlinks")
            source_bytes = source.read_bytes()
            if hashlib.sha256(source_bytes).hexdigest() != approval["artifact_sha256"].get(source.name):
                raise ValueError(f"allowlisted artifact changed after approval: {source.name}")
            destination = stage / source.name
            if source.suffix == ".json":
                try:
                    metadata = json.loads(source_bytes.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(f"allowlisted artifact metadata is invalid: {source.name}") from exc
                destination.write_text(
                    json.dumps(_redact_model_metadata(metadata, approval["public_base_model"]), indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                )
            else:
                destination.write_bytes(source_bytes)
        (stage / "README.md").write_text(card, encoding="utf-8")
        public_record["artifact_sha256"] = artifact_sha256_map(stage)
        (stage / "training_run.public.json").write_text(json.dumps(public_record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        local_identities = [str(run_path)]
        if isinstance(training.get("base_model"), str) and Path(training["base_model"]).is_absolute():
            local_identities.append(training["base_model"])
        for staged_file in stage.iterdir():
            if staged_file.is_file() and staged_file.suffix in {".json", ".md", ".txt"}:
                content = staged_file.read_text(encoding="utf-8", errors="replace")
                if _LOCAL_EXPORT_PATH_RE.search(content) or any(
                    identity and identity in content for identity in local_identities
                ):
                    raise ValueError(f"private local path remains in staged export: {staged_file.name}")

        if dry_run:
            return {
                "repo_id": repo_id,
                "private": private,
                "qualification_id": approval["qualification_id"],
                "publish_eligible": evidence_class == "operator-reviewed-local",
                "files": sorted(path.name for path in stage.iterdir() if path.is_file()),
                "dry_run": True,
                "success": True,
            }

        if evidence_class != "operator-reviewed-local":
            raise ValueError("publication requires operator-reviewed local qualification evidence")

        auth_token = resolve_hf_token(token)
        from huggingface_hub import HfApi

        api = HfApi(token=auth_token)

        logger.info("Creating / checking Hugging Face repository %s (private=%s)...", repo_id, private)
        api.create_repo(repo_id=repo_id, private=private, exist_ok=True, repo_type="model")
        msg = commit_message or f"Upload qualified fine-tuned {artifact_dir.name} from Local AI Hub"
        logger.info("Uploading allowlisted artifacts to %s...", repo_id)
        commit_info = api.upload_folder(
            folder_path=str(stage),
            repo_id=repo_id,
            repo_type="model",
            commit_message=msg,
            ignore_patterns=FORBIDDEN_UPLOAD_PATTERNS,
        )

    repo_url = f"https://huggingface.co/{repo_id}"
    logger.info("Successfully published model to %s", repo_url)
    return {
        "repo_id": repo_id,
        "repo_url": repo_url,
        "artifact_dir": str(artifact_dir),
        "is_laya": is_laya,
        "commit_info": str(commit_info),
        "success": True,
    }


def publish_matrix_to_hf(
    matrix_dir: Path | str,
    repo_prefix: str,
    *,
    token: str | None = None,
    private: bool = True,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Publish all models in a matrix run folder to Hugging Face under repo_prefix/model_name."""
    m_path = Path(matrix_dir).resolve()
    if not m_path.exists():
        raise FileNotFoundError(f"Matrix directory not found: {m_path}")

    # Clean prefix
    prefix = repo_prefix.strip().rstrip("/")

    # Detect model subdirectories
    subdirs = [d for d in m_path.iterdir() if d.is_dir() and ((d / "adapter").exists() or (d / "checkpoint").exists())]
    if not subdirs:
        # Check if matrix_dir itself is a model run
        if (m_path / "adapter").exists() or (m_path / "checkpoint").exists():
            subdirs = [m_path]
        else:
            raise ValueError(f"No model runs found under matrix directory: {m_path}")

    results = []
    for d in sorted(subdirs, key=lambda x: x.name):
        model_name = d.name
        # Sanitize model name for HF repo ID
        clean_model_name = re.sub(r"[^a-zA-Z0-9._-]", "-", model_name)
        full_repo_id = f"{prefix}/{clean_model_name}" if "/" not in prefix else f"{prefix.split('/')[0]}/{prefix.split('/')[1]}-{clean_model_name}"

        logger.info("Publishing matrix component %s -> %s", d.name, full_repo_id)
        res = publish_run_to_hf(d, full_repo_id, token=token, private=private, dry_run=dry_run)
        results.append(res)

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish Local AI Hub fine-tuned models to Hugging Face Hub")
    parser.add_argument("--run-dir", required=True, type=Path, help="Path to single model run or matrix folder")
    parser.add_argument("--repo-id", help="Full repository ID (e.g. username/my-model) for single run")
    parser.add_argument("--repo-prefix", help="Repository prefix (e.g. username) when publishing a matrix of models")
    parser.add_argument("--token", help="Hugging Face token (defaults to HF_TOKEN or huggingface-cli cache)")
    parser.add_argument("--public", action="store_true", help="Publish publicly; requires matching explicit public approval")
    parser.add_argument("--dry-run", action="store_true", help="Validate approval and export allowlist without Hugging Face calls")
    parser.add_argument("--matrix", action="store_true", help="Treat run-dir as a matrix containing multiple models")

    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    if args.matrix or args.repo_prefix:
        if not args.repo_prefix and args.repo_id:
            args.repo_prefix = args.repo_id
        if not args.repo_prefix:
            parser.error("--repo-prefix or --repo-id required for matrix publishing")
        res = publish_matrix_to_hf(args.run_dir, args.repo_prefix, token=args.token, private=not args.public, dry_run=args.dry_run)
        print(json.dumps(res, indent=2))
        return 0

    if not args.repo_id:
        parser.error("--repo-id required when publishing a single run")

    res = publish_run_to_hf(args.run_dir, args.repo_id, token=args.token, private=not args.public, dry_run=args.dry_run)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
