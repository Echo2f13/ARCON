"""Plain commands read without the cloud (voice-test/fixed.py), and the limit for every decision. Nothing is asked and nothing is done."""

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

import shared_path as base

import apps
import fixed
import hands

ok = base.ok
HERE = Path(__file__).resolve().parent
for name in ("Google Chrome", "Spotify", "WhatsApp", "Notepad", "Discord", "Visual Studio Code", "Obsidian", "Microsoft Edge", "VALORANT", "Steam", "OBS Studio", "Calculator", "Telegram Desktop", "Settings"):
    apps._apps[apps.words(name)] = apps.App(name, name)
NOW = datetime(2026, 12, 31, 14)
READ = {
    "pc": {
        "Open Spotify.": ("apps", {"do": "open", "names": ["Spotify"]}), "Okay ARCON, close Chrome please": ("apps", {"do": "close", "names": ["Google Chrome"]}), "Scroll down": ("window", {"do": "page_down"}),
        "Close this tab": ("window", {"do": "close_tab"}), "Start the stopwatch": ("handy", {"do": "stopwatch_start"}), "What song is this?": ("music", {"do": "what"}),
        "Add milk to my shopping list": ("lists", {"do": "add", "items": ["milk"], "list": "shopping"}), "Clear my shopping list": ("lists", {"do": "clear", "list": "shopping"}),
        "Wake me up at 7 tomorrow": ("remind", {"do": "add", "kind": "alarm", "time": "07:00", "date": "2027-01-01", "what": "wake up"}), "Turn on dark mode": ("settings", {"do": "dark"}), "Do I have any notifications?": ("notifications", {"do": "read"}),
        "Wake me at half past six": None, "Open it": None, "Open my resume": None, "Open Spotify and play Coldplay": None, "Open WhatsApp and Notepad": None, "Don't open Spotify": None, "Close all windows": None,
        "Add milk and eggs to my shopping list": None, "Add it to my shopping list": None, "Should I open Discord?": None, "Open the settings": None, "Go back": None, "When I scroll down the page jumps": None, "Turn on dark mode at eight": None,
        "Take everything off my shopping list": None, "Wake me up at 7": None, "What song is this from the movie Up?": None, "Zoom in on the picture": None, "Open Spotify on my phone": None, "Close the door": None, "Flip a coin and tell me a joke": None,
    },
    "phone": {"Go back": ("phone", {"do": "back"}), "Take a selfie": ("phone", {"do": "selfie"}), "Scroll down": None, "Open Spotify": None, "Close this tab": None, "I can't find my phone": ("phone", {"do": "find"})},
}
for device, those in READ.items():
    wrong = [(said, fixed.read(said, device, NOW)) for said, wanted in those.items() if fixed.read(said, device, NOW) != wanted]
    ok(f"{len(those)} commands and near misses on the {device}", not wrong, wrong)

seen, by_code, wrong = 0, 0, []
for line in (HERE / "requests.txt").read_text("utf-8").splitlines():
    if line.strip() and not line.startswith("#"):
        device, said, wanted = (p.strip() for p in line.split("|"))
        seen += 1
        if got := fixed.read(said, device, NOW):
            by_code += 1
            if not any(way.split()[0] == got[0] and (len(way.split()) < 2 or "=" in way.split()[1] or way.split()[1] == got[1].get("do")) for way in wanted.split("/")):
                wrong.append((said, wanted, got))
for name in ("test.jsonl", "real.jsonl", "fresh.jsonl"):  # the exams of ARCON's own small model, where they are there
    file = HERE.parent / "training" / name
    for line in file.read_text("utf-8").splitlines() if file.exists() else ():
        one = json.loads(line)
        said, step = one.get("said") or one.get("text") or "", one.get("step") or one.get("want") or {}
        seen += 1
        if said and (got := fixed.read(said, one.get("device", "pc"), NOW)):
            by_code += 1
            step = json.loads(step) if isinstance(step, str) else step
            if step.get("tool") != "pass" and (step.get("tool"), step.get("do")) != (got[0], got[1].get("do")):
                wrong.append((said, step, got))
ok(f"no wrong action in {seen} requests, {by_code} of them read here", seen > 200 and not wrong, wrong)
began = time.perf_counter()
for _ in range(200):
    fixed.read("Tell me something nice about the sea", "pc", NOW)
ok(f"looking takes {(time.perf_counter() - began) / 200 * 1000:.2f} ms", time.perf_counter() - began < 2)

# -- the limit --------------------------------------------------------------------------------------------------------
asked: list[str] = []
STEP = {"tool_calls": [{"function": {"name": "talk", "arguments": "{}"}}]}


def cloud(seconds: float, second: float = 0.2):
    async def ask(messages, those, patience, tokens=700, must=True, model=""):
        asked.append("second" if model else "cloud")
        await asyncio.wait_for(asyncio.sleep(second if model else seconds), patience)
        return STEP | {"by": "second" if model else "cloud"}

    return ask


def home(seconds: float | None):
    async def ask_here(messages, those):
        asked.append("home")
        if seconds is None:
            raise ConnectionError
        await asyncio.sleep(seconds)
        return STEP | {"by": "home"}

    return ask_here


async def one(name, cloud_takes, home_takes, by, at_most, second=0.2):
    asked.clear()
    hands.ask, hands.ask_here = cloud(cloud_takes, second), home(home_takes)
    began = time.monotonic()
    try:
        got = (await hands._either([], [], hands.PATIENCE))["by"]
    except TimeoutError:
        got = "nobody"
    took = time.monotonic() - began
    ok(f"{name}: {got} after {took:.1f} s", got == by and took < at_most, (asked, took))


async def main():
    for name, *rest in (("the cloud as usual", 0.3, 0.3, "cloud", 0.6), ("the cloud a little late: the second one is as good", 3.2, 0.5, "second", 2.9)):
        hands.slow.until = 0
        await one(name, *rest)
    await one("both in the cloud stall", 60, 0.5, "home", 4.8, second=60)
    ok("that is remembered", hands.slow.now())
    await one("so the next one waits less", 60, 0.5, "home", 3.3, second=60)
    await one("only the first stalls", 60, 0.5, "second", 1.3)
    await one("nobody answers: it ends in time", 60, 60, "nobody", 6, second=60)
    await one("the cloud is back", 0.3, 0.3, "cloud", 0.6)
    ok("and that is noticed", not hands.slow.now())
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


asyncio.run(main())
