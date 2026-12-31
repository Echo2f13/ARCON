"""Says how this PC is doing, and controls it: brightness, Bluetooth, Wi-Fi, lock, sleep, restart.

Simple questions are answered by code. For "why is it so slow?" the brain gets the real numbers.
"""

import asyncio
import ctypes
import re
import socket
import struct
import subprocess
import time
from pathlib import Path

import psutil
from loguru import logger

import clicking
import runner
import skills
from apps import BROWSERS, program
from elsewhere import ON_PC
from skills import Skill, Turns, bare, on_com, shape

ROOT = Path(__file__).resolve().parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GB = 2**30
GRACE = 15  # seconds in which a restart or shutdown can still be stopped

# What programs are called by people.
NAMES = {
    "msedge": "Edge", "chrome": "Chrome", "code": "VS Code", "claude": "Claude", "memory compression": "memory Windows has squeezed together",
    "svchost": "Windows services", "msmpeng": "Windows Defender", "explorer": "File Explorer", "dwm": "the Windows desktop",
    "vmmemwsl": "Docker or Linux (WSL)", "vmmem": "a virtual machine", "searchhost": "Windows Search", "searchindexer": "Windows Search",
    "system": "Windows itself", "registry": "the Windows registry", "language_server_windows_x64": "a code editor helper",
    "msedgewebview2": "small web views in apps", "tiworker": "Windows Update", "trustedinstaller": "Windows Update",
}  # fmt: skip


# -- the state of the PC ---------------------------------------------------------------------------


