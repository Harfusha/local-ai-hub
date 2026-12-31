import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.model_training.epoch_checkpoint import (
    base_snapshot_digest, load_lora_adapter, restore_epoch_checkpoint, save_epoch_checkpoint,
)


class State:
    def __init__(self, value):
        self.value = value

    def state_dict(self):
        return self.value

    def load_state_dict(self, value):
        self.value = value


class Model:
    def __init__(self, value):
        self.value = value

    def save_pretrained(self, path, safe_serialization):
        assert safe_serialization
        path.mkdir()
        (path / "adapter.fixture").write_text(self.value, encoding="utf-8")


class Torch:
    def __init__(self):
        self.cpu_rng = [1, 2]
        self.cuda_rng = [[3, 4]]
        self.cuda = SimpleNamespace(get_rng_state_all=lambda: self.cuda_rng,
                                    device_count=lambda: 1, set_rng_state_all=self.set_cuda)

    def set_cuda(self, value):
        self.cuda_rng = value

    def get_rng_state(self):
        return self.cpu_rng

    def set_rng_state(self, value):
        self.cpu_rng = value

    def save(self, value, path):
        path.write_text(json.dumps(value), encoding="utf-8")

    def load(self, path, *, map_location, weights_only):
        assert map_location == "cpu" and weights_only is True
        return json.loads(path.read_text(encoding="utf-8"))


def test_epoch_roundtrip_and_reject_tampering(tmp_path):
    model, optimizer, scaler, torch = Model("weights"), State({"step": 2}), State({"scale": 4}), Torch()
    identity = {"manifest": "abc"}
    root = tmp_path / ".checkpoints"
    directory = save_epoch_checkpoint(root=root, epoch=1, identity=identity, model=model,
                                      optimizer=optimizer, scaler=scaler, torch=torch, metrics=[{"epoch": 1}])
    with pytest.raises(FileExistsError):
        save_epoch_checkpoint(root=root, epoch=1, identity=identity, model=model, optimizer=optimizer,
                              scaler=scaler, torch=torch, metrics=[{}])
    model.value, optimizer.value, scaler.value = "changed", {}, {}
    torch.cpu_rng, torch.cuda_rng = [], []

    def load_adapter(target, path):
        target.value = (path / "adapter.fixture").read_text(encoding="utf-8")

    args = dict(directory=directory, root=root, identity=identity, model=model, optimizer=optimizer,
                scaler=scaler, torch=torch, load_adapter=load_adapter)
    with pytest.raises(ValueError, match="identity"):
        restore_epoch_checkpoint(**{**args, "identity": {"manifest": "different"}})
    assert restore_epoch_checkpoint(**args) == (1, [{"epoch": 1}])
    assert (model.value, optimizer.value, scaler.value) == ("weights", {"step": 2}, {"scale": 4})
    assert (torch.cpu_rng, torch.cuda_rng) == ([1, 2], [[3, 4]])
    (directory / "state.pt").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="inventory"):
        restore_epoch_checkpoint(**args)


def test_base_snapshot_digest_tracks_content(tmp_path):
    (tmp_path / "model").write_bytes(b"first")
    before = base_snapshot_digest(tmp_path)
    (tmp_path / "model").write_bytes(b"second")
    assert base_snapshot_digest(tmp_path) != before


def test_real_cpu_lora_optimizer_roundtrip(tmp_path):
    torch = pytest.importorskip("torch")
    peft = pytest.importorskip("peft")

    class Tiny(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.projection = torch.nn.Linear(2, 2)

        def forward(self, x):
            return self.projection(x)

    model = peft.get_peft_model(Tiny(), peft.LoraConfig(r=1, target_modules=["projection"]))
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=False)
    model(torch.ones(1, 2)).sum().backward()
    optimizer.step()
    expected = {key: value.clone() for key, value in peft.get_peft_model_state_dict(model).items()}
    cpu_torch = SimpleNamespace(save=torch.save, load=torch.load, get_rng_state=torch.get_rng_state,
                                set_rng_state=torch.set_rng_state, cuda=SimpleNamespace(
                                    get_rng_state_all=lambda: [], device_count=lambda: 0,
                                    set_rng_state_all=lambda states: None))
    root = tmp_path / "checkpoints"
    directory = save_epoch_checkpoint(root=root, epoch=1, identity={"run": "cpu-fixture"}, model=model,
                                      optimizer=optimizer, scaler=scaler, torch=cpu_torch, metrics=[{"epoch": 1}])
    with torch.no_grad():
        for parameter in model.parameters():
            if parameter.requires_grad:
                parameter.add_(10)
    restore_epoch_checkpoint(directory=directory, root=root, identity={"run": "cpu-fixture"}, model=model,
                             optimizer=optimizer, scaler=scaler, torch=cpu_torch, load_adapter=load_lora_adapter)
    assert all(torch.equal(value, expected[key]) for key, value in peft.get_peft_model_state_dict(model).items())
    assert optimizer.state
