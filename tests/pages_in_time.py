"""Calendar by voice, the page of the coming days, and how fast a change shows up in Obsidian. In a folder of its own."""

import asyncio
import os
import re
import time
from datetime import datetime, timedelta

import shared_path as base

import agenda
import comingpage
import hands  # noqa: F401
import notes
import reminder_page
import vault
from stays_deleted import Scheduler, ours

ok, turn = base.ok, base.turn
reminder_page.STATE = base.ROOM / "page-in-time.json"  # never the real one
NOW = datetime.now().replace(second=0, microsecond=0)
DAY = (NOW + timedelta(days=3)).date()


async def say(text: str, **want) -> str:
    skill = agenda.Agenda()
    return (await skill.act({"which": [], "name": "", "date": "", "last_date": "", "time": "", "end": "", "place": "", "repeat": "", "days": [], "until": "", "only": ""} | want, turn(text)))[0]


async def calendar():
    page = vault.page(vault.CALENDAR)
    page.unlink(missing_ok=True)
    said = await say("Put the dentist in", do="add", name="dentist", date=f"{DAY}", time="16:00")
    ok("put in", "Dentist is in your calendar" in said and f"{DAY} 16:00" in vault.read(page), said)
    await comingpage.write()
    coming = vault.page(vault.COMING)
    ok("it is on the page of the coming days", "- 16:00-17:00 Dentist" in vault.read(coming), vault.read(coming))
    ok("nothing new, so the page is left alone", not await comingpage.write())
    number = agenda.book.number(agenda.book.entries()[0])
    later = DAY + timedelta(days=1)
    said = await say("Move it to the day after at five", do="change", which=[number], date=f"{later}", time="17:00")
    ok("moved", "Dentist is now" in said and f"{later} 17:00-18:00 Dentist" in vault.read(page) and f"{DAY}" not in vault.read(page), said)
    await comingpage.write()
    ok("and moved on the page", "17:00-18:00 Dentist" in vault.read(coming) and "16:00-17:00" not in vault.read(coming))
    page.write_text(vault.read(page) + f"- {DAY} Holiday\n- {NOW.date()} 09:00-09:15 Stand-up (every day)\n", "utf-8")
    await comingpage.write()
    text = vault.read(coming)
    ok("what they write by hand too", text.count("Stand-up") == comingpage.DAYS and "- All day Holiday" in text and text.index("Today") < text.index("Tomorrow"), text)
    number = next(agenda.book.number(e) for e in agenda.book.entries() if e.name == "Dentist")
    said = await say("Cancel the dentist", do="cancel", which=[number])
    ok("deleted", "Cancelled" in said and "Dentist" not in vault.read(page), said)
    await comingpage.write()
    ok("and gone from the page", "Dentist" not in vault.read(coming))
    said = await say("Cancel the party", do="cancel", which=[99], name="party")
    ok("one that is not there: it says so", "can't find" in said, said)

    async def broken(*_):
        raise OSError

    before, kept = vault.read(coming), agenda.connected
    agenda.connected = broken
    try:
        await comingpage.write()
        ok("a calendar that cannot be read leaves the page alone", False)
    except OSError:
        ok("a calendar that cannot be read leaves the page alone", vault.read(coming) == before)
    agenda.connected = kept
    ok("ARCON does not take it for a list", vault.COMING not in notes.names())
    page.unlink(), coming.unlink()


async def seconds_until(what, most: float = 12) -> float:
    began = time.monotonic()
    while time.monotonic() - began < most:
        if what():
            break
        await asyncio.sleep(0.05)
    return time.monotonic() - began


async def reminders():
    scheduler = Scheduler()
    them = ours(scheduler)
    page = them.page
    file = vault.page(vault.REMINDERS)
    file.unlink(missing_ok=True)
    for name in ("to water the plants", "to call the plumber", "about the parcel"):
        due = datetime.now().astimezone() + timedelta(days=1)
        await them.put(name, "once", {"kind": "at", "at": due.isoformat()})
    task = asyncio.create_task(page.keep())
    names = lambda: {j["name"] for j in scheduler.jobs.values()}  # noqa: E731
    try:
        took = await seconds_until(lambda: "parcel" in vault.read(file))
        ok(f"a spoken reminder is on the page after {took:.1f} s", took < 5)
        await them.cancel(next(j for j in await them.waiting() if "plumber" in j["name"]))
        page.changed()
        took = await seconds_until(lambda: "plumber" not in vault.read(file).split("## Done")[0])
        ok(f"a cancelled one is gone after {took:.1f} s", took < 5)
        await asyncio.sleep(1.2)
        file.write_text(re.sub(r"(?m)^- \[ \] ", "- [x] ", vault.read(file), count=1), "utf-8")
        before = len(names())
        took = await seconds_until(lambda: len(names()) < before)
        ok(f"a tick in Obsidian counts after {took:.1f} s", took < 5, took)
        await asyncio.sleep(1.2)
        file.write_text("\n".join(line for line in vault.read(file).splitlines() if "parcel" not in line and "plants" not in line or "[x]" in line) + "\n", "utf-8")
        took = await seconds_until(lambda: not names())
        ok(f"a line deleted there after {took:.1f} s", took < 5.5, took)
        await asyncio.sleep(1.2)
        # Somebody types slowly: "at 1", then "at 11". ARCON must not take the first half.
        half = f"- [ ] buy stamps {(NOW + timedelta(days=2)).date()} at 1"
        whole = vault.read(file).replace("Nothing right now.", half)
        file.write_text(whole, "utf-8")
        await asyncio.sleep(5)
        ok("half a line is not read while they type", not names(), names())
    finally:
        task.cancel()
    file.unlink(missing_ok=True)


async def main():
    began = time.monotonic()
    book = notes.Notes()
    await book.act({"do": "add", "list": "shopping", "items": ["milk"]}, turn("Add milk to my shopping list"))
    ok(f"an item of a list is in the file after {time.monotonic() - began:.2f} s", "milk" in (notes.FOLDER / "Shopping.md").read_text("utf-8") and time.monotonic() - began < 1)
    os.unlink(notes.FOLDER / "Shopping.md")
    await asyncio.gather(calendar(), reminders())
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


asyncio.run(main())
