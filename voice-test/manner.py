"""ARCON's manners: a butler with a dry sense of humour. How it greets, and the "sir" in everything its own code says.

What the brain says in its own words is told to do the same in SOUL.md; what code says goes through address() or by_itself().
The user can change it: "call me boss", "stop calling me sir", "be serious", "you can joke again".
"""

import json
import random
import re
from datetime import datetime

import vault
from skills import Skill, Turns, bare

STATE = vault.STATE / "manner.json"
AGAIN = 3 * 3600  # seconds after which a new call is greeted with the time of day again

# -- what the user wants ---------------------------------------------------------------------------


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _keep(**new):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(_state() | new), encoding="utf-8")


def title() -> str:
    """What they are called: "sir", unless they wanted something else. Empty: nothing."""
    return _state().get("title", "sir")


def humour() -> int:
    """0 none, 1 a little, 2 as usual, 3 more."""
    kept = _state()
    return kept.get("humour", 2) if kept.get("jokes", True) else 0


def jokes() -> bool:
    return humour() > 0


def for_brain() -> str:
    """What differs from SOUL.md, for the brain and the models that write a spoken report."""
    notes = []
    if (name := title()) != "sir":
        notes.append(f'The user wants to be called "{name}", never "sir"' if name else 'The user does not want to be called "sir" or anything like it')
    if not jokes():
        notes.append("The user wants no jokes or witty remarks at the moment")
    elif (level := humour()) != 2:
        notes.append("The user wants less humour: a dry remark only now and then, in about one of ten answers" if level == 1 else "The user wants more humour: a dry remark in about every third answer, still never about anything sad, urgent, health or money")
    return ". ".join(notes)


# -- greeting --------------------------------------------------------------------------------------


def time_of_day(now: datetime) -> str:
    return "Good morning" if 4 <= now.hour < 12 else "Good afternoon" if 12 <= now.hour < 17 else "Good evening"


def greeting(now: datetime | None = None, news: bool = False, keep: bool = True) -> str:
    """The first words of a call: short. The time of day the first time, a word or two when they are back soon.

    news: something is told right after it.
    """
    now, name = now or datetime.now(), title()
    last, part = _state().get("greeted", 0), time_of_day(now)
    soon = now.timestamp() - last < AGAIN and last and time_of_day(datetime.fromtimestamp(last)) == part
    if keep:
        _keep(greeted=now.timestamp())
    sir = f", {name}" if name else ""
    if not soon:
        if now.hour < 4 and jokes() and not news:
            return random.choice([f"Good evening{sir}. Or good morning, strictly speaking.", f"Still up{sir}?", f"Good evening{sir}."])
        return f"{part}{sir}."
    if now.timestamp() - last < 90:  # the call broke off, or they closed it by mistake
        return f"Yes{sir}?"
    return random.choice([f"Welcome back{sir}.", f"At your service{sir}.", f"Yes{sir}?", f"I'm here{sir}."])


GREETS = re.compile(r"\b(?:hi|hello|hey|yo|greetings|good (?:morning|afternoon|evening|day)|good ?night|i'm (?:back|up|home|here)|just woke up)\b", re.I)
OPENS = re.compile(r"\s*Good (?:morning|afternoon|evening)((?:,? \w+){0,2})([.!])\s*")


def may_open(text: str) -> bool:
    """Whether these first letters of an answer may still become a greeting."""
    return len(text) < 45 and bool(re.match(r"\s*(?:G|Go|Goo|Good|Good (?:[mae]\w*)?(?:,? [\w.]*){0,2})$", text) or not text.strip())


def opening(text: str, asked: str, now: datetime | None = None) -> str:
    """The brain greets in the middle of a talk now and then, and at seven in the morning with "Good evening"."""
    if not (m := OPENS.match(text)):
        return text
    if GREETS.search(asked):
        return f"{time_of_day(now or datetime.now())}{m[1]}{m[2]} {text[m.end():]}".rstrip()
    if not (rest := text[m.end():]):
        return f"{time_of_day(now or datetime.now())}{m[1]}{m[2]}"  # better than nothing at all
    return rest[:1].upper() + rest[1:]


# -- "sir" in what code says -----------------------------------------------------------------------

PLAIN = {  # one word is not much of an answer for a butler
    "okay.": ["Very good{}.", "As you wish{}.", "Of course{}."],
    "yes?": ["Yes{}?", "{}?", "At your service{}."],
    "done.": ["Done{}.", "All done{}."],
    "i'm here.": ["Here{}.", "Always{}.", "At your service{}."],
    "okay, i won't.": ["Very good{}. I'll leave it.", "As you wish{}. I'll leave it."],
}
# Where the first sentence ends: not in "9 a.m. today", "Dr. Rao", "2.5" or "St. John".
END = re.compile(r"(?<![A-Z])(?<!\b[ap]\.m)(?<!\b(?:Dr|Mr|St|No|vs|Rs))(?<!\b(?:Mrs|Ltd|etc|Inc|Pvt))([.!?]+)(?=\s|$)")
# Words that lose their capital after "Sir, ". Names keep it.
SMALL = re.compile(r"(?:Your|The|A|An|It|It's|There|There's|This|That|That's|In|At|On|You|You're|You've|You have|Time|One|Two|Three|Someone|Somebody|Something|Nobody|Today|Tomorrow|Reminder|Please|While|When|No|My|We|Some|Two|Another|Nothing|All|Here|Here's|For|By|About|Just|Only|If|Shall|Don't|Rain|New)\b")


