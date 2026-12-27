"""The silent trial of ARCON's own small command model (see ../training).

After the big model has read a request, the small one reads it too. Nothing it says is ever done: both answers are only written
to brain/state/trial.jsonl, at home. `python trial.py` shows how they compare. An empty file "trial-off" next to this one stops it.
"""

import asyncio
import json
import math
import re
import time
from datetime import datetime
from pathlib import Path

import httpx
from loguru import logger

import lookup

HERE = Path(__file__).resolve().parent
KEPT = HERE / "brain" / "state" / "trial.jsonl"
MODEL, SURE, MOST = "arcon-steps", 0.8, 5_000_000
FORMS: dict[str, dict] = {}  # ARCON's commands and what each may contain, from hands.py
_running: set[asyncio.Task] = set()

PASS = {"tool": "pass"}
VERB = r"(?:open|close|play|pause|resume|stop|turn|switch|set|put|start|launch|quit|mute|unmute|skip|queue|add|lock|take|make|call|text|send|tell|find|ring|remind|read|search|go to|enable|disable|show|increase|decrease|lower|raise)"
TWO = re.compile(rf"\b(?:and|then|also)\b,?\s+(?:then |also |please |can you )*{VERB}\b", re.I)
NEEDS = {("music", "volume"): "level", ("pc", "brightness"): "level", ("apps", "open"): "names", ("apps", "close"): "names", ("spotify", "queue"): "title", ("settings", "switch"): "name", ("lists", "add"): "items", ("lists", "done"): "items"}

OPENING = re.compile(r"^(?:(?:hey|okay|ok|oh|um|so|now|please|arcon)\b[\s,]*)+", re.I)
ASKS = re.compile(r"(?:is|are|do i have|did i|check (?:if|whether)|tell me (?:if|whether))\b", re.I)
SILENT_OFF = re.compile(r"\bsilent(?: mode)? off\b|\b(?:turn|switch|take)\b.*\boff silent\b|\b(?:turn|switch) off (?:the )?silent\b|\bdisable silent\b", re.I)
NEXT_UP = re.compile(r"play (?!the\b|a\b|my\b|some\b|next\b|it\b|this\b|that\b)(?P<title>.+?) next\W*$", re.I)
VOLUME_2 = re.compile(r"\bvolume (?:at )?2(?P<level>\d0)\W*$", re.I)  # "volume to 20" is often written as "volume 220" or "volume 200"
BED = re.compile(r"\bI(?:'m| am) (?:going to|gonna|about to) (?:go to )?(?:sleep|bed)\b", re.I)
SAID_BY_OTHERS = re.compile(r"(?:he|she|they|somebody|someone) (?:said|says|told)\b", re.I)


def by_rule(said: str, step: dict) -> dict:
    """What the model was seen to get wrong in the exams of 27 December 2026, and what is plain from the words."""
    plain, do = OPENING.sub("", said).strip(), (step.get("tool"), step.get("do"))
    if SAID_BY_OTHERS.match(plain) or do == ("arcon", "sleep") and BED.search(plain):
        return PASS
    if ASKS.match(plain) and step.get("switch") in ("on", "off"):
        return step | {"switch": "ask"}  # a question never switches anything
    if do == ("phone", "silent") and SILENT_OFF.search(plain):
        return {"tool": "phone", "do": "sound_on"}
    if step.get("tool") in ("music", "spotify") and (m := NEXT_UP.search(plain)) and len(m["title"].split()) <= 6:
        return PASS if re.search(r"\bby\b", m["title"]) else {"tool": "spotify", "do": "queue", "title": m["title"]}
    if do == ("music", "volume") and (m := VOLUME_2.search(plain)):
        return step | {"level": int(m["level"]) or 20}
    return step


def looked_over(said: str, step: dict) -> dict:
    step = by_rule(said, step)
    tool = step.get("tool")
    if tool == "pass" or tool not in FORMS or TWO.search(said):
        return PASS
    for key, value in step.items():
        if key != "tool" and (key not in FORMS[tool] or FORMS[tool][key] and value not in FORMS[tool][key]):
            return PASS
    need = NEEDS.get((tool, step.get("do")))
    if need and step.get(need) in (None, "", []) or not 0 <= step.get("level", 0) <= 100:
        return PASS
    plain = re.sub(r"\W+", " ", said).lower()
    for word in [*step.get("names", []), step.get("title", ""), step.get("artist", "")]:
        if re.sub(r"\W+", " ", word).strip().lower() not in plain:  # a name nobody said
            return PASS
    if "names" in step:
        step = step | {"names": [re.sub(r"\s+app$", "", n, flags=re.I) for n in step["names"]]}
    return step


