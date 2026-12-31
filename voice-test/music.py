"""Plays and controls music, and sets the volume.

Plain requests ("pause", "volume 30", "play Luther by Kendrick Lamar") are matched in code. The model
on this PC reads the rest. Windows itself says what is playing and takes pause, next and previous, so
those work for Spotify, a browser video or any other player. A named song goes through Spotify's own
search: its window is asked for the result and the Play button is pressed, without moving the mouse.
"""

import asyncio
import json
import re
import threading
import time
from collections import deque
from concurrent.futures import Future
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger

import apps
import runner
import skills
from lookup import find, web
from runner import How, Result
from skills import Skill, Turns, bare, on_com, shape
from spotify_window import fits, named, open_page, play

READ = """\
The user talks to a voice assistant on their PC. Read what they want done with music, videos or the sound volume right now.

Reply as JSON: {"do": ..., "kind": ..., "title": ..., "artist": ..., "on": ..., "level": ..., "rest": ...}
- do: "play" for anything they want to hear; "pause", "resume", "next", "previous"; "volume" for an exact level; "louder", "quieter", "mute", "unmute"; "what" when they ask what is playing or who sings it; "none" when it is not about playing or volume now, or only a question or a story.
- kind: "song", "artist", "album", "playlist" (also a mood or a kind of music), "liked" for their liked or saved songs, or "any" when they name nothing.
- title: the song, album, playlist or mood, else "". artist: the singer or band, else "".
- on: "spotify" or "youtube" if they say so, else "".
- level: 0 to 100 for an exact volume, else -1.
- rest: anything else they ask for in the same message that has nothing to do with music, in their own words, else "".

Examples:
"I want to hear Yellow by Coldplay." -> {"do": "play", "kind": "song", "title": "Yellow", "artist": "Coldplay", "on": "", "level": -1, "rest": ""}
"Put on some Adele." -> {"do": "play", "kind": "artist", "title": "", "artist": "Adele", "on": "", "level": -1, "rest": ""}
"Play something calm while I work." -> {"do": "play", "kind": "playlist", "title": "calm focus", "artist": "", "on": "", "level": -1, "rest": ""}
"Play my gym playlist and tell me the time." -> {"do": "play", "kind": "playlist", "title": "gym", "artist": "", "on": "", "level": -1, "rest": "tell me the time"}
"Play the latest Marvel trailer on YouTube." -> {"do": "play", "kind": "any", "title": "latest Marvel trailer", "artist": "", "on": "youtube", "level": -1, "rest": ""}
"This is too loud." -> {"do": "quieter", "kind": "any", "title": "", "artist": "", "on": "", "level": -1, "rest": ""}
"I play football on Sundays." -> {"do": "none", "kind": "any", "title": "", "artist": "", "on": "", "level": -1, "rest": ""}
"Let's play a word game." -> {"do": "none", "kind": "any", "title": "", "artist": "", "on": "", "level": -1, "rest": ""}
"Who is the best singer ever?" -> {"do": "none", "kind": "any", "title": "", "artist": "", "on": "", "level": -1, "rest": ""}
"""
DO = ("play", "pause", "resume", "next", "previous", "volume", "louder", "quieter", "mute", "unmute", "what", "none")
MUSIC = r"(?:the |this |that |my )?(?:music|song|track|video|spotify|playback|tune|it|this|that)"
PC = r"(?:(?:the |my )?(?:pc|computer|laptop|system)(?:'s)?)"
AT = rf"(?: (?:at|set (?:to|at)|right now|now|currently|at the moment|on {PC}))*"  # "what's the volume at right now"
PLAIN = [  # what is said, and what it means
    (rf"(?:pause|stop|hold)(?: playing)?(?: {MUSIC})?(?: playing)?", "pause"),
    (rf"(?:resume|unpause|continue|play)(?: playing)?(?: {MUSIC})?", "resume"),
    (rf"(?:play |go to |skip to )?(?:the )?next(?: one| {MUSIC}| song| track)?|skip(?: (?:this|that|the)(?: one| song| track| video)?| it| to the next(?: one| song)?)?", "next"),
    (r"(?:play |go (?:back )?to )?(?:the )?(?:previous|last)(?: one| song| track)", "previous"),
    (r"what(?:'s| is)(?: this| that| the)?(?: song| track)?(?: that's| that is)? ?playing|what(?:'s| is) (?:this|that) (?:song|track)"
     r"|(?:what|which) song is (?:this|that|playing)|who(?:'s| is) (?:this|that|singing)(?: by| song by)?|who sings (?:this|that|it)(?: song)?"
     r"|what am i listening to|name (?:this|that) song", "what"),
    (r"(?:play |put on )(?:some |any |a |me )?(?:music|song|songs|something|anything|tunes)", "any"),
    (r"(?:play|shuffle|put on) (?:my |all my |the )?(?:liked|saved|favou?rite)(?: songs| music| tracks)?(?: on spotify)?", "liked"),
    (r"(?:unmute|turn (?:the )?sound (?:back )?on)(?: .{0,12})?", "unmute"),
    (rf"mute(?: (?:the |my )?(?:pc|computer|laptop|sound|volume|audio|speakers?|it|everything))?(?: on {PC})?", "mute"),
    (r"(?:make it |a bit |a little |bit )*(?:louder|quieter|softer)(?: a bit| a little)?", "step"),
    (r"(?:turn|bring|crank) (?:it|that|this|(?:the |my )?(?:volume|music|sound|song|spotify)) (?:up|down|back up|back down)(?: a bit| a little| a lot)?", "step"),
    (r"(?:turn|bring|crank) (?:up|down) (?:the |my )?(?:volume|music|sound|song|spotify)(?: a bit| a little| a lot)?", "step"),
    (r"(?:volume|music|sound) (?:up|down)(?: a bit| a little| a lot)?|(?:increase|raise|decrease|lower|reduce) (?:the |my )?(?:volume|music|sound)(?: a bit| a little| a lot)?", "step"),
    (rf"(?:(?:what(?:'s| is| level is)|how (?:loud|high|much) is|tell me|check) )?(?:the |my )?(?:current |{PC} |sound )*volume(?: level)?{AT}"
     rf"|how loud is (?:it|the sound|{PC}){AT}|what(?: level| percent)? is (?:the |my )?(?:sound|audio)(?: level)? (?:at|set (?:to|at)){AT}", "level"),
]
PLAIN = [(re.compile(said, re.I), means) for said, means in PLAIN]
SET = re.compile(
    r"(?:(?:set|turn|put|bring|change|make) )?(?:the |my )?(?P<what>volume|music|sound|spotify)(?: volume)?(?: up| down)?(?: to| at)? "
    r"(?P<level>\d{1,3}|full|max|maximum|half|zero|(?:one )?hundred)(?: ?%| percent)?(?: volume)?",
    re.I,
)
SONG = re.compile(r"(?:play|put on)(?: me)?(?: the song| the track)? (?P<title>.+?) by (?P<artist>.+?)(?: on (?P<on>spotify|youtube))?", re.I)
WORDS = re.compile(
    r"\b(play|played|pause|resume|unpause|listen(ing)? to|hear|put on|songs?|music|playlist|album|volume|louder|quieter"
    r"|softer|loud|mute|unmute|shuffle|sing(s|ing)?|tunes?|turn (it|that|this) (up|down|off))\b",
    re.I,
)
ASKS_VOLUME = re.compile(r"\b(?:what|how|which|tell me|check|know)\b.*\b(?:volume|loud)\b|\bvolume\b.*\bat\W*$", re.I)
ABOUT_SONG = re.compile(r"\b(?:songs?|tracks?|playing|sings?|singing|singer|artist|listening|called|mean|should)\b", re.I)
LEVELS = {"full": 100, "max": 100, "maximum": 100, "half": 50, "zero": 0, "hundred": 100, "one hundred": 100}
SAVED = Path(__file__).resolve().parent / "brain" / "state" / "music-volume.json"

