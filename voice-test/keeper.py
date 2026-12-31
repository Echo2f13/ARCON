"""The keeper: a second model that watches the conversation and remembers what the user asked for.

The main model answers; this one only reads along afterwards and keeps a short list of what is still open: a wish that got lost in
a long sentence, a "do that later", a promise ARCON made and did not keep. The list reminds the main model with every message, and
in the next quiet moment ARCON asks whether it should do what is open. "What's still open?" reads the list, "forget about the trains"
takes something off it.

What is private never goes to the cloud (lookup.without_private); a wish that was hidden this way is simply not on the list.
"""

import asyncio
import json
import re
import time

from loguru import logger

import butler
import lookup
import vault
from skills import Skill, Turns, bare, shape

STATE = vault.STATE / "open.json"
KEEP = 3 * 86400  # seconds after which something open is forgotten
QUIET = 6  # seconds of silence before it is brought up
# Only a message like this can leave something open: several wishes, a "later", or a promise in the answer. A lone "pause" can't.
SEVERAL = re.compile(r"\b(?:and|also|then|plus|too|as well|after that|afterwards|later|first|before|when you're done|don't forget|remember|oh|another thing|besides|while you(?:'re| are) at it|by the way)\b|[.;?!,]\s+\w+ \w+", re.I)
PROMISE = re.compile(r"\b(?:i'll|i will|i'm going to|let me|i can do that (?:after|later)|i'll get (?:back )?to)\b", re.I)
CLOSED = re.compile(r"\b(?:forget|leave|drop|skip|never ?mind|not needed|no need|did (?:it|that) (?:myself|already)|done already|already done)\b", re.I)

ASK = """\
You keep the list of what a user asked their voice assistant ARCON for and what is still open. You get the open list, the newest message, what the assistant did, and what it answered. Answer only with JSON:
{"new": [{"what": "...", "command": "...", "later": false}], "closed": [numbers]}

new: only what the user clearly asked to be done in the newest message and that was neither done, nor answered, nor refused, nor asked back about, nor begun; or what the assistant promised to do later without setting it up.
- Questions that got an answer are not open, even if the answer was short. "I can't do that" closes a wish too.
- Something the assistant works on in the background, a reminder, an alarm or a plan that was set is not open.
- Wishes for the future with a time are only open if no reminder or plan was made for them.
- What the user only tells about themselves, their plans or other people is not a wish. Neither is what they took back.
- When in doubt, it is not open. Most messages leave nothing open.
what: a few words that finish the sentence "Still open is ...", like "looking up trains to Pune for Friday". command: the wish as a full request that makes sense alone, like "Look up trains from Hyderabad to Pune for Friday."
later: true if the user said that it is for later or not now.
closed: numbers of the open list that were done now, or that the user no longer wants."""


class Ledger:
    listed = -1e9  # when it was read to them last

    def __init__(self):
        self.read()

    def read(self):
        try:
            self.items = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = []

    def open(self) -> list[dict]:
        return [i for i in self.items if i["at"] > time.time() - KEEP * (5 if i.get("theirs") else 1)]

    def keep(self, items: list[dict]):
        self.items = items[-12:]
        STATE.parent.mkdir(parents=True, exist_ok=True)
        part = STATE.with_suffix(".part")
        part.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
        part.replace(STATE)

    def close(self, items: list[dict]):
        gone = [i["at"] for i in items]
        self.keep([i for i in self.items if i["at"] not in gone])


ledger = Ledger()


def worth(asked: str, answered: str) -> bool:
    """Whether the keeper has to read this at all."""
    return len(asked.split()) > 6 and bool(SEVERAL.search(asked)) or bool(PROMISE.search(answered.replace("’", "'"))) or bool(ledger.open()) and len(asked.split()) > 2


def alike(one: str, two: str) -> bool:
    a, b = ({w[:5] for w in re.findall(r"\w{3,}", t.lower())} - {"looki", "the", "for", "and"} for t in (one, two))
    return bool(a and b) and len(a & b) >= 0.6 * min(len(a), len(b))


async def read(asked: str, did: list[str], answered: str, going: list[str]) -> tuple[list[dict], list[dict]]:
    """(what is newly open, what of the list is closed)."""
    listed = ledger.open()
    text = "The open list:\n" + ("\n".join(f"{n}. {i['command']}" for n, i in enumerate(listed, 1)) or "(empty)")
    text += f"\n\nThe newest message of the user: {asked}\n\nWhat the assistant did:\n" + ("\n".join(f"- {d[:260]}" for d in did) or "- nothing, it only answered")
    if going:
        text += "\n\nIt works on this in the background: " + "; ".join(going)
    text += f"\n\nIts answer: {answered[:900] or '(silent)'}"
    raw = json.loads(await lookup.ask_cloud([{"role": "system", "content": ASK}, {"role": "user", "content": text}], 12, 260, "json", later=True))
    new = [{"what": str(n.get("what", "")).strip(" ."), "command": str(n.get("command", "")).strip(), "later": n.get("later") is True} for n in raw.get("new", []) if isinstance(n, dict)]
    new = [n for n in new if n["what"] and len(n["command"].split()) > 1 and not any(alike(n["command"], i["command"]) for i in listed) and not any(alike(n["command"], g) for g in going)]
    if answered.rstrip().endswith("?"):
        new = []  # ARCON asked something back; the wish goes on with their answer
    # What it names has to be in the user's own words, or ARCON has promised it: models like to invent a next step.
    new = [n for n in new if alike(n["command"], f"{asked} {answered}")]
    closed = [listed[n - 1] for n in raw.get("closed", []) if isinstance(n, int) and 0 < n <= len(listed)]
    # And nothing is crossed off that was not talked about: "it", "that" and "forget the rest" mean the list, five times nine does not.
    about = " ".join([asked, *did, answered])
    closed = [i for i in closed if alike(i["command"], about) or re.search(r"\b(?:it|that|this|them|both|all|rest|everything|list|never ?mind|forget)\b", asked, re.I)]
    return new[:3], closed


