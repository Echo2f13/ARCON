"""Record the name and the sound of the room for the tests. The recordings stay in tests/sounds on this PC.

    cd voice-test
    uv run python ../tests/record.py      # then open http://localhost:7899

On the phone, connected by USB: adb reverse tcp:7899 tcp:7899, then open the same address in its browser.
"""

import re
from pathlib import Path

from aiohttp import web

HERE = Path(__file__).resolve().parent
PORT = 7899
KINDS = {"name", "room"}


async def page(_):
    return web.FileResponse(HERE / "record.html")


async def keep(request: web.Request):
    if request.headers.get("Origin") not in (f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}"):
        raise web.HTTPForbidden()  # no other page may write here
    kind, name = request.match_info["kind"], request.match_info["name"]
    if kind not in KINDS or not re.fullmatch(r"[a-z0-9-]{1,80}", name):
        raise web.HTTPBadRequest()
    data = await request.read()
    if not data:
        raise web.HTTPBadRequest(text="empty")
    folder = HERE / "sounds" / kind
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"{name}.webm"
    if file.exists():
        raise web.HTTPConflict()
    file.write_bytes(data)
    return web.json_response({"kept": file.name, "bytes": len(data)})


def app() -> web.Application:
    a = web.Application(client_max_size=64 << 20)
    a.add_routes([web.get("/", page), web.post("/keep/{kind}/{name}", keep)])
    return a


if __name__ == "__main__":
    web.run_app(app(), host="127.0.0.1", port=PORT)
