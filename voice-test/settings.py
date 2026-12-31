"""Windows settings by voice: dark mode, where the sound comes out, the microphone, the screen, staying awake, the Recycle Bin, and
opening the right page of the Settings app for everything else.
"""

import ctypes
import os
import re
import threading
import time
import winreg

from loguru import logger

import clicking
import pc
import runner
import skills
import switches
from reminders import length_words
from skills import Skill, Turns, bare, on_com, shape
from sounds import closest

THEMES = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
FORM = "{1DA5D803-D492-4EDD-8C23-E0C0FFEE7F0E} 0"  # what kind of thing a sound device is
KINDS = {"headphones": (3, 5), "headset": (5, 3), "earphones": (3, 5), "earbuds": (3, 5), "airpods": (3, 5), "speakers": (1,), "speaker": (1,), "laptop": (1,), "tv": (9, 8), "television": (9, 8), "monitor": (9, 8), "hdmi": (9, 8), "screen": (9, 8)}
PAGES = {  # what people call a page of the Settings app
    "bluetooth": "bluetooth", "wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network-status", "internet": "network-status", "vpn": "network-vpn", "hotspot": "network-mobilehotspot", "airplane mode": "network-airplanemode",
    "sound": "sound", "audio": "sound", "volume mixer": "apps-volume", "display": "display", "screen": "display", "resolution": "display", "night light": "nightlight", "brightness": "display", "notifications": "notifications",
    "do not disturb": "quiethours", "focus": "quiethours", "update": "windowsupdate", "windows update": "windowsupdate", "updates": "windowsupdate", "power": "powersleep", "sleep": "powersleep", "battery": "batterysaver",
    "personalization": "personalization", "wallpaper": "personalization-background", "background": "personalization-background", "lock screen": "lockscreen", "colors": "colors", "theme": "themes", "taskbar": "taskbar",
    "apps": "appsfeatures", "installed apps": "appsfeatures", "default apps": "defaultapps", "startup apps": "startupapps", "storage": "storagesense", "microphone": "privacy-microphone", "camera": "privacy-webcam", "privacy": "privacy",
    "location": "privacy-location", "about": "about", "mouse": "mousetouchpad", "touchpad": "devices-touchpad", "keyboard": "keyboard", "printers": "printers", "printer": "printers", "date and time": "dateandtime", "time": "dateandtime",
    "language": "regionlanguage", "accounts": "yourinfo", "account": "yourinfo", "sign in": "signinoptions", "password": "signinoptions", "accessibility": "easeofaccess", "text size": "easeofaccess-display", "game mode": "gaming-gamemode",
    "clipboard": "clipboard", "multitasking": "multitasking", "security": "windowsdefender", "settings": "",
}  # fmt: skip


# -- how things are --------------------------------------------------------------------------------


def is_dark() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, THEMES) as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def set_dark(dark: bool):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, THEMES, 0, winreg.KEY_SET_VALUE) as key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(not dark))
    # Open programs look again when they hear this.
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, ctypes.c_wchar_p("ImmersiveColorSet"), 2, 300, None)


def outputs() -> list[tuple[str, str, int]]:
    """Where sound can come out: (id, name, kind)."""
    from pycaw.constants import DEVICE_STATE, EDataFlow
    from pycaw.pycaw import AudioUtilities

    found = AudioUtilities.GetAllDevices(EDataFlow.eRender.value, DEVICE_STATE.ACTIVE.value)
    return [(d.id, d.FriendlyName, d.properties.get(FORM, 0)) for d in found if d and d.FriendlyName]


def earphones() -> bool:
    """Whether the sound goes to headphones or a headset."""
    now = output_now()
    return any(id_ == now and (kind in (3, 5) or re.search(r"head(?:phone|set)|ear(?:phone|bud)|airpods|\bbuds\b", name, re.I)) for id_, name, kind in outputs())


def output_now() -> str:
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetSpeakers().id


def send_sound_to(device: str):
    from pycaw.pycaw import AudioUtilities

    AudioUtilities.SetDefaultDevice(device)


