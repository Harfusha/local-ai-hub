import json
import struct
from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch")
from torch import nn

from tools.model_training.gemma_qat import GemmaQATSession, fake_quant_q4_0
from tools.model_training.train_gemma_qat import run_epoch
from tools.model_training.pipeline_export import export_preprocessing_sft_rows


def reference(values):
    result = []
    for start in range(0, len(values), 32):
        block = values[start:start + 32]
        scale = max(block, key=abs) / -8
        stored = struct.unpack("e", struct.pack("e", scale))[0]
        result.extend((min(15, max(0, int(x / scale + 8.5))) - 8) * stored if scale else 0 for x in block)
    return result


def test_q4_reference_and_straight_through():
    values = [0.] * 32 + [((i * 13) % 29 - 14) / 7 for i in range(32)]
    weight = torch.tensor([values], requires_grad=True)
    quantized = fake_quant_q4_0(weight)
    assert torch.allclose(quantized, torch.tensor([reference(values)]), atol=1e-6)
    quantized.sum().backward()
    assert torch.equal(weight.grad, torch.ones_like(weight))
    with pytest.raises(ValueError):
        fake_quant_q4_0(torch.ones(1, 31))
    with pytest.raises(ValueError):
        fake_quant_q4_0(torch.full((1, 32), float("nan")))


class Tiny(nn.Module):
    def __init__(self):
        super().__init__()
        self.model = nn.Module()
        self.model.language_model = nn.Module()
        self.model.language_model.layers = nn.ModuleList([nn.Linear(32, 32, bias=False)])
        self.vision = nn.Linear(32, 32)

    def forward(self, input_ids, attention_mask, labels):
        x = nn.functional.one_hot(input_ids, 32).float()
        logits = self.model.language_model.layers[0](x)
        loss = nn.functional.cross_entropy(logits[:, :-1].reshape(-1, 32), labels[:, 1:].reshape(-1))
        return SimpleNamespace(loss=loss)


class Tokenizer:
    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt):
        return [1, 2] if add_generation_prompt else [1, 2, 3, 4]


def test_cpu_training_adapter_restore_and_merge(tmp_path):
    model = Tiny()
    session = GemmaQATSession(model, rank=2, alpha=4)
    assert not model.vision.weight.requires_grad
    optimizer = torch.optim.AdamW(list(session.parameters()), lr=.01)
    row = {"id": "fixture", "messages": [{"role": "user", "content": "fixture"},
                                           {"role": "assistant", "content": "answer"}]}
    loss = run_epoch(model, Tokenizer(), [row], max_length=16, device="cpu", optimizer=optimizer,
                     admitted=lambda: True)
    assert loss > 0
    saved = tmp_path / "adapter"
    session.save_pretrained(saved)
    before = model.model.language_model.layers[0].weight.detach().clone()
    with torch.no_grad():
        for p in session.parameters():
            p.add_(1)
    session.load_adapter(saved)
    assert torch.equal(model.model.language_model.layers[0].weight, before)
    session.merge_for_export()
    assert not hasattr(model.model.language_model.layers[0], "parametrizations")
    assert torch.allclose(fake_quant_q4_0(model.model.language_model.layers[0].weight), before, atol=1e-6)


def test_admission_revocation_prevents_cpu_step():
    model = Tiny()
    session = GemmaQATSession(model, rank=2, alpha=4)
    optimizer = torch.optim.AdamW(list(session.parameters()))
    row = {"id": "fixture", "messages": [{"role": "assistant", "content": "answer"}]}
    with pytest.raises(RuntimeError, match="admission"):
        run_epoch(model, Tokenizer(), [row], max_length=16, device="cpu", optimizer=optimizer, admitted=lambda: False)
    assert not optimizer.state


@pytest.mark.parametrize("invalid", ["nan", "dtype"])
def test_adapter_rejects_invalid_tensors_before_copy(tmp_path, invalid):
    from safetensors.torch import load_file, save_file

    session = GemmaQATSession(Tiny(), rank=2, alpha=4)
    saved = tmp_path / "saved"
    session.save_pretrained(saved)
    weights = {key: value.clone() for key, value in load_file(str(saved / "qat_adapter.safetensors")).items()}
    key = next(iter(weights))
    if invalid == "nan":
        weights[key].fill_(float("nan"))
    else:
        weights[key] = weights[key].double()
    tampered = tmp_path / "tampered"
    tampered.mkdir()
    (tampered / "qat_config.json").write_text((saved / "qat_config.json").read_text(encoding="utf-8"), encoding="utf-8")
    save_file(weights, str(tampered / "qat_adapter.safetensors"))
    before = [parameter.detach().clone() for parameter in session.parameters()]
    with pytest.raises(ValueError, match="finite float32"):
        session.load_adapter(tampered)
    assert all(torch.equal(a, b) for a, b in zip(before, session.parameters(), strict=True))


def test_nonfinite_adapter_cannot_be_saved_or_merged(tmp_path):
    session = GemmaQATSession(Tiny(), rank=2, alpha=4)
    with torch.no_grad():
        next(session.parameters()).fill_(float("nan"))
    destination = tmp_path / "invalid"
    with pytest.raises(ValueError, match="finite float32"):
        session.save_pretrained(destination)
    assert not destination.exists()
    with pytest.raises(ValueError, match="merged QAT weights must be finite"):
        session.merge_for_export()


def test_synthetic_pipeline_export_to_cpu_qat_and_dev():
    examples = []
    for split in ("train", "dev", "test"):
        source = f"Synthetic {split} module defines a validated field."
        examples.append({"record_id": split, "group_id": split, "split": split,
            "sample": {"input": {"source": source}, "contract_version": "card-v1", "model_version": "fixture",
                       "provenance": {"source": "synthetic-fixture"}},
            "events": [{"stage": "candidate", "task": "preprocessing", "proposal_schema_version": 1,
                "input": {"source": source, "contract_version": "card-v1"}, "raw_output": "synthetic raw",
                "reason": "Synthetic source checked.", "teacher_verified": True,
                "validator_version": "fixture-v1",
                "teacher": {"model": "fixture-teacher", "revision": "fixture-r1"}, "confidence": .9,
                "evidence": [{"start": 0, "end": len(source), "quote": source}],
                "ideal_output": '{"name":"card"}', "label": {"name": "card"}},
                {"stage": "approved", "reviewer": "fixture", "reason": "Synthetic source checked.",
                 "label": '{"name":"card"}'}]})
    rows = export_preprocessing_sft_rows({"task_type": "preprocessing", "examples": examples})
    model = Tiny()
    session = GemmaQATSession(model, rank=2, alpha=4)
    optimizer = torch.optim.AdamW(list(session.parameters()))
    assert run_epoch(model, Tokenizer(), rows["train"], max_length=16, device="cpu",
                     optimizer=optimizer, admitted=lambda: True) > 0
    before = [p.detach().clone() for p in session.parameters()]
    assert run_epoch(model, Tokenizer(), rows["dev"], max_length=16, device="cpu") > 0
    assert all(torch.equal(a, b) for a, b in zip(before, session.parameters(), strict=True))
