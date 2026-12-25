from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import preprocessing_cuda_fit as fit

MIB = 1024**2
GIB = 1024**3


@pytest.mark.parametrize('bad', ['-c 32768 -ngl 12', '-c 65536 -ngl 0',
                                '-c 65536 -ngl 10 -ot "x=CPU"', '-c 65536 -ngl 10 -ts 1,2',
                                'unexpected\n-c 65536 -ngl 10'])
def test_fit_rejects_context_reduction_cpu_only_or_unmodeled_placement(bad):
    assert fit.parse_fitted_layers(bad, expected_context=65536) is None


def test_fit_measures_exact_gpu_and_host_bytes_rounded_up(tmp_path, monkeypatch):
    from local_ai_hub.llama_cpp_runtime import CUDA_WINDOWS_X64
    runtime = tmp_path / 'runtime'
    binary = runtime / 'bin' / 'llama-server.exe'
    binary.parent.mkdir(parents=True); binary.touch()
    planner = binary.with_name('llama-fit-params.exe'); planner.touch()
    (runtime / '.runtime-sha256').write_text(':'.join(asset[1] for asset in CUDA_WINDOWS_X64), encoding='utf-8')
    model_dir = tmp_path / 'models'; model_dir.mkdir()
    model = model_dir / 'preprocess.gguf'; model.touch()
    entry = {'model_filename': model.name, 'model_sha256': 'a'*64, 'context_length': 65536}
    managed = SimpleNamespace(cuda_selected=True, _preprocessing_cuda={'name': 'NVIDIA'},
        runtime_dir=runtime, model_dir=model_dir, llama_config={'models': {'preprocess': entry}},
        config={'background_gpu': {'prompt_cache_mib': 512}}, _find_server=lambda _: binary,
        _verify_model_asset_once=Mock(return_value=True))
    calls = []
    def run(command, **_):
        calls.append(command)
        if '--fit-print' in command:
            return SimpleNamespace(returncode=0, stdout='CUDA0 1000 200 300\nHost 1800 100 200\n')
        return SimpleNamespace(returncode=0, stdout='-c 65536 -ngl 13\n')
    monkeypatch.setattr(fit, 'run_hidden', run)
    plan = fit.plan_shared_cuda_placement(managed, 'preprocess', fit_budget_bytes=2800*MIB, device_available_bytes=3000*MIB)
    assert plan is not None and plan.gpu_layers == 13 and plan.context_tokens == 65536
    assert plan.gpu_required_bytes == (1500+3)*MIB + GIB
    assert plan.host_required_bytes == (2100+3+512+256)*MIB
    assert calls[0][0] == str(planner) and calls[0][calls[0].index('--fit-target')+1] == '1224'
    assert calls[0][calls[0].index('--fit-ctx')+1] == '65536'
    assert calls[1][calls[1].index('-ngl')+1] == '13' and calls[1][calls[1].index('--fit')+1] == 'off'
    managed._verify_model_asset_once.assert_called_once_with(model, 'a'*64)


@pytest.mark.parametrize('bad', ['CUDA0 1000 200 300\n', 'CUDA0 1000 200 300\nHost 1800 100 200\nCUDA1 1 1 1',
                                  'CUDA0 0 200 300\nHost 1800 100 200', 'CUDA0 -1 200 300\nHost 1800 100 200',
                                  'CUDA0 1000 200 300\nHost 1800 100 200\nHost 1 1 1'])
def test_fit_rejects_unknown_multidevice_or_incomplete_memory_output(bad):
    assert fit.parse_fit_memory(bad) is None


@pytest.mark.parametrize("layers,gpu_columns,expected_fit", [
    (8, "903 128 505", True), (9, "976 157 505", False),
])
def test_fit_corrects_measured_native_target_overrun_once(tmp_path, monkeypatch, layers, gpu_columns, expected_fit):
    from local_ai_hub.llama_cpp_runtime import CUDA_WINDOWS_X64
    runtime = tmp_path / 'runtime'
    binary = runtime / 'bin' / 'llama-server.exe'
    binary.parent.mkdir(parents=True); binary.touch()
    binary.with_name('llama-fit-params.exe').touch()
    (runtime / '.runtime-sha256').write_text(':'.join(asset[1] for asset in CUDA_WINDOWS_X64), encoding='utf-8')
    model_dir = tmp_path / 'models'; model_dir.mkdir()
    model = model_dir / 'preprocess.gguf'; model.touch()
    entry = {'model_filename': model.name, 'model_sha256': 'a'*64, 'context_length': 65536}
    managed = SimpleNamespace(cuda_selected=True, _preprocessing_cuda={'name': 'NVIDIA'},
        runtime_dir=runtime, model_dir=model_dir, llama_config={'models': {'preprocess': entry}},
        config={'background_gpu': {'prompt_cache_mib': 512}}, _find_server=lambda _: binary,
        _verify_model_asset_once=Mock(return_value=True))
    calls=[]
    responses=iter(['-c 65536 -ngl 14\n', 'CUDA0 1368 307 505\nHost 1853 320 90\n',
                    f'-c 65536 -ngl {layers}\n', f'CUDA0 {gpu_columns}\nHost 2310 470 90\n'])
    def run(command, **_):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=next(responses))
    monkeypatch.setattr(fit, 'run_hidden', run)
    plan=fit.plan_shared_cuda_placement(managed, 'preprocess', fit_budget_bytes=2663*MIB, device_available_bytes=14434*MIB)
    if expected_fit:
        assert plan is not None and plan.gpu_layers == layers and plan.context_tokens == 65536
        assert plan.gpu_required_bytes == (903+128+505+3+1024)*MIB
    else:
        assert plan is None
    initial, corrected=[call[call.index('--fit-target')+1] for call in (calls[0],calls[2])]
    assert int(corrected)-int(initial) == 547
    assert all(call[call.index('-c')+1] == '65536' for call in calls)
    assert len(calls) == 4
    managed._verify_model_asset_once.assert_called_once()