# -- what is playing -----------------------------------------------------------------------------

PLAYING = 4
_asking: Future | None = None  # Windows was asked who knows the players
silent = False  # it gave no answer: seen on 26 December 2026, for every program that asked


def _ask() -> Future:
    """Ask Windows who knows the players.

    It may never answer, and the question cannot be taken back. In a thread of its own nothing waits for it, not even
    ARCON's end.
    """
    answer: Future = Future()

    async def ask():
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )

        return await Manager.request_async()

    def run():
        try:
            answer.set_result(asyncio.run(ask()))
        except Exception as e:
            answer.set_exception(e)

    threading.Thread(target=run, daemon=True).start()
    return answer


async def players() -> list:
    """The programs that can be paused and resumed; the one playing or used last comes first."""
    global _asking, silent
    _asking = _asking or _ask()
    asked = _asking
    done, _ = await asyncio.wait([asyncio.wrap_future(asked)], timeout=0.05 if silent else 1.5)
    if bool(done) == silent:
        silent = not done
        logger.warning("Windows does not tell what is playing" if silent else "Windows tells what is playing again")
    if silent:
        return []
    _asking = None
    manager = asked.result()
    found = list(manager.get_sessions())
    current = manager.get_current_session()
    first = current.source_app_user_model_id if current else ""
    return sorted(found, key=lambda p: (not playing(p), p.source_app_user_model_id != first))


def is_spotify(player) -> bool:
    return "spotify" in player.source_app_user_model_id.lower()


def playing(player) -> bool:
    info = player.get_playback_info()
    return bool(info) and int(info.playback_status) == PLAYING


async def song(player) -> tuple[str, str]:
    try:
        now = await player.try_get_media_properties_async()
        return now.title or "", now.artist or ""
    except OSError:
        return "", ""


