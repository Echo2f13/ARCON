"""What ARCON's icon runs: starts ARCON without a console and opens its app, the orb on the screen (../app).

A small window shows the progress. ARCON then stays in the notification area next to the clock,
where it can be opened again or stopped. Without the app it opens ARCON's page in Edge.

Run:  .venv/Scripts/pythonw.exe window.py            Make the icon:  uv run window.py --icon
Start it only next to the clock, without opening the window:  ... window.py --hidden
"""

import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "http://localhost:7870"
ICON = ROOT / "web" / "arcon.ico"
LOG = ROOT / "logs" / "start.log"
APP = ROOT.parent / "app" / "dist" / "ARCON" / "ARCON.exe"
EDGE = [
    Path(os.environ.get(place, "")) / "Microsoft/Edge/Application/msedge.exe"
    for place in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
]


def running() -> bool:
    try:
        # Windows takes seconds to say that nobody answers; a running ARCON answers at once.
        socket.create_connection(("127.0.0.1", 7870), 0.25).close()
        return urllib.request.urlopen("http://127.0.0.1:7870/api/voices", timeout=2).status == 200
    except OSError:
        return False


def show():
    """Open the app, or bring its orb back. Without the app: ARCON's page, in Edge without tabs and address bar."""
    if APP.exists() and "ARCON_PAGE" not in os.environ:
        subprocess.Popen([str(APP)])
        return
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    if handle := user32.FindWindowW("Chrome_WidgetWin_1", "ARCON"):
        handle = ctypes.c_void_p(handle)
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)
        user32.SetForegroundWindow(handle)
        return
    address = os.environ.get("ARCON_PAGE", f"{URL}/?talk")
    if edge := next((path for path in EDGE if path.exists()), None):
        subprocess.Popen([str(edge), f"--app={address}", "--window-size=520,860"])
    else:
        os.startfile(address)


def stop(start: subprocess.Popen):
    """Ask ARCON to stop by itself, so it can finish saving; end it if it does not."""
    if APP.exists():
        subprocess.Popen([str(APP), "--quit"])
    try:
        request = urllib.request.Request(f"{URL}/api/stop", method="POST", headers={"x-arcon": "1"})
        urllib.request.urlopen(request, timeout=3)
        start.wait(20)
    except (OSError, subprocess.TimeoutExpired):
        subprocess.run(["taskkill", "/PID", str(start.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)


def tray(start: subprocess.Popen):
    import pystray
    from PIL import Image

    menu = pystray.Menu(
        pystray.MenuItem("Open ARCON", lambda: show(), default=True),
        pystray.MenuItem("Show or hide the orb", lambda: subprocess.Popen([str(APP), "--toggle"]), visible=APP.exists()),
        pystray.MenuItem("Stop ARCON", lambda: threading.Thread(target=stop, args=(start,)).start()),
    )
    icon = pystray.Icon("ARCON", Image.open(ICON), "ARCON", menu)
    icon.run_detached()
    return icon


def show_notices(start: subprocess.Popen, icon):
    """Show what ARCON has to say as Windows notifications, when it does not say it aloud in a call."""
    request = urllib.request.Request(f"{URL.replace('localhost', '127.0.0.1')}/api/notices", headers={"x-arcon": "1"})
    while start.poll() is None:
        time.sleep(2)
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                for text in json.load(reply):
                    icon.notify(text if len(text) < 240 else text[:236] + "...", "ARCON")
        except (OSError, ValueError):
            pass  # it is starting or stopping


class Progress:
    """The little window that is there while ARCON starts."""

    def __init__(self):
        self.ready = False  # ARCON said so itself
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        self.root = root = tk.Tk()
        scale = root.winfo_fpixels("1i") / 96
        width, height = int(400 * scale), int(150 * scale)
        x, y = (root.winfo_screenwidth() - width) // 2, (root.winfo_screenheight() - height) // 2
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.title("Starting ARCON")
        root.iconbitmap(str(ICON))
        root.configure(bg="#05080d")
        root.resizable(False, False)
        self.text = tk.StringVar(value="Starting")
        tk.Label(root, text="ARCON", bg="#05080d", fg="#e4edf5", font=("Segoe UI Semibold", 16)).pack(pady=(int(28 * scale), 4))
        self.label = tk.Label(root, textvariable=self.text, bg="#05080d", fg="#93a5b5", font=("Segoe UI", 11), wraplength=width - 40)
        self.label.pack()

    def later(self, job):
        self.root.after(0, job)


def follow(start: subprocess.Popen, progress: Progress):
    """Show what start.py says, until ARCON is ready or has failed."""
    began, last = time.time(), ""
    with open(LOG, "w", encoding="utf-8") as log:
        for text in start.stdout:
            log.write(text), log.flush()
            text = text.strip()
            if text.startswith("ARCON is ready"):
                log.write(f"Ready after {time.time() - began:.0f} s\n"), log.flush()
                progress.ready = True
                progress.later(lambda: ("--hidden" in sys.argv or show(), progress.root.destroy()))
                break
            if text:
                last = text
                progress.later(lambda t=text: progress.text.set(t))
        else:
            message = f"ARCON could not start. {last}"
            progress.later(lambda: (progress.text.set(message), progress.label.configure(fg="#ffb4a8")))
            return
        for text in start.stdout:  # keep emptying it, or start.py would get stuck
            log.write(text), log.flush()


def main():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "ARCON-window")
    already = ctypes.get_last_error() == 183
    if running():
        return show()
    if already:
        return  # it is starting; its window shows that
    LOG.parent.mkdir(exist_ok=True)
    progress = Progress()
    start = subprocess.Popen(
        [str(Path(sys.executable).with_name("python.exe")), "-u", str(ROOT / "start.py")],
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=0x08000000,  # no console window
        env=os.environ | {"PYTHONUTF8": "1"},
    )
    icon = tray(start)
    threading.Thread(target=show_notices, args=(start, icon), daemon=True).start()
    threading.Thread(target=follow, args=(start, progress), daemon=True).start()
    progress.root.mainloop()  # until ARCON is ready, or the user closes a failed start
    # Not asked with running(): just after the start ARCON can be too busy to answer in time, and was then stopped again.
    if start.poll() is None and not progress.ready:
        stop(start)  # the user closed the little window: they changed their mind
    start.wait()
    icon.stop()


def make_icon():
    """Put ARCON's icon on the desktop."""
    desktop = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"], capture_output=True, text=True
    ).stdout.strip()
    link = Path(desktop) / "ARCON.lnk"
    script = (
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut('{link}');"
        f"$s.TargetPath = '{ROOT / '.venv/Scripts/pythonw.exe'}'; $s.Arguments = '\"{ROOT / 'window.py'}\"';"
        f"$s.WorkingDirectory = '{ROOT}'; $s.IconLocation = '{ICON}'; $s.Description = 'Start ARCON'; $s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
    print(f"Made {link}")


if __name__ == "__main__":
    make_icon() if "--icon" in sys.argv else main()