def snapshot() -> dict[int, tuple[str, float, int]]:
    """Every program: its name, seconds of processor time and memory. One call to Windows, a few ms."""
    size, need = 1 << 20, ctypes.c_ulong()
    while True:
        buffer = ctypes.create_string_buffer(size)
        status = ctypes.windll.ntdll.NtQuerySystemInformation(5, buffer, size, ctypes.byref(need)) & 0xFFFFFFFF
        if status != 0xC0000004:  # not "the buffer is too small"
            break
        size = need.value + (1 << 16)
    found, at = {}, 0
    while True:
        following, _, memory = struct.unpack_from("<IIq", buffer, at)
        user, kernel, length = struct.unpack_from("<qqH", buffer, at + 40)
        (text,), (pid,) = struct.unpack_from("<Q", buffer, at + 64), struct.unpack_from("<Q", buffer, at + 80)
        name = ctypes.wstring_at(text, length // 2) if text else "Idle"
        if pid:
            found[pid] = name, (user + kernel) / 1e7, memory
        if not following:
            return found
        at += following


def ours(pid: int) -> bool:
    """Whether a program is a part of ARCON."""
    try:
        return str(ROOT).lower() in " ".join(psutil.Process(pid).cmdline()).lower()
    except psutil.Error:
        return False


def graphics() -> dict | None:
    """The NVIDIA card: load, memory and temperature; None if there is none."""
    import pynvml

    try:
        pynvml.nvmlInit()
        card = pynvml.nvmlDeviceGetHandleByIndex(0)
        memory = pynvml.nvmlDeviceGetMemoryInfo(card)
        return {
            "load": pynvml.nvmlDeviceGetUtilizationRates(card).gpu,
            "used": memory.used,
            "total": memory.total,
            "heat": pynvml.nvmlDeviceGetTemperature(card, 0),
        }
    except pynvml.NVMLError:
        return None


def specs() -> dict[str, str]:
    """What this PC is made of."""
    import winreg

    def value(key: str, name: str) -> str:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
                return re.sub(r"\((R|TM)\)", "", str(winreg.QueryValueEx(k, name)[0]), flags=re.I).strip()
        except OSError:
            return ""

    cards = [value(rf"SYSTEM\CurrentControlSet\Control\Class\{{4d36e968-e325-11ce-bfc1-08002be10318}}\{n:04}", "DriverDesc") for n in range(6)]
    cards = [c for c in dict.fromkeys(cards) if c and not re.search(r"\b(basic|remote|virtual|mirror|idd)\b", c, re.I)]
    cards.sort(key=lambda c: not re.search("nvidia|radeon rx", c, re.I))
    system = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    eleven = int(value(system, "CurrentBuild") or 0) >= 22000  # Windows 11 still calls itself 10 there
    bios = r"HARDWARE\DESCRIPTION\System\BIOS"
    return {
        "graphics": " and ".join(cards),
        "processor": value(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString"),
        "memory": f"{psutil.virtual_memory().total / GB:.0f} gigabytes of memory",
        "windows": f"Windows {11 if eleven else 10} {value(system, 'EditionID')}, version {value(system, 'DisplayVersion')}",
        "model": f"{value(bios, 'SystemManufacturer').title()} {value(bios, 'SystemFamily')}".strip(),
    }


def specs_text(question: str) -> str:
    have = specs()
    if re.search(r"\b(gpus?|graphics?|video card|vram|nvidia)\b", question, re.I):
        card = graphics()
        first, _, other = have["graphics"].partition(" and ")
        own = f", with {card['total'] / GB:.0f} gigabytes of its own memory" if card else ""
        return f"You have an {first}{own}." + (f" There is also the smaller {other}." if other else "") if first else "I can't find a graphics card."
    if re.search(r"\b(cpus?|processors?|chip|cores?)\b", question, re.I):
        return f"You have an {have['processor']}, with {psutil.cpu_count(False)} cores."
    if re.search(r"\bwindows|operating system|\bos\b", question, re.I):
        return f"You have {have['windows']}."
    if re.search(r"\b(ram|memory)\b", question, re.I):
        return f"You have {have['memory']}."
    return f"It's a {have['model']}, with an {have['processor']}, {have['memory']} and an {have['graphics'].partition(' and ')[0]}. It runs {have['windows'].partition(',')[0]}."


def report(online: str) -> str:
    """The whole PC in a few spoken sentences: first what stands out, then every part."""
    psutil.cpu_percent(None)
    load, memory = busiest()
    total, card, battery, ram = psutil.cpu_percent(None), graphics(), psutil.sensors_battery(), psutil.virtual_memory()
    memory = [(name, used) for name, used in memory if name != NAMES["memory compression"]]
    wrong = []
    if ram.percent >= 85:
        wrong.append(f"memory is {ram.percent:.0f} percent full")
    if total >= 85:
        wrong.append("the processor is very busy")
    if card and card["heat"] >= 85:
        wrong.append(f"the graphics card is hot, at {card['heat']} degrees")
    for drive in psutil.disk_partitions():
        if drive.fstype and "cdrom" not in drive.opts and (space := psutil.disk_usage(drive.mountpoint)).percent >= 90:
            wrong.append(f"drive {drive.device[0]} is {space.percent:.0f} percent full")
    if battery and battery.percent <= 20 and not battery.power_plugged:
        wrong.append(f"the battery is down to {battery.percent:.0f} percent")
    if online.startswith("Offline"):
        wrong.append("you are offline")
    if time.time() - psutil.boot_time() > 7 * 86400:
        wrong.append("it has not been restarted for over a week")
    first = f"Your PC is mostly fine, but {' and '.join([', '.join(wrong[:-1]), wrong[-1]] if len(wrong) > 1 else wrong)}." if wrong else "Your PC is healthy."
    parts = [first, f"The processor is {total:.0f} percent busy" + (f", mostly with {load[0][0]}." if load and load[0][1] > 5 else ".")]
    most = f" Most of it goes to {memory[0][0]}, {memory[0][1]:.1f} gigabytes" + (f", then {memory[1][0]}, {memory[1][1]:.1f}." if len(memory) > 1 else ".") if memory else ""
    parts.append(f"Memory has {ram.available / GB:.1f} of {ram.total / GB:.0f} gigabytes free.{most}")
    if card:
        parts.append(f"The graphics card is at {card['heat']} degrees and {card['load']} percent busy.")
    parts += [disk_text(), battery_text() if battery else ""]
    quick = re.search(r"quickest in (\d+) ms", online)
    parts.append(f"The internet works, with a delay of {quick[1]} milliseconds." if quick else "" if wrong and "you are offline" in wrong else online)
    parts.append(f"It has been on for {lasts(time.time() - psutil.boot_time()) if time.time() - psutil.boot_time() < 172800 else f'{(time.time() - psutil.boot_time()) / 86400:.0f} days'}.")
    return " ".join(filter(None, parts)).replace("ARCON itself", "me")


def gauges() -> dict:
    """The few numbers ARCON's window shows all the time."""
    battery, card = psutil.sensors_battery(), graphics()
    return {
        "cpu": round(psutil.cpu_percent(None)),
        "ram": round(psutil.virtual_memory().percent),
        "gpu": card and card["load"],
        "vram": card and round(100 * card["used"] / card["total"]),
        "battery": battery and round(battery.percent),
        "charging": bool(battery and battery.power_plugged),
        "full": full_screen() if ON_PC else "",
    }


def full_screen() -> str:
    """ "game" or "film" while a program fills the whole screen. ARCON's orb then stays out of the way."""
    state = ctypes.c_int()
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    if state.value not in (2, 3, 4):  # 2: something fills the screen, 3: a game, 4: a presentation
        return ""
    front = program(ctypes.windll.user32.GetForegroundWindow())
    return "film" if state.value != 3 and (front in BROWSERS or re.search(r"player|vlc|mpv|netflix|powerpnt", front)) else "game"


def busiest(seconds: float = 0.6) -> tuple[list[tuple[str, float]], list[tuple[str, float]]]:
    """The programs that use the most processor time (percent) and the most memory (GB)."""
    before, began = snapshot(), time.perf_counter()
    time.sleep(seconds)
    after, passed = snapshot(), time.perf_counter() - began
    load: dict[str, float] = {}
    memory: dict[str, float] = {}
    for pid, (name, spent, used) in after.items():
        name = name.lower().removesuffix(".exe")
        if name in ("python", "pythonw", "node", "ollama", "llama-server") and ours(pid):
            name = "ARCON itself"
        else:
            name = NAMES.get(name, name.capitalize())
        was = before.get(pid, ("", spent, 0))[1]
        load[name] = load.get(name, 0) + 100 * (spent - was) / passed / psutil.cpu_count()
        memory[name] = memory.get(name, 0) + used / GB

    def top(of: dict[str, float], least: float):
        return sorted(((n, v) for n, v in of.items() if v >= least), key=lambda x: -x[1])[:6]

    return top(load, 1), top(memory, 0.25)


def lasts(seconds: float) -> str:
    hours, minutes = divmod(round(seconds / 60), 60)
    parts = [f"{hours} hour{'s' * (hours != 1)}" * bool(hours), f"{minutes} minutes" * bool(minutes)]
    return " and ".join(filter(None, parts)) or "under a minute"


def battery_text() -> str:
    battery = psutil.sensors_battery()
    if not battery:
        return "This PC has no battery."
    level = f"Battery is at {round(battery.percent)} percent"
    if battery.power_plugged:
        return f"{level}{' and plugged in' if battery.percent < 99 else ', full, and plugged in'}."
    left = battery.secsleft
    return f"{level}, about {lasts(left)} left." if 0 < left < 100 * 3600 else f"{level}, not plugged in."


def disk_text() -> str:
    parts = []
    for drive in psutil.disk_partitions():
        if drive.fstype and "cdrom" not in drive.opts:
            space = psutil.disk_usage(drive.mountpoint)
            parts.append(f"{drive.device[0]} has {round(space.free / GB)} of {round(space.total / GB)} gigabytes free")
    return "Drive " + ", and ".join(parts) + "."


def memory_text() -> str:
    memory = psutil.virtual_memory()
    most = [x for x in busiest(0.05)[1] if x[0] != NAMES["memory compression"]][:3]
    return (
        f"Memory is {round(memory.percent)} percent full, {memory.available / GB:.1f} of {memory.total / GB:.0f} gigabytes free. "
        "Most is used by " + ", ".join(f"{name} with {used:.1f}" for name, used in most).replace("ARCON itself", "me") + " gigabytes."
    )


def facts() -> str:
    """How the PC is doing, for the brain."""
    psutil.cpu_percent(None)
    disk, began = psutil.disk_io_counters(), time.perf_counter()
    load, memory = busiest()
    total, card, battery = psutil.cpu_percent(None), graphics(), psutil.sensors_battery()
    passed, now = time.perf_counter() - began, psutil.disk_io_counters()
    moved = (now.read_bytes + now.write_bytes - disk.read_bytes - disk.write_bytes) / passed / 2**20
    ram = psutil.virtual_memory()
    lines = [
        f"Processor {total:.0f}% busy. Busiest: " + (", ".join(f"{n} {v:.0f}%" for n, v in load) or "nothing much"),
        f"Memory {ram.percent:.0f}% full, {ram.available / GB:.1f} of {ram.total / GB:.0f} GB free. "
        "Biggest: " + ", ".join(f"{n} {v:.1f} GB" for n, v in memory),
        f"Disk moving {moved:.0f} MB per second. {disk_text()}",
        f"Up for {lasts(time.time() - psutil.boot_time())}",
    ]
    if card:
        lines.append(
            f"Graphics card {card['load']}% busy, {card['heat']} degrees Celsius, "
            f"{card['used'] / GB:.1f} of {card['total'] / GB:.0f} GB of its memory used, about 6 of it by ARCON"
        )
    if battery:
        lines.append(battery_text())
    return "\n".join(lines)


async def internet() -> str:
    """How the connection is doing, for the brain."""

    async def reach(host: str) -> float | None:
        began = time.perf_counter()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(host, 443), 3)
            writer.close()
            return (time.perf_counter() - began) * 1000
        except (OSError, TimeoutError):
            return None

    times = await asyncio.gather(*(reach(h) for h in ("1.1.1.1", "8.8.8.8", "9.9.9.9")))
    good = [t for t in times if t is not None]
    show = await asyncio.create_subprocess_exec(
        "netsh", "wlan", "show", "interfaces", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW
    )
    text = (await show.communicate())[0].decode(errors="replace")
    wifi = [f"{key} {m[1].strip()}" for key in ("Signal", "Receive rate (Mbps)", "Band") if (m := re.search(rf"{re.escape(key)}\s*: (.+)", text))]
    return (
        (f"Online. {len(good)} of 3 servers answered, the quickest in {min(good):.0f} ms." if good else "Offline: no server answered.")
        + (f" Wi-Fi: {', '.join(wifi)}." if wifi else " Not on Wi-Fi.")
    )


def address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("1.1.1.1", 53))  # sends nothing, only picks the way out
            return s.getsockname()[0]
        except OSError:
            return ""


