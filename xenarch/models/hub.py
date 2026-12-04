"""Hugging Face Hub metadata lookup (public API) to verify model ids, license, formats and shape."""

from __future__ import annotations

import re
from typing import Any

import httpx

from xenarch.models.estimate import ModelShape

HF = "https://huggingface.co"
_ID_RE = re.compile(r"^[\w.\-]+/[\w.\-]+$")


class HubError(RuntimeError):
    pass


async def model_info(repo_id: str, token: str | None = None,
                     transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    if not _ID_RE.match(repo_id):
        raise HubError("invalid repository id")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(timeout=20, headers=headers, transport=transport, follow_redirects=True) as c:
        r = await c.get(f"{HF}/api/models/{repo_id}", params={"blobs": "false"})
        if r.status_code == 404:
            raise HubError("model not found (or gated/private without token)")
        r.raise_for_status()
        info = r.json()
        cfg: dict[str, Any] = {}
        cr = await c.get(f"{HF}/{repo_id}/resolve/main/config.json")
        if cr.status_code == 200:
            try:
                cfg = cr.json()
            except ValueError:
                cfg = {}
    files = [s.get("rfilename", "") for s in info.get("siblings", [])]
    gguf = sorted(f for f in files if f.lower().endswith(".gguf"))
    tags = info.get("tags", [])
    card = info.get("cardData") or {}
    text_cfg = cfg.get("text_config", cfg)
    heads = text_cfg.get("num_attention_heads")
    hidden = text_cfg.get("hidden_size")
    head_dim = text_cfg.get("head_dim") or (hidden // heads if hidden and heads else None)
    params = None
    st = info.get("safetensors") or {}
    if st.get("total"):
        params = st["total"] / 1e9
    formats = []
    if gguf:
        formats.append("gguf")
    if any(f.endswith(".safetensors") for f in files):
        formats.append("safetensors")
    qcfg = (cfg.get("quantization_config") or {}).get("quant_method")
    if qcfg:
        formats.append(str(qcfg))
    template = (info.get("config") or {}).get("tokenizer_config", {}).get("chat_template") or ""
    return {
        "id": info.get("id", repo_id),
        "license": card.get("license") or next((t.split(":", 1)[1] for t in tags if t.startswith("license:")), None),
        "gated": info.get("gated", False),
        "pipeline_tag": info.get("pipeline_tag"),
        "tags": tags[:40],
        "formats": formats,
        "gguf_files": gguf[:60],
        "params_b": round(params, 2) if params else None,
        "shape": {
            "layers": text_cfg.get("num_hidden_layers"),
            "kv_heads": text_cfg.get("num_key_value_heads") or heads,
            "head_dim": head_dim,
            "max_context": text_cfg.get("max_position_embeddings"),
        },
        "tool_calling_hint": ("tools" in template) or any("tool" in t for t in tags),
        "custom_code": bool(cfg.get("auto_map")),
        "notes": ["custom modelling code present: requires trust_remote_code; Xenarch refuses it by default"]
        if cfg.get("auto_map") else [],
    }


def shape_from_info(info: dict[str, Any], params_b: float | None = None) -> ModelShape:
    s = info.get("shape", {})
    return ModelShape(params_b=params_b or info.get("params_b") or 0.0, layers=s.get("layers"),
                      kv_heads=s.get("kv_heads"), head_dim=s.get("head_dim"), max_context=s.get("max_context"))
