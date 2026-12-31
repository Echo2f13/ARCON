"""Are the requests in requests.txt turned into the right steps? They are only read, nothing is done."""

import asyncio
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
VOICE = HERE.parent / "voice-test"
sys.path.insert(0, str(VOICE))
PORT = 18995  # an own connection to the cloud model, so a running ARCON is not disturbed
EVERY = 2.5  # seconds between two questions: the free service allows about 40 in a minute

from dotenv import load_dotenv  # noqa: E402

load_dotenv(VOICE / ".env")
os.environ["ARCON_CLOUD_URL"] = f"http://127.0.0.1:{PORT}/v1"
os.environ.setdefault("ARCON_CLOUD_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")
os.environ["ARCON_GATEWAY_URL"], os.environ["ARCON_GATEWAY_TOKEN"] = "http://127.0.0.1:9", "test"  # nobody is there

import httpx  # noqa: E402
from loguru import logger  # noqa: E402

import hands  # noqa: E402
import server  # noqa: E402
import tasks  # noqa: E402
import trial  # noqa: E402

logger.remove()  # server.py has set up its own


async def _nobody(*a, **k):
    raise RuntimeError("only the cloud model is asked in this test")


hands.ask_here = _nobody
trial.listen_along = lambda *a, **k: None  # the test must not count as something the user said


def requests() -> list[tuple[str, str, str]]:
    lines = (HERE / "requests.txt").read_text("utf-8").splitlines()
    return [tuple(p.strip() for p in line.split("|")) for line in lines if line.strip() and not line.startswith("#")]


ME = SimpleNamespace(_skills=list(server.abilities()))


def by_heart(said: str) -> tuple[str, str, dict] | None:
    """(ability, what it does, the rest) if ARCON's own code knows this request, as in a talk. Only read, not done."""
    if not server.OpenClawBrain._by_heart(ME, [("user", said)]):
        return None
    for skill in ME._skills:
        if skill.knows(said):
            want = dict(skill.plain(said) or {})
            name = want.pop("ability", "Music") if type(skill).__name__ == "Phone" else type(skill).__name__
            return name, want.pop("do", ""), want
    return "Reminders", "add", {"kind": "timer"}


def fits_heart(got: tuple[str, str, dict], wanted: str) -> bool:
    name, did, rest = got
    for way in wanted.split("/"):
        tool, *more = way.split()
        if tool == "remind" and name == "Reminders":
            return "kind=timer" in more
        do = {("later", "plan"): "later"}.get((tool, more[0] if more else ""), more[0] if more else "")
        values = dict(m.split("=") for m in more if "=" in m)
        if name in (hands.ABILITY.get(tool), {"calendar": "Day"}.get(tool)) and (not do or do == did) and all(str(rest.get(k)) == v for k, v in values.items()):
            return True
    return False


def fits(steps: list, wanted: str) -> bool:
    """wanted: "music volume level=30 / music louder". "apps open, apps open" are two steps. One step too many is wrong."""
    return any(len(way.split(",")) == len(steps) and all(map(is_step, steps, way.split(","))) for way in wanted.split("/"))


def is_step(step, wanted: str) -> bool:
    tool, *more = wanted.split()
    do = [m for m in more if "=" not in m]
    values = dict(m.split("=") for m in more if "=" in m)
    return step.tool == tool and (not do or step.want.get("do") == do[0]) and all(str(step.want.get(k)) == v for k, v in values.items())


async def one(device: str, said: str, wanted: str) -> dict:
    began = time.perf_counter()
    if heart := by_heart(said):
        return {"said": said, "device": device, "wanted": wanted, "got": f"{heart[0]} {heart[1]} {heart[2]}", "right": fits_heart(heart, wanted), "by": "heart", "seconds": round(time.perf_counter() - began, 3)}
    try:
        now = hands.about_now([], [], "", "", datetime(2026, 12, 27, 14), device=device)
        steps = hands.mended(await hands.plan([("user", said)], now, tasks.MORE), said)
        got, right = "; ".join(map(str, steps)), fits(steps, wanted)
        hands.play.clear()  # "Quiz me" starts a quiz, and the next request must not be taken for its answer
    except Exception as e:
        got, right = f"NO ANSWER {type(e).__name__}", False
    return {"said": said, "device": device, "wanted": wanted, "got": got, "right": right, "by": "cloud", "seconds": round(time.perf_counter() - began, 2)}


async def awake() -> bool:
    """Whether the free cloud model answers at its usual pace. In a bad hour the test would measure only that."""
    good = 0
    for _ in range(12):
        answer = await one("pc", "Tell me something nice about the sea", "talk")
        good = good + 1 if answer["seconds"] < 4 and not answer["got"].startswith("NO ANSWER") else 0
        if good == 2:
            return True
        await asyncio.sleep(2 if good else 8)
    return False


async def main() -> dict:
    relay = subprocess.Popen(
        [sys.executable, str(VOICE / "relay.py")], cwd=VOICE, env=os.environ | {"ARCON_RELAY_PORT": str(PORT)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        async with httpx.AsyncClient() as web:
            for _ in range(60):
                try:
                    if (await web.get(f"http://127.0.0.1:{PORT}/health")).is_success:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.5)
        if not await awake():
            sys.exit("The cloud model is too slow just now. Nothing was measured, try again later.")
        running = []
        for request in requests():
            running.append(asyncio.create_task(one(*request)))
            await asyncio.sleep(0 if by_heart(request[1]) else EVERY)
        answers = await asyncio.gather(*running)
    finally:
        relay.terminate()
    cloud = [a for a in answers if a["by"] == "cloud"]
    if (refused := sum(a["got"].startswith("NO ANSWER") for a in cloud)) > len(cloud) / 5:
        sys.exit(f"The cloud model gave no answer to {refused} of {len(cloud)}, most likely because of its limit in a minute. Nothing was measured, try again later.")
    took = sorted(a["seconds"] for a in cloud)
    return {
        "right": sum(a["right"] for a in answers), "of": len(answers), "no answer": sum(a["got"].startswith("NO ANSWER") for a in answers),
        "by heart": len(answers) - len(cloud), "by heart right": sum(a["right"] for a in answers if a["by"] == "heart"),
        "middle": took[len(took) // 2], "slowest tenth from": took[int(len(took) * 0.9)], "slowest": took[-1],
        "wrong": [a for a in answers if not a["right"]], "all": answers,
    }  # fmt: skip


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), ensure_ascii=False))
