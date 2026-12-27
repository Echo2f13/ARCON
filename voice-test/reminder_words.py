"""What the user's own words say about a reminder, read in code.

A model reads the whole request (reminders.py). But where it slipped, the wrong reminder was cancelled or "nine and a half
minutes" became 9:09. So lengths, impossible dates, several times in one sentence and which reminder is meant are checked here.
"""

import calendar
import re
from datetime import date

import calc
from verdict import AGAIN

TENS = {"ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
HALF_WORDS = re.compile(rf"\b(\d{{1,2}}) ({'|'.join(TENS)})(?:[ -]([1-9]))?\b(?! ?(?:minutes?|mins?|seconds?|hours?|days?|percent|%))")  # "6 thirty"


def digits(text: str) -> str:
    """Number words as digits, and "7:45" in one piece."""
    said = re.sub(r"(?<=\d) ?: ?(?=\d\d\b)", ":", calc.digits(text))
    return HALF_WORDS.sub(lambda m: f"{m[1]}:{TENS[m[2]] + int(m[3] or 0):02d}", said)


SIZES = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
SIZE = r"(?P<size>seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
LENGTH = re.compile(rf"\b(?P<n>\d+(?:\.\d+)?|half an?|an?|a couple of|a few)(?P<half> and (?:a |0\.5 ?)?half)?[ -]{SIZE}\b(?P<half2> and a half)?", re.I)
IN_YEARS = re.compile(r"\bin (?P<n>\d+|a|an) (?P<size>month|year)s?\b", re.I)
MONTHS = [m.lower() for m in calendar.month_name][1:]
MONTH = "|".join([*MONTHS, "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sept?", "oct", "nov", "dec"])
ON_DATE = re.compile(rf"\b(?:(?P<day>\d{{1,2}})(?: ?(?:st|nd|rd|th))?(?: of)? (?P<month>{MONTH})|(?P<month2>{MONTH})(?: the)? (?P<day2>\d{{1,2}})(?: ?(?:st|nd|rd|th))?)\b", re.I)
REPEATS = re.compile(r"\b(every|each|daily|weekly|monthly|yearly|hourly|annual(ly)?|weekdays|repeat\w*|always|keep reminding|(mon|tues|wednes|thurs|fri|satur|sun)days|mornings|evenings|nights)\b", re.I)
FORTNIGHT = re.compile(r"\b(?:every (?:other|second) (?P<day>\w+)|every (?:two|2) weeks|every fortnight|fortnightly|bi-?weekly)\b", re.I)
CANCELS = re.compile(r"\b(cancel\w*|delete|remove|clear|stop|forget|drop|kill|get rid|turn off|switch off|no longer|not any ?more|don't|do not|never ?mind|dismiss|skip|undo|off)\b", re.I)
ASKS = re.compile(r"\b(what|which|list|show|how (long|much|many)|do i have|any|read|tell me|check|when|left|is there|are there)\b", re.I)
ALL = re.compile(r"\b(all|every ?thing|every (?:single )?(?:one|reminder|alarm|timer)|both)\b", re.I)
EXCEPT = re.compile(r"\b(?:except(?: for)?|but not|apart from|besides|other than|but)\b(?P<but>.+)", re.I)
VAGUE = re.compile(r"\W*(?:please )?(?:can you |could you )?remind me(?: (?:about|of|to do) (?:it|that|this|something|the thing|a thing|things))?(?: please)?\W*", re.I)
LATER = re.compile(r"\b(in a (?:bit|while|moment|second)|later|soon|some ?time|eventually)\b", re.I)
COMMON = set("a an the my your our me i to for of at in on and or about that this it is be with one ones reminder reminders remind alarm alarms timer timers please cancel delete remove clear stop forget don't do not any more anymore move change make push postpone later earlier hour hours minute minutes from set all everything except but am pm o'clock tomorrow today tonight".split())  # fmt: skip


def seconds_in(text: str) -> int:
    """The length the words name: "nine and a half minutes", "an hour and 20 minutes". 0 if there is none."""
    total = 0.0
    for m in LENGTH.finditer(digits(re.sub(r"(?<=\w)-(?=[a-z])", " ", text, flags=re.I))):
        n = m["n"].lower()
        many = 0.5 if n.startswith("half") else {"a": 1, "an": 1, "a couple of": 2, "a few": 3}.get(n) or float(n)
        total += (many + bool(m["half"] or m["half2"]) / 2) * SIZES[m["size"][0].lower()]
    return round(total)


def shift(text: str) -> int:
    """Seconds to move a reminder by: "an hour later", "push it back by 10 minutes". 0 if they gave no such thing."""
    said = digits(text)
    length = seconds_in(said)
    if not length or re.search(r"\bin (?:an?|\d|half)", said) or not re.search(r"\b(later|earlier|sooner|back|forward|ahead|by|postpone|delay|up)\b", said):
        return 0
    return -length if re.search(r"\b(earlier|sooner|forward|ahead|up)\b", said) else length


def far_day(text: str, today: date) -> date | None:
    """The day for "in a year" or "in three months"."""
    if not (m := IN_YEARS.search(digits(text))):
        return None
    many = 1 if m["n"] in ("a", "an") else int(m["n"])
    months = today.month - 1 + many * (12 if m["size"].lower() == "year" else 1)
    year, month = today.year + months // 12, months % 12 + 1
    return date(year, month, min(today.day, calendar.monthrange(year, month)[1]))


def problem(text: str, today: date) -> str:
    """What cannot be about the time they said, as a question to them, or ""."""
    said = digits(text)
    if re.search(r"\byesterday\b|\blast (?:week|month|year|night)\b", said) and re.search(r"\bremind me\b", said):
        return "That day has already passed. When should I remind you?"
    if m := re.search(r"\b(?:at )?(\d{2,}) ?(o'? ?clock|[ap]\.?m\b)", said):
        if int(m[1]) > 24 or m[2][0] in "ap" and int(m[1]) > 12 and int(m[1]) != 24 and int(m[1]) > 23:
            return f"There is no {m[1]} o'clock. At what time?"
    if m := re.search(r"\bat (\d{1,2}):(\d\d)\b", said):
        if int(m[1]) > 24 or int(m[2]) > 59:
            return "I don't know that time. At what time?"
    if m := ON_DATE.search(said):
        day, name = int(m["day"] or m["day2"]), (m["month"] or m["month2"]).lower()
        month = next(i for i, full in enumerate(MONTHS, 1) if full.startswith(name[:3]))
        most = calendar.monthrange(today.year + (month < today.month), month)[1]
        if not 1 <= day <= most:
            return f"{MONTHS[month - 1].capitalize()} has only {most} days. On which day?"
    if m := re.search(r"\btimer (?:for|of) (\d+)$|\b(\d+) timer$", said.strip(" .!?")):
        return f"{m[1] or m[2]} minutes or seconds?"
    if re.search(r"\bwake me\b|\balarm\b", said) and re.search(r"\bmorning\b", said) and not re.search(r"\d", said):
        return "At what time?"
    if LATER.search(said) and not shift(said) and not re.search(r"\d", said) and not re.search(r"\b(morning|noon|afternoon|evening|night|tonight|tomorrow|day|week|month|year)\b", said):
        return "In how many minutes should I remind you?"
    return ""


TIME = r"(?:\d{1,2}(?::\d\d)?(?: ?[ap]\.?m\.?)?(?: ?o'clock)?|noon|midnight|half past \w+|quarter (?:past|to) \w+)"
TIMES = re.compile(rf"\b(?P<word>at|for|in) (?P<first>{TIME})(?P<unit> (?:seconds?|minutes?|mins?|hours?))?(?P<more>(?:,? (?:and |and also |and then |also )+(?:(?:at|for|in) )?{TIME}(?: (?:seconds?|minutes?|mins?|hours?))?|, {TIME}(?: (?:seconds?|minutes?|hours?))?)+)(?![:\d%])", re.I)
ONE_LENGTH = re.compile(r"\b(?:hours?|minutes?|mins?) and (?!(?:also|then|in|for|at)\b)[\w.]+ (?:minutes?|mins?|seconds?)\b(?<!hours)", re.I)  # "1 hour and 20 minutes"
TWO = re.compile(rf"(?P<ask>.*?\bremind me )(?P<to>to|about|that) (?P<one>.+? (?:at|in|on) (?:(?!\band\b).)+?),? and (?:also )?(?:remind me )?(?:(?:to|about|that) )?(?P<two>.+? (?:at {TIME}|in \w+ (?:seconds?|minutes?|hours?))(?: .*)?)", re.I)


def apart(text: str) -> list[str]:
    """One message for each reminder: "alarms for 7, 7:30 and 8", "to call mum at 5 and dad at 6"."""
    said = re.sub(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty)\b", lambda m: digits(m[0]), text, flags=re.I)
    if (m := TIMES.search(said)) and not ONE_LENGTH.search(m[0]) and re.search(r"\b(remind|alarms?|timers?|wake)\b", said, re.I):
        parts = re.split(r",\s*(?:and\s+)?|\s+and\s+", m["more"].strip(" ,"))
        times, units = [m["first"]], [m["unit"] or ""]
        for part in filter(None, (re.sub(r"^(?:(?:and|also|then|at|for|in)\s+)+", "", p.strip(), flags=re.I) for p in parts)):
            unit = re.search(r" (?:seconds?|minutes?|mins?|hours?)$", part, re.I)
            times.append(part[: unit.start()] if unit else part), units.append(unit[0] if unit else "")
        last = next((u for u in reversed(units) if u), "")
        half = re.search(r" ?[ap]\.?m\.?$", times[-1], re.I)  # "at 7 and 8 pm"
        times = [t if not half or re.search(r"[ap]\.?m", t, re.I) or not re.match(r"\d", t) else t + half[0] for t in times]
        return [f"{said[: m.start()]}{m['word']} {t}{u or last}{said[m.end() :]}" for t, u in zip(times, units)][:6]
    if m := TWO.fullmatch(said.strip(" .!?")):
        two = m["two"]
        name = re.split(r" (?:at|in|on) ", two)[0]
        verb = m["one"].split()[0]
        if m["to"].lower() == "to" and (len(name.split()) == 1 or re.match(r"(?:my|the|our|his|her)\b", name, re.I)):
            two = f"{verb} {two}"  # "and dad at 6"
        return [f"{m['ask']}{m['to']} {m['one']}", f"{m['ask']}{m['to']} {two}"]
    return [text]


LEAVE = re.compile(r"\W*(?:(?:no|oh|okay|ok|actually|um|ah|well)\b\W*)*(?:never ?mind|forget (?:it|that|about it)|leave (?:it|them|that)(?: alone)?|cancel (?:it|that)|don't bother|(?:neither|none)(?: of (?:them|those|these))?|nothing|no(?:pe)?|not now|stop|skip it|drop it)?(?: please| thanks?(?: you)?)?\W*", re.I)
OTHER = re.compile(r"\W*(?:what|who|whose|how|why|where|which|is|are|was|do|does|did|can|could|would|will|tell|play|open|close|search|show|turn|put|add|read|start|stop|pause|take|look|find|research|record|lock|run|good|thanks?|thank you)\b", re.I)
NAMES_WHEN = re.compile(r"\d|\b(noon|midnight|morning|afternoon|evening|night|tonight|today|tomorrow|half|quarter|an? (?:hour|minute|day|week)|mon|tues|wednes|thurs|fri|satur|sun|(?:mon|tues|wednes|thurs|fri|satur|sun)day|first|second|third|next|every|daily|minutes?|seconds?|hours?)\b", re.I)


def answers(question: str, text: str, names: list[str]) -> bool:
    """Whether the text answers this question about reminders. If not, they talk about something else."""
    if LEAVE.fullmatch(text) or AGAIN.fullmatch(text):
        return True
    if len(text.split()) > 16 or OTHER.match(text) and not re.match(r"\W*(?:is|will) ", text):
        return False
    if question.startswith("Which one") or question.startswith("You only have one"):
        return bool(ALL.search(text) or re.search(r"\b(first|second|third|last|yes|yeah|yep|sure|one|right|correct|exactly)\b", text, re.I) or any(fits(text, n) for n in names))
    if question.startswith("What should"):
        return True
    return bool(NAMES_WHEN.search(digits(text)))


def complete(question: str, request: str, answer: str) -> str:
    """The whole request, where question and answer fit together without a model. Otherwise ""."""
    said = digits(answer).strip(" .!?")
    if (m := re.fullmatch(r"(\d+) minutes or seconds\?", question)) and (unit := re.search(r"\b(seconds?|minutes?|hours?)\b", said)):
        return re.sub(rf"\b{m[1]}\b", f"{m[1]} {unit[0]}", digits(request).strip(" .!?"), count=1)
    if question.startswith("In how many minutes"):
        if m := re.fullmatch(r"(?:in |maybe |say |about )*(\d+)", said):
            said = f"{m[1]} minutes"
        if seconds_in(said):
            return LATER.sub(f"in {re.sub(r'^(?:in|maybe|say|about) ', '', said)}", request, count=1)
    return ""


BEFORE = re.compile(r"(?P<ask>.*?)\b(?P<long>(?:\d+(?:\.\d+)?|half an?|an?|a couple of)(?: and a half)? (?:minutes?|mins?|hours?|days?)) (?:before|ahead of) (?P<event>.+)", re.I)


def before(text: str) -> tuple[str, int] | None:
    """("Remind me about my flight at 6 pm tomorrow", 7200) for "Remind me 2 hours before my flight at 6 pm tomorrow"."""
    m = BEFORE.fullmatch(digits(text).strip(" .!?"))
    if not m or not re.search(r"\d|noon|midnight", m["event"]):
        return None
    what = re.search(r"\bto (?P<do>.+?)[ ,]*$", m["ask"])
    return (f"Remind me to {what['do']} {m['event']}" if what else f"Remind me about {m['event']}"), seconds_in(m["long"])


def words_of(text: str) -> set[str]:
    return {w.removesuffix("'s") for w in re.findall(r"[a-z0-9']+", text.lower())} - COMMON


def fits(text: str, name: str) -> int:
    """How many telling words of a reminder's name are in the text."""
    said = words_of(text)
    return sum(any(w == s or len(w) > 3 and len(s) > 3 and (w.startswith(s) or s.startswith(w)) for s in said) for w in words_of(name))


CLOCK = re.compile(r"\b(?:to|at|for|until|till|by|make it) (?:about |around )?(?:(?P<part>half past|quarter past|quarter to|half) )?(?P<h>\d{1,2})(?:(?:[:.]| )(?P<m>[0-5]\d))?(?! ?(?:minutes?|mins?|hours?|hrs?|seconds?|days?|weeks?|%|percent|:|\d))", re.I)


def clock_in(text: str) -> str:
    """The last clock time after "to" or "at", as HH:MM: "move the 3 pm one to half past four". "" if there is none."""
    said = re.sub(r"\bnoon\b", "12 pm", re.sub(r"\bmidnight\b", "12 am", digits(text)))
    found = [m for m in CLOCK.finditer(said) if int(m["h"]) <= 24 and int(m["m"] or 0) < 60]
    if not found:
        return ""
    m = found[-1]
    hour, minute = int(m["h"]) % 24, int(m["m"] or 0)
    if m["part"]:
        minute = {"half past": 30, "half": 30, "quarter past": 15, "quarter to": 45}[m["part"]]
        hour = (hour - 1) % 24 if m["part"] == "quarter to" else hour
    return f"{hour:02d}:{minute:02d}"


def among(text: str, names: list[str]) -> list[int]:
    """The ones they can mean: a timer is not a reminder, unless they say "everything"."""
    timers = [n for n, name in enumerate(names) if name.endswith("timer")]
    others = [n for n in range(len(names)) if n not in timers]
    timer, other = re.search(r"\btimers?\b", text, re.I), re.search(r"\b(?:reminders?|alarms?)\b", text, re.I)
    return timers if timer and not other else (others or timers) if other and not timer else [*range(len(names))]


DAY = re.compile(r"\b(today|tonight|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b", re.I)


def meant(text: str, names: list[str], chosen: list[int], times: list[tuple[int, int]] = (), latest: int | None = None) -> list[int] | None:
    """Which of these reminders they mean. None if that is not clear, so that ARCON asks instead of guessing.

    chosen: what the model thinks. times: hour and minute of each. latest: the one set or named just now.
    """
    text = digits(text)
    every = among(text, names)
    if ALL.search(text):
        if m := EXCEPT.search(text):
            keep = [n for n in every if fits(m["but"], names[n])]
            return [n for n in every if n not in keep] if keep else None
        return every
    if len(every) == 1 and not words_of(text) - PLACES:
        return every
    scores = {n: fits(text, names[n]) for n in every}
    if best := max(scores.values(), default=0):
        right = [n for n in every if scores[n] == best]
        return right if len(right) == 1 else [n for n in chosen if n in right][:1] if DAY.search(text) else None
    if words_of(text) - PLACES:
        return None  # they named something that is on no reminder
    if clock := re.search(r"\b(\d{1,2})(?::(\d\d))?\b(?! ?(?:minutes?|mins?|hours?|seconds?))", text):
        at = [n for n in every if n < len(times) and times[n][0] % 12 == int(clock[1]) % 12 and times[n][1] == int(clock[2] or 0)]
        if at:
            return at if len(at) == 1 else None
    if re.search(r"\b(it|that|this|that one|last|latest|newest|just)\b", text, re.I) and latest is not None:
        return [latest]
    for place, word in enumerate(("first|next|earliest", "second", "third", "fourth")):
        if re.search(rf"\b({word})\b", text, re.I):
            return every[place : place + 1] or None
    if re.search(r"\b(last|latest)\b", text, re.I):
        return every[-1:]
    return [n for n in chosen if n in every][:1] or None if DAY.search(text) else None


PLACES = set("first second third fourth last latest next newest earliest old other just 1 2 3 4 5 6 7 8 9 10 11 12 morning evening afternoon night monday tuesday wednesday thursday friday saturday sunday yes yeah no okay actually instead want need can could you now what for from half quarter past noon midnight 15 20 30 45 make by back forward up ahead sooner 00".split())

IS_SET = re.compile(r"\b(?:did you (?:really |actually )?(?:set|save|make|add|get)|(?:is|was) (?:it|that|the (?:\w+ )?(?:reminder|alarm|timer)|my (?:\w+ )?(?:reminder|alarm|timer)) (?:set|saved|on|there)|have you (?:set|saved))\b", re.I)
