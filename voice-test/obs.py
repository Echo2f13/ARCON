"""Records the screen or the voice with OBS Studio.

ARCON starts OBS out of the way (in the tray), already recording, and uses the shortcuts the user has set in OBS
for the rest. OBS writes every start and stop into its log, so that is where ARCON sees whether it records, also when
the user presses the shortcut. The user's own scenes stay as they are: a recording that needs the microphone uses a
copy named ARCON, which is removed again afterwards.
"""

import asyncio
import copy
import ctypes
import json
import os
import re
import subprocess
import time
import uuid
import winreg
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from loguru import logger

import apps
import skills
import vault
from skills import REQUEST, Skill, Turns, bare, on_com, shape

user32 = ctypes.WinDLL("user32")
HOME = Path(os.environ.get("ARCON_OBS_DIR") or Path(os.environ.get("APPDATA", ".")) / "obs-studio")
STATE = vault.STATE / "obs.json"
OURS = "ARCON"  # the name of the copied scenes
PATIENCE = 25  # seconds for OBS to start and record


# -- OBS's own files -------------------------------------------------------------------------------


def program() -> Path | None:
    """Where OBS is installed."""
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for place in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall\OBS Studio", r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\OBS Studio"):
            try:
                with winreg.OpenKey(root, place) as key:
                    path = Path(winreg.QueryValueEx(key, "DisplayIcon")[0].split(",")[0].strip('"'))
                    if path.is_file():
                        return path
            except OSError:
                pass
    path = Path(os.environ.get("ProgramFiles", "")) / "obs-studio/bin/64bit/obs64.exe"
    return path if path.is_file() else None


def _setting(file: Path, name: str) -> str:
    try:
        return next((x.split("=", 1)[1].strip() for x in file.read_text("utf-8-sig").splitlines() if x.startswith(name + "=")), "")
    except OSError:
        return ""


def log() -> tuple[bool, str]:
    """(whether OBS records, the file it records or recorded last), from OBS's newest log."""
    try:
        newest = max((HOME / "logs").glob("*.txt"), key=lambda f: f.stat().st_mtime)
        text = newest.read_text("utf-8", errors="replace")
    except (OSError, ValueError):
        return False, ""
    return state_of(text)


def state_of(text: str) -> tuple[bool, str]:
    marks = re.findall(r"==== Recording (Start|Stop) =|Writing [^\n]*?file '([^\n]+?)'\.\.\.|(File output complete)", text)
    files = [path for _, path, _ in marks if path]
    last = next((mark for mark, _, _ in reversed(marks) if mark), "")
    return last == "Start", files[-1] if files else ""


def shortcut(action: str) -> tuple[list[int], int] | None:
    """The keys the user has set in OBS: (the ones to hold, the key). StartRecording, StopRecording and so on."""
    profile = _setting(HOME / "user.ini", "ProfileDir") or "Untitled"
    line = _setting(HOME / "basic" / "profiles" / profile / "basic.ini", f"OBSBasic.{action}")
    try:
        bound = next(b for b in json.loads(line)["bindings"] if b.get("key"))
    except (ValueError, KeyError, StopIteration):
        return None
    name = bound["key"].removeprefix("OBS_KEY_")
    if re.fullmatch(r"NUM\d", name):
        key = 0x60 + int(name[3:])
    elif re.fullmatch(r"F\d{1,2}", name):
        key = 0x6F + int(name[1:])
    elif re.fullmatch(r"[A-Z0-9]", name):
        key = ord(name)
    else:
        return None
    return [code for held, code in (("control", 0x11), ("alt", 0x12), ("shift", 0x10), ("command", 0x5B)) if bound.get(held)], key


def press(action: str) -> bool:
    """Press the user's shortcut so that only OBS sees it. In a browser, Ctrl+2 would also change the tab."""
    if not (keys := shortcut(action)):
        return False
    held, key = keys
    flags = sum({0x11: 2, 0x12: 1, 0x10: 4, 0x5B: 8}[k] for k in held)
    taken = user32.RegisterHotKey(None, 0x4F42, flags, key)  # what is registered does not reach the window in front
    try:
        for k in [*held, key]:
            user32.keybd_event(k, user32.MapVirtualKeyW(k, 0), 0, 0)
        time.sleep(0.12)  # OBS looks at the keys 40 times a second
    finally:
        for k in [key, *reversed(held)]:
            user32.keybd_event(k, user32.MapVirtualKeyW(k, 0), 2, 0)
        time.sleep(0.05)
        if taken:
            user32.UnregisterHotKey(None, 0x4F42)
    return True


