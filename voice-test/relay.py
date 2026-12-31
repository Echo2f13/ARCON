"""Passes OpenClaw's requests on to NVIDIA over a connection that stays open.

OpenClaw closes a connection after 4 quiet seconds, so in a conversation nearly every reply had
to open a new one first, about 0.1 s. start.py runs this next to the brain. It holds no key:
each request brings its own.

The free service allows only so many requests in a minute for each model, and refuses the rest ("429 Too Many Requests").
Asking again and again only makes that longer. So a refused request is asked once more, and then a smaller model of NVIDIA's
answers, which has its own allowance. For planning the model at home is better, and hands.py asks it when this refuses. What can
wait (the header x-later) goes to the smaller model as soon as the minute gets busy, so that the rest is left for the talk.

A spoken answer never ends in a refusal: see spoken(). OpenClaw would turn to the model at home then, and the user's chat is too long
for that one. On 27 December 2026 it shortened the chat again and again, 80 seconds each time, and the PC's graphics card had no time
left to hear the user.
"""

import asyncio
import json
import os
import time
from collections import deque
from datetime import datetime

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response, StreamingResponse

import label

PASS_ON = ("authorization", "content-type", "accept")

app = FastAPI()
http = httpx.AsyncClient(
    base_url="https://integrate.api.nvidia.com",
    timeout=httpx.Timeout(60, connect=8),
    limits=httpx.Limits(keepalive_expiry=120),
)


@app.get("/health")
def health():
    return {"ok": True}