def microphone(mute: bool | None = None) -> bool:
    """Whether the microphone is muted; mute: change it first."""
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    device = AudioUtilities.GetMicrophone()
    if not device:
        raise ValueError("I find no microphone on this PC.")
    volume = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None).QueryInterface(IAudioEndpointVolume)
    if mute is not None:
        volume.SetMute(mute, None)
    return bool(volume.GetMute())


def short(name: str) -> str:
    """ "Speakers (Realtek(R) Audio)" is "Speakers"; two with the same first word keep more."""
    return re.sub(r"\s*\(.*\)$", "", name).strip() or name


def screen_off():
    ctypes.windll.user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)


class Awake:
    """Keeps the PC and its screen from going to sleep. Windows wants that from a thread that stays."""

    def __init__(self):
        self._stop: threading.Event | None = None

    @property
    def on(self) -> bool:
        return bool(self._stop and not self._stop.is_set())

    def start(self, seconds: float | None):
        self.stop()
        self._stop = stop = threading.Event()

        def hold():
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 1 | 2)
            stop.wait(seconds)
            stop.set()
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)

        threading.Thread(target=hold, name="awake", daemon=True).start()

    def stop(self):
        if self._stop:
            self._stop.set()


awake = Awake()


class _Bin(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("bytes", ctypes.c_longlong), ("items", ctypes.c_longlong)]


def in_bin() -> tuple[int, int]:
    """(things in the Recycle Bin, their bytes)"""
    info = _Bin(ctypes.sizeof(_Bin))
    ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
    return info.items, info.bytes


def empty_bin():
    ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 1 | 2 | 4)  # no question of its own, no window, no sound


def open_page(page: str):
    os.startfile(f"ms-settings:{page}")


# -- requests --------------------------------------------------------------------------------------


ON_OFF = re.compile(
    r"is (?P<e>.+?) (?:turned |switched )?(?:on|off)|(?:turn|switch|put) (?:on|off) (?P<a>.+)|(?:turn|switch|put) (?P<b>.+) (?:on|off)|(?:enable|disable|activate|deactivate) (?P<c>.+)|(?P<d>.+) (?:on|off)", re.I)


def _now(key: str):
    """How a setting is at the moment."""
    kind, _, name = key.partition(":")
    if kind == "switch":
        return switches.flip(switch, None) if (switch := switches.meant(name)) and switch.direct else None
    return {"dark": is_dark, "sound": output_now, "power": switches.power_mode, "microphone": microphone, "awake": lambda: awake.on, "screen": lambda: list(switches.dark_after() or []) or None}[kind]()


async def _as_said(change: dict) -> bool | None:
    now = await on_com(_now, change["key"])
    return None if now is None else True if now == change["now"] else False if now == change["was"] else None


async def _as_before(change: dict) -> bool:
    (kind, _, name), was = change["key"].partition(":"), change["was"]
    if await _as_said(change) is not True:
        return False
    if kind == "switch":
        await on_com(switches.flip, switches.meant(name), was)
    elif kind == "power":
        await on_com(switches.power_mode, next((k for k, (_, said) in switches.MODES.items() if said == was), "balanced"))
    elif kind == "screen":
        if was[0] != was[1]:
            return False  # two different times are the user's own choice; this can only set one
        await on_com(switches.goes_dark, was[0])
    else:
        await on_com({"dark": set_dark, "sound": send_sound_to, "microphone": microphone, "awake": lambda on: awake.start(None) if on else awake.stop()}[kind], was)
    return await _as_said(change | {"now": was, "was": None}) is True


runner.card(ability="Settings", does=("dark", "light", "sound_to", "switch", "power_mode", "screen_after", "mic_off", "mic_on", "stay_awake", "may_sleep"), can="changes Windows settings", limits="switches without a direct way go through the Settings app, which it reads back itself", where="pc", risk="undo", within=30, look=_as_said, undo=_as_before, check=True, failed="I tried, but Windows left it as it was.")
runner.UNSEEN |= {"Settings screen_off": "Windows does not say whether the screen is dark", "Settings second_screen": "the picture can take seconds to come, and the user sees it"}


