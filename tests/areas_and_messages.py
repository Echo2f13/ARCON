"""Code and backups with answers of their own, messages announced only by name, and further questions about what was read. Nothing real is read."""

import asyncio
import os
import subprocess
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import shared_path as base

os.environ["ARCON_CODE_ASKED"] = str(base.ROOM / "code-asked.json")
os.environ["ARCON_ANNOUNCE"] = str(base.ROOM / "announce.json")

import alerts
import announce
import butler
import clock
import files
import handy
import homelab
import repos
import screen


ok, turn = base.ok, base.turn


def git(folder, *order):
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *order], cwd=folder, check=True, capture_output=True)


async def code():
    room = base.ROOM / "code"
    for name in ("fruit-shop", "weather"):
        folder = room / name
        folder.mkdir(parents=True)
        git(folder, "init", "-q")
        (folder / "a.txt").write_text("1")
        git(folder, "add", ".")
        git(folder, "commit", "-qm", f"Start the {name}")
    (room / "weather" / "a.txt").write_text("2")
    kept, repos.repos = repos.repos, lambda: [files.Folder(str(room / n), True) for n in ("fruit-shop", "weather")]
    ability = repos.Repos()
    for text in ("Any code updates?", "Are there any git updates?", "What's new in my projects?", "Any code changes since I last asked?"):
        ok(f"{text} is about the code", (ability.plain(text) or {}).get("do") == "updates", ability.plain(text))
    say = (await ability.act({"do": "updates", "project": ""}, turn("Any code updates?")))[0]
    ok("names, times and what is not uploaded", "fruit shop has 1 new commit, the last at" in say and "Not uploaded yet: weather with 1 changed file" in say, say)
    ok("what is in private projects stays at home", ability.hide)
    say = (await ability.act({"do": "updates", "project": ""}, turn("Any code updates?")))[0]
    ok("asked again: nothing new since then", "No new commits since today at" in say, say)
    repos.STARTED, before = 0, repos.STARTED
    ok("an old version that still runs is named", "need a restart" in repos.running_old())
    repos.STARTED, repos.repos = before, kept


def backups():
    server = homelab.HomeServer()
    for text in ("How are the backups?", "Are the backups of my server all right?", "When was the last backup?", "Is a backup due?"):
        ok(f"{text} is about the backups", (server.plain(text) or {}).get("do") == "backups")
    ok("the server itself is something else", (server.plain("How is my home server?") or {}).get("do") == "status")
    now = time.time()
    say = server._backups({"backup": {"last_success": now - 2 * 86400, "due_days": 7, "bytes": 42e9, "guests": ["notes", "website"]}})
    ok("with names, time, size and the next one", "of notes and website" in say and "42 gigabytes" in say and "next one is due by" in say, say)
    ok("an overdue one", "3 days overdue" in server._backups({"backup": {"last_success": now - 10.2 * 86400, "due_days": 7}}))
    ok("one that failed since", "failed" in server._backups({"backup": {"last_success": now - 86400, "last_error": "x"}}))
    ok("none known: no claim that all is well", "can't see" in server._backups({}) and "no backup that went well" in server._backups({"backup": {}}))


def alert(n: int, app: str, title: str, text: str, ago: float = 0) -> alerts.Alert:
    return alerts.Alert(n, datetime.now() - timedelta(seconds=ago), app, title, text)


