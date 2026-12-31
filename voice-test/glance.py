"""The time, the date and the weather at home, answered by code alone.

These are asked most, and the numbers are here already. The free cloud model needs 2 to 6 seconds for them, more when it is
busy. Only plain questions count: "What time is it?", "Will it rain tomorrow?". Everything else is read by the model.
"""

import re
from collections.abc import Callable
from datetime import datetime

import lookup
import manner
from skills import Skill, Turns, bare

DAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
ASKED = r"(?:(?:tell me|do you know|say) )?"
END = r"(?: please)?\W*"
WHEN = rf"(?: (?:outside|out there|here|at home))?(?: (?:like|looking))?(?: (?:outside|out there|here))?(?: (?P<when>(?:right )?now|today|tomorrow|(?:on )?(?:{DAYS})))?"
TIME = re.compile(rf"{ASKED}(?:what(?:'s| is) the (?:current |exact )?time|what time (?:is it|it is)|(?<=me )the time)(?: (?:(?:right )?now|currently))?{END}", re.I)
DATE = re.compile(rf"{ASKED}(?:what(?:'s| is) (?:the |today's )date|what (?:day|date)(?: of the week)? (?:is (?:it|today)|it is)|what(?:'s| is) today)(?: today)?{END}", re.I)
WEATHER = re.compile(rf"{ASKED}(?:how(?:'s| is| will) the weather(?: be| going to be)?|what(?:'s| is| will) the weather(?: be| going to be)?(?: like)?){WHEN}{END}", re.I)
WARM = re.compile(rf"{ASKED}(?:what(?:'s| is) the temperature|how (?:hot|cold|warm) (?:is it|will it be|it is)){WHEN}{END}", re.I)
RAIN = re.compile(rf"{ASKED}(?:(?:will it|is it (?:going to|gonna)) rain|is it raining|(?:do|should|will) i (?:need|take|bring|carry) (?:an|my) umbrella){WHEN}{END}", re.I)
NOW = re.compile(r"(.+?), .*?Now: (-?\d+) degrees Celsius, feels like (-?\d+), ([^,]+),")
PLACE = re.compile(r"\b(?:weather|rain\w*|umbrella|temperature|hot|cold|warm|forecast|degrees|sunny)\b", re.I)
CITY = re.compile(r"\b(?:in|to|at|for|from|near) (?!(?:January|February|March|April|May|June|July|August|September|October|November|December|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b)[A-Z][a-z]+")


def elsewhere(turns: Turns) -> bool:
    """Whether they just talked about the weather in some city, or about a journey: "Will it rain tomorrow?" may mean there."""
    return bool(PLACE.search(turns[-1][1])) and any(CITY.search(text) for _, text in turns[-7:-1])


def clock(now: datetime) -> str:
    hour, h = now.hour % 12 or 12, now.hour
    part = "at night" if h < 4 or h > 20 else "in the morning" if h < 12 else "in the afternoon" if h < 17 else "in the evening"
    name = manner.title()  # manner.address() leaves a sentence with a colon alone
    return f"It's {hour}:{now:%M} {part}{f', {name}' if name else ''}." if now.minute else f"It's {hour} o'clock."


def _day(text: str, when: str, today: datetime) -> tuple[str, dict] | None:
    """(the day as it is said, its numbers) from the forecast of lookup.py."""
    name = re.sub(r"^on ", "", when.lower())
    if name in ("", "now", "right now", "today", f"{today:%A}".lower()):
        name = "today"
    line = re.search(rf"^{name}: (?P<sky>[^,]+), high (?P<high>-?\d+), low (?P<low>-?\d+), chance of rain (?P<rain>\d+)%", text, re.I | re.M)
    if not line and name in DAYS.split("|") and (today.weekday() + 1) % 7 == DAYS.split("|").index(name):
        return _day(text, "tomorrow", today)
    if not line:
        return None
    numbers = {k: v.replace("-", "minus ") for k, v in line.groupdict().items()}
    return name if name in ("today", "tomorrow") else f"on {name.capitalize()}", numbers | {"rain": int(line["rain"])}


def weather(do: str, when: str, text: str, today: datetime) -> str:
    """One or two sentences about the weather, or "" if the forecast does not have it."""
    now, found = NOW.match(text), _day(text, when or "", today)
    if not now or not found:
        return ""
    (day, that), degrees, feels, sky = found, now[2], now[3], now[4]
    wet = any(w in sky for w in ("rain", "drizzle", "thunder", "snow"))
    degrees, feels = degrees.replace("-", "minus "), feels.replace("-", "minus ") if abs(int(feels) - int(degrees)) > 2 else ""
    if do == "rain":
        if day == "today" and wet:
            return {"rain": "It's raining right now.", "snow": "It's snowing right now."}.get(sky, f"There {'are' if sky.endswith('s') else 'is'} {sky} out there right now.")
        if (when or "").endswith("now"):
            return f"Not right now. The chance for today is {that['rain']} percent."
        chance = f"The chance of rain {day} is {that['rain']} percent."
        return ("No. " if that["rain"] < 20 else "Probably not. " if that["rain"] < 50 else "Quite likely. " if that["rain"] < 75 else "Yes. ") + chance
    if day == "today":
        first = f"It's {degrees} degrees" + (f", and feels like {feels}" if feels else "")
        if do == "warm":
            return f"{first}. Today goes up to {that['high']}."
        words = {"clear": "clear", "fog": "foggy"}.get(sky, sky)
        first = f"It's {degrees} degrees with {words}" if wet else f"It's {degrees} degrees and {words}"
        return f"{first}. The high today is {that['high']}, and the chance of rain is {that['rain']} percent."
    if do == "warm":
        return f"Up to {that['high']} degrees {day}, and {that['low']} at the coldest."
    words = {"fog": "foggy"}.get(that["sky"], that["sky"])
    verb = "brings" if any(w in words for w in ("rain", "drizzle", "thunder", "snow")) else "will be"
    who = day.capitalize() if day == "tomorrow" else day[3:]
    return f"{who} {verb} {words}, between {that['low']} and {that['high']} degrees. The chance of rain is {that['rain']} percent."


class Glance(Skill):
    def __init__(self, home: Callable[[], str]):
        super().__init__()
        self._home = home

    def plain(self, text: str) -> dict | None:
        said = " ".join(bare(text).split())
        if TIME.fullmatch(said):
            return {"do": "time"}
        if DATE.fullmatch(said):
            return {"do": "date"}
        if self._home():
            for do, words in (("weather", WEATHER), ("warm", WARM), ("rain", RAIN)):
                if m := words.fullmatch(said):
                    return {"do": do, "when": m["when"] or ("now" if "raining" in said.lower() else "")}
        return None

    async def answer(self, want: dict) -> str:
        now = datetime.now()
        if want["do"] == "time":
            return clock(now)
        if want["do"] == "date":
            return f"It's {now:%A}, {now.day} {now:%B}."
        forecast = await lookup.weather(self._home())
        said, sorry = weather(want["do"], want.get("when", ""), forecast, now), lookup.not_found(forecast)
        return f"{sorry} {said}".strip() or "I can't get the weather just now."

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        return await self.answer(want), ""
