"""What ARCON remembers about the user from one call to the next.

It is kept in MEMORY.md in the brain's workspace, which OpenClaw puts in front of every
conversation, so using it takes no time in a call. After a call a model reads the call once and
lists what to add, change or forget. The code here applies that list, so a careless answer cannot
rewrite or lose the rest.
"""

import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path

from loguru import logger

import talks
import label
import lookup
from lookup import CLOUD, ask_cloud, ask_local, without_private
from pipecat.services.openclaw.client import OpenClawGatewayClient
from reminders import calendar

# Calls that still have to be learned from. They wait here if ARCON stops or the cloud is down.
CALLS = Path(__file__).resolve().parent / "brain" / "state" / "calls-to-learn"
KEEP_CALLS = 30  # how many earlier calls stay listed in the memory

TOP = """\
# What you know about the user

The user told you this in earlier calls. Use it when it helps, and never recite it unasked. The day \
it was saved is in brackets.
"""
CALLS_TITLE = "# Your earlier calls with the user"

LEARN = """\
You keep the long-term memory of ARCON, a voice assistant, about its user. Read the call and say what changes in the memory. Reply with one line of JSON only, and leave out every field that is empty, for example:
{"add": [{"fact": "The user's sister is called Leela.", "words": "my sister Leela"}], "change": {"3": "The user lives in Pune."}, "forget": [5], "call": "Planned a trip to Goa."}

add: new facts that the user stated about themselves and that will still matter in a month: their name, family, friends, pets, home, work, studies, health, tastes, habits, belongings, projects, plans and dates, and how they want ARCON to behave. Always add what they ask ARCON to remember. One fact per sentence, starting with "The user". Write days as full dates like "4 March 2027", never "tomorrow" or "last week". Skip what the memory already says. "words" are the user's own words that say it, copied exactly from one message.
change: when the user corrects or updates a fact in the memory, its number and the new sentence.
forget: only when the user asks you to forget something or says that it is no longer so, the numbers of everything in the memory that mentions it, earlier calls too. To cancel a reminder, a timer, an event or a task, or to take something off a list, is no such request: the memory stays as it is.
call: a few words on what the call was about, never what the user wants forgotten. Leave it out if they only tested the assistant or made small talk.

The user's words come from speech recognition, which often mishears and cuts sentences up. A wrong memory is worse than none: add a fact only if the user clearly said it in words that make sense where they stand. An odd fragment that does not fit the talk around it is a mishearing, not a fact.

Never add:
- what only ARCON said, web results, news, weather or general knowledge
- questions: asking about a thing does not mean that the user has it, likes it or plans it
- reminders, alarms and timers, which are kept elsewhere
- passing things: moods, where they are right now ("I'm at home"), what they are doing right now, jokes, guesses, tests of your memory
- what ARCON is, can do or should be able to do, unless it is how they want to be treated
- passwords, PINs, codes, and bank, card or identity numbers, not even when asked to"""

SECRET = re.compile(
    r"\b(password|passcode|pass code|pin (code|number|is)|cvv|otp|security code|one.time code"
    r"|(card|account|aadhaar|passport|licen[cs]e) number)\b|\d(?:[ -]?\d){11,}",
    re.IGNORECASE,
)
COMMON = set(
    "user their them themselves they from with that this have about called name lives likes wants"
    " works talked told said asked shared mentioned introduced personal details years when"
    " arcon call called more some also been were will would very".split()
)
# "Forget what I told you about my sister": then it goes out of the earlier talks as well.
FORGET = re.compile(
    r"(?:^|[.,!?;]\s*|\b(?:please|just|and|now|then|okay|ok|no|so|actually|arcon|also|(?:can|could|would|will|want|need) you(?: to| please)?|should)\s+)forget\s+(?!(?:[^.?!]{0,40}\b)?(?:reminders?|timers?|alarms?|events?|appointments?|meetings?|tasks?|lists?|notes?)\b)"
    r"(?:about|what|that (?:i|my|we)|everything|anything|all (?:about|my|i|we|you know)|my|our|i (?:said|told|ever))\b"
    r"|\b(?:delete|erase|remove|wipe|clear|take)\b[^.?!]{0,60}\b(?:your memory|memories|you remember|you know about|i told you|we (?:said|talked)|facts?|our (?:talks?|conversations?|calls?))\b"
    r"|\b(?:don't|do not|stop|never) (?:remember(?:ing)?|(?:keep|keeping|save|saving|store|storing) (?:that|this|it|anything)[^.?!]{0,20}\bmemory)\b",
    re.IGNORECASE,
)
# Or a fact is over: "I'm not going to Goa any more".
OVER = re.compile(
    r"\b(?:no longer|any ?more|(?:not|isn't|wasn't) true|that's (?:wrong|false|not right|not true)|(?:i|we) never said|(?:i|we) (?:broke up|quit|sold|left|moved|stopped|gave up)|(?:i'm|we're|i am|we are) not (?:going|doing)|(?:won't|will not) be going"
    r"|forget (?:the|that (?:trip|plan|idea)))\b",
    re.IGNORECASE,
)
PASSING = re.compile(
    r"\buser is (currently |now )?(at home|at work|outside|busy|tired|hungry|sleepy|bored)\b", re.IGNORECASE
)
OWN_WORDS = re.compile(
    r"\b(i|i'm|i've|i'd|my|me|mine|we|we're|our|us|remember|note|call|always|never|don't|from now on|please)\b",
    re.IGNORECASE,
)
LIVES = re.compile(r"\buser (?:lives|stays|is based|is living) in ((?:[A-Z][\w'-]+)(?:\s[A-Z][\w'-]+)*)")


