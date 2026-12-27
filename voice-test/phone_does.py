"""What ARCON does on the user's phone: open apps, play music, search, write messages, and tell how the phone is.

phone.py decides whether something is for the phone and brings it there; this is what happens then, one method for each ability
that the PC has too (Apps, Browse, Music, ...), and one for what only a phone has. What a phone does not let an app do, it says.
"""

import asyncio
import re
import time
from datetime import datetime
from urllib.parse import quote, quote_plus

from loguru import logger

import alerts
import apps
import browse
import messages
import music
import screen
import skills
from apps import squash, words
from phone_hands import LOCKS, PAGE, SWITCHES, Hands, switch_named
from reminders import length_words
from skills import Turns
from sounds import closest

ON_PC = 'Say "on my PC" and I\'ll do it there.'
NOT_ALLOWED = {  # what the user has to switch on first; the phone has opened its own page for it
    "notices": "Your phone doesn't let me see that yet. I've opened the page for it: switch ARCON on there, then ask me again.",
    "light": "Your phone doesn't let me change the brightness yet. I've opened the page for it: switch ARCON on there, then ask me again.",
    "quiet": "Your phone doesn't let me do that yet. I've opened the page for it: switch ARCON on there, then ask me again.",
    "hands": "For that I need to be switched on in your phone's accessibility settings. I've opened them: tap Downloaded apps, then ARCON, and switch it on. Then ask me again.",
    "contacts": "I need your contacts for that. Your phone is asking you now: tap Allow, then say it again.",
}
SPOTIFY, YOUTUBE_MUSIC = "com.spotify.music", "com.google.android.apps.youtube.music"

# What people call an app -> what it is called on a phone; the first one that is there.
CALLED = {
    "play store": ("google play store",), "app store": ("google play store",), "store": ("google play store",), "insta": ("instagram",), "fb": ("facebook",), "twitter": ("x",),
    "browser": ("chrome", "google chrome", "firefox", "brave", "mi browser"), "internet": ("chrome", "google chrome"), "google chrome": ("chrome",), "edge": ("microsoft edge",),
    "maps": ("google maps",), "google maps": ("maps",), "mail": ("gmail",), "email": ("gmail",), "photos": ("google photos", "gallery"), "gallery": ("photos", "google photos"), "google photos": ("photos",),
    "calc": ("calculator",), "files": ("file manager", "files by google"), "file manager": ("files", "files by google"), "file explorer": ("file manager", "files", "files by google"), "dialer": ("phone",),
    "telephone": ("phone",), "texts": ("messages",), "sms": ("messages",), "alarm": ("clock",), "alarms": ("clock",), "music": ("spotify",), "drive": ("google drive",), "meet": ("google meet",),
    "calendar": ("google calendar",), "claude": ("claude",), "chat gpt": ("chatgpt",), "prime": ("prime video", "amazon prime video"), "hotstar": ("jiohotstar", "disney hotstar"), "vscode": ("vs code",),
    "google pay": ("gpay",), "g pay": ("gpay", "google pay"), "gpay": ("google pay",),
}  # fmt: skip

