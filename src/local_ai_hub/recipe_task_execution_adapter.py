"""Fail-closed bridge from task qualification services to recipe scheduling.

The current task qualification runner can execute bounded cases, but it does
not accept a recipe experiment identity or emit authenticated model revision,
runtime closure, and cleanup receipts. Until that owned service contract
exists, this adapter deliberately denies scheduler admission and cannot mint
trusted measurements.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
from typing import Any

from .recipe_candidate_store import RecipeCandidateStoreError, canonical_experiment_identity


RECIPE_EXECUTION_BLOCKERS = (
    "recipe_bound_task_execution_api_missing",
    "task_run_origin_authentication_missing",
    "exact_model_revision_receipt_missing",
    "installed_artifact_admission_unavailable",
    "runtime_closure_receipt_missing",
    "cleanup_receipt_missing",
)


class RecipeTaskExecutionAdapter:
    """Scheduler callbacks that refuse execution without owned evidence APIs.

    The adapter intentionally has no injectable boolean or receipt source.
    Passing task qualification JSON, a candidate declaration, or a scheduler
    authorization set cannot establish runtime admission or evidence origin.
    """

    @property
    def blocker(self) -> dict[str, Any]:
        return {
            "schema": "hub-recipe-task-execution-adapter-blocker/1",
            "status": "blocked",
            "execution_supported": False,
            "trusted_measurements": [],
            "reasons": list(RECIPE_EXECUTION_BLOCKERS),
        }

    def validate_suite(
        self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
        suite: Mapping[str, Any], *, max_calls: int,
    ) -> None:
        """Bind the complete task suite to the scheduled workload before any execution."""
        from .task_qualification import _validated_suite

        if not self.matches_experiment(candidate, spec, experiment_id):
            raise ValueError("recipe_experiment_identity_mismatch")
        if type(max_calls) is not int or not 1 <= max_calls <= 256:
            raise ValueError("recipe_task_call_budget_invalid")
        _validated_suite(suite, max_calls)
        workload = spec.get("workload")
        digest = hashlib.sha256(json.dumps(
            suite, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()
        if (not isinstance(workload, Mapping) or suite.get("suite_version") != workload.get("suite_id")
                or digest != workload.get("data_sha256")
                or type(suite.get("seed")) is not int or type(spec.get("seed")) is not int
                or suite["seed"] != spec["seed"]
                or not isinstance(suite.get("methodology"), Mapping)
                or suite["methodology"] != spec.get("methodology")):
            raise ValueError("recipe_task_suite_identity_mismatch")

    def run_unverified_task(
        self, runner: Any, candidate: Mapping[str, Any], spec: Mapping[str, Any],
        experiment_id: str, suite: dict[str, Any], *, authorized_experiment_id: str,
        provider: str, timeout_seconds: float, max_calls: int,
    ) -> dict[str, Any]:
        """Run an explicitly authorized task and return observations without promotion."""
        from .task_qualification import run_task_cases

        if authorized_experiment_id != experiment_id:
            raise ValueError("recipe_experiment_not_authorized")
        self.validate_suite(candidate, spec, experiment_id, suite, max_calls=max_calls)
        model = candidate["model_identity"]["id"]
        config = spec.get("config", {})
        if not isinstance(config, Mapping) or set(config) - {"cpu_threads"}:
            raise ValueError("recipe_task_configuration_unsupported")
        if provider not in {"ollama", "llama_cpp", "magnitude"}:
            raise ValueError("recipe_task_provider_unsupported")
        self._last_run = None
        result = run_task_cases(
            runner, suite, model=model, provider=provider, timeout_seconds=timeout_seconds,
            max_calls=max_calls, cpu_threads=config.get("cpu_threads"),
            recipe_experiment_id=experiment_id,
        )
        digest = self._run_digest(result)
        self._last_run = (experiment_id, result, digest)
        return result

    @staticmethod
    def _run_digest(result: Mapping[str, Any]) -> str:
        return hashlib.sha256(json.dumps(
            result, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")).hexdigest()

    def is_owned_run(self, experiment_id: str, result: Mapping[str, Any]) -> bool:
        """Accept only the unchanged object returned by this adapter's latest run."""
        owned = getattr(self, "_last_run", None)
        if owned is None or owned[0] != experiment_id or owned[1] is not result:
            return False
        try:
            return owned[2] == self._run_digest(result)
        except (TypeError, ValueError):
            return False


    def inspect_owned_run(
        self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Evaluate owned observations while retaining the remaining receipt gates."""
        from .task_qualification import evaluate_task_qualification

        if (not self.matches_experiment(candidate, spec, experiment_id)
                or not self.is_owned_run(experiment_id, result)
                or result.get("recipe_experiment_id") != experiment_id):
            raise ValueError("recipe_task_run_origin_unverified")
        provenance = result.get("candidate_provenance")
        if provenance is not None:
            model = candidate["model_identity"]
            if (not isinstance(provenance, Mapping)
                    or provenance.get("model_sha256") != model.get("sha256")
                    or provenance.get("declared_revision") != model.get("revision")):
                raise ValueError("recipe_task_model_provenance_mismatch")
        evaluation = evaluate_task_qualification(result, reviewed=False)
        inventory = result.get("inventory") if isinstance(result.get("inventory"), Mapping) else {}
        model = candidate.get("model_identity") if isinstance(candidate.get("model_identity"), Mapping) else {}
        runtime = candidate.get("runtime_identity") if isinstance(candidate.get("runtime_identity"), Mapping) else {}
        observed_digest = inventory.get("model_digest")
        expected_digest = model.get("sha256")
        digest_status = ("matched" if expected_digest == observed_digest else "mismatch"
                         if isinstance(expected_digest, str) and isinstance(observed_digest, str) else "unknown")
        expected_version = runtime.get("version")
        observed_version = inventory.get("runtime_version")
        version_status = ("matched" if expected_version == observed_version else "mismatch"
                          if isinstance(expected_version, str) and isinstance(observed_version, str) else "unknown")
        cleanup_observation = result.get("cleanup_observation")
        return {
            "experiment_id": experiment_id,
            "run_id": result.get("run_id"),
            "run_sha256": self._run_digest(result),
            "origin": "owned_in_process",
            "observed_evidence": {
                "model": {
                    "expected_sha256": expected_digest,
                    "observed_sha256": observed_digest,
                    "digest_status": digest_status,
                    "revision_status": "matched_observation" if provenance is not None else "unknown",
                },
                "runtime": {
                    "expected_version": expected_version,
                    "observed_version": observed_version,
                    "version_status": version_status,
                    "expected_closure_sha256": runtime.get("closure_sha256"),
                    "observed_closure_sha256": None,
                    "closure_status": "receipt_missing",
                },
                "cleanup": {
                    "observation": cleanup_observation if isinstance(cleanup_observation, str) else "unknown",
                    "receipt_status": "receipt_missing",
                },
            },
            "evaluation": evaluation,
            "trusted_measurements": [],
            "blockers": ["exact_model_revision_receipt_missing", "runtime_closure_receipt_missing",
                         "cleanup_receipt_missing"],
        }

    def matches_experiment(
        self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
    ) -> bool:
        """Check the exact portable identity before attempting runtime admission."""
        try:
            return canonical_experiment_identity(candidate, spec) == experiment_id
        except (RecipeCandidateStoreError, TypeError, ValueError):
            return False

    def inspect_installed_pack(
        self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
        receipt_bytes: bytes, *, receipt_sha256: str, manifest_bytes: bytes,
        model_root: str, runtime_root: str,
    ) -> dict[str, Any]:
        """Verify staged bytes for this exact experiment without granting admission."""
        from .recipe_installed_pack_evidence import verify_recipe_pack

        if not self.matches_experiment(candidate, spec, experiment_id):
            raise ValueError("recipe_experiment_identity_mismatch")
        evidence = verify_recipe_pack(
            candidate, receipt_bytes, receipt_sha256=receipt_sha256, manifest_bytes=manifest_bytes,
            model_root=model_root, runtime_root=runtime_root,
        )
        return {**evidence, "experiment_id": experiment_id}

    def is_installed_and_admitted(
        self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
    ) -> bool:
        """Fail closed: declared identities do not prove installed artifacts."""
        return False

    def runner(
        self, candidate: Mapping[str, Any], spec: Mapping[str, Any], experiment_id: str,
    ) -> Mapping[str, Any]:
        """Raise a precise blocker if called outside the scheduler admission gate."""
        if not self.matches_experiment(candidate, spec, experiment_id):
            raise ValueError("recipe_experiment_identity_mismatch")
        raise RuntimeError("recipe_bound_task_execution_api_missing")

    def verify_receipts(
        self,
        candidate: Mapping[str, Any],
        spec: Mapping[str, Any],
        experiment_id: str,
        run_result: Mapping[str, Any],
    ) -> None:
        """Never promote untrusted task qualification records to measurements."""
        return None
