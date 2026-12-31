"""When NVIDIA takes the main model away (31 December 2026: "404 Not Found"), another one takes over at once, for planning and for talking.
The cloud is a stand-in; nothing leaves this PC."""

import asyncio
import json

import shared_path as base

import httpx

import relay

ok = base.ok
world = {"away": True, "asked": []}


def cloud(request: httpx.Request) -> httpx.Response:
    want = json.loads(request.content)
    world["asked"].append(want)
    if want["model"].endswith(relay.BIG) and world["away"]:
        return httpx.Response(404, stream=httpx.ByteStream(b"Not Found"))
    if want.get("stream"):
        return httpx.Response(200, stream=httpx.ByteStream('data: {"choices":[{"delta":{"content":"Good evening, sir."}}]}\n\n'.encode()), headers={"content-type": "text/event-stream"})
    return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"choices": [{"message": {"content": "", "tool_calls": [{"id": "1"}]}}]}).encode()), headers={"content-type": "application/json"})


async def main():
    relay.http = httpx.AsyncClient(transport=httpx.MockTransport(cloud), base_url="https://cloud")
    door = httpx.AsyncClient(transport=httpx.ASGITransport(relay.app), base_url="http://door")

    async def ask(**more):
        world["asked"].clear()
        return await door.post("/v1/chat/completions", json={"model": f"nvidia/{relay.BIG}", "messages": [{"role": "system", "content": "You are ARCON."}, {"role": "user", "content": "Hi"}], **more})

    tools = {"tools": [{"type": "function", "function": {"name": "note"}}], "tool_choice": "required"}
    came = await ask(**tools)
    ok("planning goes on, with the tools", came.status_code == 200 and world["asked"][-1]["model"] == relay.SPARE and world["asked"][-1]["tools"] == tools["tools"], came.text)
    came = await ask(**tools)
    ok("the next request does not try the missing one first", came.status_code == 200 and [w["model"] for w in world["asked"]] == [relay.SPARE])
    came = await ask(stream=True, **tools)
    ok("talking, too, and it keeps its tools", "Good evening" in came.text and world["asked"][0]["model"] == relay.SPARE and world["asked"][0].get("tools"), came.text)
    world["away"] = False
    relay.away["until"] = 0
    came = await ask(**tools)
    ok("after two minutes the main one is tried, and is back", [w["model"] for w in world["asked"]] == [f"nvidia/{relay.BIG}"] and came.status_code == 200)
    ok("a request for another model is left alone", relay.for_spare(json.dumps({"model": relay.STAND_IN}).encode()) is None)
    print(f"\n{base.good} right, {len(base.bad)} wrong", flush=True)
    raise SystemExit(bool(base.bad))


asyncio.run(main())
