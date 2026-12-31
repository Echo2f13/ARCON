"""Deleted lists and reminders are gone, stay gone, and ARCON never says "deleted" when they are not. The scheduler is a stand-in."""

import asyncio
import copy
import time
from datetime import datetime, timedelta
from pathlib import Path

import shared_path as base

import hands
import notes
import reminder_page
import reminders
import runner
import vault
from hands import Step
from runner import How

ok, turn = base.ok, base.turn
FOLDER = notes.FOLDER


def make(name: str, *items: str) -> Path:
    file = FOLDER / f"{name}.md"
    file.write_text(f"# {name}\n\n" + "".join(f"- [ ] {i}\n" for i in items), "utf-8")
    return file


async def ask(skill, text: str, want: dict) -> str:
    return (await skill.act({"do": "clear", "list": ""} | want, turn(text)))[0]


async def yes(skill) -> str:
    return (await skill.handle([*turn("x"), ("assistant", "Delete?"), ("user", "Yes.")]))[0]


async def lists():
    book = notes.Notes()
    movies = make("Movies", "Heat", "Alien")
    before = movies.read_text("utf-8")
    said = await ask(book, "Delete my movies list.", {"list": "movies"})
    ok("it asks first and says what is on it", said == "Delete your movies list with 2 things?" and movies.exists(), said)
    said = await yes(book)
    ok("then the list itself is gone", said == "I deleted your movies list." and not movies.exists(), said)
    ok("and is not named any more", "Movies" not in notes.names())
    came = await book._undo({"list": ""}, "undo the last change to my movies list")
    ok("it can be taken back", came.how == How.DONE and movies.exists() and movies.read_text("utf-8") == before, came)
    said = await ask(book, "Delete everything on my movies list.", {"list": "movies"})
    ok("everything ON it only empties it", said == "Clear all 2 things from your movies list?", said)
    await yes(book)
    ok("the empty list is still there", movies.exists() and not book.book.open_items("Movies"))
    said = await ask(book, "Remove the movies list please.", {"list": "movies"})
    ok("an empty list can be deleted too", said == "Delete your movies list?" and "deleted" in await yes(book) and not movies.exists(), said)
    ok("one that is not there: no claim", (await ask(book, "Delete my movies list.", {"list": "movies"})) == "You have no movies list.")

    make("Books", "Dune"), make("Movies", "Heat"), make("Goa trip", "sunscreen")
    steps = [Step("lists", {"do": "clear", "list": "books"}, "x"), Step("lists", {"do": "clear", "list": "movies"}, "x")]
    said = await ask(book, "Delete my books and movies lists.", {"list": "books", "lists": [s.want["list"] for s in steps]})
    ok("two in one question", said == "Delete your books and movies lists with 2 things?", said)
    said = await yes(book)
    ok("both are gone, the third is not", said == "I deleted your books and movies lists." and notes.names() == ["Goa trip"], (said, notes.names()))
    make("Books", "Dune")
    said = await ask(book, "Delete all my lists.", {"list": "to-do"})
    ok("all of them", "goa trip" in said and "books" in said, said)
    ok("a no keeps them", "won't" in (await book.handle([*turn("x"), ("assistant", said), ("user", "No.")]))[0] and len(notes.names()) == 2)

    real, stuck = Path.unlink, FOLDER / "Books.md"
    Path.unlink = lambda self, missing_ok=False: None if self == stuck else real(self, missing_ok)
    await ask(book, "Delete my books list.", {"list": "books"})
    said = await yes(book)
    Path.unlink = real
    ok("one that cannot be deleted: it says so", "couldn't delete" in said and "still there" in said, said)

    gone = 0
    for n in range(20):
        file = make(f"Test {n}", "a", "b")
        await ask(book, f"Delete my test {n} list.", {"list": f"test {n}"})
        await yes(book)
        book = notes.Notes()  # as after a restart
        runner.book.__init__(base.ROOM / "jobs.db")
        gone += not file.exists()
    ok("20 of 20 lists stay gone", gone == 20, gone)


