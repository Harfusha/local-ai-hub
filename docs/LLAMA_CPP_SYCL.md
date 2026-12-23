# llama.cpp SYCL on Intel GPUs

This guide describes the managed runtime in
[llama_cpp_runtime.py](../src/local_ai_hub/llama_cpp_runtime.py) and the external
router configuration accepted by this checkout. Model roles are configured
separately; see [model capabilities](MODEL_CAPABILITIES.md).

Use `llama_cpp.mode = "on"` when Local AI Hub should use managed llama.cpp. Setup downloads a pinned llama.cpp build and the default Qwen 1.5B GGUF into `server.state_dir`, verifies both SHA-256 digests, and supervises a loopback router. On Windows x64 with Intel graphics it tries SYCL0 for up to 180 seconds (or the smaller configured startup timeout), then retries once with CPU if GPU initialization fails. First-time Intel GPU model loading can take over a minute while SYCL initializes and uploads model data. Supported CPU packages cover Windows x64/ARM64, macOS x64/ARM64, and Ubuntu x64/ARM64. `mode = "auto"` only checks a pre-existing loopback server; it never downloads. With Ollama enabled, managed provisioning requires the explicit mixed CUDA configuration below.

Other supported platforms use the pinned CPU runtime unless the operator configures an external endpoint. Official llama.cpp SYCL support targets Intel GPUs; other-vendor GPUs are not supported by this backend. [SYCL backend support](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/SYCL.md)

An experimental managed CUDA build is available on Windows x64 with a detected NVIDIA GPU by explicitly setting `llama_cpp.backend = "cuda"`. It installs two pinned, digest-verified upstream b13584 CUDA 13.5 archives in a separate runtime directory. Exclusive mode tries `CUDA0`, then CPU. A custom GGUF must already exist in the managed model directory, with its filename in `managed_model_filename` and lowercase SHA-256 in `managed_model_sha256`. CUDA support does not qualify a model or automatically prefer FP4.

Windows x64 also supports explicit `llama_cpp.backend = "vulkan"` in exclusive managed mode (`ollama.enabled = false`). The separate b13584 Vulkan runtime selects `Vulkan0` without silently falling back to CPU. This is useful on Intel shared-memory GPUs when SYCL fails; select a measured GGUF and Q4 KV cache sized against available system RAM rather than reported dedicated VRAM. CUDA-only expert-cache options and mixed-provider residency are not implied by Vulkan support.

Mixed operation requires `ollama.enabled = true`, `smart_ollama.enabled = false`, `llama_cpp.mode = "on"`, `llama_cpp.backend = "cuda"`, `llama_cpp.managed_with_ollama = true`, and `llama_cpp.managed_model_logical` naming one configured logical route. Configure a conservative VRAM estimate for that model. The managed CUDA router starts without loading the model; the scheduler checks residency and available VRAM before switching. Set `fallback_to_ollama = true` explicitly to allow a fallback. The fallback reserves the managed server port while an Ollama fallback model remains resident; ambiguous ownership, residency or VRAM prevents switching. Mixed mode uses CUDA only. Independent clients are outside this coordination. Changes to source or configuration require a restart and runtime verification.

The selected mixed model must be prepared with a post-unload VRAM admission callback before inference can use Ollama fallback. Fallback inference requires a fresh, complete Ollama inventory showing that model as the sole resident with at least the configured execution-profile context. If loading times out or its result is uncertain, the port reservation remains held and inference stays blocked until preparation succeeds or a verified unload releases it.

For CUDA routing, set the selected model route's `context_length` to at least the execution profile's required context. A missing or smaller value is rejected before CUDA model loading; the offline-server fallback remains subject to its own admission and residency checks.

## Managed setup

