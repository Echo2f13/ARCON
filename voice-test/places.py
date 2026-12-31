"""Places: what is near, how far it is, how long the way takes and when to leave. From OpenStreetMap, free and without an account.

It knows no traffic, and says so for longer drives. Places the user has named ("remember that home is ...") are kept on
this machine only.
"""

import asyncio
import json
import math
import re
from collections.abc import Callable
from datetime import datetime, timedelta

import httpx
from loguru import logger

import lookup
import pagefile
import vault
from reminders import clock_words, day_words, length_words
from skills import Skill, Turns, shape

STATE = vault.STATE / "places.json"
AGENT = {"User-Agent": "voice-assistant/1.0"}
home_city: Callable[[], str] = lambda: ""  # where the user lives; server.py puts it here
ROUTES = {"drive": "car", "cycle": "bike", "walk": "foot"}
# What people look for, as OpenStreetMap calls it.
KINDS = {
    "pharmacy": '"amenity"="pharmacy"', "medical shop": '"amenity"="pharmacy"', "chemist": '"amenity"="pharmacy"', "hospital": '"amenity"="hospital"', "clinic": '"amenity"~"clinic|doctors"', "doctor": '"amenity"~"clinic|doctors"', "dentist": '"amenity"="dentist"',
    "atm": '"amenity"="atm"', "bank": '"amenity"="bank"', "petrol": '"amenity"="fuel"', "gas station": '"amenity"="fuel"', "fuel": '"amenity"="fuel"', "charging": '"amenity"="charging_station"', "restaurant": '"amenity"="restaurant"', "food": '"amenity"~"restaurant|fast_food"',
    "cafe": '"amenity"="cafe"', "coffee": '"amenity"="cafe"', "bar": '"amenity"~"bar|pub"', "pub": '"amenity"~"bar|pub"', "bakery": '"shop"="bakery"', "supermarket": '"shop"="supermarket"', "grocery": '"shop"~"supermarket|convenience"', "mall": '"shop"="mall"', "bookshop": '"shop"="books"', "bookstore": '"shop"="books"',
    "gym": '"leisure"="fitness_centre"', "park": '"leisure"="park"', "swimming": '"leisure"="swimming_pool"', "cinema": '"amenity"="cinema"', "theatre": '"amenity"="theatre"', "library": '"amenity"="library"', "school": '"amenity"="school"', "college": '"amenity"~"college|university"',
    "police": '"amenity"="police"', "post office": '"amenity"="post_office"', "bus": '"highway"="bus_stop"', "metro": '"railway"="station"', "train": '"railway"="station"', "station": '"railway"="station"', "parking": '"amenity"="parking"', "toilet": '"amenity"="toilets"', "hotel": '"tourism"~"hotel|guest_house"',
    "temple": '"amenity"="place_of_worship"]["religion"="hindu"', "mosque": '"amenity"="place_of_worship"]["religion"="muslim"', "church": '"amenity"="place_of_worship"]["religion"="christian"', "museum": '"tourism"="museum"', "salon": '"shop"~"hairdresser|beauty"', "barber": '"shop"="hairdresser"',
}  # fmt: skip


