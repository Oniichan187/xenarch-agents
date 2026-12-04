"""VRAM estimation and backend compatibility.

Estimates are approximations and are labelled as such in the UI. They account for:
weights (by quantization), KV cache (layers x kv_heads x head_dim x context x parallel sequences),
backend runtime overhead, and tensor-parallel splitting across GPUs.
"""

from __future__ import annotations

from dataclasses import dataclass

# Effective bits per weight including quantization scales (approximate, llama.cpp / AWQ / GPTQ docs).
QUANT_BITS: dict[str, float] = {
    "fp32": 32, "bf16": 16, "fp16": 16, "fp8": 8, "int8": 8.0,
    "q8_0": 8.5, "q6_k": 6.56, "q5_k_m": 5.69, "q4_k_m": 4.85, "q4_0": 4.55, "iq4_xs": 4.25,
    "q3_k_m": 3.91, "q2_k": 3.0, "awq-4bit": 4.25, "gptq-4bit": 4.25, "gptq-8bit": 8.25,
}

FORMAT_BACKENDS: dict[str, list[str]] = {
    "gguf": ["llama.cpp", "ollama"],
    "safetensors": ["vllm", "sglang"],
    "awq": ["vllm", "sglang"],
    "gptq": ["vllm", "sglang"],
    "fp8": ["vllm", "sglang"],
}

KV_BYTES = {"fp16": 2.0, "bf16": 2.0, "fp8": 1.0, "q8_0": 1.0625, "q4_0": 0.5625}


@dataclass
class ModelShape:
    params_b: float
    layers: int | None = None
    kv_heads: int | None = None
    head_dim: int | None = None
    max_context: int | None = None


@dataclass
class VramEstimate:
    weights_gb: float
    kv_cache_gb: float
    overhead_gb: float
    total_gb: float
    per_gpu_gb: float
    fits: bool | None
    notes: list[str]


def estimate_vram(
    shape: ModelShape,
    quant: str,
    context: int,
    parallel: int = 1,
    kv_type: str = "fp16",
    num_gpus: int = 1,
    gpu_ram_gb: float | None = None,
    backend: str = "llama.cpp",
) -> VramEstimate:
    notes: list[str] = ["Estimate only; verify on real hardware."]
    bits = QUANT_BITS.get(quant.lower())
    if bits is None:
        raise ValueError(f"unknown quantization {quant}")
    weights = shape.params_b * bits / 8.0  # 1e9 params * bytes / 1e9
    if shape.layers and shape.kv_heads and shape.head_dim:
        kv = 2 * shape.layers * shape.kv_heads * shape.head_dim * context * parallel * KV_BYTES.get(kv_type, 2.0)
        kv_gb = kv / 1e9
    else:
        kv_gb = 0.0
        notes.append("KV cache unknown: model config (layers/kv_heads/head_dim) not available.")
    if shape.max_context and context > shape.max_context:
        notes.append(f"Requested context {context} exceeds model maximum {shape.max_context}.")
    # Runtime overhead: CUDA context + activations/compute buffers. vLLM reserves memory up front
    # (gpu_memory_utilization), so the usable fraction is lower.
    per_gpu_overhead = 0.8 if backend in ("llama.cpp", "ollama") else 1.5
    overhead = per_gpu_overhead * num_gpus + 0.04 * weights
    total = weights + kv_gb + overhead
    per_gpu = total / max(num_gpus, 1)
    if num_gpus > 1:
        notes.append("Assumes even tensor/layer split across GPUs; PCIe/NVLink bandwidth affects speed, not fit.")
    fits = None
    if gpu_ram_gb:
        usable = gpu_ram_gb * (0.90 if backend in ("vllm", "sglang") else 0.95)
        fits = per_gpu <= usable
    return VramEstimate(round(weights, 2), round(kv_gb, 2), round(overhead, 2), round(total, 2),
                        round(per_gpu, 2), fits, notes)
