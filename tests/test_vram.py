from __future__ import annotations

import pytest

from xenarch.models.estimate import ModelShape, estimate_vram


def test_weights_scale_with_quant():
    s = ModelShape(params_b=27, layers=64, kv_heads=4, head_dim=128, max_context=262144)
    q4 = estimate_vram(s, "q4_k_m", 32768)
    f16 = estimate_vram(s, "bf16", 32768)
    assert q4.weights_gb == pytest.approx(27 * 4.85 / 8, rel=1e-3)
    assert f16.weights_gb == pytest.approx(54, rel=1e-3)


def test_kv_cache_and_parallel():
    s = ModelShape(params_b=8, layers=32, kv_heads=8, head_dim=128)
    one = estimate_vram(s, "q8_0", 8192, parallel=1)
    four = estimate_vram(s, "q8_0", 8192, parallel=4)
    # 2 * 32 * 8 * 128 * 8192 * 2 bytes = 1.07 GB
    assert one.kv_cache_gb == pytest.approx(1.07, abs=0.01)
    assert four.kv_cache_gb == pytest.approx(4 * one.kv_cache_gb, abs=0.02)


def test_multi_gpu_fit():
    s = ModelShape(params_b=27, layers=64, kv_heads=4, head_dim=128)
    e = estimate_vram(s, "q6_k", 65536, num_gpus=2, gpu_ram_gb=24)
    assert e.per_gpu_gb == pytest.approx(e.total_gb / 2, rel=1e-3)
    assert e.fits is True
    big = estimate_vram(ModelShape(params_b=70), "bf16", 8192, num_gpus=1, gpu_ram_gb=24)
    assert big.fits is False and any("KV cache unknown" in n for n in big.notes)


def test_unknown_quant():
    with pytest.raises(ValueError):
        estimate_vram(ModelShape(params_b=1), "q9_magic", 1024)