async def ask(said: str) -> tuple[dict, float, float]:
    """(the step, how sure, seconds). On the processor, so that it takes nothing from ARCON's own model on the graphics card."""
    began = time.monotonic()
    async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=1)) as web:
        reply = await web.post(f"{lookup.OLLAMA}/api/generate", json={"model": MODEL, "raw": True, "stream": False, "logprobs": True, "keep_alive": "30m",
                               "options": {"temperature": 0, "num_predict": 70, "num_ctx": 512, "num_gpu": 0, "num_thread": 4}, "prompt": f"Said: {said}\nStep:"})
    reply.raise_for_status()
    answer = reply.json()
    sure = math.exp(min((p["logprob"] for p in answer.get("logprobs") or []), default=-9))
    try:
        step = json.loads(answer["response"])
    except ValueError:
        step, sure = PASS, 0.0
    return looked_over(said, step if sure >= SURE and isinstance(step, dict) else PASS), sure, time.monotonic() - began


async def _compare(said: str, did: list[dict], took: float):
    try:
        step, sure, seconds = await ask(said)
        if KEPT.exists() and KEPT.stat().st_size > MOST:
            return
        with KEPT.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"at": f"{datetime.now():%Y-%m-%d %H:%M:%S}", "said": said, "arcon": did, "took": round(took, 2), "small": step, "sure": round(sure, 2), "small_took": round(seconds, 2)}, ensure_ascii=False) + "\n")
    except Exception as e:  # the PC is off, or the model is not there: ARCON must not notice
        logger.debug(f"The trial has no answer: {type(e).__name__}")


def listen_along(said: str, steps: list, took: float):
    """Called when ARCON has its steps. Returns at once, and never fails."""
    try:
        if (HERE / "trial-off").exists() or len(said) > 300 or lookup.busy():
            return
        if not FORMS:
            import hands
            FORMS.update({t["function"]["name"]: {k: f.get("enum") for k, f in t["function"]["parameters"]["properties"].items()} for t in hands.tools()})
        did = [{"tool": s.tool} | {k: v for k, v in s.want.items() if k != "wish"} for s in steps]
        task = asyncio.get_running_loop().create_task(_compare(said, json.loads(json.dumps(did, default=str)), took))
        _running.add(task)
        task.add_done_callback(_running.discard)
    except Exception as e:
        logger.debug(f"The trial did not start: {e!r}")


def verdict(row: dict) -> str:
    """same: both would do the same. handed: the small one leaves it to the big one. differs: to be looked at."""
    small, arcon = row["small"], row["arcon"]
    if small == PASS:
        return "handed"
    if len(arcon) != 1 or arcon[0]["tool"] != small["tool"] or arcon[0].get("do") != small.get("do"):
        return "differs"
    low = lambda v: re.sub(r"[^\w]+", " ", json.dumps(v, ensure_ascii=False)).strip().lower()
    return "same" if all(low(arcon[0].get(k)) == low(v) for k, v in small.items() if k != "kind") else "differs"


def report():
    rows = [json.loads(line) for line in KEPT.read_text("utf-8").splitlines()] if KEPT.exists() else []
    if not rows:
        return print("Nothing was compared yet.")
    found = [verdict(r) for r in rows]
    print(f"{len(rows)} requests: {found.count('same')} the same, {found.count('handed')} left to the big model, {found.count('differs')} different")
    for name in ("took", "small_took"):
        times = sorted(r[name] for r in rows)
        print(f"  {'ARCON now' if name == 'took' else 'small model'}: half within {times[len(times) // 2]} s, slowest {times[-1]} s")
    for r, v in zip(rows, found):
        if v == "differs":
            print(f"  {r['at']}  {r['said']}\n      ARCON: {json.dumps(r['arcon'], ensure_ascii=False)}\n      small: {json.dumps(r['small'], ensure_ascii=False)} ({r['sure']})")


if __name__ == "__main__":
    report()