# -- controls --------------------------------------------------------------------------------------


def _screens(kind: str):
    import comtypes.client

    return comtypes.client.CoGetObject("winmgmts:root/wmi").ExecQuery(f"select * from {kind}")


def get_brightness() -> int | None:
    try:
        return next((int(s.Properties_("CurrentBrightness").Value) for s in _screens("WmiMonitorBrightness")), None)
    except Exception:  # only the built-in screen of a laptop has this
        return None


def set_brightness(level: int):
    for screen in _screens("WmiMonitorBrightnessMethods"):
        values = screen.Methods_("WmiSetBrightness").InParameters.SpawnInstance_()
        values.Properties_("Timeout").Value, values.Properties_("Brightness").Value = 0, level
        screen.ExecMethod_("WmiSetBrightness", values)


async def radio(kind: str, on: bool | None = None) -> bool | None:
    """Whether Bluetooth or Wi-Fi is on, after switching it if asked to; None if there is none."""
    from winrt.windows.devices.radios import Radio, RadioKind, RadioState

    wanted = RadioKind.BLUETOOTH if kind == "bluetooth" else RadioKind.WI_FI
    found = [r for r in await Radio.get_radios_async() if r.kind == wanted]
    if not found:
        return None
    if on is not None:
        await Radio.request_access_async()
        for r in found:
            await r.set_state_async(RadioState.ON if on else RadioState.OFF)
    return any(r.state == RadioState.ON for r in found)


