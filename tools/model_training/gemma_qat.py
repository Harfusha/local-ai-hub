"""Q4_0-aware low-rank adaptation of Gemma text decoder weights.

The simulated quantizer follows the GGML Q4_0 block convention. Conversion and
runtime qualification remain separate. Import only in an authorized training run.
"""
from __future__ import annotations

import json
from pathlib import Path

import torch
from torch import nn
from torch.nn.utils import parametrize


def fake_quant_q4_0(weight: torch.Tensor) -> torch.Tensor:
    """Simulate Q4_0 dequantization with straight-through gradients."""
    if weight.ndim != 2 or weight.shape[-1] % 32 or not weight.is_floating_point():
        raise ValueError("Q4_0 requires a floating matrix with row width divisible by 32")
    blocks = weight.float().reshape(-1, 32)
    with torch.no_grad():
        if not torch.isfinite(blocks).all():
            raise ValueError("Q4_0 weights must be finite")
        index = blocks.abs().argmax(dim=1, keepdim=True)
        scale = blocks.gather(1, index) / -8
        inverse = torch.where(scale == 0, torch.zeros_like(scale), 1 / scale)
        codes = torch.trunc(blocks * inverse + 8.5).clamp(0, 15)
        # GGML stores the scale as FP16, even when the input is FP32.
        dequantized = (codes - 8) * scale.half().float()
        if not torch.isfinite(dequantized).all():
            raise ValueError("Q4_0 scale exceeds FP16 range")
    quantized = blocks + (dequantized - blocks).detach()
    return quantized.reshape_as(weight).to(weight.dtype)


class Q4LowRank(nn.Module):
    def __init__(self, weight: torch.Tensor, rank: int, alpha: float):
        super().__init__()
        if type(rank) is not int or rank < 1 or rank > min(weight.shape) or not 0 < alpha <= 1024:
            raise ValueError("invalid QAT adapter rank or alpha")
        self.scale = alpha / rank
        self.a = nn.Parameter(torch.empty(rank, weight.shape[1], device=weight.device, dtype=torch.float32))
        self.b = nn.Parameter(torch.zeros(weight.shape[0], rank, device=weight.device, dtype=torch.float32))
        nn.init.kaiming_uniform_(self.a, a=5 ** .5)

    def merged(self, weight: torch.Tensor) -> torch.Tensor:
        return (weight.float() + (self.b @ self.a) * self.scale).to(weight.dtype)

    def forward(self, weight: torch.Tensor) -> torch.Tensor:
        return fake_quant_q4_0(self.merged(weight))


class GemmaQATSession:
    """Own only selected text decoder linears; keep other weights frozen."""
    def __init__(self, model: nn.Module, *, rank: int, alpha: float):
        self.model, self.rank, self.alpha = model, rank, alpha
        candidates = [(name, module) for name, module in model.named_modules()
                      if name.startswith("model.language_model.layers.") and isinstance(module, nn.Linear)
                      and module.in_features % 32 == 0]
        if not candidates or any(not module.weight.is_floating_point() for _, module in candidates):
            raise ValueError("no supported Gemma text decoder linear weights")
        if any(parametrize.is_parametrized(module, "weight") for _, module in candidates):
            raise ValueError("decoder weights already parametrized")
        model.requires_grad_(False)
        self.layers = dict(candidates)
        for module in self.layers.values():
            parametrize.register_parametrization(module, "weight", Q4LowRank(module.weight, rank, alpha))

    def parameters(self):
        for module in self.layers.values():
            yield from module.parametrizations.weight[0].parameters()

    def save_pretrained(self, directory: Path, safe_serialization: bool = True) -> None:
        if not safe_serialization:
            raise ValueError("safetensors required")
        from safetensors.torch import save_file

        tensors = {f"{name}.{key}": value.detach().cpu().contiguous()
                   for name, module in self.layers.items()
                   for key, value in module.parametrizations.weight[0].named_parameters()}
        if any(value.dtype != torch.float32 or not torch.isfinite(value).all().item() for value in tensors.values()):
            raise ValueError("QAT adapter tensors must be finite float32")
        directory.mkdir(parents=True, exist_ok=False)
        save_file(tensors, str(directory / "qat_adapter.safetensors"))
        (directory / "qat_config.json").write_text(json.dumps({"schema": "gemma_q4_0_lora.v1",
            "rank": self.rank, "alpha": self.alpha, "layers": sorted(self.layers)}, sort_keys=True) + "\n", encoding="utf-8")

    def load_adapter(self, directory: Path) -> None:
        from safetensors.torch import load_file

        config = json.loads((directory / "qat_config.json").read_text(encoding="utf-8"))
        expected = {"schema": "gemma_q4_0_lora.v1", "rank": self.rank, "alpha": self.alpha, "layers": sorted(self.layers)}
        if config != expected:
            raise ValueError("QAT adapter configuration mismatch")
        weights = load_file(str(directory / "qat_adapter.safetensors"), device="cpu")
        parameters = {f"{name}.{key}": value for name, module in self.layers.items()
                      for key, value in module.parametrizations.weight[0].named_parameters()}
        if set(weights) != set(parameters) or any(weights[k].shape != p.shape for k, p in parameters.items()):
            raise ValueError("QAT adapter tensor mismatch")
        if any(value.dtype != torch.float32 or not torch.isfinite(value).all().item() for value in weights.values()):
            raise ValueError("QAT adapter tensors must be finite float32")
        with torch.no_grad():
            for key, parameter in parameters.items():
                parameter.copy_(weights[key])

    def merge_for_export(self) -> None:
        """Materialize unquantized merged weights for an external Q4_0 exporter."""
        with torch.no_grad():
            for module in self.layers.values():
                chain = module.parametrizations.weight
                merged = chain[0].merged(chain.original).detach()
                if not torch.isfinite(merged).all().item():
                    raise ValueError("merged QAT weights must be finite")
                parametrize.remove_parametrizations(module, "weight", leave_parametrized=False)
                module.weight.copy_(merged)
