"""Writes the learned model as one small file (GGUF, 8 bits per number) that ARCON's local engine can read.  .venv/Scripts/python.exe shrink.py"""
import json, struct
from pathlib import Path
import numpy as np, torch
from safetensors import safe_open

HERE = Path(__file__).resolve().parent; SRC = HERE / "model" / "whole"
c = json.loads((SRC / "config.json").read_text("utf-8")); t = json.loads((SRC / "tokenizer.json").read_text("utf-8"))
theta = (c.get("rope_parameters") or {}).get("rope_theta") or c.get("rope_theta")
tokens = [f"[PAD{i}]" for i in range(c["vocab_size"])]; kinds = [5] * c["vocab_size"]  # unused
for w, i in t["model"]["vocab"].items(): tokens[i], kinds[i] = w, 1
for a in t["added_tokens"]: tokens[a["id"]], kinds[a["id"]] = a["content"], 3 if a["special"] else 4
merges = [m if isinstance(m, str) else " ".join(m) for m in t["model"]["merges"]]
end = next(a["id"] for a in t["added_tokens"] if a["content"] == json.loads((SRC / "tokenizer_config.json").read_text("utf-8"))["eos_token"])
text = lambda s: struct.pack("<Q", len(s.encode())) + s.encode()
def value(v):
    if isinstance(v, bool): return struct.pack("<I?", 7, v)
    if isinstance(v, int): return struct.pack("<II", 4, v)
    if isinstance(v, float): return struct.pack("<If", 6, v)
    if isinstance(v, str): return struct.pack("<I", 8) + text(v)
    if isinstance(v[0], int): return struct.pack("<IIQ", 9, 5, len(v)) + np.array(v, "<i4").tobytes()
    return struct.pack("<IIQ", 9, 8, len(v)) + b"".join(map(text, v))
Q = "qwen3."
meta = {"general.architecture": "qwen3", "general.name": "arcon-steps", "general.file_type": 7, "general.quantization_version": 2, Q + "block_count": c["num_hidden_layers"], Q + "context_length": 2048, Q + "embedding_length": c["hidden_size"], Q + "feed_forward_length": c["intermediate_size"], Q + "attention.head_count": c["num_attention_heads"], Q + "attention.head_count_kv": c["num_key_value_heads"], Q + "attention.key_length": c["head_dim"], Q + "attention.value_length": c["head_dim"], Q + "attention.layer_norm_rms_epsilon": float(c["rms_norm_eps"]), Q + "rope.freq_base": float(theta),
        "tokenizer.ggml.model": "gpt2", "tokenizer.ggml.pre": "qwen2", "tokenizer.ggml.tokens": tokens, "tokenizer.ggml.token_type": kinds, "tokenizer.ggml.merges": merges, "tokenizer.ggml.eos_token_id": end, "tokenizer.ggml.padding_token_id": end, "tokenizer.ggml.add_bos_token": False}
PART = {"input_layernorm": "attn_norm", "post_attention_layernorm": "ffn_norm", "self_attn.q_proj": "attn_q", "self_attn.k_proj": "attn_k", "self_attn.v_proj": "attn_v", "self_attn.o_proj": "attn_output", "self_attn.q_norm": "attn_q_norm", "self_attn.k_norm": "attn_k_norm", "mlp.gate_proj": "ffn_gate", "mlp.up_proj": "ffn_up", "mlp.down_proj": "ffn_down"}
def named(n):
    if n == "model.embed_tokens.weight": return "token_embd.weight"
    if n == "model.norm.weight": return "output_norm.weight"
    if n == "lm_head.weight": return "output.weight"
    _, _, layer, *rest = n.split("."); return f"blk.{layer}.{PART['.'.join(rest[:-1])]}.weight"
def eight(x):
    b = x.reshape(-1, 32); s = b[np.arange(len(b)), np.abs(b).argmax(1)]; s = np.abs(s) / 127
    q = np.rint(b * np.where(s, 1 / np.where(s, s, 1), 0)[:, None]).astype(np.int8)
    out = np.empty(len(b), np.dtype([("s", "<f2"), ("q", "i1", 32)])); out["s"], out["q"] = s, q; return out.tobytes()
head, body, at = [], [], 0
with safe_open(SRC / "model.safetensors", "pt") as f:
    for n in f.keys():
        if n == "lm_head.weight" and c["tie_word_embeddings"]: continue
        x = f.get_tensor(n).to(torch.float32).numpy(); small = x.ndim == 2
        data = eight(x) if small else x.astype("<f4").tobytes(); pad = -len(data) % 32
        head.append(text(named(n)) + struct.pack(f"<I{x.ndim}QIQ", x.ndim, *reversed(x.shape), 8 if small else 0, at)); body.append(data + b"\0" * pad); at += len(data) + pad
out = struct.pack("<4sIQQ", b"GGUF", 3, len(head), len(meta)) + b"".join(text(k) + value(v) for k, v in meta.items()) + b"".join(head)
(HERE / "model" / "arcon-steps.gguf").write_bytes(out + b"\0" * (-len(out) % 32) + b"".join(body)); print(len(head), "parts,", round((len(out) + at) / 1e6), "MB")