Set `ollama.enabled = false` and `llama_cpp.mode = "on"`, then run setup or restart the Hub. The installer selects the pinned platform build; on Windows Intel it uses the official SYCL bundle, which includes the SYCL runtime DLLs. The default GGUF is Qwen2.5-Coder 1.5B Q4_K_M. Neither `auto` nor `off` provisions a managed llama.cpp runtime/GGUF. Embedding, reranker and Laya downloads have separate policies. [Official releases](https://github.com/ggml-org/llama.cpp/releases) · [Windows SYCL instructions](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/SYCL.md#option-1-download-the-binary-package-directly)

The managed Intel SYCL process disables Level Zero virtual memory (`GGML_SYCL_ENABLE_VMM=0`) to avoid startup failures in the VMM allocator on affected Windows drivers. If SYCL initialization still fails, the managed server retries on CPU and status reports `device: none`. To use a manually managed server, leave mode at `auto` and point the configured model routes at its loopback URL.

## Advanced: external Windows router

1. Select a compatible `Windows x64 (SYCL)` build from the [official llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases); the managed runtime pins its tested build in `llama_cpp_runtime.py`. Download that explicitly selected archive and extract it, for example to `$env:LOCALAPPDATA\llama.cpp-sycl`. Keep the extracted DLLs beside `llama-server.exe`.
2. Make a persistent model directory and obtain trusted GGUF weight files from the model publisher. Do not install Ollama or use an Ollama cache as an implicit prerequisite:

   ```powershell
   $modelDir = Join-Path $env:LOCALAPPDATA 'llama.cpp-sycl\models'
   New-Item -ItemType Directory -Path $modelDir -Force | Out-Null
   ```

   The example below serves four Qwen2.5-Coder aliases and an optional vision model. Supply only the models you intentionally configure and remove unused preset entries. If vision is enabled, provide both its GGUF and matching projector. This example does not provide every current role: for a selected Qwen3.5 or Gemma route, add its own verified files, preset alias and Hub mapping. If a required file is unavailable, report it rather than silently routing the role to another model.
3. Create `models.ini` in the extracted llama.cpp directory. Stable internal aliases avoid model-tag punctuation being rewritten by the router; the Hub maps its own model tags to these aliases. The preset caps residency at one model to match the Hub scheduler:

   ```ini
   version = 1

   [*]
   n-gpu-layers = 99
   device = SYCL0
   c = 32768
   load-on-startup = false

   [hub-qwen-05]
   model = ./models/qwen2.5-coder-0.5b.gguf
   c = 16384

   [hub-qwen-15]
   model = ./models/qwen2.5-coder-1.5b.gguf
   c = 32768

   [hub-qwen-3]
   model = ./models/qwen2.5-coder-3b.gguf

   [hub-qwen-7]
   model = ./models/qwen2.5-coder-7b.gguf

   [hub-qwen-vl]
   model = ./models/qwen3-vl-4b-q4_k_m.gguf
   mmproj = ./models/qwen3-vl-4b-mmproj-q8_0.gguf
   c = 8192
   ```

   `./models/...` is relative to the server's working directory. If the machine has less than 24 GB system memory or model loading fails, reduce the `c` values and the corresponding `context_length` values in `config.toml` to the same size. The Intel SYCL guide calls out shared memory as a model-size limit. [llama.cpp router presets and model loading](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#using-multiple-models)
4. In PowerShell, verify the device and start the local model router:

   ```powershell
   $llamaDir = Join-Path $env:LOCALAPPDATA 'llama.cpp-sycl'
   Push-Location $llamaDir
   .\llama-server.exe --list-devices
   .\llama-server.exe --models-preset .\models.ini --models-max 1 --host 127.0.0.1 --port 12438 --device SYCL0 -ngl 99 --no-ui
   ```

   Leave the server running. For startup at user logon, create a hidden launcher in the user's Startup folder:

   ```powershell
   $dir = Join-Path $env:LOCALAPPDATA 'llama.cpp-sycl'
   $launcher = Join-Path $dir 'start-llama-server.vbs'
   @'
   Set shell = CreateObject("WScript.Shell")
   baseDir = shell.ExpandEnvironmentStrings("%LOCALAPPDATA%\llama.cpp-sycl")
   shell.CurrentDirectory = baseDir
   command = Chr(34) & baseDir & "\llama-server.exe" & Chr(34) & " --models-preset " & Chr(34) & baseDir & "\models.ini" & Chr(34) & " --models-max 1 --host 127.0.0.1 --port 12438 --device SYCL0 -ngl 99 --no-ui"
   shell.Run command, 0, False
   '@ | Set-Content -LiteralPath $launcher -Encoding ascii
   $startup = [Environment]::GetFolderPath('Startup')
   $wsh = New-Object -ComObject WScript.Shell
   $shortcut = $wsh.CreateShortcut((Join-Path $startup 'Local AI Hub llama.cpp SYCL.lnk'))
   $shortcut.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe'
   $shortcut.Arguments = '"' + $launcher + '"'
   $shortcut.WorkingDirectory = $dir
   $shortcut.WindowStyle = 7
   $shortcut.Save()
   ```

   Keep the host on `127.0.0.1`; do not expose the unauthenticated local inference endpoint to the network.
5. In `~/.local-ai-hub/config.toml`, retain the default `[llama_cpp.models]` aliases and set:

   ```toml
   [llama_cpp]
   mode = "auto"
   fallback_to_ollama = false
   ```

   Keep `mode = "auto"` for this externally managed server, including on hybrid GPU systems. `mode = "on"` selects Hub-managed provisioning; it is not a hardware-detection override for an external process. Keep `fallback_to_ollama = false` unless Ollama is separately enabled and intended.
6. Leave the router running and open a separate PowerShell terminal. Verify it, then restart the actual Hub installation (replace the default installation path if yours differs):

   ```powershell
   Invoke-RestMethod http://127.0.0.1:12438/health
   (Invoke-RestMethod http://127.0.0.1:12438/models).data | Select-Object id, status
   $lahInstall = Join-Path $env:USERPROFILE '.local-ai-hub'
   Set-Location $lahInstall
   & (Join-Path $lahInstall '.venv/Scripts/python.exe') (Join-Path $lahInstall 'tools/hubctl.py') restart
   & (Join-Path $lahInstall '.venv/Scripts/python.exe') (Join-Path $lahInstall 'tools/doctor.py')
   ```

   `/models` must list each `served_model` alias used by your effective Hub routes. The four aliases above do not change role selection: shipped baseline routes use 3B for background/fast work, 7B for general/heavy work and Qwen3.5 9B for reasoning, with hardware-profile and explicit overrides. Check actual profile settings and add missing router models before requesting those roles. Keep each Hub `context_length` aligned with its preset and execution requirements. `--models-max 1` bounds router residency; it does not prove free VRAM or qualify a model. The Hub only sends inference to loopback URLs validated by config.

## Advanced: external Linux SYCL router

Managed Linux setup currently provisions the pinned Ubuntu CPU bundle. For Intel Linux acceleration, run an external SYCL router: build or install one explicitly compiled with `GGML_SYCL=ON`, install its matching Intel driver/runtime, and verify `sycl-ls` reports a `[level_zero:gpu]` device. Point `mode="auto"` routes at its loopback URL. Follow the [official Linux SYCL setup](https://github.com/ggml-org/llama.cpp/blob/master/docs/backend/SYCL.md#linux); a Windows release archive is not a Linux runtime.

## Rollback and other GPUs

Set `llama_cpp.mode = "off"` and apply the required Hub restart to disable managed llama.cpp. `mode = "auto"` continues to use only a configured external endpoint. When mode is off and Ollama is disabled, model requests report the selected backend as disabled/unavailable. Automatic managed selection uses the CPU bundle outside supported Intel SYCL detection. The explicit Windows x64 NVIDIA CUDA path described above is a separate option; other GPU acceleration requires a compatible externally managed endpoint.
