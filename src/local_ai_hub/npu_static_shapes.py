"""Opt-in single-resident static sequence buckets for OpenVINO NPU retrieval."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SHORT_SEQUENCE = 128
BUCKET_PROTOCOL = "npu-static-128-or-model-max-v1"


def sequence_buckets_enabled(config: dict[str, Any], backend: str, device: str, *, role: str) -> bool:
    ov = config.get("openvino", {})
    return bool(backend == "openvino" and str(device).upper().startswith("NPU")
                and isinstance(ov, dict) and role in {"embedding", "reranker"}
                and ov.get(f"npu_{role}_sequence_buckets") is True
                and isinstance(ov.get("cache_dir"), str) and ov["cache_dir"].strip())


@dataclass(frozen=True, slots=True)
class ExactTokenInventory:
    total: int
    maximum: int
    last: int


def exact_token_inventory(model: Any, inputs: list[Any]) -> ExactTokenInventory | None:
    """One exact tokenizer pass, or no receipt when any element is unknown."""
    encode = getattr(getattr(model, "tokenizer", None), "encode", None)
    if not callable(encode) or not inputs:
        return None
    total = maximum = last = 0
    for item in inputs:
        parts = item if isinstance(item, (list, tuple)) else (item,)
        if not parts or len(parts) > 2:
            return None
        try:
            tokens = encode(str(parts[0]), text_pair=str(parts[1]) if len(parts) > 1 else None,
                            add_special_tokens=True, truncation=False)
        except Exception:
            return None
        if not isinstance(tokens, (list, tuple)) or not tokens:
            return None
        last = len(tokens)
        total += last
        maximum = max(maximum, last)
    return ExactTokenInventory(total, maximum, last)


def exact_token_max(model: Any, inputs: list[Any]) -> int | None:
    """Use the actual tokenizer and semantic pair/prefix, never a truncating estimate."""
    inventory = exact_token_inventory(model, inputs)
    return inventory.maximum if inventory is not None else None

class NpuStaticShape:
    """Mutate one owned Optimum IR and own at most one compiled request.

    Call under the same inference lock used for the physical model request.
    OpenVINO's existing disk cache reuses compiled programs; no resident copies.
    """

    def __init__(self, ov_model: Any, *, max_length: int, batch_size: int) -> None:
        self.ov_model = ov_model
        self.max_length = max_length
        self.batch_size = batch_size
        self.active_width: int | None = None

    def plan(self, exact_length: int | None) -> int:
        if type(exact_length) is int and exact_length > self.max_length:
            raise ValueError("NPU input exceeds the unchanged semantic model limit")
        width = min(SHORT_SEQUENCE, self.max_length) if type(exact_length) is int and 0 < exact_length <= SHORT_SEQUENCE else self.max_length
        # Never repeatedly re-import a smaller program after a long request.
        # Normal model release discards this controller and resets the choice.
        return max(width, self.active_width or 0)

    @property
    def compiled_width(self) -> int | None:
        return self.active_width if getattr(self.ov_model, "request", None) is not None else None

    def release(self) -> None:
        self.active_width = None
        self.ov_model.clear_requests()

    def ensure(self, width: int) -> None:
        if type(width) is not int or width not in {min(SHORT_SEQUENCE, self.max_length), self.max_length}:
            raise ValueError("unknown NPU static sequence shape")
        if self.active_width == width and getattr(self.ov_model, "request", None) is not None:
            return
        self.release()
        try:
            self.ov_model.reshape(self.batch_size, width)
            self.ov_model.compile()
            if getattr(self.ov_model, "request", None) is None:
                raise RuntimeError("OpenVINO NPU compilation did not produce an inference request")
        except BaseException:
            self.ov_model.clear_requests()
            raise
        self.active_width = width


def model_static_shape(model: Any) -> NpuStaticShape | None:
    shape = getattr(model, "_lah_npu_static_shape", None)
    return shape if isinstance(shape, NpuStaticShape) else None
