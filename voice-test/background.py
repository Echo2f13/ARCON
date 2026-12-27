"""Finds and ends the parts of an app that run without a window, like one next to the clock."""

import os
import re
import subprocess
from pathlib import Path

import psutil

ROOT = str(Path(__file__).resolve().parent.parent).lower()
WINDOWS = os.environ.get("SYSTEMROOT", r"C:\Windows").lower() + "\\"
# Shared by many programs, or Windows would be broken without them.
NEVER = {"explorer", "python", "pythonw", "node", "java", "javaw", "powershell", "pwsh", "cmd", "conhost", "msmpeng", "ollama", "update"}


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _ours(process: psutil.Process) -> bool:
    try:
        return process.pid == os.getpid() or ROOT in " ".join(process.cmdline()).lower()
    except psutil.Error:
        return True  # when in doubt, leave it alone


def running(name: str, id: str, shown: set[int]) -> list[psutil.Process]:
    """The programs of an app. shown: the ones with a window, which are not touched, nor is what belongs to Windows."""
    store = re.match(r"([\w.-]+)_(\w+)!", id)
    own = re.search(r"([^\\/]+)\.exe$", id, re.I)
    # Without "{6D80...}", which stands for a folder like "Program Files".
    folder = re.sub(r"^\{[^}]+\}", "", id.replace("/", "\\")).rsplit("\\", 1)[0].lower() + "\\" if own else ""
    if folder.count("\\") < 3 or WINDOWS in folder:
        folder = ""  # "C:\Program Files\" is not one app's folder
    called, found = "msedge" if name == "Microsoft Edge" else _plain(name), []
    for process in psutil.process_iter(["name", "exe"]):
        path, stem = (process.info["exe"] or "").lower(), (process.info["name"] or "").lower().removesuffix(".exe")
        if not path or path.startswith(WINDOWS) or stem in NEVER or process.pid in shown:
            continue
        if store:
            fits = f"\\{store[1].lower()}_" in path and f"__{store[2].lower()}\\" in path
        elif own:
            fits = stem == own[1].lower() or bool(folder) and folder in path and "\\steamapps\\" not in path
        else:
            fits = _plain(stem) == called or len(stem) > 3 and called.endswith(_plain(stem))
        if fits and not _ours(process):
            found.append(process)
    return found


def end(processes: list[psutil.Process]) -> tuple[int, bool]:
    """End programs: ask them first, then insist. (how many are left, whether Windows refused)."""
    ask = [part for p in processes for part in ("/PID", str(p.pid))]
    subprocess.run(["taskkill", *ask], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
    _, left = psutil.wait_procs(processes, timeout=1.5)
    refused = False
    for process in left:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            refused = True
    return len(psutil.wait_procs(left, timeout=2)[1]), refused