SETTINGS = "android.settings."
PAGES = {  # what people call a page of the phone's settings -> Android's names for it, the best one first
    "wifi": ("panel.action.WIFI", "WIFI_SETTINGS"), "internet": ("panel.action.INTERNET_CONNECTIVITY", "WIRELESS_SETTINGS"), "mobile data": ("panel.action.INTERNET_CONNECTIVITY", "DATA_USAGE_SETTINGS"),
    "network": ("WIRELESS_SETTINGS",), "data usage": ("DATA_USAGE_SETTINGS",), "hotspot": ("TETHER_SETTINGS", "WIRELESS_SETTINGS"), "airplane mode": ("AIRPLANE_MODE_SETTINGS",), "vpn": ("VPN_SETTINGS",),
    "bluetooth": ("BLUETOOTH_SETTINGS",), "nfc": ("panel.action.NFC", "NFC_SETTINGS"), "sim": ("MANAGE_ALL_SIM_PROFILES_SETTINGS", "NETWORK_OPERATOR_SETTINGS"), "cast": ("CAST_SETTINGS",),
    "display": ("DISPLAY_SETTINGS",), "dark mode": ("DARK_THEME_SETTINGS", "DISPLAY_SETTINGS"), "night light": ("NIGHT_DISPLAY_SETTINGS", "DISPLAY_SETTINGS"), "brightness": ("DISPLAY_SETTINGS",),
    "sound": ("SOUND_SETTINGS",), "volume": ("panel.action.VOLUME", "SOUND_SETTINGS"), "ringtone": ("SOUND_SETTINGS",), "do not disturb": ("ZEN_MODE_SETTINGS", "SOUND_SETTINGS"),
    "notifications": ("ALL_APPS_NOTIFICATION_SETTINGS", "NOTIFICATION_SETTINGS"), "battery": ("BATTERY_SAVER_SETTINGS",), "battery saver": ("BATTERY_SAVER_SETTINGS",), "storage": ("INTERNAL_STORAGE_SETTINGS",),
    "apps": ("MANAGE_APPLICATIONS_SETTINGS", "APPLICATION_SETTINGS"), "default apps": ("MANAGE_DEFAULT_APPS_SETTINGS",), "location": ("LOCATION_SOURCE_SETTINGS",), "security": ("SECURITY_SETTINGS",),
    "fingerprint": ("FINGERPRINT_ENROLL", "SECURITY_SETTINGS"), "password": ("SECURITY_SETTINGS",), "lock screen": ("SECURITY_SETTINGS",), "privacy": ("PRIVACY_SETTINGS",), "language": ("LOCALE_SETTINGS",),
    "keyboard": ("INPUT_METHOD_SETTINGS",), "date and time": ("DATE_SETTINGS",), "accessibility": ("ACCESSIBILITY_SETTINGS",), "accounts": ("SYNC_SETTINGS",), "wallpaper": ("DISPLAY_SETTINGS",),
    "about phone": ("DEVICE_INFO_SETTINGS",), "software update": ("DEVICE_INFO_SETTINGS",), "developer options": ("APPLICATION_DEVELOPMENT_SETTINGS",), "settings": ("SETTINGS",),
}  # fmt: skip
SAME_PAGE = {"wi fi": "wifi", "wi-fi": "wifi", "data": "mobile data", "screen": "display", "dnd": "do not disturb", "focus": "do not disturb", "flight mode": "airplane mode", "aeroplane mode": "airplane mode", "update": "software update", "updates": "software update", "power": "battery", "about": "about phone", "gps": "location", "theme": "dark mode"}  # fmt: skip
EMERGENCY = re.compile(r"(?:the |an? )?(?:police|ambulance|fire (?:brigade|department|service|engine)|emergency(?: services| number)?)", re.I)
WAY = re.compile(r"(?:(?:directions?|the way|navigate|route)\b.*?\b)?(?:(?:from )?(?P<start>.+?) )?to (?P<to>.+)", re.I)
HERE = re.compile(r"(?:here|my (?:current )?location|where i am|my place|current location)", re.I)
SMS = re.compile(r"\bsms\b|\btext message\b", re.I)


class Needs(Exception):
    """The user has to allow this on the phone first."""


def address(url: str, **more) -> dict:
    return {"url": url} | more


def of(song: dict) -> str:
    return f"{song['title']} by {song['artist']}" if song.get("artist") and song.get("title") else song.get("title", "")


class Phonecall(messages.Messages):
    """Messages that open in the phone's own WhatsApp. ask: brings an order to the phone."""

    ask = None
    _draft, _drafted, _hinted = ("", "", ""), 0.0, set()  # not those of the PC

    async def _open(self, text: str, name: str, found: tuple[str, str] | None) -> str:
        how = "sms" if SMS.search(self.heard) else "whatsapp"
        said = re.sub(r"^(?:my|the|your) ", "", name, flags=re.I)
        done = await self.ask("person", wait=8, how=how, text=text, name="" if found else said, number=f"+{found[1]}" if found else "", code=messages.CODE)
        if several := done.get("several"):
            raise ValueError(f"Which one: {', '.join(several[:-1])} or {several[-1]}?")
        if done.get("none"):
            raise ValueError("I can't find WhatsApp on your phone.")
        return done.get("name") or (found[0] if found else "")

    def newer(self) -> bool:
        """Whether the message they are talking about was written on the phone."""
        return bool(self._draft[1]) and time.monotonic() - self._drafted < 900