async def after(asked: str, did: list[str], answered: str, going: list[str], brain) -> None:
    """After an answer: bring the list up to date, and offer what got lost once it is quiet."""
    if not lookup.CLOUD or not worth(asked, answered):
        return
    try:
        new, closed = await read(asked, did, answered, going)
    except Exception as e:
        logger.warning(f"The keeper could not read along: {type(e).__name__}")
        return
    if not new and not closed:
        return
    kept = [i for i in ledger.open() if i not in closed]
    items = [n | {"at": time.time() + k / 1000, "told": False} for k, n in enumerate(new)]
    ledger.keep([*kept, *items])
    logger.info(f"The keeper: {len(items)} new, {len(closed)} done, {len(ledger.items)} open")
    if lost := [i for i in items if not i["later"]]:
        await offer(lost, brain)
    if later := [i for i in items if i["later"]]:  # not now, as they said; with the next news
        await butler.tell(words(later) + " Say \"go on with it\", and I'll do that.", "later", "tasks")


async def offer(items: list[dict], brain, patience: float = 90):
    """Bring it up in this call as soon as nobody talks; if that is not possible, the next good moment does."""
    heard, end = brain.heard, time.monotonic() + patience
    while time.monotonic() < end:
        await asyncio.sleep(0.5)
        if brain.heard > heard + 25 or brain not in butler.calls:
            break  # the talk went on about something else, or they hung up
        if not brain._busy and time.monotonic() - max(brain.heard, getattr(brain, "voice_ends", 0)) > QUIET and not any(s.asked for s in brain._skills):
            items = [i for i in items if i in ledger.items]  # it may be done by now
            if not items:
                return
            skill = next((s for s in brain._skills if isinstance(s, Keeper)), None)
            for i in items:
                i["told"] = True
            ledger.keep(ledger.items)
            if skill and await brain.remind(words(items) + " Shall I do that now?", gentle=True):
                skill.question = {"do": "go_on", "which": ""}
                skill.offered = items
            return
    if items := [i for i in items if i in ledger.items]:
        await butler.tell(words(items) + " Say \"go on with it\", and I'll do that.", "later", "tasks")


def words(items: list[dict]) -> str:
    what = [i["what"][0].lower() + i["what"][1:] if not i["what"][:2].isupper() else i["what"] for i in items]
    return f"{'One thing is' if len(what) == 1 else 'Some things are'} still open: {what[0] if len(what) == 1 else ', '.join(what[:-1]) + ' and ' + what[-1]}."


def bring_up(now: float | None = None) -> str:
    """What they left for "later, no rush" some hours ago, once every two days, for butler.py."""
    now = now or time.time()
    due = [i for i in ledger.open() if i.get("theirs") and now - i["at"] > 4 * 3600 and now - i.get("said", 0) > 2 * 86400]
    if not due:
        return ""
    for i in due:
        i["said"] = now
    ledger.keep(ledger.items)
    what = [i["what"][0].lower() + i["what"][1:] for i in due]
    return f"No rush, but you wanted to {what[0] if len(what) == 1 else ', '.join(what[:-1]) + ' and ' + what[-1]}."


def for_brain() -> str:
    """The reminder for the main model."""
    items = ledger.open()
    return f"Still open from before, in case it comes up (don't bring it up yourself): {'; '.join(i['command'] for i in items[-4:])}" if items else ""


# -- asking for the list ----------------------------------------------------------------------------

LIST = re.compile(r"(?:what(?:'s| is) (?:still )?(?:open|left|pending)|what (?:did i|have i) ask(?:ed)?(?: you)?(?: for)? that you (?:haven't|didn't|have not|did not) (?:done?|do)(?: yet)?|(?:is there |do you have )?anything (?:still )?(?:open|left to do|pending)|did you forget (?:anything|something)|have you forgotten (?:anything|something))(?: from (?:before|earlier))?(?: for me)?", re.I)
GO_ON = re.compile(r"(?:go (?:on|ahead) with (?:it|that|them)|do (?:what(?:'s| is)|the things? that(?:'s| is| are)) (?:still )?open)", re.I)
DROP = re.compile(r"(?:forget|drop|leave|cancel|clear)\b (?:about )?(?:everything|all|what(?:'s| is)|the (?:things|list|rest)|whatever is)(?: that(?:'s| is| are))? (?:still )?(?:open|pending)", re.I)