def lock():
    ctypes.windll.user32.LockWorkStation()


def sleep():
    ctypes.windll.powrprof.SetSuspendState(False, False, False)


def power(how: str):
    # Without "/f", so an app with unsaved work can still stop it and ask.
    subprocess.run(["shutdown", "/r" if how == "restart" else "/s", "/t", "0"], creationflags=NO_WINDOW)


# -- requests --------------------------------------------------------------------------------------

DO = ("battery", "memory", "disk", "slow", "report", "specs", "heat", "internet", "address", "uptime", "brightness", "brighter", "dimmer", "bluetooth", "wifi",
      "lock", "sleep", "restart", "shutdown", "cancel", "none")  # fmt: skip
PC = r"(?:the |my |this )?(?:pc|computer|laptop|machine|system)"
PART = r"(?:gpu|graphics? card|graphics|video card|cpu|processor|chip|windows(?: version)?|version of windows|operating system|os)"
CHECK = r"(?:(?:full|complete|whole|quick|proper|detailed|overall|general|pc|computer|laptop|system|status|health) )*(?:report|check(?:[- ]?up)?|overview|status|diagnos(?:is|tics))"
PLAIN = [
    (rf"(?:so )?(?:what|which)(?: kind of| type of| sort of)? {PART} (?:do i (?:have|use|own|run)|have i got|am i (?:using|running|on)|is (?:in(?:side)? )?(?:this|{PC})|does {PC} have)(?: (?:now|in {PC}|here|installed))*"
     rf"|what(?:'s| is| are) (?:the name of )?my (?:{PART}|specs|specifications|pc specs)(?: called)?|(?:what|which)(?: kind of| model of)? (?:pc|computer|laptop) (?:do i have|is this|am i using)"
     rf"|(?:what are |tell me |list )?(?:the |my )(?:specs|specifications)(?: of {PC})?|(?:the )?name of my {PART}", "specs"),
    (rf"(?:(?:give|get|show|tell|make|do|run|read|bring|prepare) (?:me )?(?:a |the |an )?)?{CHECK}(?: (?:of|on|for|about) (?:(?:all of |everything (?:on|in|about) )?{PC}))(?: status| health)?"
     rf"|(?:(?:give|show|tell|do|run) (?:me )?(?:a |the )?)(?:(?:full|complete|quick) )*(?:pc|computer|laptop|system|health)(?: (?:status|health))* (?:report|check(?:[- ]?up)?|overview)"
     rf"|how healthy is {PC}|is {PC} (?:healthy|okay|fine|in good (?:health|shape))|check (?:the health of |everything (?:on|about) |all of ){PC}|check {PC}(?:'s)?(?: (?:health|status))?", "report"),
    (rf"(?:how much|how's|how is|what's|what is|what) ?(?:the |my )?(?:battery|charge)(?: level| percentage| status| life)?"
     r"(?: is)?(?: left| do i have(?: left)?| at| looking| doing)?|battery(?: level| percentage| status| life)?|check (?:the |my )?battery"
     rf"|is (?:{PC}|it) (?:charging|plugged in)|how (?:much )?long will (?:the |my )?battery last", "battery"),
    (r"how much (?:memory|ram) (?:is |do i have |am i )?(?:left|free|used|using|in use|being used|have)?(?: left| free)?"
     r"|what(?:'s| is) (?:using|eating|hogging|taking)(?: up)?(?: all)? (?:the |my )?(?:memory|ram)|memory usage", "memory"),
    (r"how much (?:disk |free |storage )?(?:space|storage) (?:is |do i have )?(?:left|free)?(?: on (?:my |the )?(?:disk|drive|pc|laptop|computer))?"
     r"|how full is (?:my |the )?(?:disk|drive|ssd|storage|c drive|laptop|pc)|(?:disk|free) space|(?:do i|would i|will i) (?:still )?have (?:enough |any )?(?:disk |free )?(?:space|room|storage)(?: left)?(?: (?:for|to (?:install|download|store|save)) .+)?|(?:am i|is (?:my |the )?(?:disk|drive)) (?:running out of space|full)", "disk"),
    (rf"why(?:'s| is| does) (?:{PC}|this thing|everything) (?:so |running |feel |being )*(?:slow|sluggish|lagging|laggy|hot|loud|slowly)(?: today| now| right now)?"
     rf"|how(?:'s| is) {PC}(?: doing| running| performing)?|{PC} (?:status|health)"
     r"|what(?:'s| is) (?:using|eating|hogging|taking)(?: up)?(?: all)? (?:the |my )?(?:cpu|gpu|processor|graphics card)|(?:cpu|gpu) usage", "slow"),
    (r"(?:i(?:'d| would) like to know|i want to know|(?:do you|let me) know|tell me|check|see|show me) how (?:my|the|this) (?:pc|computer|laptop|machine|system) is (?:doing|feeling|running|holding up)(?: (?:right )?now| today| at the moment)?", "slow"),
    (rf"how (?:hot|warm) is (?:{PC}|(?:the |my )?(?:graphics card|gpu|cpu|processor))(?: running)?|(?:what(?:'s| is) (?:the |my )?)?(?:gpu|cpu|graphics card|processor) temperature", "heat"),
    (r"(?:am i online|is (?:the |my )?(?:internet|wi-?fi|connection|network) (?:down|working|slow|okay|fine|up)"
     r"|why is (?:the |my )?(?:internet|wi-?fi|connection|network) (?:so )?(?:slow|down|bad)|check (?:the |my )?(?:internet|connection|wi-?fi))", "internet"),
    (r"what(?:'s| is) my (?:local )?ip(?: address)?", "address"),
    (rf"how long (?:has|have) (?:{PC}|i) been (?:on|running|up)|uptime", "uptime"),
    (rf"lock(?: {PC}| (?:the |my )?screen| it)?", "lock"),
    (rf"(?:put|send) {PC} to sleep|sleep {PC}|make {PC} sleep", "sleep"),
    (rf"(?:restart|reboot) {PC}", "restart"),
    (rf"(?:shut ?down|power off|turn off|switch off) {PC}|(?:shut|power|turn|switch) {PC} (?:down|off)", "shutdown"),
    (r"(?:cancel|stop|abort) (?:the )?(?:shut ?down|restart|reboot)", "cancel"),
    (r"(?:make (?:it|the screen) )?(?:a bit |a little )?brighter|(?:turn|bring) (?:up (?:the )?|the )?(?:screen )?brightness(?: up)?"
     r"|(?:increase|raise) (?:the )?(?:screen )?brightness|(?:screen )?brightness up", "brighter"),
    (r"(?:make (?:it|the screen) )?(?:a bit |a little )?(?:dimmer|darker)|dim (?:the |my )?screen|(?:turn|bring) (?:down (?:the )?|the )?(?:screen )?brightness(?: down)"
     r"|(?:turn|bring) down (?:the )?(?:screen )?brightness|(?:decrease|lower|reduce) (?:the )?(?:screen )?brightness|(?:screen )?brightness down", "dimmer"),
]  # fmt: skip
PLAIN = [(re.compile(said, re.I), means) for said, means in PLAIN]
BRIGHT = re.compile(
    r"(?:(?:set|turn|put|bring|change|make) )?(?:the |my )?(?:screen )?brightness(?: up| down)?(?: to| at)? (?P<level>\d{1,3}|full|max|maximum|half|minimum)(?: ?%| percent)?",
    re.I,
)
RADIO = re.compile(
    r"(?:(?:turn|switch) )?(?P<a>on|off) (?:the |my )?(?P<b>bluetooth|wi-?fi)|(?:turn|switch) (?:the |my )?(?P<c>bluetooth|wi-?fi) (?P<d>on|off)"
    r"|is (?:the |my )?(?P<e>bluetooth|wi-?fi) (?:turned |switched )?(?:on|off)",
    re.I,
)