class Memory(OpenClawGatewayClient):
    """The memory file, reached through the brain, so it also works when that is another machine.

    A connection of its own, because writing the file needs more rights than chatting does.
    """

    def __init__(self):
        super().__init__(
            url=os.environ["ARCON_GATEWAY_URL"],
            token=os.environ["ARCON_GATEWAY_TOKEN"],
            session_key="agent:main:memory",
            scopes=["operator.admin"],
        )
        self.home = ""  # the user's city, for questions like "will it rain?"
        self.forgot = False  # something was forgotten that is still in the chat's history
        self.also: Path | None = None  # on the PC: the server learns from its calls too, from this folder
        self._learning = asyncio.Lock()

    async def read(self) -> tuple[list[str], list[str]]:
        """(facts, earlier calls)"""
        await self.connect()
        found = await self._request("agents.files.get", {"agentId": "main", "name": "MEMORY.md"})
        facts, _, calls = (found["file"].get("content") or "").partition(CALLS_TITLE)
        facts, calls = (re.findall(r"^- (.+?)\s*$", part, re.MULTILINE) for part in (facts, calls))
        homes = [m[1] for fact in facts if (m := LIVES.search(fact))]
        self.home = homes[-1] if homes else ""
        return facts, calls

    async def _write(self, facts: list[str], calls: list[str]):
        text = f"{TOP}\n" + "".join(f"- {fact}\n" for fact in facts)
        if calls:
            text += f"\n{CALLS_TITLE}\n\n" + "".join(f"- {call}\n" for call in calls)
        await self.connect()
        await self._request(
            "agents.files.set", {"agentId": "main", "name": "MEMORY.md", "content": text}
        )
        await self.read()

    async def learn(self, busy: set[Path | None]):
        """Learn from every finished call."""
        async with self._learning:
            for path in sorted(CALLS.glob("*.json")):
                if path in busy:
                    continue
                try:
                    call = json.loads(path.read_text(encoding="utf-8"))
                    await self._learn_from(call)
                    talks.keep(call, path.stem)
                    if self.also:
                        self.also.mkdir(exist_ok=True)
                        path.replace(self.also / path.name)
                    else:
                        path.unlink()
                except Exception as e:
                    logger.warning(f"Could not learn from {path.name}, trying again later: {e!r}")

    async def _learn_from(self, call: dict):
        when = datetime.fromisoformat(call["at"])
        before, earlier = await self.read()
        facts, calls, changes = await learned(before, earlier, call["turns"], when, call.get("open"))
        if changes:
            home = self.home
            await self._write(facts, calls)
            if self.home != home:
                await lookup.weather(self.home)  # finds out now whether there is such a place, not when they ask for the weather
        if gone := [change.removeprefix("forgot ").strip("'\"") for change in changes if change.startswith("forgot")]:
            facts_gone = [fact for fact in gone if fact in before]
            if asked := any(role == "user" and FORGET.search(text) for role, text in call["turns"]):  # what is only over was still said
                await asyncio.to_thread(talks.forget_facts, facts_gone)
                for fact in facts_gone:
                    talks.forget_later(topics(fact))
            self.forgot |= asked
        logger.info(f"Learned from the call of {when:%H:%M}: {changes or 'nothing new'}")

    async def new_chat(self, session_key: str):
        """Start the chat afresh, so that what is forgotten is not still in its history."""
        await self.connect()
        await self._request("sessions.reset", {"key": session_key, "reason": "new"})
        self.forgot = False
        logger.info("Started a new chat, because something had to be forgotten")


_open: dict[str, str] = {}  # answers of this call, without what is private


def keep_call(path: Path, started: datetime, turns: list[tuple[str, str]]):
    """Save the call so far, to be learned from once it is over.

    What the cloud may see of it is worked out now: after a restart nobody knows any more what was private.
    """
    if len(_open) > 3000:
        _open.clear()
    for role, text in turns:
        if role != "user" and text not in _open:
            _open[text] = "(a code, not kept)" if label.of_text(text) == label.Label.NEVER else without_private(text)
    if any(role == "user" for role, _ in turns):
        path.parent.mkdir(parents=True, exist_ok=True)
        new = path.with_suffix(".new")
        new.write_text(
            json.dumps({"at": started.isoformat(), "turns": [(role, text if role == "user" else _open[text] if _open[text].startswith("(a code") else text) for role, text in turns], "open": [(role, text if role == "user" else _open[text]) for role, text in turns]}, ensure_ascii=False), encoding="utf-8"
        )
        new.replace(path)