async def messages():
    ability = alerts.Alerts()
    for text, do in (("Announce my WhatsApp messages", "announce"), ("Stop announcing WhatsApp messages", "silence"), ("Which apps do you announce", "announced"), ("What do you announce", "announced"), ("Tell me when Priya writes", None)):
        ok(f"{text}: {do}", (ability.plain(text) or {}).get("do") == do, ability.plain(text))
    ok("nothing is announced unless they choose it", announce.chosen() == [])
    say = (await ability.act({"do": "announce", "name": "whatsapp", "minutes": 0}, turn("Announce my WhatsApp messages")))[0]
    ok("an app is chosen", announce.chosen() == ["WhatsApp"] and "ask before I read" in say, (say, announce.chosen()))
    say = (await ability.act({"do": "announce", "name": "HDFC Bank", "minutes": 0}, turn("Announce my bank messages")))[0]
    ok("a bank is refused", "private" in say and len(announce.chosen()) == 1, say)
    watch, old = announce.Watch(), alert(1, "WhatsApp", "Asha", "old")
    ok("what was there before is not announced", watch.news([old]) == [])
    new = alert(2, "WhatsApp", "Divya", "SECRETWORD see you at eight")
    said = watch.news([old, new])
    ok("a new one: who, not what", said == ["WhatsApp: a message from Divya. Shall I read it?"], said)
    ok("never twice", watch.news([old, new]) == [])
    those = [
        alert(3, "WhatsApp", "JD-HDFCBK", "Rs. 500 debited from a/c XX12"), alert(4, "WhatsApp", "Shop", "Your OTP is 482913"), alert(5, "WhatsApp", "X", "482913 is your code"),
        alert(6, "Google Pay", "Asha", "paid you"), alert(7, "Slack", "Ravi", "hi"), alert(8, "WhatsApp", "Late", "x", ago=600),
    ]
    ok("codes, banks, other apps and old ones: nothing", watch.news(those) == [], None)
    ok("codes and banks are not read aloud either", all("look at it yourself" in alerts.told(a) for a in those[:4]) and alerts.told(new).startswith("Divya: SECRETWORD"), [alerts.told(a) for a in those[:4]])
    ok("an ordinary number is no secret", not announce.secret("WhatsApp", "Ravi", "The meeting is in room 204, flat 1203"))
    several = watch.news([alert(9, "WhatsApp", "Divya", "a"), alert(10, "WhatsApp", "Ravi (2 messages)", "b")])
    ok("several in one sentence", several == ["WhatsApp: 2 messages from Divya and Ravi. Shall I read them?"], several)
    asked = ("assistant", said[0])
    ok("yes reads this person's", announce.answer([asked, ("user", "Yes, please.")]) == {"read": "Divya", "app": "WhatsApp"})
    ok("yes to several reads that app's", announce.answer([("assistant", several[0]), ("user", "Sure")])["read"] == "WhatsApp")
    ok("no reads nothing", announce.answer([asked, ("user", "Not now.")]) == {"read": "", "app": ""})
    ok("something else is no answer", announce.answer([asked, ("user", "What time is it?")]) is None and announce.answer([("assistant", "Shall I read the news?"), ("user", "Yes")]) is None)

    told, where = [], {"idle": 30, "full": "", "others": False, "ears": False}

    async def say_it(text, place, private):
        told.append((text, place, private))
        return True

    async def around():
        return where

    butler.say, butler.around = say_it, around
    butler.kept.set(waiting=[], told=[], numbers=[])
    queue = butler.Watch()
    noon = datetime.now()
    await butler.tell(said[0], "soon", "messages", private=True)
    await queue.look(noon)
    ok("without a talk or earphones: silence", told == [])
    where["ears"], where["idle"] = True, 1
    await queue.look(noon)
    ok("with earphones, but busy typing: not yet", told == [])
    where["idle"] = 6
    where["full"] = "game"
    await queue.look(noon)
    ok("not in a game", told == [])
    where["full"] = ""
    await queue.look(noon)
    ok("at the next pause, and nothing of it goes to the cloud", len(told) == 1 and told[0][1:] == ("here", True), told)
    await queue.look(noon)
    ok("once", len(told) == 1)
    where["ears"] = False
    butler.calls.append(SimpleNamespace(_busy=True, heard=time.monotonic()))
    await butler.tell("WhatsApp: a message from Ravi. Shall I read it?", "soon", "messages", private=True)
    await queue.look(noon)
    ok("not into a sentence", len(told) == 1)
    butler.calls[0]._busy, butler.calls[0].heard = False, time.monotonic() - 10
    await queue.look(noon)
    ok("but in the talk's next pause", len(told) == 2, told)
    butler.calls.clear()
    ok("old after three minutes", all(i["until"] - i["at"] <= 180 for i in [*butler.kept.get("waiting", [])] or [{"until": 1, "at": 0}]))
    await ability.act({"do": "silence", "name": "WhatsApp", "minutes": 0}, turn("Stop announcing WhatsApp messages"))
    ok("switched off again", announce.chosen() == [])


def further():
    here, other = SimpleNamespace(handle=1), SimpleNamespace(handle=2)
    screen.read_text.update(text="The deposit is 40,000 rupees.", window=1, at=time.monotonic())
    ok("a further question, another window in front: the text from before", screen.last_text("And how high is the deposit?", other).startswith("The deposit"))
    ok("the same window is looked at again", not screen.last_text("And how high is the deposit?", here))
    ok("this or the screen means what is there now", not screen.last_text("What does this say?", other) and not screen.last_text("What is on my screen?", other))
    screen.read_text["at"] -= 700
    ok("after ten minutes it is forgotten", not screen.last_text("And how high is the deposit?", other))
    screen.read_text.clear()


async def main():
    clock._said.clear()
    first, again = clock.with_me("timer"), clock.with_me("timer")
    ok("its own timer is named openly, once a day", "not in the Clock app" in first and not again)
    handy.WATCH = base.ROOM / "watch.json"
    ok("the stopwatch too", "not in the Clock app" in handy.Handy()._stopwatch("stopwatch_start"))
    backups(), further()
    await code()
    await messages()
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


if __name__ == "__main__":
    asyncio.run(main())