def kept() -> dict[str, dict]:
    try:
        return json.loads(STATE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


async def find(name: str, near: tuple[float, float] | None = None) -> dict | None:
    """A place by its name: {"name", "lat", "lon", "text"}. The user's own names come first."""
    said = re.sub(r"^(the|my)\s+", "", name.strip(" .").lower())
    if own := kept().get(said):
        return own
    near = near or await _city()
    trouble: Exception | None = None
    services = (_nominatim, _photon)  # the first knows what is important, the second forgives bad spelling
    for service in (_airport, *services) if re.search(r"\bairport$", said) else services:
        try:
            if found := await service(name, near):
                return found
        except httpx.HTTPError as e:
            trouble = e
    if trouble:
        raise trouble
    return None


_cities: dict[str, tuple[float, float]] = {}


async def _city() -> tuple[float, float] | None:
    """Where the user's own city is: a name is looked for around there first."""
    if (city := home_city()) and city not in _cities:
        try:
            if found := await _nominatim(city, None):
                _cities[city] = found["lat"], found["lon"]
        except httpx.HTTPError:
            return None
    return _cities.get(city)


async def _nominatim(name: str, near: tuple[float, float] | None) -> dict | None:
    params = {"q": name, "format": "jsonv2", "limit": 5, "accept-language": "en", "addressdetails": 1}
    if near:
        params["viewbox"] = f"{near[1] - 0.4},{near[0] + 0.4},{near[1] + 0.4},{near[0] - 0.4}"
    reply = await lookup.web().get("https://nominatim.openstreetmap.org/search", params=params, headers=AGENT, timeout=8)
    reply.raise_for_status()
    if not (found := reply.json()):
        return None
    airport = "airport" in name.lower()
    best = next((f for f in found if airport and f.get("type") == "aerodrome"), found[0])
    about = best["address"]
    area = about.get("suburb") or about.get("neighbourhood") or about.get("village")
    city = about.get("city") or about.get("town") or about.get("county") or about.get("state_district")
    where = [w for w in dict.fromkeys([about.get("road"), area, city, about.get("state")]) if w and w != best["name"]]
    return {"name": best["name"] or name, "lat": float(best["lat"]), "lon": float(best["lon"]), "text": ", ".join(where[:3]), "country": about.get("country", "")}


async def _airport(name: str, near: tuple[float, float] | None) -> dict | None:
    """"Hyderabad airport" is not the bus depot of that name. Of several, the international one."""
    city = re.sub(r"\b(the|my|nearest|closest|international|domestic|airport)\b", "", name.lower()).strip() or home_city()
    if not city:
        return None
    params = {"q": city, "osm_tag": "aeroway:aerodrome", "limit": 6, "lang": "en"} | ({"lat": near[0], "lon": near[1]} if near else {})
    reply = await lookup.web().get("https://photon.komoot.io/api/", params=params, headers=AGENT, timeout=8)
    reply.raise_for_status()
    found = [f for f in reply.json()["features"] if f["properties"].get("name")]
    if not found:
        return None
    best = next((f for f in found if "international" in f["properties"]["name"].lower()), found[0])
    about, (lon, lat) = best["properties"], best["geometry"]["coordinates"]
    return {"name": about["name"], "lat": lat, "lon": lon, "text": ", ".join(filter(None, [about.get("state")])), "country": about.get("country", "")}


async def _photon(name: str, near: tuple[float, float] | None) -> dict | None:
    params = {"q": name, "limit": 1, "lang": "en"} | ({"lat": near[0], "lon": near[1]} if near else {})
    reply = await lookup.web().get("https://photon.komoot.io/api/", params=params, headers=AGENT, timeout=8)
    reply.raise_for_status()
    if not (found := reply.json()["features"]):
        return None
    about, (lon, lat) = found[0]["properties"], found[0]["geometry"]["coordinates"]
    where = dict.fromkeys(filter(None, [about.get("street"), about.get("district") or about.get("locality"), about.get("city") or about.get("county")]))
    return {"name": about.get("name") or name, "lat": lat, "lon": lon, "text": ", ".join(where), "country": about.get("country", "")}


def apart(a: dict, b: dict) -> float:
    """Metres as the crow flies."""
    x = math.radians(b["lon"] - a["lon"]) * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
    return math.hypot(x, math.radians(b["lat"] - a["lat"])) * 6371000


def far(metres: float) -> str:
    if metres < 950:
        return f"{max(round(metres / 50) * 50, 50)} metres"
    number = f"{metres / 1000:.1f}".removesuffix(".0") if metres < 9950 else f"{round(metres / 1000)}"
    return f"{number} kilometre{'s' * (number != '1')}"


PLAIN = re.compile(r"\b(shops?|stores?|pumps?|bunk|stations?|stands?|places?|centres?|centers?|good|best|cheap|nearest|closest|open|a|the|to|eat|stop|stops|medical|markets?|clubs?|machines?|points?|ev|electric|s|es)\b")


async def around(kind: str, place: dict, metres: int) -> list[dict]:
    """Places of a kind near another, the closest first."""
    said = kind.lower()
    word, tag = next(((w, t) for w, t in KINDS.items() if re.search(rf"\b{w}", said)), ("", None))
    if not tag or PLAIN.sub("", re.sub(rf"\b{word}\w*", "", said)).strip():  # "Karachi Bakery" is one bakery, not any
        safe = re.sub(r'["\\\[\](){}.*+?^$|]', "", said)[:40]
        tag = f'"name"~"{safe}",i'
    question = f'[out:json][timeout:12];nwr(around:{metres},{place["lat"]:.5f},{place["lon"]:.5f})[{tag}]["name"];out center 80;'
    reply = await lookup.web().post("https://overpass-api.de/api/interpreter", data={"data": question}, headers=AGENT, timeout=14)
    reply.raise_for_status()
    found = []
    for item in reply.json()["elements"]:
        spot = item.get("center") or item
        if "lat" in spot:
            tags = item["tags"]
            found.append({"name": tags.get("name:en") or tags["name"], "lat": spot["lat"], "lon": spot["lon"], "text": tags.get("addr:street", ""), "hours": tags.get("opening_hours", "")})
    best: dict[str, dict] = {}
    for spot in sorted(found, key=lambda s: apart(place, s)):
        best.setdefault(spot["name"].lower(), spot)
    return list(best.values())


async def way(a: dict, b: dict, how: str) -> tuple[float, float]:
    """(seconds, metres) of the way. Raises ValueError if there is none."""
    reply = await lookup.web().get(
        f"https://routing.openstreetmap.de/routed-{ROUTES[how]}/route/v1/driving/{a['lon']:.5f},{a['lat']:.5f};{b['lon']:.5f},{b['lat']:.5f}", params={"overview": "false"}, headers=AGENT, timeout=10
    )
    if reply.status_code == 400:
        raise ValueError("I find no way between those two.")
    reply.raise_for_status()
    route = reply.json()["routes"][0]
    return route["duration"], route["distance"]


def takes(seconds: float) -> str:
    return length_words(max(round(seconds / 300) * 300 if seconds > 1800 else round(seconds / 60) * 60, 60))


pagefile.card("Places", ("save",), "remembers where a place of theirs is", undo=False)


class Places(Skill):
    SHAPE = shape(do=str, what=str, place=str, start=str, how=str, by=str)

    def __init__(self):
        super().__init__()
        self._found: list[dict] = []

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Places: {want['do']}")
        try:
            return await {"near": self._near, "way": self._way, "where": self._where, "save": self._save}[want["do"]](want), ""
        except httpx.HTTPError as e:
            logger.warning(f"Places: {type(e).__name__}")
            return "The map service doesn't answer just now.", ""

    async def _start(self, name: str) -> dict:
        """Where they begin: the place they say, or their home, or their city."""
        name = name.strip()
        if name and not re.fullmatch(r"(here|me|my place|my location|home|my home)", name, re.I):
            if not (place := await find(name)):
                raise ValueError(f"I can't find {name} on the map.")
            return place
        if home := kept().get("home"):
            return home
        raise ValueError("Where do you start? You can also tell me once where your home is, and I'll remember it.")

    async def _near(self, want: dict) -> str:
        try:
            start = await self._start(want["place"] or want["start"])
        except ValueError as e:
            raise ValueError("Near which place? If you tell me once where your home is, I'll look around there." if str(e).startswith("Where do you start") else str(e)) from None
        what = want["what"].strip(" .") or "something"
        kinds = [what] + [w for w in KINDS if re.search(rf"\b{w}", what.lower())][:1]
        for kind, metres in [(k, m) for k in dict.fromkeys(kinds) for m in (1500, 6000, 20000)]:
            self._found = await around(kind, start, metres)
            if self._found:
                break
        if not self._found:
            return f"I find no {what} near {start['name']} on the map."
        said = []
        for spot in self._found[:3]:
            hours = ", open all day and night" if spot["hours"] == "24/7" else ""
            said.append(f"{spot['name']}, {far(apart(start, spot))} away{hours}")
        at = "you" if start.get("own") else start["name"]
        return f"The closest to {at} is {said[0]}." + (f" Then {' and '.join(said[1:])}." if said[1:] else "")

    async def _way(self, want: dict) -> str:
        how = want["how"] if want["how"] in ROUTES else "drive"
        start = await self._start(want["start"])
        goal = next((s for s in self._found if s["name"].lower() == want["place"].lower()), None) or await find(want["place"] or "nowhere", (start["lat"], start["lon"]) if self._found else None)
        if not goal:
            raise ValueError(f"I can't find {want['place'] or 'that'} on the map.")
        if apart(start, goal) > 4_000_000:
            return f"{goal['name']} is about {round(apart(start, goal) / 100_000) * 100:,} kilometres from {start['name']}, as the crow flies. That's one for a plane."
        seconds, metres = await way(start, goal, how)
        verb = {"drive": "by car", "cycle": "by bike", "walk": "on foot"}[how]
        begin = "home" if start.get("own") == "home" else start["name"]
        say = f"From {begin} to {goal['name']} it is {far(metres)}, about {takes(seconds)} {verb}{', without traffic' if how == 'drive' and metres > 3000 else ''}."
        if match := re.fullmatch(r"(?:(\d{4}-\d\d-\d\d)[ T])?(\d\d?):(\d\d)", want["by"].strip()):
            now = datetime.now()
            there = (datetime.fromisoformat(match[1]) if match[1] else now).replace(hour=int(match[2]) % 24, minute=int(match[3]), second=0, microsecond=0)
            there += timedelta(days=1) if there < now and not match[1] else timedelta()
            spare = 1.3 if how == "drive" else 1.05  # for traffic
            leave = there - timedelta(seconds=seconds * spare + 300)
            leave -= timedelta(minutes=leave.minute % 5, seconds=leave.second)
            if leave <= now:
                return f"{say} To be there at {clock_words(there)} you should leave right now."
            day = "" if leave.date() == now.date() else f" {day_words(leave.date(), now)}"
            say += f" To be there at {clock_words(there)}, leave{day} at {clock_words(leave)}{', which leaves some room for traffic' if how == 'drive' else ''}."
        return say

    async def _where(self, want: dict) -> str:
        if not (place := await find(want["place"] or want["what"])):
            return f"I can't find {want['place'] or 'that'} on the map."
        return f"{place['name']} is in {place['text'] or place.get('country') or 'a place without a name'}." + (f" That's in {place['country']}." if place.get("country") and place["country"] not in place["text"] and place["text"] else "")

    async def _save(self, want: dict) -> str:
        name = re.sub(r"^(the|my)\s+", "", want["what"].strip(" .").lower()) or "home"
        if not (place := await find(want["place"])):
            return f"I can't find {want['place']} on the map. Tell me a street or a well known place close by."
        places = kept() | {name: place | {"own": name}}
        await asyncio.to_thread(pagefile.write, STATE, json.dumps(places, ensure_ascii=False))
        return f"Okay, {'your home' if name == 'home' else name} is at {place['name']}{', ' + place['text'] if place['text'] and place['text'] != place['name'] else ''}."