async def learned(
    facts: list[str], calls: list[str], turns: list, when: datetime, shown: list | None = None
) -> tuple[list[str], list[str], list[str]]:
    """The memory after this call, and what changed in it. shown: the call without what the cloud may not see."""
    talk = "\n".join(f"{'User' if role == 'user' else 'ARCON'}: {text}" for role, text in shown or turns)
    task = (
        f"The call was on {when:%A %d %B %Y, %H:%M}.\nCalendar:\n{calendar(when)}\n\nThe memory now:\n"
        + ("\n".join(f"{n}. {text}" for n, text in enumerate([*facts, *calls], 1)) or "empty")
        + f"\n\nThe call:\n{talk}"
    )
    messages = [{"role": "system", "content": LEARN}, {"role": "user", "content": task}]
    # Nobody is waiting, so the cloud gets time. A wrong memory would last, so the small local
    # model only does this when there is no cloud at all.
    answer = await (ask_cloud(messages, 30, 1000) if CLOUD else ask_local(messages, 60, 1000))
    return update(facts, calls, json_in(answer), turns, when)


def json_in(text: str) -> dict:
    return json.loads(text[text.index("{") : text.rindex("}") + 1])


def stated(words: str, turns: list) -> bool:
    """Whether the user really said these words, and as a statement rather than a stray fragment.

    Speech recognition can turn "from Iron Man" into "from Ireland, man".
    """

    def plain(text: str) -> str:
        return f" {re.sub(r'[^\w]+', ' ', text.lower().replace('’', chr(39))).strip()} "

    if not plain(words).strip():
        return False
    before = ""
    for role, text in turns:
        if role == "user" and plain(words) in plain(text):
            return bool(OWN_WORDS.search(text)) or before.rstrip().endswith("?")
        before = text if role != "user" else before
    return False


def topics(text: str) -> set[str]:
    """The words that say what a sentence is about."""
    words = re.findall(r"[^\W\d_]{4,}", re.sub(r"\[[^]]*\]|'s\b", "", text).lower())
    return set(words) - COMMON


def update(
    facts: list[str], calls: list[str], reply: dict, turns: list, when: datetime
) -> tuple[list[str], list[str], list[str]]:
    """The memory after the model's list, and what changed in it."""
    known: list[str | None] = [*facts, *calls]
    day, changes = f"{when.day} {when:%b %Y}", []

    def clean(text) -> str:
        text = re.sub(r"\s+", " ", str(text)).strip(" -")
        return "" if SECRET.search(text) or PASSING.search(text) else text

    def plain(text: str) -> str:
        return re.sub(r"\W+", " ", re.sub(r"\[[^]]*\]$", "", text)).strip().lower()

    changed = reply.get("change") if isinstance(reply.get("change"), dict) else {}
    for number, text in changed.items():
        n = int(number) - 1 if str(number).isdigit() else -1
        if 0 <= n < len(facts) and (text := clean(text)) and plain(text) != plain(facts[n]):
            changes.append(f"changed {facts[n]!r} to {text!r}")
            known[n] = f"{text} [{day}]"

    drop = {int(n) - 1 for n in re.findall(r"\d+", str(reply.get("forget") or ""))}
    drop = {n for n in drop if 0 <= n < len(known)}
    said = " ".join(text for role, text in turns if role == "user")
    everything = re.search(r"\b(everything|all|anything)\b", said, re.IGNORECASE)
    if len(drop) > max(5, len(known) // 3) and not everything:
        logger.warning(f"Not forgetting {len(drop)} things at once without being asked to")
        drop = set()
    if drop and not any(role == "user" and (FORGET.search(text) or OVER.search(text)) for role, text in turns):
        logger.info(f"Nothing is forgotten, because the user did not ask for it: {len(drop)}")  # they cancelled a reminder, say
        drop = set()
    for n in sorted(drop):
        changes.append(f"forgot {known[n]!r}")
        known[n] = None

    # Notes on earlier calls that share a word with what was forgotten go as well.
    gone = topics(" ".join(facts[n] for n in drop if n < len(facts)))
    for n in range(len(facts), len(known)):
        if known[n] and gone & topics(known[n]):
            changes.append(f"forgot {known[n]!r}")
            known[n] = None

    new_facts = [text for text in known[: len(facts)] if text]
    new_calls = [text for text in known[len(facts) :] if text]
    have = {plain(text) for text in new_facts}
    added = reply.get("add") if isinstance(reply.get("add"), list) else []
    for new in added:
        if not isinstance(new, dict) or not stated(str(new.get("words") or ""), turns):
            logger.info(f"Not saved, because the user did not clearly say it: {new}")
            continue
        text = clean(new.get("fact") or "")
        if text and plain(text) not in have:
            have.add(plain(text))
            new_facts.append(f"{text} [{day}]")
            changes.append(f"added {text!r}")
    # A note such as "asked to forget their sister" would keep what should go.
    if not drop and (about := clean(reply.get("call") or "")):
        new_calls.append(f"{day}, {when:%I:%M %p}: {about}")
        changes.append(f"call: {about}")
    return new_facts, new_calls[-KEEP_CALLS:], changes