DONE = re.compile(r"(?=.*\b(?:done|finished|sorted|taken care|did|off|out)\b)(?:(?:okay|yes|arcon|oh)\W+)*(?:that(?:'s| is)|it(?:'s| is)|this is|they(?:'re| are)|i(?:'ve| have)? (?:already )?did (?:that|it)|i(?:'ve| have) done (?:that|it)|already)(?: (?:already|all|both))?(?: (?:done|finished|sorted|taken care of))?(?: now| already)?(?:,? (?:so )?(?:you can |please )?(?:forget (?:it|that|them)|take (?:it|that|them) off(?: the list| your list)?|cross (?:it|that|them) (?:off|out)))?", re.I)
# "Remind me later to look at it", "some day I have to call them, no rush": no time, so no reminder, but it is not forgotten.
VAGUE = r"(?:later(?: on)?|sometime|some time|some ?day|at some point|eventually|one of these days|when(?:ever)? (?:i have|there(?:'s| is)) time)"
SOMETIME = re.compile(rf"(?:please )?(?:remind me|don't let me forget|remember)(?: {VAGUE})(?: that i (?:have|need|want))?,? to (?P<what>.{{4,120}}?)(?:,? (?:no (?:rush|hurry)|it'?s not urgent|not urgent))?", re.I)
NO_RUSH = re.compile(rf"(?:please )?(?:remind me|don't let me forget|i (?:have|need))(?: {VAGUE})? to (?P<what>(?!.*\b(?:tomorrow|tonight|today|at \d|in \d|on (?:mon|tues|wednes|thurs|fri|satur|sun)day)\b).{{4,120}}?)(?:,? {VAGUE}(?:,? (?:no (?:rush|hurry)|not urgent))?|,? (?:no (?:rush|hurry)|(?:it'?s )?not urgent))", re.I)


class Keeper(Skill):
    SHAPE = shape(do=("list", "go_on", "drop", "none"), which=str)

    def __init__(self):
        super().__init__()
        self.offered: list[dict] = []

    def plain(self, text: str) -> dict | None:
        said = bare(text).replace("’", "'")
        if m := (SOMETIME.fullmatch(said) or NO_RUSH.fullmatch(said)):
            return {"do": "keep", "which": (m["what"]).strip(" ,.")}
        if DONE.fullmatch(said) and ledger.open() and (len(ledger.open()) == 1 or time.monotonic() - ledger.listed < 180):
            return {"do": "done", "which": ""}
        do = "list" if LIST.fullmatch(said) else "drop" if DROP.fullmatch(said) and ledger.open() else "go_on" if GO_ON.fullmatch(said) and any(i["told"] for i in ledger.open()) else ""
        return {"do": do, "which": ""} if do else None

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        if self.question and re.match(r"\W*(?:no|nope|nah|leave|drop|forget|never ?mind)\b", turns[-1][1], re.I):
            ledger.close(self.offered)  # "no" to the offer: it is not open any more
        return await super().handle(turns, sure)

    async def _out(self, want: dict, turns: Turns, rest: str) -> tuple[str, str, str]:
        if want["do"] != "go_on":
            return await super()._out(want, turns, rest)
        items = [i for i in self.offered if i in ledger.items] or [i for i in ledger.open() if i["told"]]
        if not items:
            return "Nothing is open any more.", rest, ""
        ledger.close(items)
        self.offered = []
        return "Very good.", " ".join([" ".join(i["command"].rstrip(".") + "." for i in items), rest]).strip(), ""  # done like a message of theirs

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        items = ledger.open()
        if want["do"] == "done":
            ledger.close(items)
            return "Good. It's off the list." if len(items) == 1 else "Good. They're off the list.", ""
        if want["do"] == "keep":
            what = re.sub(r"\bmy\b", "your", re.sub(r"\bme\b", "you", want["which"]))
            what = what[:1].upper() + what[1:]
            if not any(alike(what, i["what"]) for i in items):
                ledger.keep([*ledger.items, {"what": what, "command": f"Remind me to {want['which']}", "at": time.time(), "told": False, "theirs": True}])
            return "On the list. I'll bring it up at a good moment.", ""
        if want["do"] == "drop":
            ledger.close(items)
            return "Done. The list is empty.", ""
        if not items:
            return "Nothing is open. Everything you asked for is done.", ""
        for i in items:
            i["told"] = True
        ledger.listed = time.monotonic()
        if not (mine := [i for i in items if not i.get("theirs")]):
            return words(items) + (" Tell me when it's done." if len(items) == 1 else " Tell me when they're done."), ""
        self.question, self.offered = {"do": "go_on", "which": ""}, mine
        if len(mine) < len(items):
            return words(items) + f" Shall I do {'mine' if len(mine) == 1 else 'my part'} now?", ""
        return words(items) + (" Shall I do it now?" if len(items) == 1 else " Shall I do them now?"), ""