def _named(text: str) -> bool:
    return bool((name := title()) and re.search(rf"\b{re.escape(name)}\b", text, re.I))


def address(text: str) -> str:
    """ "Bluetooth is off." as a butler says it: "Bluetooth is off, sir." Only once, and never in words that are not ARCON's own."""
    name, plain = title(), text.strip()
    if lines := PLAIN.get(plain.lower()):
        said = random.choice(lines).format(f", {name}" if name else "")
        said = said.lstrip(", ")
        return text.replace(plain, said[:1].upper() + said[1:] if len(said) > 1 else "Yes?")
    if not name or _named(text) or not (end := END.search(text)):
        return text
    first = text[: end.start()]
    # Something read out, spoken in another language, or so long that "sir" would come out of nowhere.
    if len(first.split()) > 18 or re.search(r"[:\"\u201c\u201d\n<\[]|[^\x00-\u024f\u2018\u2019\u2013\u2014\u20ac\u20b9]", first) or not re.search(r"[a-z]$|[\d%)]$", first):
        return text
    return f"{first}, {name}{text[end.start():]}"


def by_itself(text: str) -> str:
    """Something ARCON says without being asked: "Sir, your battery is at 15 percent." """
    name = title()
    if not name or not text.strip() or _named(text[:160]):
        return text
    if greeted := re.match(r"\s*(Good (?:morning|afternoon|evening)|Welcome back)\b(?=[.,!])", text):
        return f"{text[: greeted.end()]}, {name}{text[greeted.end():]}"
    text = text.lstrip()
    if SMALL.match(text):
        text = text[0].lower() + text[1:]
    return f"{name[:1].upper()}{name[1:]}, {text}"


THANKED = ["My pleasure{}.", "Always{}.", "You're welcome{}.", "Any time{}."]
THANKED_DRY = ["It's what you built me for{}.", "I live to serve{}. Quite literally.", "Don't mention it{}. I'll log it all the same."]


def thanked() -> str:
    lines = THANKED + (THANKED_DRY if jokes() and random.random() < 0.35 else [])
    return random.choice(lines).format(f", {title()}" if title() else "")


# -- changing it by voice --------------------------------------------------------------------------

NAMES = r"sir|ma'?am|madam|miss|boss|chief|captain|master|commander|doctor|professor|my lord|your highness|your majesty|bro|dude|buddy|mate|friend"
CALL = re.compile(rf"(?:from now on )?(?:you (?:can|may|should|must) )?(?:always )?(?:call|address) me (?:as )?(?P<name>{NAMES})(?: again)?(?: from now on| instead| not \w+)*", re.I)
CALL_NOT = re.compile(rf"(?:from now on )?(?:stop|quit|don't|do not|no need to|you don't have to|no more) ?(?:call(?:ing)?|address(?:ing)?|saying)? ?(?:me )?(?:as )?(?:{NAMES})(?: anymore| any more| from now on)*", re.I)
SERIOUS = re.compile(r"(?:be (?:more )?serious|no (?:more )?(?:jokes|humou?r)|stop (?:joking|being (?:funny|sarcastic|witty))|(?:don't|do not) (?:joke|be (?:funny|sarcastic))|cut the (?:jokes|sarcasm|humou?r)|(?:turn|switch) (?:off )?(?:the |your )?humou?r(?: off| down)?)(?: anymore| from now on| with me)*", re.I)
FUNNY = re.compile(r"(?:be (?:more )?(?:funny|funnier|sarcastic|witty)|you (?:can|may) (?:joke|be funny)(?: again)?|(?:turn|switch) (?:on )?(?:the |your )?humou?r(?: back)?(?: on| up)?|(?:lighten|loosen) up)(?: again| a bit| a little)*", re.I)
MORE = re.compile(r"(?:(?:a (?:bit|little) )?more humou?r|be (?:a (?:bit|little) )?(?:funnier|wittier)|(?:turn|crank) up (?:the |your )?humou?r)(?: please)?", re.I)
LESS = re.compile(r"(?:(?:a (?:bit|little) )?less humou?r|fewer jokes|not so (?:funny|witty|many jokes)|(?:turn|tone) down (?:the |your )?(?:humou?r|jokes))(?: please)?", re.I)


class Manner(Skill):
    def plain(self, text: str) -> dict | None:
        request = bare(text)
        if m := CALL.fullmatch(request):
            return {"do": "call", "name": m["name"].lower()}
        for pattern, do in ((CALL_NOT, "nothing"), (LESS, "less"), (MORE, "more"), (SERIOUS, "serious"), (FUNNY, "funny")):
            if pattern.fullmatch(request):
                return {"do": do}
        return None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        if do == "call":
            _keep(title=want["name"])
            return f"Very good, {want['name']}.", ""
        if do == "nothing":
            _keep(title="")
            return "As you wish. I'll drop it.", ""
        if do in ("more", "less"):
            level = min(max(humour() + (1 if do == "more" else -1), 0), 3)
            same = level == humour()
            _keep(jokes=level > 0, humour=level or 1)
            return ["Very well. No remarks at all.", "A little less, then.", "Back to my usual self.", "That is as funny as I get." if same else "More it is. I accept no liability."][level], ""
        _keep(jokes=do == "funny", humour=2)
        name = f", {title()}" if title() else ""
        return (f"I'll keep a straight face{name}." if do == "serious" else f"Finally{name}. I had been saving some up."), ""