async def _as_said(change: dict) -> bool | None:
    kind = change["key"]
    now = await skills.on_com(get_brightness) if kind == "brightness" else clicking.locked() if kind == "lock" else await radio(kind)
    near = lambda a: a is not None and now is not None and (abs(now - a) <= 3 if kind == "brightness" else now == a)  # noqa: E731
    return True if near(change["now"]) else False if near(change["was"]) else None


async def _as_before(change: dict) -> bool:
    if await _as_said(change) is not True:
        return False
    if change["key"] == "brightness":
        await skills.on_com(set_brightness, change["was"])
    else:
        await radio(change["key"], change["was"])
    return await _as_said(change | {"now": change["was"], "was": None}) is True


runner.card(ability="Computer", does=("brightness", "brighter", "dimmer", "bluetooth", "wifi"), can="sets brightness, Wi-Fi and Bluetooth", limits="only the built-in screen", where="pc", risk="undo", within=20, look=_as_said, undo=_as_before, check=True, failed="I tried, but Windows left it as it was.")
runner.card(ability="Computer", does=("lock",), can="locks the PC", limits="cannot unlock it", where="pc", risk="final", within=10, look=_as_said, check=True, failed="I tried, but the PC isn't locked.")
runner.UNSEEN |= {f"Computer {do}": "the PC is gone afterwards; it asks first and says when" for do in ("sleep", "restart", "shutdown")}