# Something that is no answer yet, so that OpenClaw goes on waiting.
NOTHING = b'data: {"id":"waiting","object":"chat.completion.chunk","created":0,"model":"","choices":[{"index":0,"delta":{},"finish_reason":null}]}\n\n'
patient = {"until": 0.0, "slow": 0.0}
BIG = os.environ.get("ARCON_CLOUD_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b").split("/")[-1]
SPARE = os.environ.get("ARCON_CLOUD_SPARE", "nvidia/nemotron-3-ultra-550b-a55b")  # does everything the big one does, while that is away
GONE = {404, 410, 500, 502, 504}  # it is not there at the moment; on 31 December 2026 it was "not found" from one hour to the next
AWAY = 120  # seconds until it is looked for again
away = {"until": 0.0}
AGAIN = 0.7  # seconds until the second attempt
BUSY = 16  # requests to the big model within a minute, after which things that can wait go to the smaller one
asked = deque(maxlen=200)  # when the big model was asked
STAND_IN = os.environ.get("ARCON_CLOUD_SECOND", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")  # reads and sorts, plain and honest
# The big model answers small talk with "Good to hear, sir." unless it has seen how a butler talks. The model at home gets this
# not: it tells the examples back.
TONE = """

What you sound like. These only show the tone; their words are used up, so never say one of them again. Find your own remark about exactly what was said:
- "I finally descaled the kettle." - "It had begun to sound like a small locomotive, sir."
- "I'm learning the accordion." - "The neighbours will be so pleased, sir."
- "The printer jammed again." - "Third time this week, sir. I'm beginning to think it's personal."
- "I bought a fourth umbrella." - "One for each time it won't rain, sir."
- "There's tea in my keyboard." - "Unplug it and turn it upside down, sir, quickly. The remarks can wait until it's dry."
"""
refused = {"until": 0.0}  # for tests: as if the big model refused everything


@app.post("/refuse")
def refuse(seconds: float):
    refused["until"] = time.monotonic() + seconds
    return {"ok": True}


def for_stand_in(content: bytes) -> bytes | None:
    """The same request for the smaller model, or None if that one would not do it well."""
    try:
        want = json.loads(content)
    except ValueError:
        return None
    if not str(want.get("model")).endswith(BIG) or not STAND_IN or want.get("tools") or want.get("stream"):
        return None
    return json.dumps(want | {"model": STAND_IN, "chat_template_kwargs": {"enable_thinking": False}}).encode()


def with_tone(content: bytes) -> bytes:
    """A spoken answer of ARCON's: with the examples after SOUL.md."""
    if b"You are ARCON" not in content or b'"stream":true' not in content.replace(b'": ', b'":'):
        return content
    try:
        want = json.loads(content)
        first = want["messages"][0]
        if first["role"] not in ("system", "developer") or not str(want["model"]).endswith(BIG):
            return content
        text = first["content"]
        first["content"] = text + TONE if isinstance(text, str) else [*text, {"type": "text", "text": TONE}]
        return json.dumps(want).encode()
    except (ValueError, KeyError, IndexError, TypeError):
        return content


TALK_ONLY = """

For this one answer you can only talk. Say one or two short sentences, the way a dry, kind butler speaks. Never say that you have done, opened, sent, saved or looked up something."""


def for_talking(content: bytes) -> bytes | None:
    """A spoken answer from the smaller model, without tools. None if the request is something else."""
    try:
        want = json.loads(content)
        if not str(want.get("model")).endswith(BIG) or not STAND_IN or not want.get("stream"):
            return None
        first = want["messages"][0]
        if first["role"] in ("system", "developer"):
            text = first["content"]
            first["content"] = text + TALK_ONLY if isinstance(text, str) else [*text, {"type": "text", "text": TALK_ONLY}]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    for name in ("tools", "tool_choice", "parallel_tool_calls"):
        want.pop(name, None)
    return json.dumps(want | {"model": STAND_IN, "chat_template_kwargs": {"enable_thinking": False}}).encode()


def in_a_minute() -> int:
    return sum(t > time.monotonic() - 60 for t in asked)


def for_spare(content: bytes) -> bytes | None:
    """The same request, whatever it is, for the model that takes over. None if it was not for the big one."""
    try:
        want = json.loads(content)
    except ValueError:
        return None
    if not SPARE or not str(want.get("model")).endswith(BIG):
        return None
    return json.dumps(want | {"model": SPARE, "chat_template_kwargs": {"enable_thinking": False}}).encode()


async def pass_on(path: str, content: bytes, headers: dict) -> httpx.Response:
    return await http.send(http.build_request("POST", f"/v1/{path}", content=content, headers=headers), stream=True)


async def send(path: str, content: bytes, headers: dict) -> httpx.Response:
    if BIG.encode() in content[:300] or BIG.encode() in content[-300:]:
        asked.append(time.monotonic())
        if time.monotonic() < refused["until"]:
            return httpx.Response(429, request=httpx.Request("POST", "http://test"), stream=httpx.ByteStream(b"refused, for a test"))
        spare = for_spare(content)
        if spare and time.monotonic() < away["until"]:
            return await pass_on(path, spare, headers)
        answer = await pass_on(path, content, headers)
        if not spare or answer.status_code not in GONE:
            return answer
        await answer.aclose()
        away["until"] = time.monotonic() + AWAY
        print(f"{datetime.now():%H:%M:%S} {answer.status_code}: the big model is away, so {SPARE.split('/')[-1]} takes over", flush=True)
        return await pass_on(path, spare, headers)
    return await pass_on(path, content, headers)


async def answered(path: str, content: bytes, headers: dict, later: bool) -> httpx.Response:
    """NVIDIA's answer. Planning (tools, not streamed) is asked again by hands.py itself, which has the model at home beside it."""
    other = for_stand_in(content)
    if other and later and in_a_minute() >= BUSY:
        return await send(path, other, headers)
    answer = await send(path, content, headers)
    if answer.status_code not in (429, 503) or not other and b'"stream":true' not in content.replace(b'": ', b'":'):
        return answer
    await answer.aclose()
    if not later or not other:
        await asyncio.sleep(AGAIN)
        answer = await send(path, content, headers)
        if answer.status_code not in (429, 503) or not other:
            return answer
        await answer.aclose()
    print(f"{datetime.now():%H:%M:%S} {answer.status_code}, so the smaller model answers ({in_a_minute()} requests in a minute)", flush=True)
    return await send(path, other, headers)


SLOW = 2.5  # seconds without a word, after which the smaller model is asked too
QUIET = 3.0  # seconds until OpenClaw has to hear something: it waits for 4
GIVE_UP = 12.0


class Refused(Exception):
    pass


async def begin(path: str, content: bytes, headers: dict):
    """An answer with its first piece: only then it has really begun."""
    answer = await send(path, content, headers)
    if answer.status_code != 200:
        await answer.aclose()
        raise Refused(answer.status_code)
    parts = answer.aiter_raw()
    try:
        return answer, await anext(parts), parts
    except BaseException as e:
        await answer.aclose()
        raise Refused("empty") if isinstance(e, StopAsyncIteration) else e


async def first_to_speak(path: str, content: bytes, other: bytes, headers: dict):
    """The big model up to three times, and the smaller one beside it once that was refused twice or takes too long."""
    start, running, tries, again_at, stood_in = time.monotonic(), {}, 1, 0.0, False
    running[asyncio.ensure_future(begin(path, content, headers))] = "big"
    try:
        while time.monotonic() - start < GIVE_UP:
            now = time.monotonic()
            if again_at and now >= again_at:
                again_at, tries = 0.0, tries + 1
                running[asyncio.ensure_future(begin(path, content, headers))] = "big"
            if not stood_in and (tries > 2 or now - start >= SLOW):
                stood_in = True
                running[asyncio.ensure_future(begin(path, other, headers))] = "smaller"
            if not running and not again_at:
                break
            times = [t for t in (again_at, 0 if stood_in else start + SLOW) if t]
            done, _ = await asyncio.wait(running, timeout=max(0.01, min(times) - now) if times else 1) if running else (await asyncio.sleep(max(0.01, again_at - now)), ())
            for task in done or ():
                which = running.pop(task)
                if not (trouble := task.exception()):
                    if which == "smaller":
                        print(f"{datetime.now():%H:%M:%S} the smaller model speaks, after {time.monotonic() - start:.2f}s", flush=True)
                    return task.result()
                if which == "big" and tries < 3 and isinstance(trouble, Refused):
                    again_at = time.monotonic() + 0.4
                elif isinstance(trouble, httpx.TransportError) and not running and not stood_in:
                    raise trouble  # no way to NVIDIA at all: the model at home has to do it
        raise Refused("nobody")
    finally:
        for task in running:
            if task.done() and not task.cancelled() and not task.exception():
                await task.result()[0].aclose()
            task.cancel()


async def spoken(path: str, content: bytes, other: bytes, headers: dict) -> Response:
    """One spoken answer, from whoever begins first."""
    start = time.monotonic()
    speaking = asyncio.ensure_future(first_to_speak(path, content, other, headers))
    await asyncio.wait([speaking], timeout=QUIET)
    if speaking.done() and speaking.exception():
        print(f"{datetime.now():%H:%M:%S} nobody answers: {speaking.exception()!r}", flush=True)
        return Response("Nobody answers", 502)  # OpenClaw then uses the local model

    async def body():
        answer = None
        try:
            while not (await asyncio.wait([speaking], timeout=1.2))[0]:
                yield NOTHING
            answer, first, parts = speaking.result()
            waited = time.monotonic() - start
            yield first
            async for piece in parts:
                yield piece
            print(f"{datetime.now():%H:%M:%S} 200 spoken after {waited:.2f}s, done at {time.monotonic() - start:.2f}s, {in_a_minute()} in a minute", flush=True)
        finally:
            speaking.cancel()
            if answer is not None:
                await answer.aclose()

    return StreamingResponse(body(), media_type="text/event-stream")


@app.post("/patient")
def be_patient(seconds: float, slow: float = 0):
    """tidy.py shortens the chat now, and nobody waits for that: give the cloud time. slow: for tests, as if the cloud took that long."""
    patient.update(until=time.monotonic() + seconds, slow=slow)
    return {"ok": True}


async def patiently(path: str, content: bytes, headers: dict):
    """The answer, with something to read in every silence. A cloud that fails is asked again until the time is over."""
    start, whole = time.monotonic(), True  # whole: not in the middle of a message
    while time.monotonic() < patient["until"]:
        sending = asyncio.ensure_future(send(path, content, headers))
        answer = None
        try:
            while not (await asyncio.wait([sending], timeout=1.5))[0] or time.monotonic() - start < patient["slow"]:
                yield NOTHING
                if sending.done():
                    await asyncio.sleep(1)
            answer = sending.result()
            if answer.status_code == 200:
                parts = answer.aiter_raw()
                while True:
                    part = asyncio.ensure_future(anext(parts, None))
                    while not (await asyncio.wait([part], timeout=1.5))[0]:
                        if whole:
                            yield NOTHING
                    if (piece := part.result()) is None:
                        print(f"{datetime.now():%H:%M:%S} 200 patiently, done at {time.monotonic() - start:.2f}s", flush=True)
                        return
                    whole = piece.endswith(b"\n\n")
                    yield piece
            print(f"{datetime.now():%H:%M:%S} {answer.status_code} patiently, asking again", flush=True)
        except httpx.HTTPError as e:
            print(f"{datetime.now():%H:%M:%S} failed: {e!r}", flush=True)
            if answer is not None and answer.status_code == 200:
                return  # half an answer: OpenClaw notices that itself
        finally:
            sending.cancel()
            if answer is not None:
                await answer.aclose()
        for _ in range(3):
            yield NOTHING
            await asyncio.sleep(1)


@app.post("/v1/{path:path}")
async def relay(path: str, request: Request):
    start = time.monotonic()
    headers = {k: v for k, v in request.headers.items() if k in PASS_ON}
    headers["accept-encoding"] = "identity"
    content = await request.body()
    try:  # nothing private goes through here, whoever sent it
        want, cut = label.through_the_door(json.loads(content))
        if cut:
            print(f"{datetime.now():%H:%M:%S} cut out {cut} private parts", flush=True)
            content = json.dumps(want).encode()
    except label.Refused as e:
        print(f"{datetime.now():%H:%M:%S} refused: {e} stays at home", flush=True)
        return Response("Private data does not go to the cloud", 403)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"{datetime.now():%H:%M:%S} refused: it could not be looked through ({type(e).__name__})", flush=True)
        return Response("This could not be looked through", 400)
    content = with_tone(content)
    if start < patient["until"] and b'"stream":true' in content.replace(b'": ', b'":'):
        return StreamingResponse(patiently(path, content, headers), media_type="text/event-stream")
    if "x-later" not in request.headers and (other := for_talking(content)):
        return await spoken(path, content, other, headers)
    try:
        answer = await answered(path, content, headers, "x-later" in request.headers)
    except httpx.HTTPError as e:
        print(f"{datetime.now():%H:%M:%S} failed: {e!r}", flush=True)
        return Response("Could not reach NVIDIA", 502)  # OpenClaw then uses the local model

    async def body():
        waited = longest = 0.0
        last = start
        try:
            async for chunk in answer.aiter_raw():
                now = time.monotonic()
                waited = waited or now - start
                longest, last = max(longest, now - last), now
                yield chunk
        finally:
            await answer.aclose()
            print(
                f"{datetime.now():%H:%M:%S} {answer.status_code} began after {waited:.2f}s, "
                f"longest silence {longest:.2f}s, done at {time.monotonic() - start:.2f}s, {in_a_minute()} in a minute",
                flush=True,
            )

    return StreamingResponse(
        body(), answer.status_code, media_type=answer.headers.get("content-type")
    )


if __name__ == "__main__":
    port = int(os.environ.get("ARCON_RELAY_PORT", "18990"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
