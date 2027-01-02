"""Versioned *local-only* stock model packs; never a model loader.

The local manifest authenticates the retained GGUF bytes, selected backend
closure and complete reproducible execution recipe. It does not assert missing
publisher/conversion provenance or confer permission to distribute, load,
promote, copy compiled caches, or write an existing index. If independently
verified provenance is available, compose an ordinary canonical V2 declaration
rather than inventing a public release identity.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, Callable, Mapping

from .model_release_bundle import (
    BundleError, BundleMember, _canonical, _check, _sha, _verify_members,
    managed_route_settings_digest,
)
from .model_release_candidates import (
    NOMIC_DIRECT_PROTOCOL, SCHEMA as CANDIDATE_SCHEMA, select_release_candidate,
)
from .model_release_role_assets import _observe
from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
from .preprocessing_speculative_presets import RUNNER_SHA256, short_speculation_parameters

SCHEMA = "hub-selected-stock-local-pack/1"
MODEL_MANIFEST_SCHEMA = "hub-stock-model-manifest/1"
RUNTIME_MANIFEST_SCHEMA = "hub-stock-runtime-manifest/1"
RUNTIME_DISTRIBUTION_SCHEMA = "hub-stock-runtime-distribution/1"
RECIPE_MANIFEST_SCHEMA = "hub-stock-recipe-manifest/1"
RUNTIME_REVISION = "30b3543c9438d7a05f3e085a2e232e2b071ad974"
RUNTIME_EXECUTABLE_FILENAME = "llama-server.exe"
RUNTIME_EXECUTABLE_SIZE_BYTES = 10240
NOMIC = NOMIC_V2_MOE_MODEL
QWEN = "qwen3.5:4b-q4_K_M"
QWEN_VISION = "qwen3.5:9b-nvfp4-vision"
GEMMA = "gemma4:e2b-it-qat-q4_0"
# Exact hashed files from the tested b13584 CUDA, stock CPU-on-SYCL-binary
# and OpenVINO Arc closures respectively. CPU's additional 23 utility/extras
# were size-observed only; do not pretend they are verified shipped members.
_CUDA_FILES = (
    ("cublas64_13.dll", 55212656, "db5a1d5a0ed0ef126e005fc7449d3584353aaeb8739a18d716fe74be1254a3da"),
    ("cublasLt64_13.dll", 499102832, "ca478e1ea932f883ef4fc284f8f33d910079df4e77f9a2ec38d9b4387795f96f"),
    ("cudart64_13.dll", 551024, "16ab35d8150b6105b7e49da264d360db4ece090157ad48d226c1dc7254136008"),
    ("ggml-base.dll", 892416, "d7acc2ee21e7b66283d2ce5f490d03dedb15d4d1cc48b19675690cca2fadfd35"),
    ("ggml-cpu-alderlake.dll", 1545728, "edfec43315cc5649efbfebe7a71fa41a5e6a353590384c5a8d544b6bbae5f3e0"),
    ("ggml-cpu-cannonlake.dll", 1783296, "158e77785bcee3da6c09d13b7d84ec5002d6c04734ed43179783195626cd11e5"),
    ("ggml-cpu-cascadelake.dll", 1751040, "117b3c5316858aec435fedfdabd59abf637ecee59433932720bfbd5dab764b4e"),
    ("ggml-cpu-cooperlake.dll", 1760256, "dd64ab7b94edc40572d7231e211526df68a8535e683b7f7d5975f66b1888aba7"),
    ("ggml-cpu-haswell.dll", 1554432, "1b179375b34e9a52e5b4fdc5f2b1a506205ba8120c91d1e21d2badf0f29b5f79"),
    ("ggml-cpu-icelake.dll", 1761792, "a42029abeb5d550cd9018a93332da0c46e5e50f8c7dae833de4a0ae2bfc5a03c"),
    ("ggml-cpu-ivybridge.dll", 1420800, "9f9d359e163bb017959ab51b0f9a51d922d17cc0027428bf2731fd22cba463b4"),
    ("ggml-cpu-piledriver.dll", 1415680, "2c211bdf5e19a7439fc6d78204b085de130ce5212d97d9645320ec9d20746639"),
    ("ggml-cpu-sandybridge.dll", 1392128, "e721b3d7bb3833b91e796fd71e2c44c06d4a0360fb1561f32abc12a961aa7a14"),
    ("ggml-cpu-sapphirerapids.dll", 2040320, "291e6cd4d07157c52e5bf22ac318538c3b00cdff13d7c9643226414d9533003d"),
    ("ggml-cpu-skylakex.dll", 1775104, "02998f547342bc66ca035320fd74c22ce0b40d47459400a69d807fcb05e6679c"),
    ("ggml-cpu-sse42.dll", 1014272, "5fa55c0ff6068a641c3801e90b4df6dcdf059bff83164683a0a6aa60bdb7accd"),
    ("ggml-cpu-x64.dll", 1002496, "6c369c7c4c1a2862b47481da0c0030110c29f8e6f8a173504cb0fb873181a8f1"),
    ("ggml-cpu-zen4.dll", 1771008, "c6329b3af4c9f823f354a023ce8f863e049e27cb60f33d85ad848f8a1ef87acb"),
    ("ggml-cuda.dll", 228551168, "8932c741203663872ce9f50134f3fafb4346961acf31fa849fad914ad88e1094"),
    ("ggml-rpc.dll", 253952, "f4ff556185cfa882cc3fc425134e8e21abdcfb3995614c712dc0feb04c2aadf5"),
    ("ggml.dll", 78848, "1999c86984780da4c1bf1249c910acee43b6447f5b07eafb50eacc372f39c9fb"),
    ("libomp.dll", 856064, "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40"),
    ("llama-common.dll", 8915456, "39b43930afa40d52dacc956457aff237ee3447aa24d6e5932abc0c6677b70cfb"),
    ("llama-server-impl.dll", 10655232, "4268b87bd1671ba56921ee0a45c009d8ecf748eaefb1f6db5d0e43d3ef5c4d92"),
    ("llama-server.exe", 10240, "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"),
    ("llama.dll", 4719104, "4c533ab5ea4b755caae506f9d2a419eaf7348f05a58d6e819b4f99335a6fe335"),
    ("mtmd.dll", 3515904, "9b4001c5279cc518b6737b701f909f7234aa4533fc0045a26b1bddc3ecfbbeeb"),
)

_CPU_FILES = (
    ("dnnl.dll", 77463616, "dd23370321852ef9d732468e4f77b8aad8b4c16209e86ba95915fec1b27b4760"),
    ("ggml-base.dll", 892416, "d7acc2ee21e7b66283d2ce5f490d03dedb15d4d1cc48b19675690cca2fadfd35"),
    ("ggml-cpu-alderlake.dll", 1545728, "edfec43315cc5649efbfebe7a71fa41a5e6a353590384c5a8d544b6bbae5f3e0"),
    ("ggml-cpu-cannonlake.dll", 1783296, "158e77785bcee3da6c09d13b7d84ec5002d6c04734ed43179783195626cd11e5"),
    ("ggml-cpu-cascadelake.dll", 1751040, "117b3c5316858aec435fedfdabd59abf637ecee59433932720bfbd5dab764b4e"),
    ("ggml-cpu-cooperlake.dll", 1760256, "dd64ab7b94edc40572d7231e211526df68a8535e683b7f7d5975f66b1888aba7"),
    ("ggml-cpu-haswell.dll", 1554432, "1b179375b34e9a52e5b4fdc5f2b1a506205ba8120c91d1e21d2badf0f29b5f79"),
    ("ggml-cpu-icelake.dll", 1761792, "a42029abeb5d550cd9018a93332da0c46e5e50f8c7dae833de4a0ae2bfc5a03c"),
    ("ggml-cpu-ivybridge.dll", 1420800, "9f9d359e163bb017959ab51b0f9a51d922d17cc0027428bf2731fd22cba463b4"),
    ("ggml-cpu-piledriver.dll", 1415680, "2c211bdf5e19a7439fc6d78204b085de130ce5212d97d9645320ec9d20746639"),
    ("ggml-cpu-sandybridge.dll", 1392128, "e721b3d7bb3833b91e796fd71e2c44c06d4a0360fb1561f32abc12a961aa7a14"),
    ("ggml-cpu-sapphirerapids.dll", 2040320, "291e6cd4d07157c52e5bf22ac318538c3b00cdff13d7c9643226414d9533003d"),
    ("ggml-cpu-skylakex.dll", 1775104, "02998f547342bc66ca035320fd74c22ce0b40d47459400a69d807fcb05e6679c"),
    ("ggml-cpu-sse42.dll", 1014272, "5fa55c0ff6068a641c3801e90b4df6dcdf059bff83164683a0a6aa60bdb7accd"),
    ("ggml-cpu-x64.dll", 1002496, "6c369c7c4c1a2862b47481da0c0030110c29f8e6f8a173504cb0fb873181a8f1"),
    ("ggml-cpu-zen4.dll", 1771008, "c6329b3af4c9f823f354a023ce8f863e049e27cb60f33d85ad848f8a1ef87acb"),
    ("ggml-rpc.dll", 253952, "f4ff556185cfa882cc3fc425134e8e21abdcfb3995614c712dc0feb04c2aadf5"),
    ("ggml-sycl.dll", 95438848, "d3542e390f5084e4158f34af81889ff702412b07327729167f5ea5d8315e04a0"),
    ("ggml.dll", 78848, "1999c86984780da4c1bf1249c910acee43b6447f5b07eafb50eacc372f39c9fb"),
    ("libhwloc-15.dll", 285072, "40c3cc41b7ee4181569a9eb253581e3a0c9751b3124cb6524aa9422ade21fb0e"),
    ("libimalloc.dll", 20400, "03e8bede1bca77333211c04788d8e86d80ddb188a02f8ed603452d227d03f451"),
    ("libiomp5md.dll", 1633408, "b0d2c2beac01b5c2d0f74912cb3e5bc50ab0b060d9d5ceb62b76fdfa690ceec5"),
    ("libmmd.dll", 4608128, "58fa9910f6b502792ccca9fd9d01e2046a39a08aef518299bff648f3c1e9f1e8"),
    ("libomp.dll", 856064, "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40"),
    ("llama-batched-bench-impl.dll", 63488, "63b5402de229f3a57b663fd8d3372eb242473e92b605465c6e86aff2e529402c"),
    ("llama-bench-impl.dll", 409088, "dbfc41a9700d87fe1834e1fdf3dfbff74618976c07ee58b6b20c66610d8426d1"),
    ("llama-cli-impl.dll", 3441664, "953637b53a57c224f59ddfa14c060348425770cfbfad9470a92b1f15a4d63d19"),
    ("llama-common.dll", 8915456, "39b43930afa40d52dacc956457aff237ee3447aa24d6e5932abc0c6677b70cfb"),
    ("llama-completion-impl.dll", 143360, "4488916dc2840c6939ff3b25f8cd6ac864d69944076ba0eb0d811c890ea3b245"),
    ("llama-fit-params-impl.dll", 49152, "9bfdf7d110e14cd48b0b9859eb19efce6eb208bbdf675eb15085e5105c8a8d3b"),
    ("llama-perplexity-impl.dll", 199168, "74f7a110256eb1000635a3083129000d33ea0020ad709fed636e2b8e00534ec0"),
    ("llama-quantize-impl.dll", 175104, "11841eae366e757b471c18ab8453a17b87f14a518b43ab7b37b0353ed16cbcae"),
    ("llama-server-impl.dll", 10655232, "4268b87bd1671ba56921ee0a45c009d8ecf748eaefb1f6db5d0e43d3ef5c4d92"),
    ("llama-server.exe", 10240, "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"),
    ("llama.dll", 4719104, "4c533ab5ea4b755caae506f9d2a419eaf7348f05a58d6e819b4f99335a6fe335"),
    ("mkl_avx2.3.dll", 49621936, "5bf5c233703aa047ad2f84e38b501b22746f12ba81214151230a14f778602ab0"),
    ("mkl_core.3.dll", 72625072, "fbab8c2e67626a1efdbeff613058d347e35c071bdda09015848a0c8c39693a8b"),
    ("mkl_def.3.dll", 40286128, "9434bcb829031d31ebb098ea0ae9500b8a3be347a220bbe41056d04620c54b9f"),
    ("mkl_intel_thread.3.dll", 40840112, "529bdc2a66b1756f67d1dd868121b01a0c82bb40c014d51d7c27cf17d61475af"),
    ("mkl_sycl_blas.6.dll", 50274736, "f8ed32c67203f5bcbe55cadf27dd39d29d2a10e778cc0e31d1c1221d25cbdfc0"),
    ("mkl_tbb_thread.3.dll", 30906288, "7ceec3391f05ab9227f3bcab9d728cd694860853fd008ecf141dd4b6dd97360d"),
    ("mtmd.dll", 3515904, "9b4001c5279cc518b6737b701f909f7234aa4533fc0045a26b1bddc3ecfbbeeb"),
    ("svml_dispmd.dll", 21677184, "cfea037f818b44008fec51adeaf964554e9905d70e72cb642fe2aaa664fb07a3"),
    ("sycl9.dll", 5216896, "3030c5c87f6ea09934a90eff64c29b96449862ec21671961fbd0131c4f6d9ee9"),
    ("tbb12.dll", 353952, "67f8277a3fe2d08387a2ad0ff6d82795fff712906d72d10e1f329f6276487d58"),
    ("tcm.dll", 205472, "effe3e373b2f7fd10f946b4f6541cd61caf0e74defb89707bf8dcc70cf92d8e9"),
    ("umf.dll", 209720, "12f87c69a3cc2e6810c6aefcaf1ce03178d732523910ccbc6347dc62224a0973"),
    ("ur_adapter_level_zero_v2.dll", 1727616, "83ecf2ab8c9b2025c7e37e405936ba851a6bac5de4f2834da46e4a5bc3caca5a"),
    ("ur_adapter_level_zero.dll", 1696896, "3c855957e55baa997c078e82909c268b8919f6b260fb4837e756ef77318eed67"),
    ("ur_loader_shared.dll", 1865344, "00d7ade6cfc75875927da763308119f2c898fa4098db8a20cf4328fe40bb7d81"),
    ("ur_win_proxy_loader.dll", 76928, "13f179776c13fe943fd0952c6f9db93fb3e7d76bcaad3fb164401fdba09853fe"),
)

_ARC_FILES = (
    ("ggml-base.dll", 892416, "d7acc2ee21e7b66283d2ce5f490d03dedb15d4d1cc48b19675690cca2fadfd35"),
    ("ggml-cpu-alderlake.dll", 1545728, "edfec43315cc5649efbfebe7a71fa41a5e6a353590384c5a8d544b6bbae5f3e0"),
    ("ggml-cpu-cannonlake.dll", 1783296, "158e77785bcee3da6c09d13b7d84ec5002d6c04734ed43179783195626cd11e5"),
    ("ggml-cpu-cascadelake.dll", 1751040, "117b3c5316858aec435fedfdabd59abf637ecee59433932720bfbd5dab764b4e"),
    ("ggml-cpu-cooperlake.dll", 1760256, "dd64ab7b94edc40572d7231e211526df68a8535e683b7f7d5975f66b1888aba7"),
    ("ggml-cpu-haswell.dll", 1554432, "1b179375b34e9a52e5b4fdc5f2b1a506205ba8120c91d1e21d2badf0f29b5f79"),
    ("ggml-cpu-icelake.dll", 1761792, "a42029abeb5d550cd9018a93332da0c46e5e50f8c7dae833de4a0ae2bfc5a03c"),
    ("ggml-cpu-ivybridge.dll", 1420800, "9f9d359e163bb017959ab51b0f9a51d922d17cc0027428bf2731fd22cba463b4"),
    ("ggml-cpu-piledriver.dll", 1415680, "2c211bdf5e19a7439fc6d78204b085de130ce5212d97d9645320ec9d20746639"),
    ("ggml-cpu-sandybridge.dll", 1392128, "e721b3d7bb3833b91e796fd71e2c44c06d4a0360fb1561f32abc12a961aa7a14"),
    ("ggml-cpu-sapphirerapids.dll", 2040320, "291e6cd4d07157c52e5bf22ac318538c3b00cdff13d7c9643226414d9533003d"),
    ("ggml-cpu-skylakex.dll", 1775104, "02998f547342bc66ca035320fd74c22ce0b40d47459400a69d807fcb05e6679c"),
    ("ggml-cpu-sse42.dll", 1014272, "5fa55c0ff6068a641c3801e90b4df6dcdf059bff83164683a0a6aa60bdb7accd"),
    ("ggml-cpu-x64.dll", 1002496, "6c369c7c4c1a2862b47481da0c0030110c29f8e6f8a173504cb0fb873181a8f1"),
    ("ggml-cpu-zen4.dll", 1771008, "c6329b3af4c9f823f354a023ce8f863e049e27cb60f33d85ad848f8a1ef87acb"),
    ("ggml-openvino.dll", 2230784, "c43bb26b8059309dace4ffbcb8d595544b412d33bbde7673327d3a4d2e57078b"),
    ("ggml-rpc.dll", 253952, "f4ff556185cfa882cc3fc425134e8e21abdcfb3995614c712dc0feb04c2aadf5"),
    ("ggml.dll", 78848, "1999c86984780da4c1bf1249c910acee43b6447f5b07eafb50eacc372f39c9fb"),
    ("libomp.dll", 856064, "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40"),
    ("llama-batched-bench-impl.dll", 63488, "63b5402de229f3a57b663fd8d3372eb242473e92b605465c6e86aff2e529402c"),
    ("llama-bench-impl.dll", 409088, "dbfc41a9700d87fe1834e1fdf3dfbff74618976c07ee58b6b20c66610d8426d1"),
    ("llama-cli-impl.dll", 3441664, "953637b53a57c224f59ddfa14c060348425770cfbfad9470a92b1f15a4d63d19"),
    ("llama-common.dll", 8915456, "39b43930afa40d52dacc956457aff237ee3447aa24d6e5932abc0c6677b70cfb"),
    ("llama-completion-impl.dll", 143360, "4488916dc2840c6939ff3b25f8cd6ac864d69944076ba0eb0d811c890ea3b245"),
    ("llama-fit-params-impl.dll", 49152, "9bfdf7d110e14cd48b0b9859eb19efce6eb208bbdf675eb15085e5105c8a8d3b"),
    ("llama-perplexity-impl.dll", 199168, "74f7a110256eb1000635a3083129000d33ea0020ad709fed636e2b8e00534ec0"),
    ("llama-quantize-impl.dll", 175104, "11841eae366e757b471c18ab8453a17b87f14a518b43ab7b37b0353ed16cbcae"),
    ("llama-server-impl.dll", 10655232, "4268b87bd1671ba56921ee0a45c009d8ecf748eaefb1f6db5d0e43d3ef5c4d92"),
    ("llama-server.exe", 10240, "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"),
    ("llama.dll", 4719104, "4c533ab5ea4b755caae506f9d2a419eaf7348f05a58d6e819b4f99335a6fe335"),
    ("mtmd.dll", 3515904, "9b4001c5279cc518b6737b701f909f7234aa4533fc0045a26b1bddc3ecfbbeeb"),
    ("OpenCL.dll", 56320, "d351cde111c2239d86f5a62097b243f1bf1fd232bd93e5559d00b43554e9ead7"),
    ("openvino_auto_batch_plugin.dll", 208656, "5c51a7dba0c2e9ea19f45fe5ed756659b34611b796a706750f91a911521e7fff"),
    ("openvino_auto_plugin.dll", 840456, "87a2dc7879d9bb46605279b41d26b5f656a7b5e5bcec33f01490c17b44efda7b"),
    ("openvino_c.dll", 234248, "f95eaeb91975599caab1f57dbb90754ac3a4b336d9002c0d227d07619f8532b5"),
    ("openvino_gguf_frontend.dll", 2728712, "13854a9989027f4aacefde6d27b7f1c4a8e02ef7d142e799870e1cddb41765a1"),
    ("openvino_hetero_plugin.dll", 576776, "fe9edd304493363ca1c81e0781cdf136a0ab9484a4d0fd64d7da6ee30237e484"),
    ("openvino_intel_cpu_plugin.dll", 48327440, "de13142a03d350758129394f3b1c9081b802eeff8aa35866d26ece9e440e4114"),
    ("openvino_intel_gpu_plugin.dll", 34412808, "1e872c731caf31dcc6dbe3865497a4024cd04d606797fb4fa56e77e23dbb0cf6"),
    ("openvino_intel_npu_compiler_loader.dll", 576776, "a0c0759a4d9d4bb634684070376256bde0c0503f1a97d334a59cd596d79ba39a"),
    ("openvino_intel_npu_compiler.dll", 100927240, "e82ecdb324797e5467200082f549d803ae076b61092cb55540d30f0178e2fd36"),
    ("openvino_intel_npu_plugin.dll", 8856336, "b0c98247f25a31c0f893e0147606412ff533c99a2e6e84ade6a93484c1ece1a8"),
    ("openvino_intel_npu_vm_runtime.dll", 561928, "0febac4a5a37411100f3591a0bbb4fb3fffbf0b5f13c36cb73d3022a6f02d1d0"),
    ("openvino_ir_frontend.dll", 508688, "b42d943a27c4fa84ee6636e9685685f12d7e3771f613d61daaa84a730eb33b3b"),
    ("openvino_onnx_frontend.dll", 5503752, "7585af3ea53ab2350285e344a93277b9d6d9ceb4f56d02faa7c317b0a5ab3431"),
    ("openvino_paddle_frontend.dll", 1714448, "1efd3afc9c74ad0e2c2a4ef4ed87fa02cae6a2b002e188bc9f71231155a8835f"),
    ("openvino_pytorch_frontend.dll", 2937096, "7dba3752e005863ff4a5d7f71e78835f49fad8df3c056722a85b1eb9b7c34fd4"),
    ("openvino_tensorflow_frontend.dll", 4127504, "f2456090453a507987b8671b6d7bdb7423c98b200c2a26c5cf279f3e3454679d"),
    ("openvino_tensorflow_lite_frontend.dll", 1266448, "9be410235eed65432706cf85598b60136bc87972091bffb7ca159cb62e3d0922"),
    ("openvino.dll", 17079560, "d6e3dceec36ae7c9b99c27058b6397c890832f7208ca1a64de0774498d6e9e65"),
    ("tbb12_debug.dll", 1293584, "96400b394ef3ca8bb54cb408a5e4c62a3bd7e1d7f19d639945cb9f6166ca7b00"),
    ("tbb12.dll", 337168, "a6a5587ce493df6174a61f16be52569548d0a054da2d0ab253e81eec14d596b9"),
    ("tbbbind_2_5_debug.dll", 456456, "07e3f0b926c9b2a2e9bc8b5b22d2488ea58335ceffae2d7663820dcdb899e077"),
    ("tbbbind_2_5.dll", 209160, "b583c485b67890c9a6f6440fb748599ebffb543e6821431feb6dbeeccf26af63"),
    ("tbbmalloc_debug.dll", 359688, "eaa746f65cc062690738a287144e599f205a3533fb2faeac7af97d2c41532a91"),
    ("tbbmalloc_proxy_debug.dll", 125712, "59ae66e8e1a36f6ab039b35c143a7f7869801e3ed02b357265a4d551f1d791c5"),
    ("tbbmalloc_proxy.dll", 41744, "12d5ab4c5a4b93788850ae1194d8907fc572487e0f5ff0c4901bacea76fb6de6"),
    ("tbbmalloc.dll", 119048, "3b4048491e1197ebe4f5f86ff56bd41e27592c8b5256a2de9a2b04e3c07f056c"),
)

_ARC_ARCHIVE = "5d952b023b9f03030643062541679775d8dcc770d2e147106dc75f9590489ccb"

def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _artifact(filename: str, size: int, sha: str, kind: str,
              repository: str | None = None, revision: str | None = None) -> dict[str, Any]:
    return {"filename": filename, "size_bytes": size, "sha256": sha, "kind": kind,
            "repository": repository, "revision": revision}


def _artifacts(model: str) -> list[dict[str, Any]]:
    if model == NOMIC:
        return [_artifact(
            NOMIC_Q5_FILENAME, 370828256, NOMIC_Q5_SHA256, "model",
            "nomic-ai/nomic-embed-text-v2-moe-GGUF", "ffbcf4c99e5d617dda10ec8c0e9f75754b0cbb80",
        )]
    if model == QWEN_VISION:
        return [
            _artifact("Qwen3.5-9B-NVFP4.gguf", 8462014912,
                      "11708c51bf221d834fc88dda2ff4e86332829b114e85be9dd723892bf71b67db", "model",
                      "prithivMLmods/Qwen3.5-9B-NVFP4-GGUF",
                      "f8f2233aa6e1710b3823c9329d42a5b124c46ff3"),
            _artifact("Qwen3.5-9B.mmproj.gguf", 921705024,
                      "1da0e186a2b9fc9bb27915d49cbe9c2a347ce597062db3951880eaec95174e3d", "projector",
                      "prithivMLmods/Qwen3.5-9B-NVFP4-GGUF",
                      "f8f2233aa6e1710b3823c9329d42a5b124c46ff3"),
        ]
    named = short_speculation_parameters(model)
    if model == QWEN:
        return [
            _artifact(named["model_filename"], 3032091584, named["model_sha256"], "model",
                      "ggml-org/Qwen3.5-4B-GGUF", "8d43d974efc48399cb58957ad49c8b26bf5a109c"),
            _artifact(named["spec_draft_model_filename"], 464893600,
                      named["spec_draft_model_sha256"], "draft",
                      "oneiron-dev/Qwen3.5-4B-DFlash2-GGUF",
                      "5253639948c42e6aeae90ed58914635125b26ff4"),
        ]
    _check(model == GEMMA, "stock_pack_profile_unknown")
    return [_artifact(named["model_filename"], 3349516256, named["model_sha256"], "model",
                      "google/gemma-4-E2B-it-qat-q4_0-gguf",
                      "675cff42a74c774d6cb76f76d8eacb49b48c9b93")]


def _runtime(accel: str) -> tuple[dict[str, Any], tuple[tuple[str, int, str], ...]]:
    manifest = RUNTIME_MANIFESTS.get(accel)
    if manifest is None:
        raise BundleError("stock_pack_runtime_unknown")
    return manifest.compose()


def _nomic_settings(cuda: bool) -> dict[str, Any]:
    settings = {
        "embedding": True, "model_filename": NOMIC_Q5_FILENAME, "model_sha256": NOMIC_Q5_SHA256,
        "context_length": 512, "parallel": 1, "batch_size": 512, "ubatch_size": 512,
        "threads": 2 if cuda else 4, "threads_batch": 2 if cuda else 4,
        "gpu_layers": 99 if cuda else 0, "fit": "off", "cache_type_k": "f16", "cache_type_v": "f16",
        "spec_type": "none", "pooling": "mean", "embd_normalize": 2,
        "cache_ram": 0, "context_shift": False,
    }
    if cuda:
        settings["flash_attention"] = "on"
    return settings


@dataclass(frozen=True, slots=True)
class StockModelManifest:
    schema: str
    model_id: str
    artifacts_factory: Callable[[], list[dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class StockRuntimeSource:
    filename: str
    size_bytes: int
    sha256: str
    source_url: str
    attestation_url: str
    source_revision: str = RUNTIME_REVISION

    def compose(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "source_url": self.source_url,
            "attestation_url": self.attestation_url,
            "source_revision": self.source_revision,
        }


@dataclass(frozen=True, slots=True)
class StockRuntimeManifest:
    schema: str
    runtime_id: str
    accelerator: str
    device_kind: str
    device: str
    files: tuple[tuple[str, int, str], ...]
    sources: tuple[StockRuntimeSource, ...] = ()
    platform: str = "windows-amd64"
    backend: str = "llama_cpp"
    revision: str = RUNTIME_REVISION
    executable_sha256: str = RUNNER_SHA256
    portable_target: Mapping[str, Any] | None = None

    def compose(self) -> tuple[dict[str, Any], tuple[tuple[str, int, str], ...]]:
        runtime = {"backend": self.backend, "revision": self.revision,
                   "executable_sha256": self.executable_sha256,
                   "runtime_artifact_sha256": _digest(self.files),
                   "accelerator": self.accelerator, "device_kind": self.device_kind,
                   "device": self.device}
        return runtime, self.files

    def distribution_manifest(self) -> dict[str, Any]:
        return {
            "schema": RUNTIME_DISTRIBUTION_SCHEMA,
            "runtime_id": self.runtime_id,
            "runtime_revision": self.revision,
            "platform": self.platform,
            "portable_target": dict(self.portable_target),
            "sources": [source.compose() for source in self.sources],
        }


@dataclass(frozen=True, slots=True)
class StockRecipeManifest:
    schema: str
    profile_id: str
    model_id: str
    runtime_id: str
    role: str
    scope: str
    selection_state: str
    builder: str
    options: Mapping[str, Any]
    historical_evidence_scope: str
    historical_receipt_sha256: str | None
    runtime_archive_sha256: str | None
    qualification_baseline_priority: int = 100


@dataclass(frozen=True, slots=True)
class _RecipeSettings:
    route: dict[str, Any]
    execution: dict[str, Any]


def _build_vision_recipe(model: StockModelManifest, options: Mapping[str, Any]) -> _RecipeSettings:
    del options
    artifacts = model.artifacts_factory()
    route = {
        "model_filename": artifacts[0]["filename"], "model_sha256": artifacts[0]["sha256"],
        "mmproj_filename": artifacts[1]["filename"], "mmproj_sha256": artifacts[1]["sha256"],
        "context_length": 8192, "parallel": 1, "threads": 4, "threads_batch": 4,
        "batch_size": 128, "ubatch_size": 32, "gpu_layers": 99, "fit": "off",
        "cache_type_k": "q4_0", "cache_type_v": "q4_0", "flash_attention": "on",
        "image_min_tokens": 1024, "load_mode": "mmap", "reasoning": "off",
    }
    execution = {
        "native_device": "CUDA0", "managed_alias": "high-qwen35-nvfp4-vision",
        "managed_url": "http://127.0.0.1:12438", "load_on_startup": False,
        "models_max": 1, "fallback_to_ollama": False, "allow_cpu_fallback": False,
        "input_modality": "text+image", "output_limit_policy": "consumer-specific bounded request",
        "relative_visual_estimates_are_calibrated_geometry": False,
        "historical_commit": "cad091d8bf3338b9d45f2e4116c2b42a19b59223",
        "historical_evidence_files": {
            "source.json": "4085bf35247b361d6ab772e8d1f8ab482b6306956f368e388bb27f551d8e0408",
            "result.json": "5d15aef04ee3a8ce097713be12aaee3fc5a7ce1362609b08f66409b94a9b74e6",
        },
        "historical_quality": {"http_200": "7/7", "visual_fields": "18/19",
                               "known_case": "plate-top height expected 68 mm, actual 88 mm"},
        "native_specialist_quality": {
            "receipt": "qwen9b-vision-structured-20261231/result.json",
            "receipt_sha256": "49ae88eb686838bfb8b7c8412dcb847677068811bf542868a147cba2bc8b618a",
            "runner_sha256": "3124a5d565691db1b3d4046c5c26490d181016ae026b24a20c7b956526e8be7e",
            "fixture_manifest_sha256": "e110bd36942f97a7942931a4c8cacc4a256b95677c6e1db762199726b4912c93",
            "exact_cases": "6/6", "exact_fields": "24/24", "warm_repeats_identical": True,
            "cold_seconds": [1.4873, 1.0334, 0.8814, 1.0761, 0.9989, 1.8631],
            "warm_seconds": [0.7419, 0.6431, 0.3782, 0.5792, 0.5165, 0.7640],
            "managed_acceptance": "not_performed",
        },
    }
    return _RecipeSettings(route, execution)


def _build_nomic_recipe(model: StockModelManifest, options: Mapping[str, Any]) -> _RecipeSettings:
    del model
    cuda = bool(options["cuda"])
    route = _nomic_settings(cuda)
    execution = {
        "native_device": "CUDA0" if cuda else "none",
        "embedding_input_protocol": nomic_input_protocol_id(256),
        "raw_dimensions": 768, "dimensions": 256, "pooling": "mean",
        "normalization": "slice_l2", "truncate": False,
        "max_input_tokens": 512, "http_batch": 64 if cuda else 8,
        "managed_wire_default": "float",
        "base64_historical_comparison_only": cuda,
        "process_local_env": {"KMP_BLOCKTIME": "0"} if cuda else {},
        "native_args": ["--offline", "--no-cache-prompt", "--no-context-shift"],
        "cross_device_same_space": False,
    }
    return _RecipeSettings(route, execution)


def _build_qwen_recipe(model: StockModelManifest, options: Mapping[str, Any]) -> _RecipeSettings:
    del model
    long = bool(options["long"])
    route = short_speculation_parameters(QWEN, profile="long-q4" if long else "short-q4")
    execution = {"native_device": "CUDA0", "prompt_cache_mib": 0, "temperature": 0,
                 "seed": 310, "historical_request_output_cap": 128 if long else 512,
                 "historical_cache_prompt": "explicit_per_request_boolean" if long else False,
                 "native_args": ["--no-context-shift", "--no-mmproj", "--no-slots",
                                 "--log-verbosity", "4"] + ([] if long else ["--no-cache-prompt"]),
                 "target_draft_common_root_required": True, "exclusive_admission_required": True,
                 "require_local_artifacts": True, "shared_resource_upper_bound": False}
    return _RecipeSettings(route, execution)


def _build_gemma_openvino_recipe(model: StockModelManifest, options: Mapping[str, Any]) -> _RecipeSettings:
    artifacts = model.artifacts_factory()
    long = bool(options["long"])
    route = {"model_filename": artifacts[0]["filename"],
             "model_sha256": artifacts[0]["sha256"], "context_length": 16384 if long else 4096,
             "parallel": 1, "threads": 12, "threads_batch": 12, "batch_size": 256,
             "ubatch_size": 256, "gpu_layers": 99, "fit": "off", "cache_type_k": "f16",
             "cache_type_v": "f16", "flash_attention": "auto", "spec_type": "none",
             "reasoning": "off", "reasoning_budget": 0, "context_shift": False}
    execution = {"native_device": "OPENVINO1", "openvino_version": "2026.5.1",
                 "prompt_cache_mib": 0, "cache_compilation_policy": "host_local_cold_then_cache_only_warm",
                 "ship_compiled_cache": False, "cache_files": [],
                 "native_args": ["--offline", "--no-cache-prompt", "--no-context-shift",
                                 "--no-warmup", "--no-mmproj"],
                 "process_local_env": {
                     "GGML_OPENVINO_DEVICE": "GPU", "GGML_OPENVINO_REDUCE_COMPILE_MEM": "1",
                     "GGML_OPENVINO_COMPILE_MEM_SPILL": "0",
                     "GGML_OPENVINO_GPU_CONFIG": "COMPILATION_NUM_THREADS=2"},
                 "warm_env": {"GGML_OPENVINO_COMPILED_MODEL_CACHE_ONLY": "1"},
                 "max_output_tokens": 3072 if long else None,
                 "input_reserve_tokens": 2048 if long else None,
                 "mmap_override": None, "strict_schema": True, "truncate": False}
    if long:
        execution["process_local_env"]["GGML_OPENVINO_ENABLE_FALLBACK"] = "0"
    return _RecipeSettings(route, execution)


def _build_gemma_openvino_npu_recipe(model: StockModelManifest, options: Mapping[str, Any]) -> _RecipeSettings:
    del options
    artifact = model.artifacts_factory()[0]
    route = {"model_filename": artifact["filename"], "model_sha256": artifact["sha256"],
             "context_length": 4096, "parallel": 1, "threads": 12, "threads_batch": 12,
             "batch_size": 256, "ubatch_size": 256, "gpu_layers": 99, "fit": "off",
             "cache_type_k": "f16", "cache_type_v": "f16", "flash_attention": "auto",
             "spec_type": "none", "reasoning": "off", "reasoning_budget": 0,
             "context_shift": False}
    execution = {"native_device": "OPENVINO2", "openvino_version": "2026.5.1",
                 "prompt_cache_mib": 0, "cache_compilation_policy": "host_local_identity_bound",
                 "ship_compiled_cache": False, "cache_files": [],
                 "runtime_roster_scope": "all_79_archive_dll_exe_members; load_closure_unproven",
                 "native_args": ["--offline", "--no-cache-prompt", "--no-context-shift",
                                 "--no-warmup", "--no-mmproj"],
                 "process_local_env": {"GGML_OPENVINO_DEVICE": "NPU"},
                 "max_output_tokens": None, "strict_schema": True, "truncate": False,
                 "quality_policy": "low_end_accepted_with_limits",
                 "quality_status": "accepted_unqualified"}
    return _RecipeSettings(route, execution)


def _build_gemma_cpu_recipe(model: StockModelManifest, options: Mapping[str, Any]) -> _RecipeSettings:
    del options
    artifact = model.artifacts_factory()[0]
    route = {"model_filename": artifact["filename"], "model_sha256": artifact["sha256"],
             "context_length": 4096, "parallel": 1, "threads": 4, "threads_batch": 4,
             "batch_size": 256, "ubatch_size": 256, "gpu_layers": 0, "fit": "off",
             "cache_type_k": "f16", "cache_type_v": "f16", "flash_attention": "auto",
             "spec_type": "none", "reasoning": "off", "reasoning_budget": 0,
             "context_shift": False}
    execution = {"native_device": "none", "prompt_cache_mib": 0,
                 "cache_compilation_policy": "none", "ship_compiled_cache": False,
                 "native_args": ["--offline", "--no-cache-prompt", "--no-context-shift",
                                 "--no-warmup", "--no-mmproj"],
                 "max_output_tokens": 512, "input_reserve_tokens": 512,
                 "strict_schema": True, "truncate": False,
                 "cross_device_same_space": False}
    return _RecipeSettings(route, execution)


RecipeBuilder = Callable[[StockModelManifest, Mapping[str, Any]], _RecipeSettings]
MODEL_MANIFESTS: Mapping[str, StockModelManifest] = {
    NOMIC: StockModelManifest(MODEL_MANIFEST_SCHEMA, NOMIC, lambda: _artifacts(NOMIC)),
    QWEN: StockModelManifest(MODEL_MANIFEST_SCHEMA, QWEN, lambda: _artifacts(QWEN)),
    QWEN_VISION: StockModelManifest(MODEL_MANIFEST_SCHEMA, QWEN_VISION, lambda: _artifacts(QWEN_VISION)),
    GEMMA: StockModelManifest(MODEL_MANIFEST_SCHEMA, GEMMA, lambda: _artifacts(GEMMA)),
}
_B13871_OPENVINO_FILES = (
    ("ggml-base.dll", 892416, "b476136f89520a99faf257c8da51e3dd3ea3667d1396b6f3b1a31aa5783b08e0"),
    ("ggml-openvino.dll", 2508288, "3607893a22df20a55e2970108ed78fa29880595db564aef44389f7a90284c6b2"),
    ("OpenCL.dll", 56320, "b62f33572d109c47efce3cc2f28135da6234a808b5c7f81e2fa075ed4d5c938c"),
    ("openvino.dll", 17079560, "d6e3dceec36ae7c9b99c27058b6397c890832f7208ca1a64de0774498d6e9e65"),
    ("openvino_auto_batch_plugin.dll", 208656, "5c51a7dba0c2e9ea19f45fe5ed756659b34611b796a706750f91a911521e7fff"),
    ("openvino_auto_plugin.dll", 840456, "87a2dc7879d9bb46605279b41d26b5f656a7b5e5bcec33f01490c17b44efda7b"),
    ("openvino_c.dll", 234248, "f95eaeb91975599caab1f57dbb90754ac3a4b336d9002c0d227d07619f8532b5"),
    ("openvino_gguf_frontend.dll", 2728712, "13854a9989027f4aacefde6d27b7f1c4a8e02ef7d142e799870e1cddb41765a1"),
    ("openvino_hetero_plugin.dll", 576776, "fe9edd304493363ca1c81e0781cdf136a0ab9484a4d0fd64d7da6ee30237e484"),
    ("openvino_intel_cpu_plugin.dll", 48327440, "de13142a03d350758129394f3b1c9081b802eeff8aa35866d26ece9e440e4114"),
    ("openvino_intel_gpu_plugin.dll", 34412808, "1e872c731caf31dcc6dbe3865497a4024cd04d606797fb4fa56e77e23dbb0cf6"),
    ("openvino_intel_npu_compiler.dll", 100927240, "e82ecdb324797e5467200082f549d803ae076b61092cb55540d30f0178e2fd36"),
    ("openvino_intel_npu_compiler_loader.dll", 576776, "a0c0759a4d9d4bb634684070376256bde0c0503f1a97d334a59cd596d79ba39a"),
    ("openvino_intel_npu_plugin.dll", 8856336, "b0c98247f25a31c0f893e0147606412ff533c99a2e6e84ade6a93484c1ece1a8"),
    ("openvino_intel_npu_vm_runtime.dll", 561928, "0febac4a5a37411100f3591a0bbb4fb3fffbf0b5f13c36cb73d3022a6f02d1d0"),
    ("openvino_ir_frontend.dll", 508688, "b42d943a27c4fa84ee6636e9685685f12d7e3771f613d61daaa84a730eb33b3b"),
    ("openvino_onnx_frontend.dll", 5503752, "7585af3ea53ab2350285e344a93277b9d6d9ceb4f56d02faa7c317b0a5ab3431"),
    ("openvino_paddle_frontend.dll", 1714448, "1efd3afc9c74ad0e2c2a4ef4ed87fa02cae6a2b002e188bc9f71231155a8835f"),
    ("openvino_pytorch_frontend.dll", 2937096, "7dba3752e005863ff4a5d7f71e78835f49fad8df3c056722a85b1eb9b7c34fd4"),
    ("openvino_tensorflow_frontend.dll", 4127504, "f2456090453a507987b8671b6d7bdb7423c98b200c2a26c5cf279f3e3454679d"),
    ("openvino_tensorflow_lite_frontend.dll", 1266448, "9be410235eed65432706cf85598b60136bc87972091bffb7ca159cb62e3d0922"),
    ("tbb12.dll", 337168, "a6a5587ce493df6174a61f16be52569548d0a054da2d0ab253e81eec14d596b9"),
    ("tbb12_debug.dll", 1293584, "96400b394ef3ca8bb54cb408a5e4c62a3bd7e1d7f19d639945cb9f6166ca7b00"),
    ("tbbbind_2_5.dll", 209160, "b583c485b67890c9a6f6440fb748599ebffb543e6821431feb6dbeeccf26af63"),
    ("tbbbind_2_5_debug.dll", 456456, "07e3f0b926c9b2a2e9bc8b5b22d2488ea58335ceffae2d7663820dcdb899e077"),
    ("tbbmalloc.dll", 119048, "3b4048491e1197ebe4f5f86ff56bd41e27592c8b5256a2de9a2b04e3c07f056c"),
    ("tbbmalloc_debug.dll", 359688, "eaa746f65cc062690738a287144e599f205a3533fb2faeac7af97d2c41532a91"),
    ("tbbmalloc_proxy.dll", 41744, "12d5ab4c5a4b93788850ae1194d8907fc572487e0f5ff0c4901bacea76fb6de6"),
    ("tbbmalloc_proxy_debug.dll", 125712, "59ae66e8e1a36f6ab039b35c143a7f7869801e3ed02b357265a4d551f1d791c5"),
    ("llama-common.dll", 9006080, "6416a1b506bfe74a2b583c0cd29eac156cf46fd2ae25b9cfdda8f6dc019c13c6"),
    ("ggml-cpu-skylakex.dll", 1776128, "462c58caab1adf86eb144ec82341f300821b345abb93c0c08a17b00c2b77c177"),
    ("ggml-rpc-server.exe", 121344, "8956dbe1202087032a56b90efeea4df8fa3a757287d6aa0b928cb14d95c1c1ee"),
    ("ggml-cpu-alderlake.dll", 1546752, "fd1b6cc40da9a0df3c30518e55a603d776070f311744f55fe6e848481d52e612"),
    ("llama-completion.exe", 10240, "3943f2e0a6b9fc00d35f2ab64bbeb526de82835e62418d6284b941d7c9a6998a"),
    ("llama-tokenize.exe", 60928, "3f33f3c6fd8f3aeb6599771a392a8d737cd08138a0d7fd2142be28ec9a3b27ad"),
    ("llama-qwen2vl-cli.exe", 27648, "a0c684d3680270200380c862d77c9ac61fcc75bc0699bd92f14ecf94d4615575"),
    ("ggml-cpu-sapphirerapids.dll", 2041344, "a3107bf446adecba96470f19ba03f6b8f7e994b724dabf21c198811cf57b08e1"),
    ("llama-fit-params.exe", 10240, "47ea089da3580f0d1a6a316ed4610cf62b537c461cce11ea84d8809d3e863e07"),
    ("llama-batched-bench.exe", 10240, "40aaaa51c25c6ea47d20e1ca12c4720cba0484f57cea486265fe9bec17b1d82c"),
    ("llama-perplexity-impl.dll", 199168, "17cae814bd4a49ba0a781c4f6334a83415c191c8209992842cac8b1fb9e51fb7"),
    ("mtmd.dll", 3543552, "b38f89d322b5465dcc6767d4f360f71be053838920913051d0da4aa370e1389e"),
    ("llama-connect.exe", 11804160, "b3d08d4e2fdc4e27722903bf7716c47b2caad6fa9790d211f172acaf0055a82b"),
    ("ggml-cpu-icelake.dll", 1762816, "cf826757e46748bdc1095cab79d22b1d36c0540247081f961327d21966b1270e"),
    ("ggml-rpc.dll", 253952, "08eaabcc3e89ce57c1072f4610d05ea71eb1af2e7942091f1d337cc4063fbc09"),
    ("ggml-cpu-x64.dll", 1003008, "df57f8f2fb768bb4442755e172d9bbea528cce1a2dd02272bd300ead38716704"),
    ("llama-llava-cli.exe", 27648, "a0c684d3680270200380c862d77c9ac61fcc75bc0699bd92f14ecf94d4615575"),
    ("llama-mtmd-cli.exe", 99840, "3a5da29243743c263c3a2eb5e448751782bd873e9ea0a2c9f402d89a94f741c7"),
    ("libomp.dll", 856064, "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40"),
    ("ggml-cpu-ivybridge.dll", 1421824, "00da5a9e4531c069f955478257ecd3f477fe36292aa68cb627ddb87365fc0f05"),
    ("llama-fit-params-impl.dll", 49152, "38299499ab138ac2ff96defa12eb2b39fb7eebf1c66f053c548f684a8221aa64"),
    ("llama-minicpmv-cli.exe", 27648, "a0c684d3680270200380c862d77c9ac61fcc75bc0699bd92f14ecf94d4615575"),
    ("llama-tts.exe", 50176, "914339389e9fe111398a589236dec311b246b4873e8d360fdc84fb56c005218b"),
    ("llama-batched-bench-impl.dll", 63488, "9698423f5a0fdb50b8e303b0556d9625a8344472c3898be0dcc4ccfb78f13a34"),
    ("llama-gemma3-cli.exe", 27648, "a0c684d3680270200380c862d77c9ac61fcc75bc0699bd92f14ecf94d4615575"),
    ("ggml-cpu-zen4.dll", 1772032, "4c6b8a078a604712e65179a84af4fa2acdf80c285b29551d4baee975984048cb"),
    ("llama-results.exe", 48640, "b6670b1fbf6db461bf827d1731c5babada1c6e6b97561a5b2017f007bf8a5c77"),
    ("ggml.dll", 78848, "041c260fd5e5c79edd0ad3593c2d83949ac39cf75bd99791498753a9da3bd66a"),
    ("llama-gguf-split.exe", 61952, "6cab5f0fc9889777339c15e8a20225ffb1f78e1ec801aaaabebe2bcf4cfe27bb"),
    ("ggml-cpu-sse42.dll", 1015808, "61c9cf68dee39a9a8c5138f626959fad585fadf28de4a443e110bc7a0383a788"),
    ("llama-imatrix.exe", 339456, "25a78fc7404df16fcc76ba422739467150301b9985dd42df689b5b9d45d54215"),
    ("ggml-cpu-sandybridge.dll", 1393152, "64ee7b0d5f00821013e81bbc5d87a5ab1aadc8c6f34090517f5025bd8c521070"),
    ("ggml-cpu-piledriver.dll", 1416704, "3b8a4664d7e4b5253dc844a5f49c096460ecaa6763dfdeb4cfbd334e84b7be97"),
    ("llama-quantize-impl.dll", 175104, "2cc788570ae940fdce81fc79c968ab7aaa45d73bf23e1c6ac5ad1149eb150df3"),
    ("llama-cli.exe", 9728, "7815a5f9fbfb326dad15ff3a79e2382e567d5204d8edd83ee9176790b6fcdc25"),
    ("llama-bench-impl.dll", 412160, "6bb0e17f16fc8c1d13801b0908e2fb6e8c445152d9769c4444b1d1764c33b1a8"),
    ("ggml-cpu-cascadelake.dll", 1752064, "1ef47e5eb247322aa3af3c8ddf34599dec8a7099f467d41746734b02de40b07e"),
    ("llama-perplexity.exe", 10240, "14d951c1c1afe99a403a29e29aecda88949ca629bfb76db3f165507ccf752a31"),
    ("ggml-cpu-haswell.dll", 1555456, "a4449b5646e577bae43d027a617cc804f2bfd345b0165228a55b755a73f40d7c"),
    ("llama.dll", 4796928, "716ac063e4fe9c12988fb389f711af3f2095ab11da88ca12245d5e1459aa6b54"),
    ("llama-server.exe", 10240, "d284cfb6b771a6c07097bd85d58426ab4ebff22f102f69dc8b99d013a0cab873"),
    ("ggml-cpu-cooperlake.dll", 1761280, "457fa12c8a5c7144cee051b5e63b5c1826df071fdb03226f6f8eba96bb4bdf76"),
    ("llama-quantize.exe", 10240, "30ce468f3ffb46d582fb4c258709290849bd631203f583aba2d175231e35a94c"),
    ("ggml-cpu-cannonlake.dll", 1784320, "62949d320b51a0aaadfff0d76248b8ffbb19d968525b5ae5e9cf4ff97ac9474e"),
    ("llama-bench.exe", 9728, "e92a22c6312bb6b5e88e4b88579746c72a62ee704d8e5a5a5a8ab4816afe3a59"),
    ("llama.exe", 3544064, "8255b841a8fb09508e17925db15eb7e71f12c54fa57dd9f83d7546b3c6723771"),
    ("llama-cli-impl.dll", 3449856, "6d27e8ccc24058dd7de8e25016ea5e05e285afb4d6b11b95e372a634874eec16"),
    ("llama-server-impl.dll", 10617856, "56d8eee1c796c0160585b41659be5d0395bf1376c241c060b92eea7b4b33c85a"),
    ("llama-completion-impl.dll", 143360, "30e5e659dc798a2eff6cfa47abb2fa63a59eef74b620888407ca55d4aab53089"),
    ("llama-mtmd-debug.exe", 57856, "6a1167cc53302489eb1f3fee1e2ce07708c6f7752ba1da14c1f51351339855c0"),
)

RUNTIME_MANIFESTS: Mapping[str, StockRuntimeManifest] = {
    "cuda": StockRuntimeManifest(
        RUNTIME_MANIFEST_SCHEMA, "llama_cpp-cuda-b13584", "cuda", "gpu", "cuda:0", _CUDA_FILES,
        (
            StockRuntimeSource(
                "llama-b13584-bin-win-cuda-13.5-x64.zip", 239833341,
                "3517d60026fdd97df5e972770d32ac14096fe00934a475dadf09d3ad52d573cd",
                "https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-win-cuda-13.5-x64.zip",
                "https://github.com/ggml-org/llama.cpp/attestations/84819664",
            ),
            StockRuntimeSource(
                "cudart-llama-bin-win-cuda-13.5-x64.zip", 426314199,
                "c2bf4cc202bfbaaa7a0b75f5082457c3811326947bb216059b72839d844e9cba",
                "https://github.com/ggml-org/llama.cpp/releases/download/b13584/cudart-llama-bin-win-cuda-13.5-x64.zip",
                "https://github.com/ggml-org/llama.cpp/attestations/84819664",
            ),
        ),
        portable_target={"platform": "windows", "architecture": "x86_64", "backend": "cuda",
                         "vendor": "nvidia", "family": "blackwell", "driver_min_major": 580},
    ),
    "cpu": StockRuntimeManifest(
        RUNTIME_MANIFEST_SCHEMA, "llama_cpp-cpu-b13584", "cpu", "cpu", "cpu:amd64", _CPU_FILES,
        (
            StockRuntimeSource(
                "llama-b13584-bin-win-sycl-x64.zip", 179510799,
                "8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915",
                "https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-win-sycl-x64.zip",
                "https://github.com/ggml-org/llama.cpp/attestations/84819664",
            ),
        ),
        portable_target={"platform": "windows", "architecture": "x86_64", "backend": "cpu",
                         "vendor": "cpu", "family": "x86_64", "driver_min_major": None},
    ),
    "openvino-npu-b13871": StockRuntimeManifest(
        RUNTIME_MANIFEST_SCHEMA, "llama_cpp-openvino-npu-b13871", "openvino-npu", "npu", "OPENVINO2",
        _B13871_OPENVINO_FILES,
        (StockRuntimeSource(
            "llama-b13871-bin-win-openvino-2026.5.1-x64.zip", 110904320,
            "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6",
            "https://github.com/ggml-org/llama.cpp/releases/download/b13871/llama-b13871-bin-win-openvino-2026.5.1-x64.zip",
            "https://github.com/ggml-org/llama.cpp/attestations/89487441",
            source_revision="10bca5f4060f04e1841e6d40a8161a193834b123",
        ),),
        revision="10bca5f4060f04e1841e6d40a8161a193834b123",
        executable_sha256="d284cfb6b771a6c07097bd85d58426ab4ebff22f102f69dc8b99d013a0cab873",
        portable_target={"platform": "windows", "architecture": "x86_64", "backend": "openvino",
                         "vendor": "intel", "family": "npu", "device_architecture": "3720"},
    ),
    "openvino": StockRuntimeManifest(
        RUNTIME_MANIFEST_SCHEMA, "llama_cpp-openvino-2026.5.1", "openvino", "unified", "openvino:1", _ARC_FILES,
        (
            StockRuntimeSource(
                "llama-b13584-bin-win-openvino-2026.5.1-x64.zip", 110678462,
                "5d952b023b9f03030643062541679775d8dcc770d2e147106dc75f9590489ccb",
                "https://github.com/ggml-org/llama.cpp/releases/download/b13584/llama-b13584-bin-win-openvino-2026.5.1-x64.zip",
                "https://github.com/ggml-org/llama.cpp/attestations/84819664",
            ),
        ),
        portable_target={"platform": "windows", "architecture": "x86_64", "backend": "openvino",
                         "vendor": "intel", "family": "integrated", "driver_min_major": None},
    ),
}
RECIPE_BUILDERS: Mapping[str, RecipeBuilder] = {
    "vision": _build_vision_recipe,
    "nomic": _build_nomic_recipe,
    "qwen": _build_qwen_recipe,
    "gemma_openvino": _build_gemma_openvino_recipe,
    "gemma_openvino_npu": _build_gemma_openvino_npu_recipe,
    "gemma_cpu": _build_gemma_cpu_recipe,
}
RECIPE_MANIFESTS: Mapping[str, StockRecipeManifest] = {
    "qwen-vision-nvfp4-b13584-cuda": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "qwen-vision-nvfp4-b13584-cuda", QWEN_VISION, "cuda", "vision",
        "specialist_visual_tasks", "candidate_partial_quality_gap", "vision", {},
        "managed_red_cold_warm_and_5_visual_cases_partial_not_qualified", None, None),
    "nomic-cuda-batch64-t2": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "nomic-cuda-batch64-t2", NOMIC, "cuda", "embedding", "retrieval_256d",
        "preferred_native_reference", "nomic", {"cuda": True}, "historical_native_retrieval_102_queries_scope",
        "0d0726c4a491f7189319fb68227112bad203287dddc5f50adf1ffa1a219c1756", None),
    "nomic-notebook-cpu-batch8-t4": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "nomic-notebook-cpu-batch8-t4", NOMIC, "cpu", "embedding", "retrieval_256d",
        "preferred_native_reference", "nomic", {"cuda": False}, "native_frozen24_cpu_batch8_t4_reference",
        "9818cc4c5de144f07ed6452396db4b7b5b95ad6bfc17ef3a3f609b06e3bb1166", None),
    "qwen-cuda-short-q4-dflash2-n7": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "qwen-cuda-short-q4-dflash2-n7", QWEN, "cuda", "preprocessing", "file_card",
        "preferred_candidate_exclusive_owner_hold", "qwen", {"long": False},
        "native_broad44_structural_prior_gold_citation_diagnostic",
        "0549c318ae2463453459284870468282000bba3d767384087109e254f59d09ae", None,
        qualification_baseline_priority=10),
    "qwen-cuda-long-q4-dflash2-n7": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "qwen-cuda-long-q4-dflash2-n7", QWEN, "cuda", "preprocessing", "file_card",
        "preferred_candidate_exclusive_owner_hold", "qwen", {"long": True}, "native_long4_paired_screen",
        "77b5fcfaf085aeafaeb1f573b0b0c493a746640946be1e79c97833cccbbb44a7", None,
        qualification_baseline_priority=20),
    "gemma-notebook-arc-ov-4096": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "gemma-notebook-arc-ov-4096", GEMMA, "openvino", "preprocessing", "file_card",
        "preferred_candidate_managed_owner_hold", "gemma_openvino", {"long": False},
        "native_4096_short3_exact_long_strict_hold", "586e9ff23d993e4317247a6711b9bdace94b730073b3d2452d72b155fceeec18", _ARC_ARCHIVE),
    "gemma-notebook-arc-ov-16384": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "gemma-notebook-arc-ov-16384", GEMMA, "openvino", "preprocessing", "file_card",
        "preferred_candidate_managed_owner_hold", "gemma_openvino", {"long": True},
        "16384_not_native_qualified", "586e9ff23d993e4317247a6711b9bdace94b730073b3d2452d72b155fceeec18", _ARC_ARCHIVE),
    "gemma-notebook-npu-ov-4096": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "gemma-notebook-npu-ov-4096", GEMMA, "openvino-npu-b13871",
        "preprocessing", "file_card", "low_end_accepted_unqualified",
        "gemma_openvino_npu", {}, "native_three_case_low_end_acceptance_not_formal_quality", None,
        "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6",
    ),
    "gemma-cpu-short-4k": StockRecipeManifest(
        RECIPE_MANIFEST_SCHEMA, "gemma-cpu-short-4k", GEMMA, "cpu", "preprocessing", "file_card",
        "candidate_cpu_qualification_required", "gemma_cpu", {}, "cpu_runtime_candidate_no_native_receipt", None, None),
}


def _profile(profile_id: str) -> dict[str, Any]:
    """Compose one exact local recipe from independent model/runtime/recipe manifests."""
    recipe = RECIPE_MANIFESTS.get(profile_id)
    if recipe is None:
        raise BundleError("stock_pack_profile_unknown")
    model_manifest = MODEL_MANIFESTS[recipe.model_id]
    runtime_manifest = RUNTIME_MANIFESTS[recipe.runtime_id]
    artifacts = model_manifest.artifacts_factory()
    settings = RECIPE_BUILDERS[recipe.builder](model_manifest, recipe.options)
    runtime, files = runtime_manifest.compose()
    return {
        "profile_id": recipe.profile_id, "model": model_manifest.model_id, "role": recipe.role,
        "scope": recipe.scope, "artifacts": artifacts, "runtime": runtime,
        "runtime_files": files, "runtime_archive_sha256": recipe.runtime_archive_sha256,
        "route_settings": settings.route, "execution": settings.execution,
        "selection_state": recipe.selection_state,
        "historical_evidence_scope": recipe.historical_evidence_scope,
        "qualification_baseline_priority": recipe.qualification_baseline_priority,
        "historical_receipt_sha256": recipe.historical_receipt_sha256,
        "production_qualified": False, "activation_allowed": False,
        "other_backends": ({"arc-sycl": "experimental_not_same_space", "npu-openvino-direct-graph":
                            "experimental_not_same_space"} if model_manifest.model_id == NOMIC else {}),
    }


def compose_local_stock_pack(profile_id: str, *, hardware_fingerprint: str) -> tuple[bytes, str]:
    """Canonical reusable local manifest; hardware fingerprint must be explicit."""
    _check(_sha(hardware_fingerprint), "stock_pack_hardware_required")
    profile = _profile(profile_id)
    raw = _canonical({"schema": SCHEMA, "hardware_fingerprint": hardware_fingerprint,
                      "profile": profile, "external_distribution_allowed": False})
    return raw, hashlib.sha256(raw).hexdigest()


def _read_local(raw: bytes, *, expected_sha256: str, profile_id: str,
                hardware_fingerprint: str) -> dict[str, Any]:
    # Rebuild from immutable exact source. No permissive untrusted parser,
    # no external references, and no caller-provided hashes as truth.
    canonical, digest = compose_local_stock_pack(profile_id, hardware_fingerprint=hardware_fingerprint)
    _check(type(raw) is bytes and _sha(expected_sha256) and digest == expected_sha256 and raw == canonical,
           "stock_pack_manifest_mismatch")
    return _profile(profile_id)


@dataclass(frozen=True, slots=True)
class VerifiedLocalStockPack:
    manifest_sha256: str
    profile_id: str
    member_count: int
    runtime_file_count: int
    selected_bytes: int
    layout_state: str

    @property
    def execution_ready(self) -> bool:
        return False

    @property
    def promotion_allowed(self) -> bool:
        return False


def _inspect_local_stock_pack(
    raw: bytes, *, expected_sha256: str, profile_id: str, hardware_fingerprint: str,
    locations: Mapping[str, str], runtime_root: str,
) -> VerifiedLocalStockPack:
    """Verify exact existing local bytes; never copy, link, install or load.

    The caller keeps its serialized owner fence and must recheck actual
    loaded modules and physical admission before launch. A Qwen pair can
    verify split existing locations but needs one common owned model_dir
    before the current registered paired route can use it.
    """
    p = _read_local(raw, expected_sha256=expected_sha256, profile_id=profile_id,
                    hardware_fingerprint=hardware_fingerprint)
    _check(isinstance(locations, Mapping) and set(locations) == {m["sha256"] for m in p["artifacts"]},
           "stock_pack_locations_mismatch")
    observations = []
    directories = set()
    for row in p["artifacts"]:
        # Local-only source provenance can be absent, but content/name/size
        # are always exact. Existing verifier does not consult the publisher.
        member = BundleMember(**row)
        loc = locations[member.sha256]
        _check(type(loc) is str and 0 < len(loc) <= 32768 and "\x00" not in loc,
               "stock_pack_location_invalid")
        path = Path(loc)
        _check(path.is_absolute() and path.name == member.filename and str(path) == loc
               and path.resolve(strict=True) == path, "stock_pack_location_invalid")
        root = path.parent
        before = _observe(root, member)
        _verify_members(root, (member,), ("selected-stock-local-pack", member.sha256))
        _check(_observe(root, member) == before, "stock_pack_member_drift")
        directories.add(root)
        observations.append((root, member, before))
    _check(type(runtime_root) is str and 0 < len(runtime_root) <= 32768 and "\x00" not in runtime_root,
           "stock_pack_runtime_root_invalid")
    root = Path(runtime_root)
    _check(root.is_absolute() and str(root) == runtime_root, "stock_pack_runtime_root_invalid")
    runtime = tuple(BundleMember(name, sha, size, "runtime", "ggml-org/llama.cpp", RUNTIME_REVISION)
                    for name, size, sha in p["runtime_files"])
    before = tuple(_observe(root, member) for member in runtime)
    _verify_members(root, runtime, ("selected-stock-runtime", p["runtime"]["runtime_artifact_sha256"]))
    _check(tuple(_observe(root, item) for item in runtime) == before, "stock_pack_runtime_drift")
    for path, item, prior in observations:
        _check(_observe(path, item) == prior, "stock_pack_member_drift")
    layout = ("requires_common_owned_model_directory" if p["model"] == QWEN and len(directories) != 1
              else "verified_local_references_owner_required")
    return VerifiedLocalStockPack(expected_sha256, profile_id, len(observations), len(runtime),
                                  sum(m.size_bytes for _, m, _ in observations)
                                  + sum(m.size_bytes for m in runtime), layout)


def inspect_local_stock_pack(
    raw: bytes, *, expected_sha256: str, profile_id: str, hardware_fingerprint: str,
    locations: Mapping[str, str], runtime_root: str,
) -> VerifiedLocalStockPack:
    """Verify exact existing local bytes; typed absence or drift is a HOLD."""
    try:
        return _inspect_local_stock_pack(
            raw, expected_sha256=expected_sha256, profile_id=profile_id,
            hardware_fingerprint=hardware_fingerprint, locations=locations, runtime_root=runtime_root,
        )
    except BundleError:
        raise
    except (OSError, ValueError, RuntimeError):
        raise BundleError("stock_pack_files_unverified") from None


def compose_stock_release_candidate(
    profile_id: str, *, hardware_fingerprint: str, release: str,
    provenance: dict[str, Any], artifacts: list[dict[str, Any]],
    route: dict[str, Any], scope: dict[str, Any],
) -> tuple[bytes, str]:
    """Optional V2 composition only with explicit independently verified provenance.

    No historical receipt is rebound to a new host. The owner must supply
    genuine source provenance and proposed route/scope; this checks exact
    local asset identity and measured required settings, then calls the
    ordinary canonical V2 selection. It does not authenticate provenance,
    configure, provision, or activate the backend.
    """
    compose_local_stock_pack(profile_id, hardware_fingerprint=hardware_fingerprint)
    p = _profile(profile_id)
    _check(type(artifacts) is list and len(artifacts) == len(p["artifacts"]),
           "stock_pack_artifact_roster_mismatch")
    for actual, expected in zip(artifacts, p["artifacts"]):
        _check(type(actual) is dict and set(actual) == set(expected)
               and all(type(actual[k]) is type(v) and actual[k] == v
                       for k, v in expected.items() if v is not None),
               "stock_pack_artifact_roster_mismatch")
    _check(type(route) is dict and all(type(route.get(k)) is type(v) and route.get(k) == v
                                    for k, v in p["route_settings"].items()),
           "stock_pack_settings_mismatch")
    # Do not let unrelated runtime flags ride in a stock recipe.
    _check(set(route) <= set(p["route_settings"]) | {"model_dir", "url", "served_model"},
           "stock_pack_settings_mismatch")
    _check(type(scope) is dict and type(scope.get("max_context_tokens")) is int
           and scope["max_context_tokens"] == p["route_settings"]["context_length"],
           "stock_pack_scope_mismatch")
    if p["model"] == GEMMA and profile_id.endswith("16384"):
        _check(type(scope.get("max_input_tokens")) is int and scope["max_input_tokens"] <= 11264
               and scope.get("max_output_tokens") == 3072, "stock_pack_scope_mismatch")
    embed = None
    if p["role"] == "embedding":
        embed = {"input_protocol": nomic_input_protocol_id(256), "raw_dimensions": 768,
                 "dimensions": 256, "pooling": "mean", "normalization": "slice_l2", "truncate": False,
                 "execution_protocol": NOMIC_DIRECT_PROTOCOL if p["runtime"]["accelerator"] == "cuda" else None}
    target, *draft = artifacts
    value = {"schema": CANDIDATE_SCHEMA, "release": release, "provenance": provenance,
             "artifacts": artifacts, "presets": [{
                 "preset_id": profile_id, "role": p["role"], "model": p["model"],
                 "model_filename": target["filename"], "draft_filename": draft[0]["filename"] if draft else None,
                 "speculation": p["route_settings"]["spec_type"],
                 "hardware_fingerprint": hardware_fingerprint, "runtime": p["runtime"],
                 "route_settings_sha256": managed_route_settings_digest(route), "scope": scope,
                 "embedding": embed, "fallback_preset_id": None, "native_receipt": None,
             }]}
    raw = _canonical(value)
    digest = hashlib.sha256(raw).hexdigest()
    selection = select_release_candidate(raw, expected_sha256=digest, preset_id=profile_id,
                                         hardware_fingerprint=hardware_fingerprint)
    _check(not selection.runnable and not selection.promotion_allowed, "stock_pack_candidate_authority")
    return raw, digest