class Computer(Skill):
    WORDS = re.compile(
        r"\b(battery|charging|plug(ged)? in|sluggish|lagg(y|ing)|ram|cpu|processor|gpu|graphics card|vram|storage|(disk|free|drive) space|space left"
        r"|brightness|brighter|dimmer|dim|bluetooth|wi-?fi|internet|ip address|uptime|reboot|shut ?down|power off"
        r"|(pc|computer|laptop|machine|screen)\b.*\b(slow|hot|loud|lock|sleep|off|restart|memory|dark|bright|freez\w+|stuck|heat\w*|temperature|fan|report|health\w*|specs|check ?up)"
        r"|(slow|hot|loud|lock|sleep|off|restart|memory|dark|bright|freez\w+|stuck|heat\w*|temperature|fan|report|health\w*|specs|check ?up)\b.*\b(pc|computer|laptop|machine|screen))\b",
        re.I,
    )
    ASKS = """\
The user talks to a voice assistant on their Windows laptop. Read what they want to know about this PC or have done with it right now.

Reply as JSON: {"do": ..., "level": ..., "on": ..., "rest": ...}
- do: "battery", "memory" (RAM), "disk" (free space), "slow" (why it is slow, hot or loud, what uses the processor), "report" (a health or status report, a check of the whole PC), "specs" (which graphics card, processor or Windows it has), "heat" (the temperature itself), "internet" (is the connection working or slow), "address" (IP address), "uptime"; "brightness" for an exact screen brightness, "brighter", "dimmer"; "bluetooth" or "wifi" to switch it or ask if it is on; "lock", "sleep", "restart", "shutdown" for the whole PC; "cancel" to stop a shutdown; "none" for everything else, also for other devices, apps, servers, buying advice, stories and general questions about computers.
- level: 0 to 100 for "brightness", else -1.
- on: "on" or "off" to switch Bluetooth or Wi-Fi, "ask" if they only ask about it, else "".
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"My laptop feels really slow today, what's going on?" -> {"do": "slow", "level": -1, "on": "", "rest": ""}
"Can you take a look at everything on this laptop and tell me if it's healthy?" -> {"do": "report", "level": -1, "on": "", "rest": ""}
"Is my graphics card an NVIDIA?" -> {"do": "specs", "level": -1, "on": "", "rest": ""}
"Do I need to charge?" -> {"do": "battery", "level": -1, "on": "", "rest": ""}
"The screen is hurting my eyes." -> {"do": "dimmer", "level": -1, "on": "", "rest": ""}
"Switch the Bluetooth off and tell me a joke." -> {"do": "bluetooth", "level": -1, "on": "off", "rest": "tell me a joke"}
"Which laptop has the best battery?" -> {"do": "none", "level": -1, "on": "", "rest": ""}
"My phone battery died yesterday." -> {"do": "none", "level": -1, "on": "", "rest": ""}
"How does RAM work?" -> {"do": "none", "level": -1, "on": "", "rest": ""}
"Restart the dev server." -> {"do": "none", "level": -1, "on": "", "rest": ""}
"""
    SHAPE = shape(do=DO, level=int, on=["", "on", "off", "ask"], rest=str)

    _leaving: asyncio.Task | None = None  # a restart or shutdown that is about to happen, whoever asked for it

    def __init__(self):
        super().__init__()
        self._told = ("", 0.0)

    def plain(self, text: str) -> dict | None:
        said = bare(text)
        if match := BRIGHT.fullmatch(said):
            level = {"full": 100, "max": 100, "maximum": 100, "half": 50, "minimum": 5}.get(match["level"].lower())
            return {"do": "brightness", "level": min(int(match["level"]), 100) if level is None else level}
        if match := RADIO.fullmatch(said):
            kind = (match["b"] or match["c"] or match["e"]).lower().replace("-", "")
            return {"do": kind, "on": (match["a"] or match["d"] or "ask").lower()}
        return next(({"do": means} for pattern, means in PLAIN if pattern.fullmatch(said)), None)

    def check(self, want: dict, heard: str) -> dict:
        if want["do"] == "brightness" and not 0 <= want["level"] <= 100:
            less = re.search(r"\b(down|dim|dimmer|dark|darker|lower|less|reduce|decrease|too bright)\b", heard, re.I)
            more = re.search(r"\b(up|brighter|more|raise|increase|too dark)\b", heard, re.I)
            want["do"] = "dimmer" if less and "too dark" not in heard.lower() else "brighter" if more else "none"
        if want["do"] == "report" and not re.search(r"\b(my|this|the|your) (\w+ )?(pc|computer|laptop|machine|system)\b|\b(pc|computer|laptop|system) (\w+ )?(report|check|overview)|\bhealth", heard, re.I):
            want["do"] = "none"  # a report about laptops is for research.py
        # The model may guess; something this final needs the words themselves.
        if want["do"] in ("shutdown", "restart", "sleep") and not re.search(
            r"\b(shut|turn|power|switch|restart|reboot|sleep|log)\b", heard, re.I
        ):
            want["do"] = "none"
        return want

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        logger.info(f"PC: {want}")
        if do in ("slow", "internet"):
            if self._told[0] == do and time.monotonic() - self._told[1] < 8:
                return "", ""  # asked again while the message is being split up
            self._told = do, time.monotonic()
            now = await (asyncio.to_thread(facts) if do == "slow" else internet())
            return "", (
                f"This PC, measured just now:\n{now}\nAnswer from these numbers in two or three short spoken sentences. "
                "Name what stands out and one thing the user can do about it. If nothing is wrong, say so."
            )
        if do == "specs":
            return await asyncio.to_thread(specs_text, turns[-1][1]), ""
        return await self._act(want), ""

    async def _act(self, want: dict) -> str:
        do = want["do"]
        if do == "report":
            online = asyncio.create_task(internet())
            return await asyncio.to_thread(report, await online)
        if do in ("battery", "memory", "disk"):
            return await asyncio.to_thread({"battery": battery_text, "memory": memory_text, "disk": disk_text}[do])
        if do == "heat":
            card = graphics()
            return (f"The graphics card is at {card['heat']} degrees. " if card else "") + "Windows doesn't tell me the processor's temperature."
        if do == "address":
            return f"Your address in this network is {here}." if (here := address()) else "You're not connected to a network."
        if do == "uptime":
            return f"This PC has been on for {lasts(time.time() - psutil.boot_time())}."
        if do in ("brightness", "brighter", "dimmer"):
            return await on_com(self._light, want)
        if do in ("bluetooth", "wifi"):
            return await self._radio(do, want.get("on") or "ask", want)
        if do == "lock":
            runner.about_to("lock", clicking.locked(), True)
            lock()
            return "Locked."
        if do == "cancel":
            if not self._leaving or self._leaving.done():
                return "Nothing is about to shut down."
            self._leaving.cancel()
            return "Okay, cancelled. The PC stays on."
        words = {"sleep": "put the PC to sleep", "restart": "restart the PC", "shutdown": "shut down the PC"}[do]
        if not want.get("yes"):
            self.question = want
            return f"Should I {words}?" + (" Anything unsaved stays open and will ask you." if do != "sleep" else "")
        Computer._leaving = asyncio.create_task(self._leave(do))
        if do == "sleep":
            return "Good night."
        return f"{'Restarting' if do == 'restart' else 'Shutting down'} in {GRACE} seconds. Say cancel the {do} to stop it."

    async def _leave(self, how: str):
        await asyncio.sleep(5 if how == "sleep" else GRACE)
        await asyncio.to_thread(sleep if how == "sleep" else lambda: power(how))

    def _light(self, want: dict) -> str:
        now = get_brightness()
        if now is None:
            return "I can't change the brightness of this screen."
        level = want["level"] if want["do"] == "brightness" else now + (20 if want["do"] == "brighter" else -20)
        level = min(max(level, 5), 100)  # at 0 some screens go black
        skills.before(f"the brightness was {now}")
        runner.about_to("brightness", now, level)
        set_brightness(level)
        return f"Brightness at {level} percent."

    async def _radio(self, kind: str, on: str, want: dict) -> str:
        name = "Bluetooth" if kind == "bluetooth" else "Wi-Fi"
        if kind == "wifi" and on == "off" and want.get("far") and not want.get("yes"):
            self.question = want
            return "Then I can't reach your PC any more until somebody switches it on there. Shall I?"
        if on != "ask" and (was := await radio(kind)) is not None:
            runner.about_to(kind, was, on == "on")
        state = await radio(kind, None if on == "ask" else on == "on")
        if state is None:
            return f"This PC has no {name}."
        if on != "ask" and state != (on == "on"):
            return f"Windows didn't let me switch {name} {on}."
        note = " Without internet I use my smaller brain." if kind == "wifi" and on == "off" else ""
        return f"{name} is {'on' if state else 'off'}.{note}"


async def watch_battery(say, every: float = 60):
    """Speak up once at 20 percent and once at 10 percent when the PC is not plugged in."""
    warned = 101
    while True:
        battery = psutil.sensors_battery()
        if not battery:
            return
        if battery.power_plugged:
            warned = 101
        elif level := next((x for x in (10, 20) if battery.percent <= x < warned), None):
            warned = level
            await say(f"Your battery is at {round(battery.percent)} percent. Time to plug in.")
        await asyncio.sleep(every)