class Settings(Skill):
    SHAPE = shape(do=str, name=str, minutes=float, change=bool, switch=str)

    def plain(self, text: str) -> dict | None:
        """ "Turn on night light" needs no model, so it also works without the cloud."""
        if not (m := ON_OFF.fullmatch(bare(text))) or re.search(r"\b(?:phone|mobile)\b", text, re.I) and "hotspot" not in text.lower():
            return None
        name = next(filter(None, (m["a"], m["b"], m["c"], m["d"], m["e"])))
        name = re.sub(r"\s+(?:on|of|for) (?:my |the |this )?(?:pc|computer|laptop)$", "", name, flags=re.I)
        if not any(re.fullmatch(s.words, re.sub(r"^(?:the|my) ", "", name, flags=re.I), re.I) for s in switches.ALL):
            return None
        how = "ask" if m["e"] else "on" if re.search(r"^(?:enable|activate)|\bon\b", text.strip(" .!?"), re.I) else "off"
        return {"do": "switch", "name": name, "switch": how, "minutes": 0, "change": False}

    def same(self, want: dict):
        return time.monotonic() if want["do"] == "switch" else super().same(want)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Settings: {want['do']}")
        return await on_com(self._act, want), ""

    def _act(self, want: dict) -> str:
        do, name = want["do"], want["name"].strip(" .").lower()
        if do in ("dark", "light"):
            dark = is_dark()
            if dark == (do == "dark"):
                return f"It is {do} already."
            skills.before(f"it was {'dark' if dark else 'light'} mode")
            runner.about_to("dark", dark, do == "dark")
            set_dark(do == "dark")
            return f"Windows is {do} now."
        if do == "sound_to":
            return self._sound(name)
        if do == "switch":
            return self._switch(name, want)
        if do == "power_mode":
            mode = next((k for k in switches.MODES if k in name), "performance" if re.search(r"fast|high|full|max|turbo|gam", name) else "efficiency" if re.search(r"sav|quiet|low|eco|long", name) else "balanced" if re.search(r"balanc|normal|middle|medium", name) else "")
            was = switches.power_mode()
            if mode:
                runner.about_to("power", was, switches.MODES[mode][1])
            now = switches.power_mode(mode)
            if mode:
                skills.before(f"the power mode was {was}")
            return f"The power mode is {now}." if not mode else f"The power mode is {now} now." if now == switches.MODES[mode][1] else f"Windows left the power mode at {now}."
        if do == "second_screen":
            how = "duplicate" if re.search(r"dupl|mirror|same|clon", name) else "second_only" if re.search(r"second|extern|tv|other", name) and "only" in name else "pc_only" if "only" in name else "extend"
            return switches.second_screen(how)
        if do == "screen_after":
            minutes = max(round(want["minutes"]), 0)
            runner.about_to("screen", list(switches.dark_after() or []) or None, [minutes, minutes])
            switches.goes_dark(minutes)
            return f"The screen goes dark after {length_words(minutes * 60)} now." if minutes else "The screen stays on now, however long you're away."
        if do in ("mic_off", "mic_on"):
            if microphone() == (do == "mic_off"):
                return f"Your microphone is {'off' if do == 'mic_off' else 'on'} already."
            if do == "mic_off" and not want.get("yes"):
                self.question = want
                return "Then I can't hear you through this PC either, until you turn it on again. Shall I?"
            skills.before(f"the microphone was {'on' if do == 'mic_off' else 'off'}")
            runner.about_to("microphone", do != "mic_off", do == "mic_off")
            microphone(do == "mic_off")
            return f"Your microphone is {'off' if do == 'mic_off' else 'on'}."
        if do == "screen_off":
            screen_off()
            return "Screen off. Move the mouse to get it back."
        if do == "stay_awake":
            minutes = max(want["minutes"], 0)
            runner.about_to("awake", awake.on, True)
            awake.start(minutes * 60 or None)
            return f"The PC stays awake{f' for {length_words(max(round(minutes * 60), 1))}' if minutes else ' until you say it may sleep again'}."
        if do == "may_sleep":
            was = awake.on
            if was:
                runner.about_to("awake", True, False)
            awake.stop()
            return "It may go to sleep again." if was else "I wasn't keeping it awake."
        if do == "empty_bin":
            items, size = in_bin()
            if not items:
                return "The Recycle Bin is empty."
            if not want.get("yes"):
                self.question = want
                much = f"{size / 1e9:.1f} gigabytes" if size > 1e9 else f"{max(round(size / 1e6), 1)} megabytes"
                return f"There {'is one thing' if items == 1 else f'are {items} things'} in it, {much}. They would be gone for good. Shall I?"
            empty_bin()
            return "The Recycle Bin is empty now." if not in_bin()[0] else "Some things are still in it, because a program uses them."
        page = next((p for n, p in PAGES.items() if n == name), None)
        if page is None:
            near = closest(re.sub(r"\b(settings?|the|my|page|windows)\b", "", name).strip() or "settings", list(PAGES))
            page = PAGES[near[0][1]] if near and near[0][0] >= 0.75 else ""
        open_page(page)
        if want["change"] and page:
            return f"I can't switch that one myself, but here is the page for {name}."
        return f"Here are the {name} settings." if page else "Here are the settings."

    def _switch(self, name: str, want: dict) -> str:
        if not (switch := switches.meant(name)):
            page = next((p for n, p in PAGES.items() if n in name), "")
            if not page:
                return f"I don't know a switch called {name}."
            switch = switches.Switch(name.capitalize(), "", page, name)
        if not switch.direct and clicking.locked():
            return clicking.LOCKED
        on = {"on": True, "off": False}.get(want.get("switch") or "")
        risk = switch.on_risk if on else switch.off_risk if on is False else ""
        if on is not None and not want.get("yes"):
            if not switch.direct and (busy := pc.full_screen()):
                risk = f"{risk} That takes you out of your {busy} for a few seconds.".strip()
            if risk:
                self.question = want
                return f"{risk} Shall I?"
        was = switches.flip(switch, None) if switch.direct else None
        if on is not None and was == on:
            return f"{switch.name} is {'on' if on else 'off'} already."
        if switch.direct and on is not None and was is not None:
            runner.about_to(f"switch:{name}", was, on)
        now = switches.flip(switch, on)
        if now is None:
            return f"I found no switch for {name} on this PC."
        if on is None:
            return f"{switch.name} is {'on' if now else 'off'}."
        if now != on:
            return f"I tried, but Windows left {switch.name[:1].lower()}{switch.name[1:]} {'on' if now else 'off'}."
        skills.before(f"{switch.name} was {'off' if on else 'on'}")
        return f"{switch.name} is {'on' if on else 'off'}."

    def _sound(self, name: str) -> str:
        found, now = outputs(), output_now()
        if not found:
            return "I find nothing that could play sound."
        listed = [short(n) for _, n, _ in found]
        if not name:
            here = next((short(n) for i, n, _ in found if i == now), "somewhere I can't name")
            others = [n for (i, _, _), n in zip(found, listed) if i != now]
            return f"The sound comes out of {here}." + (f" It could also go to {', '.join(others)}." if others else " There is nothing else.")
        kinds = next((k for word, k in KINDS.items() if re.search(rf"\b{word}\b", name)), ())
        fits = [f for f in found if any(w in f[1].lower() for w in re.findall(r"\w{3,}", name) if w not in KINDS)] or [f for f in found if f[2] in kinds]
        if not fits:
            near = closest(name, listed)
            fits = [found[listed.index(near[0][1])]] if near and near[0][0] >= 0.75 else []
        if not fits:
            return f"I see no {name} connected. There is {', '.join(listed)}."
        device, full, _ = next((f for f in fits if f[0] != now), fits[0])
        if device == now:
            return f"The sound comes out of {short(full)} already."
        skills.before(f"the sound came out of {next((n for i, n, _ in found if i == now), 'something else')}")
        runner.about_to("sound", now, device)
        send_sound_to(device)
        return f"The sound comes out of {short(full)} now."
