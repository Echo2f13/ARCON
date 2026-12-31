"""The real hand-over between the server's ARCON and the PC's: two programs on this PC, with folders of their own and no real data."""

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

WHO = os.environ.get("ARCON_PLAYS", "pc")
if WHO == "pc":
    ROOM = tempfile.mkdtemp(prefix="arcon-hand-")
    os.environ.update(ARCON_TEST_ROOM=ROOM, ARCON_HAND_ROOM=ROOM)
FOLDER = Path(os.environ["ARCON_HAND_ROOM"]) / WHO
FOLDER.mkdir(parents=True, exist_ok=True)
os.environ.update(ARCON_BOOKS=str(FOLDER), ARCON_VOICE_FILE=str(FOLDER / "voice.json"), ARCON_BUTLER=str(FOLDER / "butler.json"), ARCON_BOOK=str(FOLDER / "jobs.db"), ARCON_LABELS=str(FOLDER))
import shared_path as base  # noqa: E402

import butler  # noqa: E402
import catchup  # noqa: E402
import rough  # noqa: E402
import share  # noqa: E402
import standin  # noqa: E402
import tasks  # noqa: E402
import voiceprint  # noqa: E402

PORT, ok = 18996, base.ok
share.SERVER = f"http://127.0.0.1:{PORT}"
share.token = lambda: "only-for-this-test"
for name, file in (("COPY", "from-server.json"), ("DUTY", "standing-in.json"), ("FOR_SERVER", "calls-for-server"), ("TAKEN", "handed-back.json"), ("MEMORY", "MEMORY.md"), ("CALLS", "calls")):
    setattr(standin, name, FOLDER / file)
standin.STATE = tasks.STATE = FOLDER
tasks.STATE = FOLDER / "tasks.json"
rough.STATE = FOLDER / "rough.json"
rough.book.entries, rough.book.values = [], {}
catchup.BOOKS["rough"].reload = rough.book.read
tasks.make_crew = lambda: None
tasks.desk.works = []


class Reminders:
    """The scheduler, played by a list."""

    def __init__(self):
        self.jobs, self.settled, self.elsewhere, self._said_run, self.page = [], asyncio.Event(), set(), {}, type("P", (), {"changed": lambda self: None})()

    async def _jobs(self):
        return list(self.jobs)

    waiting = _jobs

    async def put(self, name, shown, schedule):
        self.jobs.append({"id": f"{WHO}{len(self.jobs)}-{name}", "name": name, "displayName": shown, "schedule": schedule})
        return self.jobs[-1]["id"]

    async def _remove(self, job):
        self.jobs = [j for j in self.jobs if j["id"] != job["id"]]


AT = {"kind": "at", "at": "2031-01-01T09:00:00+00:00"}


def play_server():
    import uvicorn
    from fastapi import FastAPI

    app = FastAPI()
    standin.stand.reminders = Reminders()
    asyncio.run(standin.stand.reminders.put("from the server", "x", AT))
    if (FOLDER / "started").exists():
        standin.stand.reminders.jobs = []  # what the first start had is not the point here
    (FOLDER / "started").touch()
    rough.book.read()
    app.include_router(standin.router)

    @app.get("/api/voices")
    def voices():
        return {}

    @app.post("/test/plan")
    def plan(text: str):
        rough.book.jot(rough.Entry("keep", text))

    @app.get("/test/all")
    async def everything():
        return {"plans": [e.text for e in rough.book.entries], "reminders": [j["name"] for j in standin.stand.reminders.jobs], "works": [w.result for w in tasks.desk.works], "told": told}

    told = []

    @app.post("/api/from-pc")
    async def from_pc(want: dict):
        if want["number"] not in [n for n, _ in told]:
            told.append((want["number"], want["text"]))
        return True

    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="error")


async def play_pc():
    import httpx

    def start():
        return subprocess.Popen([sys.executable, "-X", "utf8", __file__], env=os.environ | {"ARCON_PLAYS": "server"}, stdout=subprocess.DEVNULL)

    web = httpx.AsyncClient(base_url=share.SERVER, timeout=5)

    async def up():
        for _ in range(150):
            try:
                await web.get("/test/all")
                return
            except httpx.HTTPError:
                await asyncio.sleep(0.2)
        raise SystemExit("the stand-in for the server did not start")

    stand = standin.stand
    stand.linked, stand.here, stand.reminders = True, False, Reminders()
    stand._http = httpx.AsyncClient(base_url=share.SERVER, timeout=5)
    spoken = []

    async def say(text):
        spoken.append(text)
        return True

    stand.say, standin.PATIENCE = say, 0
    server = start()
    try:
        await up()
        await web.post("/test/plan", params={"text": "made on the server"})
        await stand._look()
        ok("the PC has a copy, and does nothing with it", catchup._json(standin.COPY)["books"]["rough"]["entries"][0]["text"] == "made on the server" and not rough.book.entries and not catchup.borrowed())
        server.terminate(), server.wait()
        stand._seen = -1e9
        await stand._look()
        await stand._look()
        ok("the server is away: the PC works with its books and reminders", stand.here and [e.text for e in rough.book.entries] == ["made on the server"] and [j["name"] for j in stand.reminders.jobs] == ["from the server"], rough.book.entries)
        rough.book.jot(rough.Entry("keep", "made on the PC"))
        old = next(e for e in rough.book.entries if e.text == "made on the server")
        ok("a plan of the server's own tasks is left alone", not stand.mine(rough.Entry("after", "x", at=old.at, after="research")) and stand.mine(rough.Entry("after", "x", at=old.at, after="time")) and stand.mine(rough.Entry("after", "x", after="research")))
        rough.book.cross_out(old)
        await stand.reminders.put("new on the PC", "y", AT)
        work = tasks.Work(None, "find a hotel", [], [], [], "", "", "Find a hotel", aside=True)
        work.status, work.result, work.ended = "done", "The Taj has rooms.", work.began + 1
        tasks.desk.add(work)
        butler.kept.set(waiting=[{"id": "n1", "text": "The build is done.", "kind": "", "weight": "soon", "private": False, "at": 1.0, "until": 9e9, "parts": []}])
        server = start()
        await up()
        await stand._look()
        await stand._look()
        now = (await web.get("/test/all")).json()
        ok("the server has the PC's change, and what was crossed out stays gone", now["plans"] == ["made on the PC"], now)
        ok("and its new reminder, once", now["reminders"].count("new on the PC") == 1, now)
        ok("and what the task found", now["works"] == ["The Taj has rooms."], now)
        ok("and what waited to be told, once", [t for _, t in now["told"] if "build" in t] == ["The build is done."] and not butler.kept.get("waiting"), now)
        ok("the PC is quiet again, with its own books", not stand.here and not catchup.borrowed() and not rough.book.entries and not stand.reminders.jobs, rough.book.entries)
    finally:
        server.terminate()
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


if WHO == "server":
    play_server()
else:
    asyncio.run(play_pc())
