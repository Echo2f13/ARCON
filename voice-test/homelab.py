"""The user's home server and their website: how they are, and who came by.

What ARCON sees by itself: its own part of the server (heat, disk, memory), whether the website, the models' machine, the notes
and the server's main system answer. Everything else needs the user's yes once (home_feed.py): then the server hands over, read
only, what their watchdog knows, and the website's list of visits. ARCON asks for that every minute or two and changes nothing.

Visits hold no address: only the page, where they came from, the city, and the kind of device. The user's own visits don't count:
their browsers can be told to stay silent (the website's address with /?notify=off), and after "that was me" visits from that device are left out.
"""

import asyncio
import json
import os
import re
import shutil
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from loguru import logger

import butler
import skills
import vault
from elsewhere import ON_PC
from reminders import clock_words, day_words, length_words
from skills import Skill, Turns, bare, shape

try:  # {"site": "https://...", "host": "..."}: the user's own addresses, which are not in the code
    OWN = json.loads((Path(__file__).resolve().parent / "home.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    OWN = {}
SITE = os.environ.get("ARCON_SITE") or OWN.get("site", "")
HOST = os.environ.get("ARCON_HOST_SERVER") or OWN.get("host", "")  # the machine everything runs on; ARCON only knocks at its door
MODELS = os.environ.get("SPARE_OLLAMA", "")
STATE = vault.STATE / "homelab.json"
FEED = vault.STATE / "home-feed.json"  # written by home_feed.py: {"server": "file", "site": "...@..."}
SNAPSHOT = vault.STATE / "home-snapshot.json"  # the server's main system puts it there every two minutes
KEY = Path.home() / ".ssh" / "arcon_watch"
KEEP = 400  # days
LAND = {"IN": "India", "US": "the United States", "GB": "the UK", "DE": "Germany", "CA": "Canada", "AU": "Australia", "SG": "Singapore", "AE": "the Emirates", "FR": "France", "NL": "the Netherlands", "IE": "Ireland",
        "JP": "Japan", "CN": "China", "PK": "Pakistan", "BD": "Bangladesh", "LK": "Sri Lanka", "NP": "Nepal", "BR": "Brazil", "SE": "Sweden", "CH": "Switzerland", "ES": "Spain", "IT": "Italy", "PL": "Poland", "RU": "Russia", "ID": "Indonesia"}


class Kept:
    """What ARCON remembers about the visits and about what was wrong."""

    def __init__(self):
        try:
            self.all = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.all = {}

    def get(self, name: str, default):
        return self.all.get(name, default)

    def set(self, **new):
        self.all |= new
        STATE.parent.mkdir(parents=True, exist_ok=True)
        part = STATE.with_suffix(".part")
        part.write_text(json.dumps(self.all, ensure_ascii=False), encoding="utf-8")
        part.replace(STATE)


kept = Kept()

# -- what can be seen from here ---------------------------------------------------------------------


async def site() -> dict:
    """{"up", "ms", "built"}: asked over the internet, as a visitor would. This is no visit: only the page's script counts those."""
    if not SITE:
        return {"up": None, "ms": 0, "built": "", "code": 0}
    async with httpx.AsyncClient(timeout=8, headers={"User-Agent": "Mozilla/5.0 (status monitor)"}) as web:
        for attempt in range(2):
            try:
                start = time.monotonic()
                page = await web.get(SITE)
                ms = round((time.monotonic() - start) * 1000)
                if page.status_code >= 500:
                    raise httpx.HTTPError(str(page.status_code))
                built = ""
                try:
                    built = (await web.get(f"{SITE}/version.json")).json().get("builtAt", "")
                except (httpx.HTTPError, ValueError, AttributeError):
                    pass
                return {"up": page.status_code < 400, "ms": ms, "built": built, "code": page.status_code}
            except httpx.HTTPError as e:
                if attempt:
                    return {"up": False, "ms": 0, "built": "", "code": 0, "why": type(e).__name__}
                await asyncio.sleep(2)


async def knock(address: str, port: int) -> bool:
    try:
        _, door = await asyncio.wait_for(asyncio.open_connection(address, port), 3)
        door.close()
        return True
    except (OSError, TimeoutError):
        return False


async def models() -> bool | None:
    if not MODELS:
        return None
    try:
        async with httpx.AsyncClient(timeout=4) as web:
            return (await web.get(f"{MODELS}/api/version")).status_code == 200
    except httpx.HTTPError:
        return False


def _read(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def own() -> dict:
    """ARCON's own part of the server. The heat is the whole machine's."""
    if ON_PC:
        return {}
    memory = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in _read("/proc/meminfo").splitlines() if ":" in line)}
    disk = shutil.disk_usage("/")
    heat = [int(t) / 1000 for d in Path("/sys/class/hwmon").glob("hwmon*") if _read(f"{d}/name") == "coretemp" for t in [_read(f"{d}/temp1_input")] if t.isdigit()]
    return {
        "up": float(_read("/proc/uptime").split()[0]),
        "memory": round(100 * (1 - memory.get("MemAvailable", 0) / max(memory.get("MemTotal", 1), 1))),
        "disk": round(100 * disk.used / disk.total),
        "heat": round(max(heat)) if heat else None,
    }


async def notes_sync() -> bool | None:
    """Whether the program that keeps the notes the same everywhere runs here."""
    if ON_PC:
        return None
    try:
        ask = await asyncio.create_subprocess_exec("systemctl", "--user", "is-active", "arcon-obsidian.service", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        return (await asyncio.wait_for(ask.communicate(), 5))[0].decode().strip() == "active"
    except (OSError, TimeoutError):
        return None


# -- what the server hands over, once the user said yes ---------------------------------------------


def feed() -> dict:
    try:
        return json.loads(FEED.read_text(encoding="utf-8")) if KEY.exists() else {}
    except (OSError, ValueError):
        return {}


async def _fetch(who: str) -> str:
    """What one machine hands over. The key can do nothing else there: the machine runs one fixed command for it."""
    ask = await asyncio.create_subprocess_exec(
        "ssh", "-i", str(KEY), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=6", who,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    try:
        out, _ = await asyncio.wait_for(ask.communicate(), 20)
    except TimeoutError:
        ask.kill()
        raise OSError("no answer") from None
    if ask.returncode:
        raise OSError(f"ssh ended with {ask.returncode}")
    return out.decode("utf-8", "replace")


async def snapshot() -> dict:
    """What their watchdog wrote down a minute ago, or {}."""
    try:
        found = json.loads(await asyncio.to_thread(SNAPSHOT.read_text, "utf-8")) if feed().get("server") else {}
    except (OSError, ValueError):
        return {}
    return found if time.time() - found.get("at", 0) < 900 else {}  # an old one says nothing about now


VISIT = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:?\d\d) .*?visit: (Page: .+)$")


def visits_in(journal: str) -> list[dict]:
    """The visits in the website's log."""
    found = []
    for line in journal.splitlines():
        if not (m := VISIT.match(line)):
            continue
        says = dict(part.split(": ", 1) for part in m[2].split(" | ") if ": " in part)
        place = re.sub(r"[^\w ,.'-]", "", says.get("Where", "")).strip()
        found.append({
            "at": datetime.fromisoformat(m[1]).timestamp(), "page": says.get("Page", "/").replace("`", "").split(" (")[0], "missing": "(not found)" in says.get("Page", ""),
            "from": "" if "Direct" in says.get("Came from", "Direct") else says["Came from"], "tag": says.get("Link tag", "").strip("`"),
            "where": "" if place == "Unknown" else place, "device": says.get("Device", ""), "extra": says.get("Screen, language, time zone", ""),
        })  # fmt: skip
    return found


async def new_visits() -> list[dict]:
    """Fetch the website's log and keep what is new. The new ones that are not the user's own."""
    if not (who := feed().get("site")):
        return []
    known = kept.get("visits", [])
    last, there = max((v["at"] for v in known), default=0), {(v["at"], v["page"], v["device"]) for v in known[-300:]}
    new = [v for v in visits_in(await _fetch(who)) if v["at"] >= last and (v["at"], v["page"], v["device"]) not in there]
    if new or not kept.get("since", 0):
        oldest = time.time() - KEEP * 86400
        kept.set(visits=[v for v in [*known, *new] if v["at"] > oldest], since=kept.get("since", 0) or min([time.time(), *(v["at"] for v in new)]))
    return [v for v in new if not mine(v)]


def signature(visit: dict) -> str:
    return " | ".join((visit["device"], visit["extra"], visit["where"].rsplit(", ", 1)[-1]))


def mine(visit: dict) -> bool:
    return signature(visit) in kept.get("mine", [])


# -- saying it --------------------------------------------------------------------------------------


def joined(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def place(visit: dict) -> str:
    """"Bengaluru, Karnataka, IN" is Bengaluru; somewhere abroad has its country too."""
    parts = [p.strip() for p in visit["where"].split(",") if p.strip()]
    if not parts:
        return ""
    land = LAND.get(parts[-1], "") if re.fullmatch(r"[A-Z]{2}", parts[-1]) else ""
    city = parts[0] if not re.fullmatch(r"[A-Z]{2}", parts[0]) else ""
    return city if city and land == "India" else " in ".join(filter(None, [city, land]))


KNOWN = {"linkedin.com": "LinkedIn", "lnkd.in": "LinkedIn", "github.com": "GitHub", "google.com": "Google", "naukri.com": "Naukri", "t.co": "X", "x.com": "X", "indeed.com": "Indeed", "bing.com": "Bing", "instagram.com": "Instagram",
         "youtube.com": "YouTube", "reddit.com": "Reddit", "wellfound.com": "Wellfound", "com.linkedin.android": "LinkedIn", "mail.google.com": "Gmail"}


def came_from(visit: dict) -> str:
    host = visit["from"]
    if visit["tag"]:
        return f"your {re.sub(r'[-_.]+', ' ', visit['tag'])} link"
    return next((name for h, name in sorted(KNOWN.items(), key=lambda x: -len(x[0])) if host == h or host.endswith("." + h) or re.match(rf"{re.escape(h.split('.')[0])}\.co", host)), host)


def on(visit: dict) -> str:
    page = visit["page"].strip("/")
    return "a page that doesn't exist" if visit["missing"] else f"your {re.sub(r'[-_]+', ' ', page.rsplit('/', 1)[-1])} page" if page else ""


def one(visit: dict) -> str:
    """"Somebody from Bengaluru, over LinkedIn, on a phone"."""
    kind = re.search(r"\((\w+)\)", visit["device"])
    return "somebody" + (f" from {place(visit)}" if place(visit) else "") + (f", over {came_from(visit)}" if came_from(visit) else "") + (f", on a {kind[1]}" if kind and kind[1] != "desktop" else "") + (f", who opened {on(visit)}" if on(visit) else "")


def told_new(new: list[dict]) -> str:
    """The word about new visitors that nobody asked for."""
    if len(new) == 1:
        return f"Your website has a visitor: {one(new[0])}."
    places = [p for p, _ in Counter(filter(None, map(place, new))).most_common(3)]
    ways = [w for w, _ in Counter(filter(None, map(came_from, new))).most_common(2)]
    return f"{len(new)} people opened your website" + (f", from {joined(places)}" if places else "") + (f"; most of them over {ways[0]}" if ways and len(ways) == 1 and len(new) > 2 else f", over {joined(ways)}" if ways else "") + "."


def people(number: int) -> str:
    return "nobody" if not number else "one person" if number == 1 else f"{number} people"


# -- keeping watch ----------------------------------------------------------------------------------

PARTS = {"site": "Your website", "host": "Your server's main system", "models": "The machine with your models", "sync": "The program that syncs your notes"}


async def looked() -> dict:
    """How everything is that can be seen from here."""
    page, host, model, sync = await asyncio.gather(site(), asyncio.sleep(0, None) if ON_PC or not HOST else knock(HOST, 8006), models() if not ON_PC else asyncio.sleep(0, None), notes_sync())
    return {"site": page, "host": host, "models": model, "sync": sync, "own": await asyncio.to_thread(own)}


def changes(now: dict, snap: dict) -> list[tuple[str, bool]]:
    """What went down or came back since the last look: (what to say, whether it is bad). Two looks in a row must agree."""
    seen, bad = kept.get("bad", {}), {}
    state = {name: now[name]["up"] if name == "site" else now[name] for name in PARTS if (now[name] if name != "site" else now[name]["up"]) is not None}
    lines = []
    for name, fine in state.items():
        before = seen.get(name, {"times": 0, "told": False, "since": time.time()})
        if fine:
            if before["told"]:
                away = length_words(max(60, round((time.time() - before["since"]) / 60) * 60))
                lines.append((f"{PARTS[name]} is back. It was away for {away}.", False))
            continue
        bad[name] = before | {"times": before["times"] + 1}
        if bad[name]["times"] == 2:
            bad[name]["told"] = True
            lines.append((f"{PARTS[name]} {'is not answering' if name != 'sync' else 'has stopped'}.", True))
    checks = snap.get("watch", {}).get("checks", []) if isinstance(snap.get("watch"), dict) else []
    failing = {c["id"]: c["title"] for c in checks if c.get("state") not in ("ok", "up", "OK")}
    old = seen.get("watchdog", {})
    for name, title in failing.items():
        if name not in old and not any(w in name for w in ("site", "ollama") if bad.get("site" if w == "site" else "models")):
            lines.append((f"Your watchdog reports: {title}.", True))
    for name, title in old.items():
        if name not in failing and checks:
            lines.append((f"All right again on your server: {title}.", False))
    bad["watchdog"] = failing if checks else old
    numbers = now["own"]
    for name, limit, text in (("disk", 90, "ARCON's own disk on your server is {} percent full."), ("heat", 85, "Your server is hot: {} degrees.")):
        value = numbers.get(name) or 0
        if value >= limit:
            bad[name] = {"times": 1, "told": True, "since": time.time()}
            if name not in seen:
                lines.append((text.format(value).replace("ARCON's own", "My"), True))
        elif name in seen and value >= limit - 5:
            bad[name] = seen[name]
    kept.set(bad=bad)
    return lines


async def watch(here, every: float = 120):
    """Runs as long as ARCON does, and only on the ARCON that keeps watch."""
    first = True
    while True:
        await asyncio.sleep(20 if first else every)
        if not here() or ON_PC and not feed():  # the PC's ARCON alone sees too little of the server
            continue
        try:
            snap = await snapshot()
            for line, bad in changes(await looked(), snap):
                await butler.tell(line, "now" if bad else "soon", "server")
        except Exception as e:
            logger.warning(f"Could not look after the home server: {e!r}")
        try:
            new = await new_visits()
            if new and not first:
                await butler.tell(told_new(new), "soon", "visitors", parts=new, join=told_new)
        except Exception as e:
            logger.warning(f"Could not read the website's visits: {type(e).__name__}")
        first = False


# -- the ability ------------------------------------------------------------------------------------

MINE = re.compile(r"\W*(?:oh |no |hey |arcon )*(?:that|it|this|the last (?:one|visit(?:or)?))(?:'s| was| is) (?:just |only )?(?:me|mine|my (?:own )?(?:phone|visit|laptop|pc|tablet|computer))\b(?:[,.!]? (?:(?:please )?(?:don't|do not) count .{2,20}|again|just now|by the way|actually|on my \w+))?", re.I)
STATUS = re.compile(r"\b(?:how(?:'s| is| are)|status|state|check|is)\b.{0,25}\b(?:home ?server|proxmox|my server|the server|homelab|home lab)\b", re.I)
BACKUPS = re.compile(r"(?:how|what)(?:'s| is| are| about) (?:the |my )?(?:server(?:'s)? )?back ?ups?(?: of (?:my|the) (?:home )?server)?(?: doing)?|(?:are|is) (?:the |my )?(?:server(?:'s)? )?back ?ups?(?: of (?:my|the) (?:home )?server)? (?:all right|alright|okay|ok|fine|good|up to date|working|current|done)|when was (?:the|my) last (?:server )?back ?up|(?:any|is a) back ?ups? (?:due|overdue|missing)", re.I)
SITE_UP = re.compile(r"\bis (?:my|the) (?:website|site|portfolio)(?: still)? (?:up|online|down|working|running|okay|ok|fine|alive|live)\b", re.I)
CALLED = re.escape(re.sub(r"^https?://(?:www\.)?|[.:/].*$", "", SITE) or "website")  # "who visited <its name>?"
VISITS = re.compile(r"\b(?:how many|who|any(?:body|one)?|did)\b.{0,40}\b(?:visit\w*|opened|looked at|came to|viewed|been on)\b.{0,25}\b(?:website|site|portfolio|" + CALLED + r")\b|\b(?:website|site|portfolio)\b.{0,12}\b(?:visitors|visits|traffic)\b", re.I)


class HomeServer(Skill):
    SHAPE = shape(do=("status", "backups", "site", "visits", "mine", "not_mine", "none"), days=int, date=str, detail=str)

    def __init__(self):
        super().__init__()
        self._visits_at = -1e9  # when visits were last talked about, for "that was me"

    def plain(self, text: str) -> dict | None:
        said, empty = bare(text), {"do": "", "days": -1, "date": "", "detail": ""}
        if MINE.fullmatch(said) and time.monotonic() - max(self._visits_at, butler.told_at("visitors")) < 900:
            return empty | {"do": "mine"}
        if BACKUPS.fullmatch(said):
            return empty | {"do": "backups"}
        if SITE_UP.search(said):
            return empty | {"do": "site"}
        if VISITS.search(said) and len(said.split()) < 14 and not re.search(r"\b(?:month|january|february|march|april|may|june|july|august|september|october|november|december|\d|and then|remind)\b", said, re.I):
            days = 0 if re.search(r"\btoday\b", said, re.I) else 1 if re.search(r"\byesterday\b", said, re.I) else 7 if re.search(r"\bweek\b", said, re.I) else -1
            return empty | {"do": "visits", "days": days}
        if STATUS.search(said) and len(said.split()) < 12 and not re.search(r"\b(?:restart|start|stop|push|commit|repo|git|build|code|test|server (?:of|for))\b", said, re.I):
            return empty | {"do": "status"}
        return None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        if do == "visits":
            self._visits_at = time.monotonic()
            return await self._visits(want), ""
        if do in ("mine", "not_mine"):
            return self._mine(do == "mine"), ""
        if do == "site":
            page = await site()
            return (f"Yes, it is up and answers in {page['ms']} milliseconds." + self._built(page)) if page["up"] else "No, your website is not answering." + ("" if ON_PC else " I'll tell you when it is back."), ""
        if do == "backups":
            return self._backups(await snapshot()), ""
        return await self._status(want), ""

    @staticmethod
    def _backups(snap: dict) -> str:
        """The last good one with its time and size, and whether one is due."""
        copy = snap.get("backup")
        if not isinstance(copy, dict):
            return "I can't see your backups from here right now. Your server's watchdog keeps count of them, and its report hasn't reached me."
        now, last = datetime.now(), copy.get("last_success")
        if not last:
            return "I know of no backup that went well. Please have a look at that."
        at = datetime.fromtimestamp(last)
        names = [str(g.get("name") if isinstance(g, dict) else g) for g in copy.get("guests", copy.get("names", [])) or []]
        what = f" of {joined(names[:6])}" if names else ""
        bytes_ = next((copy[k] for k in ("size", "bytes", "total_bytes") if isinstance(copy.get(k), (int, float))), 0)
        size = f", {bytes_ / 1e9:.0f} gigabytes" if bytes_ >= 1e9 else f", {bytes_ / 1e6:.0f} megabytes" if bytes_ else ""
        text = f"The last good backup{what} was {day_words(at.date(), now)} at {clock_words(at)}{size}."
        days, due = (time.time() - last) / 86400, copy.get("due_days", 7)
        if copy.get("last_error") or copy.get("failed"):
            text += " The one after that failed."
        return text + (f" It is {int(days - due) or 1} day{'s' * (int(days - due) > 1)} overdue." if days > due else f" The next one is due by {day_words((at + timedelta(days=due)).date(), now).removeprefix('on ')}.")

    @staticmethod
    def _built(page: dict) -> str:
        try:
            day = datetime.fromisoformat(page["built"].replace("Z", "+00:00")).astimezone()
        except ValueError:
            return ""
        return f" The version online is from {day_words(day.date(), datetime.now()).removeprefix('on ')}."

    async def _status(self, want: dict) -> str:
        now, snap = await asyncio.gather(looked(), snapshot())
        bad = [PARTS[n] for n in PARTS if (not now[n]["up"] if n == "site" else now[n] is False)]
        if ON_PC and not snap:
            return f"I can't look at your home server from here: your PC's own copy of me is answering. {'Your website is up, so the server is running.' if now['site']['up'] else 'Your website is not answering either, so the server may be off.'}"
        own_part, host = now["own"], snap.get("host") if isinstance(snap.get("host"), dict) and "error" not in snap["host"] else {}
        up = host.get("uptime") or own_part.get("up", 0)
        parts = []
        if bad:
            parts.append(f"Not everything is well: {joined([b[0].lower() + b[1:] for b in bad])} {'is' if len(bad) == 1 else 'are'} not answering.")
        else:
            parts.append(f"All is well with your home server. It has been up for {length_words(round(up / 3600) * 3600 if up > 7200 else round(up / 60) * 60 or 60)}.")
        if host:
            guests = [g for g in snap.get("guests", []) if isinstance(g, dict)] if isinstance(snap.get("guests"), list) else []
            off = [g["name"] for g in guests if g.get("status") != "running"]
            memory = round(100 * (1 - host["mem_avail"] / max(host["mem_total"], 1)))
            disk = round(100 * (1 - host["root_free"] / max(host["root_total"], 1)))
            parts.append(f"The processor is at {round(host['cpu_pct'])} percent, memory at {memory}, the disk {disk} percent full" + (f", and it runs at {max(host['temps'].values())} degrees." if host.get("temps") else "."))
            if guests:
                parts.append(f"{'All ' if not off else ''}{len(guests) - len(off)}{'' if not off else f' of {len(guests)}'} machines on it are running" + (f"; {joined(off)} {'is' if len(off) == 1 else 'are'} off." if off else "."))
            failing = [c["title"] for c in snap.get("watch", {}).get("checks", []) if c.get("state") not in ("ok", "up", "OK")] if isinstance(snap.get("watch"), dict) else []
            if failing:
                parts.append(f"Your watchdog complains about {joined(failing[:3])}.")
            if isinstance(copy := snap.get("backup"), dict) and copy.get("last_success"):
                days = (time.time() - copy["last_success"]) / 86400
                parts.append(f"The last backup was {'today' if days < 1 else 'yesterday' if days < 2 else f'{int(days)} days ago'}" + (", so one is due." if days > copy.get("due_days", 7) else "."))
        elif own_part:
            parts.append(f"It runs at {own_part['heat']} degrees; my own part has {100 - own_part['disk']} percent of its disk free and uses {own_part['memory']} percent of its memory." if own_part.get("heat") else "")
        if now["site"]["up"]:
            parts.append(f"Your website answers in {now['site']['ms']} milliseconds.")
        if now["models"] and not bad:
            parts.append("The models' machine and the notes are fine too." if now["sync"] else "The models' machine is fine too.")
        return " ".join(p for p in parts if p)

    async def _visits(self, want: dict) -> str:
        if not feed().get("site") and not kept.get("visits", []):
            return "I can't see your website's visits yet. They go to Discord, and the website's machine has to hand them to me too; that needs your yes once."
        try:
            await new_visits()
        except OSError:
            logger.warning("The website's visits could not be fetched")
        now, days = datetime.now(), want["days"]
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if re.fullmatch(r"\d{4}-\d\d-\d\d", want["date"]):
            first = datetime.fromisoformat(want["date"])
            last, name = first + timedelta(days=1), day_words(first.date(), now)
        elif days == 1:
            first, last, name = start - timedelta(days=1), start, "yesterday"
        elif days > 1:
            first, last, name = start - timedelta(days=days - 1), now, "this week" if days == 7 else f"in the last {days} days"
        else:
            first, last, name = start, now, "today"
        everyone = [v for v in kept.get("visits", []) if not mine(v)]
        those = [v for v in everyone if first.timestamp() <= v["at"] <= last.timestamp()]
        since = datetime.fromtimestamp(kept.get("since", time.time()))
        week = [v for v in everyone if v["at"] > (now - timedelta(days=7)).timestamp()]
        if not those:
            return f"Nobody new {name}." + (f" {people(len(week)).capitalize()} came in the last seven days." if name != "this week" and week else "")
        newest = those[-1]
        said = f"{people(len(those)).capitalize()} visited your website {name}"
        if len(those) == 1:
            text = f"{said}: {one(newest).removeprefix('somebody').strip(' ,') or 'I know nothing more about them'}, at {clock_words(datetime.fromtimestamp(newest['at']))}."
        else:
            places = [f"{n} from {p}" if n > 1 else f"one from {p}" for p, n in Counter(filter(None, map(place, those))).most_common(3)]
            ways = [w for w, _ in Counter(filter(None, map(came_from, those))).most_common(2)]
            pages = [p for p, _ in Counter(filter(None, map(on, those))).most_common(2)]
            text = f"{said}" + (f": {joined(places)}" if places else "") + "." + (f" They came over {joined(ways)}." if ways else "") + (f" Most opened {pages[0]}." if pages and want["detail"] else "")
            at = datetime.fromtimestamp(newest["at"])
            text += f" The last one was {day_words(at.date(), now) + ' ' if at.date() != now.date() else ''}at {clock_words(at)}, {one(newest)}." if want["detail"] or len(those) < 6 else ""
        if name == "today" and len(week) > len(those):
            text += f" That makes {len(week)} in seven days."
        elif first < since and days > 1:
            text += f" I have been counting since {day_words(since.date(), now).removeprefix('on ')}."
        return text

    def _mine(self, yes: bool) -> str:
        visits = [v for v in kept.get("visits", []) if yes != mine(v)]
        if not visits:
            return "I know of no visit that could be yours." if yes else "I leave nobody out."
        last, name = visits[-1], signature(visits[-1])
        own_devices = [s for s in kept.get("mine", []) if s != name]
        kept.set(mine=[*own_devices, name] if yes else own_devices)
        device = re.sub(r"\s*\(.*", "", last["device"])
        return f"Noted. I won't count {device} with that screen any more." if yes else f"Then I count {device} again."