class Scheduler:
    """What reminders.py needs of OpenClaw."""

    def __init__(self):
        self.jobs, self.deaf, self.lossy, self.next = {}, False, False, 0

    async def ask(self, order: str, want: dict) -> dict:
        if order == "cron.list":
            return {"jobs": copy.deepcopy(list(self.jobs.values()))}
        if order == "cron.remove":
            if not self.deaf:
                self.jobs.pop(want["id"], None)
            return {}
        self.next += 1
        id_ = f"job-{self.next}"
        when = want["schedule"].get("at")
        due = datetime.fromisoformat(when).timestamp() * 1000 if when else (time.time() + 9999) * 1000
        if not self.lossy:
            self.jobs[id_] = want | {"id": id_, "createdAtMs": (time.time() - 60) * 1000, "state": {"nextRunAtMs": due}}
        return {"id": id_}


def ours(scheduler) -> reminders.Reminders:
    async def nothing(*_, **__):
        return True

    one = reminders.Reminders(nothing)
    one.connect, one._request = nothing, scheduler.ask
    return one


async def the_reminders():
    clockwork = Scheduler()
    reminder_page.STATE = base.ROOM / "page.json"
    mine = ours(clockwork)
    tomorrow = f"{datetime.now() + timedelta(days=1):%Y-%m-%d}"
    add = {"do": "add", "kind": "reminder", "what": "call the bank", "date": tomorrow, "time": "09:00", "heard": f"remind me on {tomorrow} at 9 to call the bank"}
    said = await mine.act(add, [])
    ok("one is saved", len(clockwork.jobs) == 1 and str(said).startswith("Okay"), said)
    clockwork.lossy = True
    said = await mine.act(add | {"what": "water the plants"}, [])
    ok("one that was not kept: it says so", isinstance(said, runner.Result) and said.how == How.NOT_DONE and "couldn't save" in said.say, said)
    clockwork.lossy, clockwork.deaf = False, True
    jobs, _ = await mine.listed()
    said = await mine.act({"do": "remove", "which": [1], "heard": "delete the bank reminder"}, jobs)
    ok("one that cannot be deleted: it says so", isinstance(said, runner.Result) and "still there" in said.say, said)
    clockwork.deaf = False

    page = mine.page
    file = vault.page(vault.REMINDERS)
    await page.sync()
    old = file.read_text("utf-8")
    said = await mine.act({"do": "remove", "which": [1], "heard": "delete the bank reminder"}, jobs)
    ok("then it is deleted", not clockwork.jobs and str(said).startswith("Cancelled"), said)
    file.write_text(old, "utf-8")  # the phone still had the page from before, and it came back
    await page.sync()
    ok("an old page does not bring it back", not clockwork.jobs and f"{tomorrow} 09:00" not in file.read_text("utf-8"))
    mine = ours(clockwork)
    file.write_text(old, "utf-8")
    await mine.page.sync()
    ok("also not after a restart", not clockwork.jobs)

    line = f"- [ ] {tomorrow} 10:00 pay the rent\n"
    page = mine.page
    file.write_text(file.read_text("utf-8").replace("## Waiting\n", f"## Waiting\n\n{line}"), "utf-8")
    written = file.read_text("utf-8")
    await page.sync()
    ok("a line on the page becomes a reminder", len(clockwork.jobs) == 1, clockwork.jobs)
    jobs, _ = await mine.listed()
    await mine.act({"do": "remove", "which": [1], "heard": "delete the rent reminder"}, jobs)
    file.write_text(written, "utf-8")
    await page.sync()
    ok("deleted by voice, that old line does not make it again", not clockwork.jobs, clockwork.jobs)

    left = 0
    for n in range(20):
        await mine.act(add | {"what": f"do thing {n}"}, [])
        jobs, _ = await mine.listed()
        await mine.page.sync()
        old = file.read_text("utf-8")
        await mine.act({"do": "remove", "which": [1], "heard": "delete that reminder"}, jobs)
        mine = ours(clockwork)
        file.write_text(old, "utf-8")
        await mine.page.sync()
        left += len(clockwork.jobs)
    ok("20 of 20 reminders stay gone", left == 0, left)


async def main():
    for part in (lists, the_reminders):
        try:
            await part()
        except Exception as e:
            import traceback

            ok(f"{part.__name__} ran to its end", False, "".join(traceback.format_exception(e))[-900:])
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


if __name__ == "__main__":
    asyncio.run(main())