# -- scenes with a microphone ----------------------------------------------------------------------


def with_microphone(scenes: dict, voice: bool) -> dict:
    """A copy of the user's scenes with the microphone on; for a voice recording also an empty scene without PC sound."""
    ours = copy.deepcopy(scenes) | {"name": OURS}
    mic = ours.setdefault("AuxAudioDevice1", {"name": "Mic/Aux", "id": "wasapi_input_capture", "versioned_id": "wasapi_input_capture", "settings": {"device_id": "default"}, "mixers": 255, "volume": 1.0, "enabled": True})  # fmt: skip
    mic |= {"muted": False, "enabled": True, "volume": mic.get("volume") or 1.0}
    if not voice:
        return ours
    for name, source in ours.items():
        if name.startswith("DesktopAudioDevice"):
            source["muted"] = True
    pattern = next((s for s in ours.get("sources", []) if s.get("id") == "scene"), {"id": "scene", "versioned_id": "scene"})
    empty = copy.deepcopy(pattern) | {"name": "Voice", "uuid": str(uuid.uuid4()), "hotkeys": {}, "settings": {"id_counter": 0, "custom_size": False, "items": []}}
    ours["sources"] = [s for s in ours.get("sources", []) if s.get("name") != "Voice"] + [empty]
    ours["scene_order"] = [s for s in ours.get("scene_order", []) if s.get("name") != "Voice"] + [{"name": "Voice"}]
    ours["current_scene"] = ours["current_program_scene"] = "Voice"
    return ours