def at_second(player) -> tuple[float, float]:
    """(where the song is, how long it is), in seconds."""
    times = player.get_timeline_properties()
    at, end = times.position.total_seconds(), times.end_time.total_seconds()
    if playing(player) and times.last_updated_time.year > 2000:  # players tell it only now and then
        at += max(0.0, (datetime.now(UTC) - times.last_updated_time).total_seconds())
    return min(at, end) if end else at, end


async def jumped(player, to: float | None, by: float, second: float = -1) -> str:
    """Go to another place in the song or video: from the start, 30 seconds back, to minute 2."""
    controls = player.get_playback_info().controls
    at, end = at_second(player)
    title, artist = await song(player)
    what = named(title, artist) if title else "it"
    goal = to if to is not None else second if second is not None and second >= 0 else at + by
    goal = max(0.0, min(goal, end - 1) if end > 1 else goal)
    skills.before(f"{what} was at second {round(at)}")
    done = controls.is_playback_position_enabled and await player.try_change_playback_position_async(int(goal * 10_000_000))
    if not done and goal == 0:  # going back a song begins this one again, except in its first seconds
        done = at < 4 or await player.try_skip_previous_async()
    if not done:
        return "That player doesn't let me jump to another place."
    if not playing(player):
        await player.try_play_async()
    if goal == 0:
        return f"From the start: {what}."
    minutes, seconds = divmod(round(goal), 60)
    where = f"minute {minutes}{f' and {seconds} seconds' if seconds else ''}" if minutes else f"second {seconds}"
    return f"{'' if to is not None or second >= 0 or not by else f'{round(abs(by))} seconds {'back' if by < 0 else 'on'}. '}Now at {where}."


async def in_order(player, do: str, mode: str) -> str:
    """Shuffle on or off; repeat this song, the whole list, or nothing."""
    if do == "shuffle":
        on = mode != "off"
        runner.about_to("shuffle", player.get_playback_info().is_shuffle_active, on)
        done = await player.try_change_shuffle_active_async(on)
        return ("Shuffle is on." if on else "Shuffle is off, it plays in order.") if done else "That player doesn't let me shuffle."
    from winrt.windows.media import MediaPlaybackAutoRepeatMode as Repeat

    wanted = {"off": Repeat.NONE, "list": Repeat.LIST}.get(mode, Repeat.TRACK)
    runner.about_to("repeat", "", int(wanted))
    if not await player.try_change_auto_repeat_mode_async(wanted):
        return "That player doesn't let me repeat."
    title, artist = await song(player)
    return {"off": "Repeat is off.", "list": "The whole list repeats now."}.get(mode, f"{named(title, artist)}, is on repeat now.")


heard: deque[tuple[float, str, str]] = deque(maxlen=60)  # (since when, title, artist), the newest last


async def keep_heard():
    """Remembers which songs were played, for "what was that song a minute ago?"."""
    while True:
        await asyncio.sleep(5)
        try:
            if now := next((p for p in await players() if playing(p)), None):
                title, artist = await song(now)
                if title and (not heard or heard[-1][1:] != (title, artist)):
                    heard.append((time.time(), title, artist))
        except Exception as e:
            logger.debug(f"Could not see what is playing: {e!r}")


def earlier(minutes: float) -> str:
    """The song from some minutes ago, or the one before the newest."""
    if minutes > 0:
        before = [h for h in heard if h[0] <= time.time() - minutes * 60]
        found = before[-1] if before else heard[0] if heard else None
    else:
        found = heard[-2] if len(heard) > 1 else None
    if not found:
        return "I didn't notice another song before this one."
    return f"That was {found[1]}{f' by {found[2]}' if found[2] else ''}."


# -- volume --------------------------------------------------------------------------------------


def _speaker():
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetSpeakers().EndpointVolume


OWN = "arcon"  # ARCON.exe, the window that ARCON speaks through


def _sound_of(browsers: bool = False, own: bool = False) -> list:
    """The sound controls of programs that are making sound now. ARCON itself only with own: its level is the user's to set."""
    from pycaw.pycaw import AudioUtilities

    found = []
    for session in AudioUtilities.GetAllSessions():
        name = session.Process.name().lower().removesuffix(".exe") if session.Process else ""
        if name and not name.startswith("python") and (own or name != OWN) and (browsers or name not in apps.BROWSERS):
            found.append((name, session.State == 1, session.SimpleAudioVolume))
    return found


def get_volume() -> tuple[int, bool]:
    speaker = _speaker()
    return round(speaker.GetMasterVolumeLevelScalar() * 100), bool(speaker.GetMute())


def set_volume(level: int):
    speaker = _speaker()
    speaker.SetMasterVolumeLevelScalar(min(max(level, 0), 100) / 100, None)
    if level > 0:
        speaker.SetMute(0, None)


def set_mute(on: bool):
    _speaker().SetMute(int(on), None)


