"""The exams for the shrunk model in the local engine.  python -X utf8 small_exam.py [address] [exam ...]"""
import json, math, sys, time, urllib.request
from guard import PASS, looked_over
URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:11600"
def ask(said):
    body = {"model": "arcon-steps", "raw": True, "stream": False, "logprobs": True, "keep_alive": "30m", "options": {"temperature": 0, "num_predict": 70, "num_ctx": 512}, "prompt": f"Said: {said}\nStep:"}
    t = time.perf_counter(); d = json.load(urllib.request.urlopen(urllib.request.Request(URL + "/api/generate", json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=60)); took = time.perf_counter() - t
    try: return json.loads(d["response"]), math.exp(min((p["logprob"] for p in d["logprobs"]), default=-9)), took, d
    except ValueError: return PASS, 0.0, took, d
first = ask("warm up")[3]; print("first:", {k: round(v / 1e9, 2) for k, v in first.items() if k.endswith("duration")})
for name in sys.argv[2:] or ["fresh", "real", "test"]:
    right = handed = 0; bad, times, parts = [], [], []
    for l in open(name + ".jsonl", encoding="utf-8"):
        r = json.loads(l); got, sure, took, d = ask(r["said"]); times.append(took); parts.append({k: round(v / 1e9, 3) for k, v in d.items() if k.endswith("duration")})
        got = looked_over(r["said"], got if sure >= 0.8 else PASS)
        if got == r["step"]: right += 1
        elif got == PASS: handed += 1
        else: bad.append((r["said"], got, round(sure, 2)))
    times.sort(); print(f"{name}: {right} right, {handed} handed over, {len(bad)} WRONG of {len(times)}; half within {times[len(times)//2]:.3f} s, 95% within {times[int(len(times)*.95)]:.3f}, slowest {times[-1]:.2f}")
    print("   one answer:", parts[len(parts)//2]); [print("   WRONG", *b, sep=" | ") for b in bad[:14]]