def prepare(kind: str, mic: bool) -> bool:
    """Note which scenes OBS has to open again afterwards, and put the copy next to them if the microphone is needed."""
    name, file = _setting(HOME / "user.ini", "SceneCollection"), _setting(HOME / "user.ini", "SceneCollectionFile")
    if name == OURS:  # left over from a recording that ended badly
        kept = json.loads(STATE.read_text("utf-8")) if STATE.exists() else {}
        name, file = kept.get("scenes", "Untitled"), kept.get("file", "Untitled.json")
    file = file if file.endswith(".json") else f"{file}.json"
    STATE.write_text(json.dumps({"scenes": name, "file": file, "kind": kind}), "utf-8")
    if not mic:
        return True
    try:
        scenes = json.loads((HOME / "basic" / "scenes" / file).read_text("utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"OBS: could not read the scenes: {e!r}")
        return False
    (HOME / "basic" / "scenes" / f"{OURS}.json").write_text(json.dumps(with_microphone(scenes, kind == "voice")), "utf-8")
    return True


def put_back():
    """Let OBS open the user's own scenes next time. Only while OBS is closed, because it writes this when it ends."""
    if not STATE.exists() or running():
        return
    kept = json.loads(STATE.read_text("utf-8"))
    file = HOME / "user.ini"
    if _setting(file, "SceneCollection") == OURS:
        raw = file.read_bytes()
        for key, value in (("SceneCollection", kept["scenes"]), ("SceneCollectionFile", kept["file"])):
            raw = re.sub(rf"(?m)^{key}=[^\r\n]*".encode(), lambda _, new=f"{key}={value}".encode(): new, raw)
        file.write_bytes(raw)
    for name in (f"{OURS}.json", f"{OURS}.json.bak"):
        (HOME / "basic" / "scenes" / name).unlink(missing_ok=True)
    STATE.unlink()


# -- the program -----------------------------------------------------------------------------------


def _windows() -> list[tuple[int, str]]:
    """OBS's main window, also when it is hidden in the tray."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        title = ctypes.create_unicode_buffer(300)
        user32.GetWindowTextW(wintypes.HWND(handle), title, 300)
        if re.match(r"OBS (Studio )?\d.* - ", title.value):
            found.append((handle, title.value))
        return True

    user32.EnumWindows(each, 0)
    return found


def running() -> bool:
    out = subprocess.run(["tasklist", "/fi", "imagename eq obs64.exe", "/nh"], capture_output=True, text=True, creationflags=0x08000000).stdout
    return "obs64.exe" in out.lower()


def launch(exe: Path, *more: str):
    subprocess.Popen([str(exe), "--startrecording", "--minimize-to-tray", "--disable-updater", *more], cwd=exe.parent)


def close() -> bool:
    """Ask OBS to end, like the X of its window."""
    for handle, _ in _windows():
        user32.PostMessageW(wintypes.HWND(handle), 0x10, 0, 0)
    end = time.monotonic() + 12
    while time.monotonic() < end:
        if not running():
            return True
        time.sleep(0.4)
    return False


def show():
    for handle, _ in _windows()[:1]:
        user32.ShowWindow(wintypes.HWND(handle), 9)
        apps.focus(handle)


# -- files -----------------------------------------------------------------------------------------


def seconds_of(file: Path) -> float:
    import av

    with av.open(str(file)) as media:
        return (media.duration or 0) / 1_000_000


def silent(file: Path) -> bool:
    """Whether there is no sound at all in the first ten minutes."""
    import av
    import numpy as np

    with av.open(str(file)) as media:
        for n, frame in enumerate(media.decode(audio=0)):
            if np.abs(frame.to_ndarray()).max() > 0.002:
                return False
            if n > 28000:
                break
    return True


def muted() -> bool:
    """Whether Windows has the microphone switched off. Runs on the "windows" thread."""
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    try:
        microphone = AudioUtilities.GetMicrophone().Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return bool(microphone.QueryInterface(IAudioEndpointVolume).GetMute())
    except Exception as e:
        logger.debug(f"OBS: could not ask about the microphone: {e!r}")
        return False


def only_sound(video: Path) -> Path:
    """The sound of a recording as a file of its own, unchanged. The video, which is empty, goes to the recycle bin."""
    import av

    sound = video.with_name(f"Voice {video.stem}.m4a")
    with av.open(str(video)) as source, av.open(str(sound), "w", format="ipod") as target:
        stream = source.streams.audio[0]
        copied = target.add_stream_from_template(stream)
        for packet in source.demux(stream):
            if packet.dts is not None:
                packet.stream = copied
                target.mux(packet)
    if abs(seconds_of(sound) - seconds_of(video)) > 1.5:
        logger.warning("OBS: the sound is shorter than the recording, so I keep both")
    else:
        recycle(video)
    return sound


class _FileJob(ctypes.Structure):
    _fields_ = [("window", wintypes.HWND), ("job", ctypes.c_uint), ("source", ctypes.c_wchar_p), ("target", ctypes.c_wchar_p), ("flags", ctypes.c_ushort), ("aborted", ctypes.c_int), ("names", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]  # fmt: skip


def recycle(file: Path):
    job = _FileJob(None, 3, str(file) + "\0", None, 0x40 | 0x10 | 0x4 | 0x400, 0, None, None)  # delete, but to the recycle bin, and quietly
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(job))


def spoken(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    if not minutes:
        return f"{rest} second{'s' * (rest != 1)}"
    return f"{minutes} minute{'s' * (minutes != 1)}" + (f" and {rest} seconds" if rest and minutes < 5 else "")


# -- requests --------------------------------------------------------------------------------------

REC = r"(?:record(?:ing|er)?)"
MINE = r"(?:my|the|this|a|an|our)"
START = re.compile(
    rf"(?:(?:start|begin|make|do|take|turn on|open obs and|open obs and start) )?(?:{MINE} )?(?:new )?(?:screen|video|desktop|display) ?{REC}"
    rf"|(?:(?:start|begin) )?{REC} (?:{MINE} )?(?:whole |entire )?(?:screen|desktop|display|video|window|pc|laptop|monitor)"
    rf"|record(?: something)?|(?:start|begin) (?:{MINE} )?{REC}|{REC} (?:this|now|this now|it)|(?:start|begin) obs {REC}|(?:open|start) obs and (?:start )?{REC}",
    re.I,
)
VOICE = re.compile(
    rf"(?:(?:start|begin|make|do|take|turn on) )?(?:{MINE} )?(?:new )?(?:voice|audio|sound|speech|microphone|mic) ?(?:{REC}|memo)"
    rf"|(?:(?:start|begin) )?{REC} (?:{MINE} )?(?:new )?(?:voice(?: memo| note)?|audio|sound|speech|voice only|only (?:my )?voice|microphone|mic|me|myself|what i say|me (?:talking|speaking|singing))",
    re.I,
)
WITH_VOICE = re.compile(r",? (?:together |along )?(?:with|and|plus|including) (?:my |the |me )?(?:own )?(?:voice|microphone|mic|audio|commentary|talking|sound of my voice)(?: (?:on|too|as well))?$", re.I)
STOP = re.compile(rf"(?:(?:please )?(?:stop|end|finish|quit|turn off|close|stop and save|save) )(?:{MINE} )?(?:(?:screen|voice|audio|video|obs|sound) ?)?{REC}(?: (?:my |the )?(?:screen|voice|audio|video|me|now|it))?(?: and save (?:it|that))?|{REC} (?:off|stop)|stop obs", re.I)
STOP_AND = re.compile(r"(?P<stop>.+?),? and (?:then )?(?:play|open|show(?: me)?|watch|listen to|let me (?:see|hear|watch)) (?:it|that|the (?:recording|file|video))(?: back)?", re.I)
PAUSE = re.compile(rf"(?:pause|hold) (?:{MINE} )?(?:(?:screen|voice|audio|video) ?)?{REC}", re.I)
RESUME = re.compile(rf"(?:resume|continue|unpause|go on with|carry on) (?:{MINE} )?(?:(?:screen|voice|audio|video) ?)?{REC}", re.I)
STATUS = re.compile(rf"(?:are you|is (?:it|obs|{MINE} (?:screen |voice )?recording)|am i|are we)(?: still| already)? ?(?:{REC}|running|on|going|recorded)?(?: (?:my |the )?(?:screen|voice|me|this|now))?(?: right now| now)?|how long (?:have (?:you|i|we)|has (?:it|the recording|obs)|is the recording)(?: been)? ?(?:{REC}|going|running|now)?(?: (?:going|running))?(?: for)?", re.I)
LAST = re.compile(rf"(?:open|play|show(?: me)?|find|where(?:'s| is| are| did you (?:save|put)))(?: {MINE})?(?: last| latest| newest| new)? ?(?:screen |voice |video |audio |obs )?recordings?(?: (?:saved|stored|you made|i made|folder))?", re.I)


class Recorder(Skill):
    WORDS = re.compile(r"\brecord(ing|er|ings)?\b(?!.*\b(world|broken|label|store|player|high|low)\b)|\bobs\b|\bvoice memo\b|\b(video|clip|movie) of (my|the|this) (whole |entire )?(screen|desktop|window)\b", re.I)
    ASKS = """\
The user talks to a voice assistant that can record their screen or their voice with OBS Studio. Read what they want right now.

Reply as JSON: {"do": ..., "voice": ..., "rest": ...}
- do: "screen" to start recording the screen; "voice" to start recording only their voice or sound; "stop" to stop and save; "pause"; "resume"; "status" if they ask whether or how long it is recording; "last" to open or find the last recording; "none" for everything else: music records, sports records, keeping a record of something, writing something down, setting up or streaming with OBS, opening OBS without recording, or only talking about recordings.
- voice: true if the screen recording should have their own voice or microphone in it.
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"Can you capture a video of what I'm doing here while I explain it? Record it with OBS." -> {"do": "screen", "voice": true, "rest": ""}
"I want to practise my talk, record me." -> {"do": "voice", "voice": true, "rest": ""}
"Okay that's enough, stop the recording and open Chrome." -> {"do": "stop", "voice": false, "rest": "open Chrome"}
"Who holds the world record for the marathon?" -> {"do": "none", "voice": false, "rest": ""}
"Keep a record of what I spend." -> {"do": "none", "voice": false, "rest": ""}
"How do I record my screen in OBS?" -> {"do": "none", "voice": false, "rest": ""}
"The recording yesterday was bad." -> {"do": "none", "voice": false, "rest": ""}
"""
    SHAPE = shape(do=("screen", "voice", "stop", "pause", "resume", "status", "last", "none"), voice=bool, rest=str)

    def __init__(self):
        super().__init__()
        self._job: asyncio.Task | None = None  # runs as long as the recording does
        self._kind, self._since, self._paused, self._ours = "", 0.0, False, False
        self._newest: Path | None = None
        self._stopping = False
        self._saved = ""

    @property
    def busy(self) -> bool:
        """Whether something is being recorded or still being saved, also if the user started it."""
        return bool(self._job and not self._job.done()) or log()[0] and running()

    def plain(self, text: str) -> dict | None:
        said = re.sub(r"\s+(?:please|now|for me|with obs|in obs|using obs|on obs|through obs)$", "", re.sub(r"\s+(?:please|for me)$", "", bare(text), flags=re.I), flags=re.I)
        if (both := STOP_AND.fullmatch(said)) and STOP.fullmatch(both["stop"]):
            return {"do": "stop", "voice": False, "rest": "open the last recording"}
        for pattern, do in ((STOP, "stop"), (PAUSE, "pause"), (RESUME, "resume"), (LAST, "last")):
            if pattern.fullmatch(said):
                return {"do": do, "voice": False}
        if re.fullmatch(r"where (?:do|does|did|are|is|have) (?:all )?(?:my |the |your |you save (?:my |the )?)?(?:screen |voice |obs )?recordings? (?:go|gone|saved|kept|stored|end up|land|live|be saved|get saved|be)(?: to)?", said, re.I):
            return {"do": "where", "voice": False}
        if STATUS.fullmatch(said) and re.search(r"record", said, re.I):
            return {"do": "status", "voice": False}
        without = WITH_VOICE.sub("", said)
        if VOICE.fullmatch(said):
            return {"do": "voice", "voice": True}
        if START.fullmatch(without):
            return {"do": "screen", "voice": without != said}
        return None

    def check(self, want: dict, heard: str) -> dict:
        if not REQUEST.match(want.get("rest", "")):
            want["rest"] = ""
        if want["do"] in ("screen", "voice") and re.match(r"\W*(how|what|why|when|who|did|does|is|was)\b", heard, re.I):
            want["do"] = "none"
        return want

    def same(self, want: dict):
        return want["do"], time.monotonic() // 20

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        logger.info(f"OBS: {do}")
        exe = await asyncio.to_thread(program)
        if not exe:
            return "I can't find OBS on this PC.", ""
        recording, file = await asyncio.to_thread(log)
        up = await asyncio.to_thread(running)
        recording = recording and up
        if do in ("screen", "voice"):
            return await self._start(exe, do, want.get("voice", False), recording, up, want.get("yes", False)), ""
        if do == "last":
            return await self._open_last(file), ""
        if do == "where":
            return f"They go to your {file.parent.name} folder. Say open the last recording to see the newest." if file else "OBS saves them in your Videos folder. There is none yet that I know of.", ""
        if not recording:
            starting = self._job and not self._job.done()
            return ("It is just starting." if starting and do == "status" else "Nothing is being recorded."), ""
        if do == "stop":
            return await self._stop(), ""
        if do in ("pause", "resume"):
            return await self._pause(do == "pause", Path(file)), ""
        length = f" for {spoken(time.monotonic() - self._since)}" if self._since else ""
        return f"Yes, OBS is recording{length}.", ""

    async def _start(self, exe: Path, kind: str, mic: bool, recording: bool, up: bool, sure: bool) -> str:
        if recording:
            return "OBS is already recording. Say stop recording when you are done."
        if self._job and not self._job.done():
            return "It is just starting."
        mic = mic or kind == "voice"
        if mic and await on_com(muted):
            return "Your microphone is switched off in Windows. Switch it on, then ask me again."
        if up and mic:
            if not sure:
                self.question = {"do": kind, "voice": mic}
                return "OBS is open with your own scenes. Should I close it and start it with the microphone on?"
            if not await asyncio.to_thread(close):
                return "OBS did not close. Please close it, then ask me again."
            up = False
        await asyncio.to_thread(put_back)
        if up and not shortcut("StartRecording"):
            return "OBS is open, but it has no shortcut to start a recording. You can set one in OBS under Settings, Hotkeys."
        if not up and not await asyncio.to_thread(prepare, kind, mic):
            return "I couldn't read your OBS scenes."
        self._kind, self._since, self._paused, self._ours, self._stopping = kind, 0.0, False, not up, False
        self._job = asyncio.create_task(self._record(exe, kind, mic, up))
        what = "your voice" if kind == "voice" else "your screen and your voice" if mic else "your screen"
        return f"Okay, I'll record {what}. I'll tell you when it runs."

    async def _record(self, exe: Path, kind: str, mic: bool, up: bool):
        """Start, wait until it stops, whoever stops it, and tidy up."""
        try:
            before = (await asyncio.to_thread(log))[1]
            if up:
                await asyncio.sleep(3)  # until ARCON has said that it will
                await on_com(press, "StartRecording")
            else:
                await asyncio.to_thread(launch, exe, *(("--collection", OURS) if mic else ()), *(("--scene", "Voice") if kind == "voice" else ()))
            end = time.monotonic() + PATIENCE
            while not ((now := await asyncio.to_thread(log))[0] and now[1] != before):
                if time.monotonic() > end:
                    await asyncio.to_thread(show)
                    await skills.speak_up("OBS did not start recording. Its window is open now, please look what it says.", must=True)
                    return
                await asyncio.sleep(0.3)
            self._since, file = time.monotonic(), Path(now[1])
            logger.info(f"OBS: records {kind} to {file.name}")
            await skills.speak_up("Recording now. Say Arcon, stop recording, when you are done." if kind == "voice" else "Recording now.", must=True)
            while (await asyncio.to_thread(log))[0] and await asyncio.to_thread(running):
                await asyncio.sleep(0.5 if self._stopping else 2)
            self._saved = await self._finish(kind, file)
            if not self._stopping:
                await skills.speak_up(self._saved, must=True)
        except Exception as e:
            logger.warning(f"OBS: {e!r}")
            self._saved = "Something went wrong with the recording. The file should still be in your Videos folder."
            await skills.speak_up(self._saved, must=True)
        finally:
            self._since = 0.0

    async def _finish(self, kind: str, file: Path) -> str:
        await asyncio.sleep(0.5)
        if self._ours:
            await asyncio.to_thread(close)
            await asyncio.to_thread(put_back)
        if not file.exists():
            return "The recording stopped, but I can't find its file."
        length = await asyncio.to_thread(seconds_of, file)
        quiet = ""
        if kind == "voice":
            if await asyncio.to_thread(silent, file):
                quiet = " But I hear nothing in it, so please check your microphone."
            file = await asyncio.to_thread(only_sound, file)
        self._newest = file
        logger.info(f"OBS: saved {file.name}")
        return f"Saved in your {file.parent.name} folder, {spoken(length)} long.{quiet}"

    async def _stop(self) -> str:
        self._stopping = True
        if not await on_com(press, "StopRecording"):
            await asyncio.to_thread(show)
            return "OBS has no shortcut to stop. I opened its window, please press Stop Recording there."
        end = time.monotonic() + 8
        while (await asyncio.to_thread(log))[0]:
            if time.monotonic() > end:
                self._stopping = False
                await asyncio.to_thread(show)
                return "OBS did not stop. I opened its window, please press Stop Recording there."
            await asyncio.sleep(0.2)
        if self._job and not self._job.done():
            await asyncio.wait([self._job], timeout=30)
            return self._saved or "Stopped."
        if STATE.exists():  # ARCON was started again while OBS recorded for it
            self._ours = True
            return await self._finish(json.loads(STATE.read_text("utf-8")).get("kind", "screen"), Path((await asyncio.to_thread(log))[1]))
        return "Stopped. OBS saved it."  # the user had started it

    async def _pause(self, pause: bool, file: Path) -> str:
        if pause == self._paused:
            return "It is paused already." if pause else "It is not paused."
        profile = _setting(HOME / "user.ini", "ProfileDir") or "Untitled"
        ini = HOME / "basic" / "profiles" / profile / "basic.ini"
        if _setting(ini, "Mode") != "Advanced" and _setting(ini, "RecQuality") == "Stream":
            return "OBS can't pause with your settings. In OBS, under Settings, Output, choose a recording quality other than same as stream."
        if not await on_com(press, "PauseRecording" if pause else "UnpauseRecording"):
            return "OBS has no shortcut for that."
        await asyncio.sleep(1.5)
        size = file.stat().st_size
        await asyncio.sleep(1.5)
        if (file.stat().st_size == size) != pause:
            return "OBS did not do that."
        self._paused = pause
        return "Paused." if pause else "Going on."

    async def _open_last(self, file: str) -> str:
        last = self._newest if self._newest and self._newest.exists() else Path(file) if file and Path(file).exists() else None
        if not last:
            return "I don't know of a recording yet."
        subprocess.Popen(f'explorer /select,"{last}"')
        return f"Here it is, from {datetime.fromtimestamp(last.stat().st_mtime):%A at %I:%M %p}.".replace(" at 0", " at ")