async def _loud_as(change: dict) -> bool | None:
    level, mute = await on_com(get_volume)
    now = mute if change["key"] == "mute" else level
    near = lambda x: x is not None and abs(now - x) <= 1 and (change["key"] != "mute" or now == x)  # noqa: E731
    return True if near(change["now"]) else False if near(change["was"]) else None


async def _as_loud_as_before(change: dict) -> bool:
    if await _loud_as(change) is not True:
        return False
    await on_com(set_mute if change["key"] == "mute" else set_volume, change["was"])
    return True


runner.card(
    ability="Music", does=("volume", "louder", "quieter", "mute", "unmute"), can="sets how loud the PC is, or one program on it", limits="only the PC's own speakers and headphones",
    where="pc", risk="undo", within=12, look=_loud_as, undo=_as_loud_as_before,
)  # fmt: skip


async def _plays_so(change: dict) -> bool | None:
    """Whether the player is as it was told to be. Not every player says."""
    found = await players()
    if change["key"] == "playing":
        return any(map(playing, found)) == change["now"]
    if not found:
        return None
    about = found[0].get_playback_info()
    now = about.is_shuffle_active if change["key"] == "shuffle" else about.auto_repeat_mode
    return None if now is None else (bool(now) if change["key"] == "shuffle" else int(now)) == change["now"]


runner.card(
    ability="Music", does=("pause", "resume", "shuffle", "repeat"), can="controls what is playing", limits="only players that tell Windows what they play", where="pc", risk="undo", within=12,
    look=_plays_so, check=True, failed="I told the player, but it didn't do it.",
)  # fmt: skip


class Duck:
    """Turns the music down while somebody is talking, and back up afterwards.

    What it was is also kept in a file: Windows remembers a program's volume, so music would
    stay quiet for good if ARCON stopped in the middle.
    """

    def __init__(self):
        self._was: dict[str, float] = {}
        self._later: asyncio.Task | None = None

    def down(self):
        self._cancel()
        asyncio.ensure_future(on_com(self._down))

    def up(self, after: float = 1.2):
        self._cancel()
        self._later = asyncio.ensure_future(self._up_after(after))

    def _cancel(self):
        if self._later:
            self._later.cancel()
            self._later = None

    async def _up_after(self, seconds: float):
        await asyncio.sleep(seconds)
        await on_com(self.restore)

    def _down(self):
        try:
            for name, active, sound in _sound_of():
                level = sound.GetMasterVolume()
                if active and name not in self._was and level > 0.2:
                    self._was[name] = level
                    SAVED.write_text(json.dumps(self._was), encoding="utf-8")
                    sound.SetMasterVolume(level * 0.2, None)
        except Exception as e:
            logger.warning(f"Could not turn the music down: {e!r}")

    def restore(self):
        if not self._was and SAVED.exists():
            self._was = json.loads(SAVED.read_text(encoding="utf-8"))  # ARCON was stopped too early
        if not self._was:
            return
        try:
            left = dict(self._was)
            for name, _, sound in _sound_of(own=True):  # an older version turned ARCON down as well
                if name in self._was:
                    if abs(sound.GetMasterVolume() - self._was[name] * 0.2) < 0.02:  # otherwise the user moved it meanwhile
                        sound.SetMasterVolume(self._was[name], None)
                    left.pop(name, None)
            self._was = left  # a closed program gets its level back when it is there again: Windows remembers the low one
            if left:
                SAVED.write_text(json.dumps(left), encoding="utf-8")
            else:
                SAVED.unlink(missing_ok=True)
        except Exception as e:
            logger.warning(f"Could not turn the music back up: {e!r}")

    def level(self, name: str) -> float | None:
        """The volume a program had before it was turned down."""
        return self._was.get(name)

    def set_level(self, name: str, level: float):
        if name in self._was:
            self._was[name] = level


duck = Duck()


def moved(level: float, step: float) -> float:
    """The level after a step. "Quieter" never ends in silence: near the bottom it goes down by half."""
    return level / 2 if step < 0 < level and level + step <= 0 else min(max(level + step, 0), 100)


def change_music(step: int | None, level: int | None) -> int | None:
    """Set or change the music player's own volume; None if no player has sound."""
    players = [(n, s) for n, active, s in _sound_of() if active] or [(n, s) for n, _, s in _sound_of() if n == "spotify"]
    result = None
    for name, sound in players:
        was = duck.level(name) or sound.GetMasterVolume()
        now = level / 100 if level is not None else moved(was * 100, step) / 100
        duck.set_level(name, now)
        sound.SetMasterVolume(now * 0.2 if duck.level(name) is not None else now, None)
        result = round(now * 100)
    return result


def _own_window() -> str:
    """The browser ARCON itself speaks through, if its page is open in one."""
    return next((w.exe for w in apps.windows() if w.exe in apps.BROWSERS and re.match(r"ARCON\b", w.title)), "")


_hushed: set[str] = set()  # programs ARCON muted one by one