class PhoneAlerts(alerts.Alerts):
    """The notifications on the phone."""

    ask = None
    LOOKS = False  # what is open in front of them cannot be seen on a phone

    async def _found(self) -> list[alerts.Alert]:
        there = (await self.ask("notices", wait=6))["notices"]
        found = [alerts.Alert(n["id"], datetime.fromtimestamp(n["at"]), n["app"], n["title"], n["text"]) for n in there]
        return sorted((a for a in found if a.title or a.text), key=lambda a: a.at, reverse=True)

    async def _clear(self, those: list[alerts.Alert]):
        await self.ask("clear", ids=[a.id for a in those])


CYRILLIC = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя", "a b v g d e yo zh z i y k l m n o p r s t u f h ts ch sh shch _ y _ e yu ya".split()))


def spoken(name: str) -> str:
    """A name in Cyrillic letters as it is said, so that "Mafia" finds it."""
    return "".join(CYRILLIC.get(c, c).strip("_") for c in name.lower())


class Does(Hands):
    """A part of phone.Phone, which has ask(), here, and others: the PC's abilities in this call."""

    listed: dict[str, str] = {}  # by the words of its name: the phone's own name of the app. For all calls: there is one phone
    _names: dict[str, str] = {}
    _listed = -1e9
    lately: list[str] = []  # the apps that ARCON opened, newest first
    _wrote: dict | None = None  # what stood in the field that ARCON typed into last

    async def list_apps(self, newest: bool = False):
        """The names of the phone's apps. They change seldom, so they are asked for every few hours."""
        if not Does.listed or newest or time.monotonic() - Does._listed > 4 * 3600:
            there = (await self.ask("apps", wait=12))["apps"]
            names, ids = {}, {}
            for app in there:
                key = words(app["name"]) or words(spoken(app["name"])) or app["name"].lower()
                if key not in ids:  # the phone gives the better one first
                    names[key], ids[key] = app["name"], app["id"]
            Does._names, Does.listed, Does._listed = names, ids, time.monotonic()
            logger.info(f"The phone has {len(ids)} apps")

    def has(self, package: str) -> bool:
        return any(id_.startswith(f"{package}/") for id_ in Does.listed.values())

    @staticmethod
    def app(name: str, exactly: bool = False) -> tuple[list[str], bool]:
        """(which apps a name can mean, whether that is certain). exactly: only by its whole name, or what people call it."""
        there = Does.listed
        name = re.sub(r"['\u2019]s(?=\W*$)", "", name) if words(name) not in there else name  # "Open VN's"
        said = words(name.strip(" .,!?"))
        short = words(apps.FILLER.sub("", apps.FILLER.sub("", name.strip(" .,!?"))))
        for one in (said, short):
            if one in there:
                return [one], True
            for other in CALLED.get(one, ()):
                if other in there:
                    return [other], True
            if one and (same := [k for k in there if k.replace(" ", "") == one.replace(" ", "")]):
                return same[:1], True
        if not short or exactly:
            return [], False
        part = sorted((k for k in there if re.search(rf"\b{re.escape(short)}\b", k)), key=lambda k: (not k.startswith(short), len(k)))
        if len(short) > 2 and part:
            return (part[:1], True) if len(part) == 1 or part[0].startswith(short) and not part[1].startswith(short) else (part[:3], False)
        if len(short) < 3:
            return [], False
        called = {Does._names[k] if words(Does._names[k]) else k: k for k in there}
        near = closest(short, list(called))[:1]
        if near and near[0][0] >= 0.7:
            return [called[near[0][1]]], near[0][0] >= 0.84
        begins = {name.split()[0]: k for name, k in called.items() if len(name.split()) > 1 and len(name.split()[0]) > 3}  # "Mafia" of a longer name
        near = closest(short, list(begins))[:1]
        return ([begins[near[0][1]]], False) if near and near[0][0] >= 0.84 else ([], False)

    @staticmethod
    def site(name: str) -> apps.Site | None:
        said = words(apps.FILLER.sub("", name))
        for key, where in apps.SITES.items():
            if squash(key) == said.replace(" ", ""):
                return apps.Site(apps.site_name(key), f"https://{where}")
        if domain := apps.DOMAIN.search(re.sub(r"\s+dot\s+", ".", name, flags=re.I)):
            return apps.Site(domain[0].lower(), f"https://{domain[0].lower()}")
        if apps.WEB_WORDS.search(name):
            bare = apps.WEB_WORDS.sub(" ", name).strip()
            return Does.site(bare) or apps.Site(f"a search for {bare}", f"https://www.google.com/search?q={quote_plus(bare)}")
        return None

    async def _open(self, say: str, **order) -> str:
        """Open something: what to say about it, or "" if the phone has nothing for it."""
        done = await self.ask("start", wait=8, **order)
        if done.get("none"):
            return ""
        return f"{say} You'll see it once you unlock your phone." if done.get("locked") else say

    # -- one for each ability of the PC ------------------------------------------------------------------------

    async def _apps(self, want: dict, turns: Turns) -> str:
        do, names = want["do"], want.get("names") or []
        if do == "windows":
            await self._touch("recents")
            return "Here are the apps you had open."
        if do == "close_all":
            return "All closed." if (await self._touch("close_all", wait=16)).get("done") else "I couldn't find the button that closes them all."
        if do in ("close", "end"):
            return await self._close(names)
        if not names:
            return "Which app do you mean?"
        opened, missing = [], []
        locked = False
        for name in names:
            if name in Does.listed.values():  # after "did you mean ...?"
                target, sure = [next(k for k, i in Does.listed.items() if i == name)], True
            else:
                await self.list_apps()
                target, sure = self.app(name)
                if not target and time.monotonic() - Does._listed > 60:  # it may be new
                    await self.list_apps(newest=True)
                    target, sure = self.app(name)
            if target and not sure and not self.site(name):
                called = [Does._names[k] for k in target]
                if len(called) == 1:
                    self.question = {"ability": "Apps", "do": "open", "names": [Does.listed[target[0]]]}
                    return f"Did you mean {called[0]}?"
                raise ValueError(f"Which one: {', '.join(called[:-1])} or {called[-1]}?")
            if target and sure:
                done, what = await self.ask("start", wait=8, app=Does.listed[target[0]]), Does._names[target[0]]
                if done.get("none"):  # it is gone since
                    Does._listed = -1e9
            elif site := self.site(name):
                done, what = await self.ask("start", wait=8, url=site.url), site.name
            else:
                missing.append(name)
                continue
            if done.get("none"):
                missing.append(what)
            else:
                opened.append(what)
                Does.lately = [what, *(x for x in Does.lately if x != what)][:8]
                locked = locked or bool(done.get("locked"))
        say = f"Opening {skills_and(opened)}{'' if self.here else ' on your phone'}." if opened else ""
        if locked:
            say += " You'll see it once you unlock your phone."
        if missing:
            say += f" There is no app called {' or '.join(missing)} on your phone. {ON_PC}"
        return say.strip()

    async def _close(self, names: list[str]) -> str:
        await self.list_apps()
        those, missing = [], []
        for name in names:
            found, sure = self.app(name)
            (those if found and (sure or len(found) == 1) else missing).append(Does._names[found[0]] if found else name)
        if not names or re.fullmatch(r"(?:this|that|it|the) ?(?:app|one)?", " ".join(names), re.I):
            await self.ask("home", wait=8)
            return "Here is your home screen."
        if not those:
            return f"There is no app called {' or '.join(missing)} on your phone."
        done = await self._touch("close", wait=12 + 5 * len(those), names=those)
        say = f"Closed {skills_and(done['closed'])}." if done.get("closed") else ""
        if done.get("not"):
            say += f" {skills_and(done['not'])} {'was' if len(done['not']) == 1 else 'were'} not open."
        return say.strip()

    async def _browse(self, want: dict, turns: Turns) -> str:
        name, where = browse.SITES[want["site"]]
        said = " ".join((want.get("words") or "").split())[:200]
        if not said:  # "open YouTube"
            return await self._apps({"do": "open", "names": [want["site"]]}, turns)
        logger.info(f"Searching {name} on the phone")  # what for stays out of the log
        if want["site"] == "google maps" and (way := WAY.fullmatch(said)):
            start = way["start"] or ""
            url = f"https://www.google.com/maps/dir/?api=1&destination={quote_plus(way['to'])}" + ("" if not start or HERE.fullmatch(start) else f"&origin={quote_plus(start)}")
            return await self._open(f"Here is the way to {way['to']}.", url=url) or "I can't open maps on your phone."
        if want.get("first") and (page := await browse.Browse()._first(want["site"], said)):
            return await self._open(f"Opening {page.name}.", url=page.url) or "Your phone can't open that."
        url = where.format(quote(said, safe="") if "#" in where else quote_plus(said))
        return await self._open(f"Searching {name} for {said}.", url=url) or "Your phone has no browser that I can open."

    async def _music(self, want: dict, turns: Turns) -> str:
        do = want["do"]
        if do == "play":
            return await self._play(want, turns[-1][1])
        if do == "earlier":
            return "I don't keep track of the songs on your phone."
        if do in ("shuffle", "repeat"):
            return "I can't change shuffle or repeat on your phone. The buttons for it are in the player."
        if do == "jump":
            now = await self.ask("media", do="jump", **({"to": int(want["to_second"])} if (want.get("to_second") or -1) >= 0 else {"by": int(want.get("seconds") or 0)}))
            return "Done." if now.get("title") else "Nothing is playing on your phone."
        if do == "resume":
            await self.list_apps()
        now = await self.ask("media", wait=9, do=do, **({"in": SPOTIFY} if do == "resume" and self.has(SPOTIFY) else {}))
        song, seen = of(now), now.get("seen")
        if do == "what":
            if now["playing"] and not seen:
                await self.ask("notices", wait=6)  # it is not allowed yet, so this opens the page for it
            if not song:
                return "Nothing is playing on your phone."
            return f"This is {song}." if now["playing"] else f"Paused right now: {song}."
        if do == "pause":
            return "Paused." if now["was"] and not now["playing"] else "Nothing is playing on your phone." if not now["was"] else "It didn't stop. Please press pause on your phone."
        if not now["playing"]:
            return "Nothing starts on your phone. Tell me what to play."
        self.line.played = time.time()
        if do == "resume":
            return f"Playing {song}." if song else "Playing."
        if do == "restart":
            return "From the beginning."
        return (f"Next is {song}." if do == "next" else f"Back to {song}.") if song else ("Skipped." if do == "next" else "Back to the last one.")

    @staticmethod
    async def _link(kind: str, title: str, artist: str, heard: str) -> str:
        """What starts it in Spotify's app at once, or "". A search there only shows it, and so does the page of an artist or album."""
        if kind == "liked":
            return "spotify:collection:tracks"
        if kind == "playlist" and re.search(r"\bmy\b", heard, re.I):
            return ""  # their own is not on the web, and another one with that name is not it
        found = await music.spotify_address("playlist", f"This Is {title or artist}", "") if kind == "artist" else ""
        found = found or await music.spotify_address(kind, title, artist)
        first, _, whole = found.partition("?context=")
        if whole.startswith("spotify:playlist:"):
            return f"{whole}:play"
        return first and f"{first}:play" + (f"?context={whole}" if whole else "")

    async def _play(self, want: dict, heard: str = "") -> str:
        kind, title, artist = want.get("kind", "any"), want.get("title") or "", want.get("artist") or ""
        said = " ".join(filter(None, (title, artist)))
        if kind == "podcast" and not said:
            return "Which podcast?"
        if kind == "radio":
            station = await music.radio(said or "radio")
            return station and await self._open(f"Here is {station[0].name}.", url=station[0].url) or "I can't find that station."
        await self.list_apps()
        player = next((p for p in (SPOTIFY, YOUTUBE_MUSIC) if self.has(p)), "")
        if want.get("on") == "youtube" or not player:
            return await self._video(said or "music mix")
        if kind == "any" and not said:
            now = await self.ask("media", wait=9, do="resume", **{"in": player})
            if now["playing"]:
                self.line.played = time.time()
                return f"Playing {of(now)}." if of(now) else "Playing."
            await self.ask("start", wait=8, app=next(i for i in Does.listed.values() if i.startswith(f"{player}/")))
            return "Nothing was playing, so I opened your music app. Tell me what to play."
        if kind == "any" and artist and not title:
            kind = "artist"
        link = await self._link(kind, title, artist, heard) if player == SPOTIFY else ""
        if kind == "liked":
            kind, title, said = "playlist", "Liked Songs", "your liked songs"
        done = await self.ask("play", wait=16, kind=kind, title=title, artist=artist, query="Liked Songs" if title == "Liked Songs" else said, **{"in": player} | ({"url": link} if link else {}))
        if done.get("none"):
            return await self._video(said or "music mix")
        for _ in range(8 if link.endswith(":play") or ":play?" in link else 0):  # the player's first start of the day takes longer
            if done["started"]:
                break
            await asyncio.sleep(0.7)
            now = await self.ask("media", do="what")
            done |= now | {"started": now["playing"] and not done["was"]}
        if done["started"]:
            self.line.played = time.time()
            return f"Playing {of(done) or (f'{title} by {artist}' if title and artist else said) or 'music'}."
        name = "Spotify" if player == SPOTIFY else "YouTube Music"
        return f"I opened {name}{f' with {said}' if said else ''}. {'Unlock your phone and press' if done.get('locked') else 'Press'} play if it doesn't start."

    async def _video(self, said: str) -> str:
        video = await music.youtube(said)
        if not video:
            return "I can't find that on YouTube."
        say = await self._open(f"Playing {video.name} on YouTube.", url=video.url)
        if say:
            self.line.played = time.time()
        return say or "Your phone can't open YouTube."

    async def _computer(self, want: dict, turns: Turns) -> str:
        do = want["do"]
        if do in ("brightness", "brighter", "dimmer"):
            done = await self.ask("light", **({"level": want["level"]} if do == "brightness" else {"by": 20 if do == "brighter" else -20}))
            skills.before(f"the phone's brightness was {done['was']}")
            return f"Your phone's brightness is at {done['level']} percent."
        if do in ("lock", "sleep"):
            await self._touch("lock")
            return "Locked."
        if do in ("shutdown", "restart"):
            return f"I can't {'restart a phone' if do == 'restart' else 'switch a phone off'}. If you mean your PC, say \"{'restart' if do == 'restart' else 'shut down'} my PC\"."
        if do in ("bluetooth", "wifi") and (want.get("on") or want.get("switch")) in ("on", "off"):
            return await self._switch(want, do, (want.get("on") or want.get("switch")) == "on")
        now = await self.ask("state")
        free, size = now["disk_free"] / 1e9, now["disk"] / 1e9
        size = next((s for s in (32, 64, 128, 256, 512, 1024) if s >= size), size)  # as it says on the box
        battery = f"at {now['battery']} percent" + (" and full" if now.get("full") else ", and charging" if now.get("plugged") else "")
        memory = f"{now['memory_free'] / 1e9:.1f} of {now['memory'] / 1e9:.0f} gigabytes of memory free"
        net = {"wifi": "on Wi-Fi", "mobile": "on mobile data"}.get(now["net"], "online")
        warm = "warm" if 38 <= now.get("heat", 0) < 43 else "hot" if now.get("heat", 0) >= 43 else ""
        if do == "battery":
            more = f" It will be full in about {length_words(round(now['full_in'] / 60) * 60)}." if now.get("plugged") and now.get("full_in", -1) > 60 else " It needs a charger soon." if now["battery"] <= 15 and not now.get("plugged") else ""
            return f"Your phone is {battery}.{more}"
        if do == "disk":
            return f"Your phone has {free:.0f} of {size:.0f} gigabytes free."
        if do == "memory":
            return f"Your phone has {memory}."
        if do == "heat":
            return f"Your phone's battery is at {now['heat']:.0f} degrees{', which is ' + warm if warm else ', so it is fine'}."
        if do in ("internet", "wifi"):
            return f"Your phone is {net}, and it reaches me."
        if do == "bluetooth":
            return await self._switch(want, do, None)
        if do == "address":
            return "I can't tell your phone's address. It is in its Wi-Fi settings."
        if do == "uptime":
            return f"Your phone has been on for {length_words(max(now['up'] // 3600 * 3600, 60) if now['up'] > 7200 else now['up'] // 60 * 60)}."
        if do == "specs":
            return f"It's a {now['maker']} {now['model']} with Android {now['android']}, {now['memory'] / 1e9:.0f} gigabytes of memory and {size:.0f} of storage."
        if do == "slow":
            why = f"It is {warm}, and that slows a phone down. Let it cool for a while." if warm else "Its memory is nearly full. Restarting it helps." if now["memory_free"] < 0.12 * now["memory"] else "Its storage is nearly full, and that slows it down." if free < 6 else "I see no reason for it. A restart often helps."
            return f"Your phone has {memory}. {why}"
        if do == "switches":  # "what is switched on on my phone?"
            on = [n for n, is_on in (now.get("switches") or {}).items() if is_on] + (["do not disturb"] if now.get("dnd") else [])
            return f"On your phone, {skills_and(on)} {'is' if len(on) == 1 else 'are'} on." if on else "Nothing special is switched on."
        return f"Your phone is {battery}, with {free:.0f} gigabytes free and {memory}. It is {net}, and {warm or 'not warm'}."

    async def _page(self, name: str, say: str) -> str:
        done = await self.ask("start", wait=8, actions=[SETTINGS + a for a in PAGES[name]] + [SETTINGS + "SETTINGS"])
        return f"{say} You'll see it once you unlock your phone." if done.get("locked") else say

    async def _settings(self, want: dict, turns: Turns) -> str:
        do, name = want["do"], (want.get("name") or "").strip(" .").lower()
        if do in ("dark", "light"):
            return await self._switch(want, "dark mode", do == "dark")
        if do in ("output_device", "sound_to"):
            return await self._page("bluetooth" if name else "volume", "Here you can choose where the sound comes out.")
        if do == "screen_off":
            await self._touch("lock")
            return "Good. The screen is off."
        if do == "screen_after":
            minutes = float(want.get("minutes") if want.get("minutes") not in (None, "", -1) else 0)
            done = await self.ask("dark_after", seconds=round(minutes * 60) or 1800)
            skills.before(f"the phone's screen went dark after {done['was']} seconds")
            return f"Your phone's screen stays on for {length_words(done['now'])} now." + ("" if minutes else " Longer than that it doesn't allow.")
        if do in ("mic_off", "mic_on", "stay_awake", "may_sleep"):
            return f"I can't change that on a phone. {ON_PC}"
        on = {"on": True, "off": False}.get(want.get("switch") or "") if do == "switch" else None
        if do == "switch":
            want = want | {"change": on is not None}
            if re.fullmatch(r"(?:the |my )?(?:flash ?light|torch|light)", name) and on is not None:
                return await self._phone({"do": "torch_on" if on else "torch_off"}, turns)
            if re.fullmatch(r"(?:the |my )?(?:sound|ringer|ring(?:tone|ing))", name) and on is not None:
                return await self._ring("sound_on" if on else "silent")
            if re.fullmatch(r"(?:the |my )?(?:silent|silence|vibrat\w+)(?: mode)?", name) and on is not None:
                return await self._ring("sound_on" if not on else "vibrate" if name.startswith("vib") else "silent")
            switch, turned = switch_named(name)
            if switch:
                return await self._switch(want, switch, on if on is None or not turned else not on)
        name = re.sub(r"\b(settings?|the|my|page|phone(?:'s)?)\b", "", name).strip() or "settings"
        name = SAME_PAGE.get(name, name)
        if name not in PAGES:
            near = closest(name, list(PAGES))
            name = near[0][1] if near and near[0][0] >= 0.75 else "settings"
        if name == "do not disturb" and do == "switch" and on is None:
            return f"Do not disturb is {'on' if (await self.ask('state'))['dnd'] else 'off'}."
        if name == "do not disturb" and want.get("change"):
            return await self._ring("dnd_off" if on is False or on is None and re.search(r"\b(off|disable|stop|end)\b", turns[-1][1], re.I) else "dnd_on")
        if want.get("change") and name != "settings":
            return await self._page(name, f"I can't switch that myself, but here is the page for {name}.")
        return await self._page(name, f"Here are the {name} settings." if name != "settings" else "Here are your phone's settings.")

    async def _messages(self, want: dict, turns: Turns) -> tuple[str, str]:
        self.texts.ask, self.texts.heard = self.ask, turns[-1][1]
        done = await self.texts.act({k: v for k, v in want.items() if k != "ability"}, turns)
        self.hide = self.texts.hide
        return done

    async def _alerts(self, want: dict, turns: Turns) -> tuple[str, str]:
        self.notes.ask = self.ask
        want = {k: v for k, v in want.items() if k != "ability"}
        done = await (self.notes._do({"name": "", "minutes": 0} | want, turns) if want.get("yes") else self.notes.act(want, turns))
        self.question = self.notes.question and {"ability": "Alerts"} | self.notes.question
        self.hide, self.notes.hide = self.notes.hide, False
        return done

    async def _screen(self, want: dict, turns: Turns) -> str:
        do = want["do"]
        if do == "copy":
            last = next((text for role, text in reversed(turns[:-1]) if role == "assistant"), "")
            if not last:
                return "There is nothing to copy yet."
            await self.ask("copy", text=last)
            return "Copied, on your phone."
        if do == "password":
            length = min(max(int(want.get("length") or 0) or 18, 8), 64)
            await self.ask("copy", text=screen.new_password(length), secret=True)
            return f"A password of {length} characters is in your phone's clipboard. I don't know it any more, so paste it now."
        if do == "shot":
            return "Screenshot taken. It's in your gallery." if (await self._touch("shot")).get("done") else "Your phone didn't take one."
        if do == "camera":
            return "I can't look through your phone's camera yet. Say \"through my PC's camera\" and I'll look there."
        if do in ("copied", "read", "change", "back"):
            return f"Android doesn't let me read what you copied on your phone. {ON_PC}"
        if do == "screen":
            return await self._screen_shown(want.get("question") or turns[-1][1])
        return f"I can't do that on your phone yet. {ON_PC}"

    async def _reader(self, want: dict, turns: Turns) -> str:
        return await self._aloud()

    async def _recorder(self, want: dict, turns: Turns) -> str:
        return f"I can't record on your phone yet. {ON_PC}"

    # -- what only a phone has ---------------------------------------------------------------------------------

    async def _ring(self, do: str) -> str:
        if do in ("dnd_on", "dnd_off"):
            await self.ask("ring", do="dnd", on=do == "dnd_on")
            return "Do not disturb is on. Alarms still ring." if do == "dnd_on" else "Do not disturb is off."
        done = await self.ask("ring", do={"sound_on": "normal"}.get(do, do))
        skills.before(f"the phone was set to {('silent', 'vibrate', 'ring')[done['was']]}")
        return {"silent": "Your phone is silent now. Alarms still ring.", "vibrate": "Your phone only vibrates now.", "sound_on": "Your phone rings again."}[do]

    async def _phone(self, want: dict, turns: Turns) -> str:
        do = want["do"]
        if do in ("torch_on", "torch_off"):
            done = await self.ask("torch", on=do == "torch_on")
            return "I find no flashlight on your phone." if done.get("none") else "The camera is using the light right now. Close it first." if done.get("busy") else f"Flashlight {'on' if do == 'torch_on' else 'off'}."
        if do in ("silent", "vibrate", "sound_on", "dnd_on", "dnd_off"):
            return await self._ring(do)
        if do == "home":
            await self.ask("home", wait=8)
            return "Here is your home screen."
        if do == "switches":
            return await self._computer(want, turns)
        if do == "back":
            await self._touch("back")
            return "Back."
        if do == "recents":
            await self._touch("recents")
            return "Here are the apps you had open."
        if do == "notices":
            await self._touch("notices")
            return "Here are your notifications."
        if do == "shazam":
            return await self._open("Shazam is listening.", url="shazam://starttagging", **{"in": "com.shazam.android"}) or "I can't find Shazam on your phone."
        if do in ("camera", "selfie", "video"):
            front = {"android.intent.extras.CAMERA_FACING": 1, "android.intent.extras.LENS_FACING_FRONT": 1, "android.intent.extra.USE_FRONT_CAMERA": True} if do == "selfie" else {}
            return await self._open("Smile." if do == "selfie" else "Here is the camera.", action=f"android.media.action.{'VIDEO_CAMERA' if do == 'video' else 'STILL_IMAGE_CAMERA_SECURE' if self.locked else 'STILL_IMAGE_CAMERA'}", extras=front) or "I can't open the camera."
        if do == "stop_ringing":
            await self.ask("find", on=False)
            return "Okay."
        if do == "find":
            if self.here:
                return "You're talking to me on it."
            await self.ask("find", wait=8, on=True)
            return "Your phone is ringing now, for half a minute. It stops when you pick it up."
        return await self._call(want)

    async def _call(self, want: dict) -> str:
        name = (want.get("name") or "").strip(" .?!")
        if not name:
            raise ValueError("Whom do you want to call?")
        number = "112" if EMERGENCY.fullmatch(name) else re.sub(r"[^\d+]", "", name) if re.fullmatch(r"[+\d][\d\s().-]{2,}", name) else ""
        known = None if number else messages.number_of(name)
        if known:
            number = f"+{known[1]}"
        done = await self.ask("person", wait=8, how="call", number=number, name="" if number else re.sub(r"^(?:my|the|your) ", "", name, flags=re.I), code=messages.CODE)
        if several := done.get("several"):
            raise ValueError(f"Which one: {', '.join(several[:-1])} or {several[-1]}?")
        if done.get("nobody"):
            return f"I find no {name} in your contacts. Tell me the number, or another name."
        if done.get("none"):
            return "I can't open the dialer on your phone."
        where = "" if self.here else " on your phone"
        who = done.get("name") or (known[0] if known else "one one two" if number == "112" else name if not re.match(r"[+\d]", name) else "The number")
        return f"{who} is ready{where}. Press the green button to call."


def skills_and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
