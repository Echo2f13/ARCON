"""A thanks nobody said gets no answer, and an unknown town gets an honest one. The map and the forecast are stand-ins."""

import asyncio
import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import shared_path as base

import day
import glance
import lookup
import places
import server

ok = base.ok
MAP = {"Hyderabad": (17.4, 78.5), "Pune": (18.5, 73.9)}


async def net(request: httpx.Request) -> httpx.Response:
    q, host = request.url.params, request.url.host
    if "geocoding" in host:
        spot = MAP.get(q["name"])
        return httpx.Response(200, json={"results": [{"name": q["name"], "country": "India", "latitude": spot[0], "longitude": spot[1]}]} if spot else {})
    if "nominatim" in host:
        return httpx.Response(200, json=[])
    if "air-quality" in host:
        return httpx.Response(200, json={"current": {"us_aqi": 40, "pm2_5": 9}})
    days = [f"{datetime.now() + timedelta(days=n):%Y-%m-%d}" for n in range(7)]
    hours = [f"{d}T{h:02}:00" for d in days for h in range(24)]
    return httpx.Response(200, json={
        "current": {"time": f"{datetime.now():%Y-%m-%dT%H:%M}", "temperature_2m": 24, "apparent_temperature": 24, "relative_humidity_2m": 50, "weather_code": 0, "wind_speed_10m": 5},
        "hourly": {"time": hours, "temperature_2m": [20] * len(hours), "precipitation_probability": [5] * len(hours), "weather_code": [0] * len(hours)},
        "daily": {"time": days, "weather_code": [0] * 7, "temperature_2m_max": [30] * 7, "temperature_2m_min": [18] * 7, "precipitation_probability_max": [5] * 7, "sunrise": [f"{d}T06:40" for d in days], "sunset": [f"{d}T17:50" for d in days], "uv_index_max": [6] * 7},
    })  # fmt: skip


async def weather():
    client = httpx.AsyncClient(transport=httpx.MockTransport(net))
    lookup.web = lambda: client
    lookup.TOWN = base.ROOM / "town.json"
    now = {"home": "Qwertynagar"}
    lookup.home = lambda: now["home"]
    ask = lambda: glance.Glance(lambda: now["home"]).answer({"do": "weather", "when": ""})  # noqa: E731
    said = await ask()
    ok("an unknown home: it says so and asks", "can't find a place called Qwertynagar" in said and said.endswith("?"), said)
    ok("the briefing says it too", "Qwertynagar" in await day.the_weather("Qwertynagar", 0))
    now["home"] = "Hyderabad"
    said = await ask()
    ok("a known home: only the weather", said.startswith("It's 24 degrees and"), said)
    now["home"] = "Qwertynagar"
    said = await ask()
    ok("an unknown home after a known one: that one's weather, and it says so", "can't find Qwertynagar" in said and "this is for Hyderabad" in said and "24 degrees" in said, said)
    said = await day.the_weather("Qwertynagar", 0)
    ok("the briefing names the town it is really for", "in Hyderabad" in said, said)
    said = await lookup.weather("Zzyzxpur")
    ok("another unknown town never gets the home's weather", "No place called" in said and "degrees" not in said, said)
    ok("a known one is found as before", (await lookup.weather("Pune")).startswith("Pune, India. Now: 24 degrees"))


def thanks():
    fits = lambda **now: server.OpenClawBrain._thanks_fits(SimpleNamespace(**{"_typed": False, "_voice_now": None, "_last_said": time.monotonic() - 5} | now))  # noqa: E731
    ok("a thanks after an answer is answered", fits())
    ok("a thanks after a quiet minute is not", not fits(_last_said=time.monotonic() - 60))
    ok("nor before ARCON said anything", not fits(_last_said=-999.0))
    ok("a typed one always is", fits(_typed=True, _last_said=-999.0))
    real, server.users_voice = server.users_voice, SimpleNamespace(known=True, fits=lambda heard, lately: heard == "theirs")
    ok("somebody else's is not", not fits(_voice_now="other") and fits(_voice_now="theirs"))
    server.users_voice = real


async def main():
    thanks()
    await weather()
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


asyncio.run(main())