def unhush() -> bool:
    """Give the programs that were muted one by one their sound back: "unmute everything"."""
    back = False
    for exe, _, sound in _sound_of(browsers=True) if _hushed else ():
        if exe in _hushed and sound.GetMute():
            sound.SetMute(0, None)
            back = True
    _hushed.clear()
    return back


def one_program(name: str, do: str, level: int, step: int, others: bool = False, heard: str = "") -> str:
    """Sound of one program only, or of all others but that one."""
    from files import likeness

    if re.fullmatch(r"(?:the |my )?(?:web ?)?browser", name.strip(), re.I):
        name = Path(apps.default_browser() or "chrome").stem
    name = re.sub(r"^(the|my) | (app|program|window|tab)$", "", name.strip(), flags=re.I)
    sessions = [(exe, s) for exe, _, s in _sound_of(browsers=True, own=not others)]
    short = re.sub(r"^(google|microsoft|mozilla) ", "", name, flags=re.I)
    known = {exe: max(likeness(exe, short), likeness(CALLED.get(exe, exe), short)) for exe, _ in sessions}
    best = max(known.values(), default=0)
    that = {exe for exe, sure in known.items() if sure == best} if best > 0.7 else set()
    if not that and not others:
        return f"{name[:1].upper() + name[1:]} isn't making any sound right now, so I can't change it."
    mine = OWN if OWN in that else _own_window()
    chosen = [(exe, s) for exe, s in sessions if (exe not in that and exe != mine if others else exe in that)]
    if not others and mine in that and (do == "mute" or do == "volume" and level == 0):
        return f"I speak through {CALLED.get(mine, mine.capitalize())} myself, so you wouldn't hear me any more. Shall I turn the whole PC down instead?"
    if not chosen:
        return "Nothing else is making sound."
    if do == "level":
        exe, sound = chosen[0]
        if re.search(r"\b(?:is|are) .{0,30}\b(?:muted|on mute|silent)\b", heard, re.I):
            return f"{'Yes' if sound.GetMute() else 'No'}, {CALLED.get(exe, exe.capitalize())} is {'' if sound.GetMute() else 'not '}muted. It is at {round((duck.level(exe) or sound.GetMasterVolume()) * 100)} percent."
        return f"{CALLED.get(exe, exe.capitalize())} is at {round((duck.level(exe) or sound.GetMasterVolume()) * 100)} percent{', but muted' if sound.GetMute() else ''}."
    now, told = 0, []
    for exe, sound in chosen:
        if do in ("mute", "unmute"):
            sound.SetMute(int(do == "mute"), None)
            (_hushed.add if do == "mute" else _hushed.discard)(exe)
            continue
        was = duck.level(exe) or sound.GetMasterVolume()
        now = level / 100 if do == "volume" else moved(was * 100, step) / 100
        told.append(f"{CALLED.get(exe, exe)} was at {round(was * 100)}")
        duck.set_level(exe, now)
        sound.SetMasterVolume(now * 0.2 if duck.level(exe) is not None else now, None)
        if now > 0:
            sound.SetMute(0, None)
    what = f"Everything but {name}" if others else CALLED.get(chosen[0][0], chosen[0][0].capitalize())
    if do in ("mute", "unmute"):
        skills.before(f"{what} was {'not ' if do == 'mute' else ''}muted")
        return f"{what} is muted." if do == "mute" else f"{what} has sound again."
    skills.before(", ".join(dict.fromkeys(told)))
    return f"{what} is at {round(now * 100)} percent."


CALLED = {"arcon": "ARCON", "msedge": "Edge", "chrome": "Chrome", "code": "VS Code", "vlc": "VLC", "ms-teams": "Teams", "potplayermini64": "PotPlayer", "whatsapp.root": "WhatsApp", "obs64": "OBS", "applemusic": "Apple Music", "valorant-win64-shipping": "Valorant"}


# -- Spotify -------------------------------------------------------------------------------------


