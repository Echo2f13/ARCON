"""Teaches a small ready-made model ARCON's everyday commands, on this PC's graphics card. ARCON itself is not touched.

    .venv/Scripts/python.exe -X utf8 train.py          learn, then take the exam
    .venv/Scripts/python.exe -X utf8 train.py exam     only the exam
    .venv/Scripts/python.exe -X utf8 train.py try 20   a short try with 20 steps
"""
import json, os, random, sys, time
from pathlib import Path

os.environ["USE_HUB_KERNELS"] = "NO"  # nothing extra is fetched from the internet
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from guard import looked_over
from transformers import AutoModelForCausalLM, AutoTokenizer

HERE = Path(__file__).resolve().parent
BASE, OUT = "Qwen/Qwen3-0.6B", HERE / "model"
SURE = 0.80  # below this the big model decides
BATCH, ROUNDS, RATE = 16, 2, 2e-4


def rows(name): return [json.loads(l) for l in (HERE / name).read_text("utf-8").splitlines() if l.strip()]
def asked(said): return f"Said: {said}\nStep:"
def step(d): return " " + json.dumps(d, ensure_ascii=False, separators=(",", ":"))


def learn(most=0):
    free = torch.cuda.mem_get_info()[0] / 1e9
    if free < 5: sys.exit(f"Only {free:.1f} GB of graphics memory is free, 5 are needed. Stop ARCON on this PC and close games first.")
    torch.manual_seed(7); random.seed(7)
    tok = AutoTokenizer.from_pretrained(BASE); tok.pad_token = tok.pad_token or tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.bfloat16).cuda()
    model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "up_proj", "down_proj", "gate_proj"], task_type="CAUSAL_LM"))
    for p in model.parameters():
        if p.requires_grad: p.data = p.data.float()
    data = []
    for r in rows("learn.jsonl"):
        a, b = tok(asked(r["said"])).input_ids, tok(step(r["step"])).input_ids + [tok.eos_token_id]
        data.append((a + b, [-100] * len(a) + b))  # only the step is learned, not the sentence
    steps = most or ROUNDS * (len(data) // BATCH)
    best = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=RATE, weight_decay=0.01)
    pace = torch.optim.lr_scheduler.LambdaLR(best, lambda n: min((n + 1) / 50, max(0.05, 1 - n / steps)))
    model.train(); began, n = time.time(), 0
    while n < steps:
        random.shuffle(data)
        for i in range(0, len(data) - BATCH + 1, BATCH):
            part = data[i:i + BATCH]; long = max(len(x) for x, _ in part)
            ids = torch.tensor([x + [tok.pad_token_id] * (long - len(x)) for x, _ in part]).cuda()
            right = torch.tensor([y + [-100] * (long - len(y)) for _, y in part]).cuda()
            see = torch.tensor([[1] * len(x) + [0] * (long - len(x)) for x, _ in part]).cuda()
            with torch.autocast("cuda", torch.bfloat16): loss = model(input_ids=ids, attention_mask=see, labels=right).loss
            loss.backward(); torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0); best.step(); pace.step(); best.zero_grad(); n += 1
            if n % 50 == 0 or n == steps: print(f"step {n} of {steps}, error {loss.item():.4f}, {time.time() - began:.0f} s", flush=True)
            if n >= steps: break
    OUT.mkdir(exist_ok=True); model.save_pretrained(OUT / "learned"); tok.save_pretrained(OUT / "learned")


@torch.inference_mode()
def answer(model, tok, said):
    ids = tok(asked(said), return_tensors="pt").to("cuda")
    out = model.generate(**ids, max_new_tokens=70, do_sample=False, output_scores=True, return_dict_in_generate=True, pad_token_id=tok.pad_token_id)
    new = out.sequences[0][ids.input_ids.shape[1]:]
    sure = min(torch.softmax(s[0].float(), -1)[t].item() for s, t in zip(out.scores, new))
    try: return json.loads(tok.decode(new, skip_special_tokens=True)), sure
    except ValueError: return {"tool": "pass"}, 0.0


def exam():
    tok = AutoTokenizer.from_pretrained(OUT / "learned")
    model = PeftModel.from_pretrained(AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.bfloat16), OUT / "learned").merge_and_unload().cuda().eval()
    answer(model, tok, "warm up")
    for name in ("fresh.jsonl", "real.jsonl", "test.jsonl"):
        right = handed = wrong = caught = 0; times, bad = [], []
        for r in rows(name):
            t = time.perf_counter(); got, sure = answer(model, tok, r["said"]); times.append(time.perf_counter() - t)
            if sure < SURE: got = {"tool": "pass"}
            raw = got; got = looked_over(r["said"], got); caught += raw != r["step"] and got != raw
            if got == r["step"]: right += 1
            elif got["tool"] == "pass": handed += 1  # slower, but not a mistake
            else: wrong += 1; bad.append((r["said"], r["step"], got, round(sure, 2)))
        times.sort()
        print(f"{name}: {right} right, {handed} handed to the big model without need, {wrong} WRONG, of {len(times)}; {caught} mistakes caught by the check; half within {times[len(times) // 2]:.2f} s, slowest {times[-1]:.2f} s")
        for b in bad[:40]: print("   WRONG", *b, sep=" | ")


if __name__ == "__main__":
    what = sys.argv[1:] or ["all"]
    if what[0] != "exam": learn(int(what[1]) if what[0] == "try" else 0)
    exam()