async def spotify_address(kind: str, title: str, artist: str) -> str:
    """The Spotify address of it from a web search, or "". Works without Spotify's window."""
    kind = {"any": "track", "song": "track", "podcast": "show"}.get(kind, kind)
    title, artist = (title or artist, "") if kind == "artist" else (title, artist)

    async def page(found: str, number: str) -> tuple[float, str, dict]:
        reply = await web().get(f"https://open.spotify.com/embed/{kind}/{number}", timeout=6, follow_redirects=True)
        data = re.search(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', reply.text, re.S)
        entity = json.loads(data[1])["props"]["pageProps"]["state"]["data"]["entity"]
        by = " ".join([entity.get("subtitle") or "", *(a["name"] for a in entity.get("artists") or [])])
        right = fits((entity.get("subtitle") if kind == "show" else "") or entity["name"], title, artist)
        if artist and not set(apps.words(artist).split()) & set(apps.words(by).split()):
            right = 0
        return right, number, entity

    try:
        found = await find(f"{title} {artist} spotify {kind} open.spotify.com/{kind}")
        numbers = [m[1] for r in found if (m := re.search(rf"open\.spotify\.com/(?:intl-\w+/)?{kind}/(\w{{22}})", r.get("url") or ""))]
        pages = await asyncio.gather(*(page(kind, n) for n in list(dict.fromkeys(numbers))[:3]), return_exceptions=True)
    except Exception as e:
        logger.warning(f"Could not look the music up: {e!r}")
        return ""
    good = [p for p in pages if not isinstance(p, BaseException) and p[0] >= 0.5]
    if not good:
        return ""
    _, number, entity = max(good, key=lambda p: p[0])
    if kind == "track":
        return f"spotify:track:{number}"
    if kind == "show":
        return entity["uri"] if entity.get("type") == "episode" else ""  # the newest one
    # Only a song starts by itself, so it is the first song of the album or playlist.
    first = (entity.get("trackList") or [{}])[0].get("uri")
    return f"{first}?context=spotify:{kind}:{number}" if first else ""


async def radio(name: str) -> tuple[apps.Site, bool] | None:
    """A radio station that can be heard on the web, by its name, else by its kind of music, and whether it is only its page."""
    name = re.sub(r"\b(?:the|a|some|live|station|online)\b", " ", name, flags=re.I)
    for by, words in (("name", " ".join(name.split())), ("tag", " ".join(re.sub(r"\b(?:radio|fm|music)\b", " ", name, flags=re.I).lower().split()))):
        if not words:
            continue
        reply = await web().get("https://all.api.radio-browser.info/json/stations/search", params={by: words, "limit": 12, "hidebroken": "true", "order": "clickcount", "reverse": "true"}, headers={"user-agent": "voice-assistant/1.0"}, timeout=8, follow_redirects=True)
        found = [s for s in reply.raise_for_status().json() if s.get("url_resolved")]
        # The browser plays a plain stream by itself.
        found.sort(key=lambda s: (s["hls"], not s["url_resolved"].startswith("https"), -fits(s["name"], words)))
        if found:
            best = found[0]
            page = best["homepage"] if best["hls"] else ""
            return apps.Site(" ".join(re.sub(r"\(.*?\)|\[.*?\]", "", best["name"]).split())[:60], page or best["url_resolved"]), bool(page)
    return None


async def youtube(query: str) -> apps.Site | None:
    """The first YouTube video for these words."""
    page = await web().get(
        "https://www.youtube.com/results",
        params={"search_query": query},
        headers={"accept-language": "en", "user-agent": "Mozilla/5.0"},
        timeout=8,
        follow_redirects=True,
    )
    found = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,1200}?"title":\{"runs":\[\{"text":"(.*?)"\}', page.text)
    if not found:
        return None
    return apps.Site(json.loads(f'"{found[2]}"'), f"https://www.youtube.com/watch?v={found[1]}")


# -- requests ------------------------------------------------------------------------------------


def plain(text: str) -> dict | None:
    """What a plain request means, or None if it needs reading."""
    said = bare(text)
    said = re.sub(r"(?i)^play$", "resume", said)
    if match := SET.fullmatch(said):
        level = LEVELS.get(match["level"].lower())
        level = int(match["level"]) if level is None else level
        return {"do": "volume", "level": min(level, 100), "music": match["what"].lower() in ("music", "spotify")}
    for pattern, means in PLAIN:
        if pattern.fullmatch(said):
            if means == "step":
                down = re.search(r"\b(down|quieter|softer|decrease|lower|reduce)\b", said, re.I)
                small, big = re.search(r"\b(bit|little)\b", said, re.I), re.search(r"\blot\b", said, re.I)
                size = 5 if small else 25 if big else 10
                music = re.search(r"\b(music|song|spotify)\b", said, re.I)
                return {"do": "quieter" if down else "louder", "size": size, "music": bool(music)}
            if means in ("any", "liked"):
                return {"do": "play", "kind": means}
            return {"do": means}
    match = SONG.fullmatch(said)
    if match and " and " not in match["artist"].lower() and not re.search(r"\b(something|anything|playlist|album|songs?)\b", match["title"], re.I):
        return {"do": "play", "kind": "song", "open_end": True, **{k: v or "" for k, v in match.groupdict().items()}}
    return None


class Music(Skill):
    WORDS, ASKS = WORDS, READ
    SHAPE = shape(
        do=DO, kind=["song", "artist", "album", "playlist", "liked", "any"], title=str, artist=str, on=["", "spotify", "youtube"], level=int, rest=str
    )

    def plain(self, text: str) -> dict | None:
        if re.fullmatch(r"skip (?:this|that)(?: (?!part|step|question|ad|page|bit|one test)[\w']+){1,2}", bare(text), re.I):
            return {"do": "next"}  # "Skip this garbage."
        return plain(text)

    def same(self, want: dict):
        return (want["do"], want.get("title"), want.get("artist")) if want["do"] == "play" else want["do"]

    def check(self, want: dict, heard: str) -> dict:
        if want["do"] == "louder" and re.search(r"\b(half as loud|less loud|not (so|as) loud)\b", heard, re.I):
            want["do"] = "quieter"
        if want["do"] in ("play", "pause", "resume", "next", "previous", "louder", "quieter", "mute", "unmute", "shuffle", "restart") and re.match(r"(?:what|which|who|when|where)\b(?! (?:if|about))", bare(heard), re.I):
            want["do"] = "none"  # "What comes after this song?" must not skip it
        if (want["do"] == "what" or want["do"] == "volume" and want["level"] < 0) and ASKS_VOLUME.search(heard) and not ABOUT_SONG.search(heard):
            want["do"] = "level"  # the model has no word for "so how high is the volume now?" and takes the nearest
        if want["do"] == "volume" and not 0 <= want["level"] <= 100:
            want["do"] = "none"
        if want["do"] == "what" and want.get("title") and not re.search(r"\b(this|that|it|playing|listening|on now)\b", heard, re.I):
            want["do"] = "none"  # "who sings Blinding Lights?" is a question, not about what is playing
        if want["do"] == "play":
            if want["kind"] in ("song", "album", "playlist") and not want["title"]:
                want["kind"] = "artist" if want["artist"] else "any"
            if re.fullmatch(r"\W*(open|start|launch|go to) (spotify|youtube)\W*", want.get("rest", ""), re.I):
                want["rest"] = ""  # playing already opens it
        return want

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        if re.fullmatch(r"\W*stop\W*", turns[-1][1], re.I) and not any(playing(p) for p in await players()):
            return "", turns[-1][1], ""  # only "stop talking"
        return await super().handle(turns, sure)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Music: {want}")
        came = await self._act(want | {"heard": turns[-1][1] if turns else ""})
        return came if isinstance(came, Result) else (came, "")

    @staticmethod
    async def _to(level: int, was: int) -> Result:
        """Set the volume and look whether it is there."""
        skills.before(f"the volume was {was}")
        runner.about_to("volume", was, level)
        for _ in range(2):
            await on_com(set_volume, level)
            now, mute = await on_com(get_volume)
            if abs(now - level) <= 1:
                return Result(f"Volume at {level} percent" + (", but it's still muted." if mute and level else "."), how=How.NOT_DONE if mute and level else How.DONE)
        return Result(f"I couldn't set the volume to {level} percent. It is at {now}.", how=How.NOT_DONE)

    async def _act(self, want: dict) -> str:
        do = want["do"]
        if do == "play":
            return await self._play(want)
        if do == "earlier":
            return earlier(float(want.get("minutes") or 0))
        if want.get("app") and do in ("volume", "louder", "quieter", "mute", "unmute", "level"):
            step = want.get("size", 10) * (1 if do == "louder" else -1)
            return await on_com(one_program, want["app"], do, want.get("level", -1), step, bool(want.get("others")), want.get("heard", ""))
        if do == "volume":
            if want.get("music") and await on_com(change_music, None, want["level"]) is not None:
                return f"Music at {want['level']} percent."
            return await self._to(want["level"], (await on_com(get_volume))[0])
        if do in ("louder", "quieter"):
            step = want.get("size", 10) * (1 if do == "louder" else -1)
            if want.get("music") and (now := await on_com(change_music, step, None)) is not None:
                return f"Music at {now} percent."
            level, _ = await on_com(get_volume)
            return await self._to(min(max(round(moved(level, step)), min(level, 1)), 100), level)
        if do in ("mute", "unmute"):
            runner.about_to("mute", (await on_com(get_volume))[1], do == "mute")
            await on_com(set_mute, do == "mute")
            if (await on_com(get_volume))[1] != (do == "mute"):
                return Result("I couldn't mute it." if do == "mute" else "I couldn't turn the sound back on.", how=How.NOT_DONE)
            if do == "unmute":
                import rough

                rough.book.settled("unmute")
            if do == "unmute" and await on_com(unhush):
                return Result("Everything has sound again.")
            return Result("Muted." if do == "mute" else "Sound is back on.")
        if do == "level":
            level, mute = await on_com(get_volume)
            if re.search(r"\b(?:is|are) (?:it|the (?:sound|volume|pc)|everything|we|you) (?:still )?(?:muted|on mute|silent|off)\b", want.get("heard", ""), re.I):
                return f"{'Yes, it is muted' if mute else 'No, it is not muted'}. The volume is at {level} percent."
            return f"The volume is at {level} percent" + (", but it's muted." if mute else ".")
        found = await players()
        if not found:
            return "Windows isn't telling me what's playing right now, so I can't do that." if silent else "Nothing is playing."
        if do == "what":
            title, artist = await song(found[0])
            if not title:
                return "I can't see what's playing."
            return f"{'This is' if playing(found[0]) else 'Paused right now, it was'} {named(title, artist)}."
        if do in ("restart", "jump"):
            return await jumped(found[0], 0.0 if do == "restart" else None, float(want.get("seconds") or 0), want.get("to_second", -1))
        if do in ("shuffle", "repeat"):
            return await in_order(found[0], do, want.get("mode", ""))
        if do == "pause":
            active = [p for p in found if playing(p)]
            runner.about_to("playing", True, False)
            for player in active:
                await player.try_pause_async()
            return "Paused." if active else "Nothing is playing."
        if do == "resume":
            if playing(found[0]):
                return "It's already playing."
            title, artist = await song(found[0])
            runner.about_to("playing", False, True)
            return f"Playing {named(title, artist)}." if await found[0].try_play_async() else "I couldn't resume it."
        old = await song(found[0])
        if old[0]:
            skills.before(f"{named(*old)} was playing")
        done = await (found[0].try_skip_next_async() if do == "next" else found[0].try_skip_previous_async())
        if not done:
            return "That player doesn't let me skip."
        new = await self._changed(found[0].source_app_user_model_id, old, 2.5)
        if new:
            return f"{named(*new)}."
        return Result("I pressed next, but I don't see another song yet." if do == "next" else "Going back.", how=How.CANNOT_TELL)

    async def _changed(self, player: str, old: tuple[str, str], seconds: float) -> tuple[str, str] | None:
        """The song that is playing now, once it is another one."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            for p in await players():
                if player.lower() in p.source_app_user_model_id.lower() and playing(p):
                    now = await song(p)
                    if now[0] and now != old:
                        await asyncio.sleep(0.15)  # the title can arrive before the artist
                        return await song(p)
            await asyncio.sleep(0.1)
        return None

    async def _play(self, want: dict) -> str:
        kind, title, artist = want.get("kind", "any"), want.get("title", ""), want.get("artist", "")
        words = " ".join(filter(None, (title, artist)))
        if kind == "radio":
            return await self._play_radio(words or "radio")
        if kind == "podcast" and not words:
            return "Which podcast?"
        if want.get("on") == "youtube" or "spotify" not in apps._apps:
            return await self._play_video(words or "music mix")
        before = await players()
        spotify = next((p for p in before if is_spotify(p)), None)
        if kind == "any" and not words:
            if spotify and await spotify.try_play_async():
                return f"Playing {named(*await song(spotify))}."
            kind = "liked"
        old = await song(spotify) if spotify else ("", "")
        if old[0]:
            skills.before(f"{named(*old)} was {'playing' if playing(spotify) else 'paused'}")
        front, window = apps.user32.GetForegroundWindow(), next((x for x in apps.windows() if x.exe == "spotify"), None)
        hidden = bool(window and apps.user32.IsIconic(window.handle))
        for other in before:  # nothing may go on under the new music
            if playing(other) and not is_spotify(other):
                await other.try_pause_async()
        new = None
        done, address = "" if kind == "podcast" else await on_com(play, kind, title, artist), ""
        if done == "pressed":
            new = await self._changed("spotify", old, 4)
        elif done == "playing":  # it is on already
            new = old if old[0] else None
        if not new and words and (address := await spotify_address(kind, title, artist)):
            logger.info(f"Spotify: opening {address}")
            await asyncio.to_thread(open_page, address)
            new, done = await self._changed("spotify", old, 6), "pressed"
        if kind == "podcast" and not new and address:
            return f"Here is the newest episode of {title or artist} in Spotify. Press play if it doesn't start by itself."
        if not new and done == "pressed":  # it was the same song as before
            again = next((p for p in await players() if is_spotify(p) and playing(p)), None)
            new = await song(again) if again else None
        window = next((x for x in apps.windows() if x.exe == "spotify"), None)
        if hidden and window:
            apps.user32.ShowWindow(window.handle, 6)
        if front and (not window or front != window.handle):
            await asyncio.to_thread(apps.focus, front)  # the user was busy with something else
        if new:
            return f"Playing {named(*new)}."
        if words:
            return await self._play_video(words, f"I couldn't start {words} on Spotify. ")
        return "I couldn't start Spotify."

    async def _play_radio(self, words: str) -> str:
        try:
            station = await radio(words)
        except Exception as e:
            logger.warning(f"Could not look up a radio station: {type(e).__name__}")
            return "I can't reach the list of radio stations right now."
        if not station:
            return f"I found no station called {words}."
        for other in await players():  # nothing may go on under it
            if playing(other):
                await other.try_pause_async()
        logger.info(f"Radio: {station[0].name}")
        station, page = station
        await asyncio.to_thread(apps.launch, station)
        return f"Here is the page of {station.name}. Press play there." if page else f"Here is {station.name}, in the browser."

    async def _play_video(self, words: str, before: str = "") -> str:
        video = await youtube(words)
        if not video or before and fits(video.name, words) < 0.5:
            return f"I couldn't find {words}."
        logger.info(f"Playing {video}")
        await asyncio.to_thread(apps.launch, video)
        return f"{before}Here is {named(video.name, '')} on YouTube."
