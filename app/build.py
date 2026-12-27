"""Makes the app: app/dist/ARCON/ARCON.exe. Run it again after changing anything here, with the app closed.

    python build.py            everything
    python build.py --page     only ui/app.js, enough for changes in ui/

It needs node and `npm install` in this folder (then `node node_modules/electron/install.js` if node_modules/electron/dist is missing).
"""

import ctypes
import shutil
import struct
import subprocess
import sys
from ctypes import wintypes as w
from pathlib import Path

APP = Path(__file__).resolve().parent
DIST = APP / "dist" / "ARCON"
ELECTRON = APP / "node_modules" / "electron" / "dist"
ESBUILD = APP.parent / "voice-test" / "brain" / "node_modules" / "esbuild" / "bin" / "esbuild"


def page():
    subprocess.run(["node", ESBUILD, APP / "ui/src/app.ts", "--bundle", "--format=iife", "--target=chrome140", f"--outfile={APP / 'ui/app.js'}", "--log-level=warning"], check=True)


def program():
    if not DIST.exists():
        shutil.copytree(ELECTRON, DIST, ignore=shutil.ignore_patterns("default_app.asar"))
        (DIST / "electron.exe").rename(DIST / "ARCON.exe")
        name_it(DIST / "ARCON.exe", APP / "arcon.ico")
    inside = DIST / "resources" / "app"
    shutil.rmtree(inside, ignore_errors=True)
    shutil.copytree(APP / "ui", inside / "ui", ignore=shutil.ignore_patterns("src"))
    for file in ("main.js", "preload.js", "package.json", "arcon.ico"):
        shutil.copy2(APP / file, inside)


def name_it(exe: Path, ico: Path):
    """Give the program ARCON's icon and name, which Windows shows in the sound settings and the task manager."""
    ICON, GROUP, VERSION, ENGLISH = 3, 14, 16, 1033
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    for f, back, takes in (
        (k.LoadLibraryExW, w.HMODULE, [w.LPCWSTR, w.HANDLE, w.DWORD]), (k.FindResourceW, w.HANDLE, [w.HMODULE, ctypes.c_void_p, ctypes.c_void_p]),
        (k.LoadResource, w.HANDLE, [w.HMODULE, w.HANDLE]), (k.LockResource, ctypes.c_void_p, [w.HANDLE]), (k.SizeofResource, w.DWORD, [w.HMODULE, w.HANDLE]),
        (k.FreeLibrary, w.BOOL, [w.HMODULE]), (k.BeginUpdateResourceW, w.HANDLE, [w.LPCWSTR, w.BOOL]),
        (k.UpdateResourceW, w.BOOL, [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, w.WORD, ctypes.c_char_p, w.DWORD]), (k.EndUpdateResourceW, w.BOOL, [w.HANDLE, w.BOOL]),
    ):
        f.restype, f.argtypes = back, takes
    module = k.LoadLibraryExW(str(exe), None, 2)  # only to read what is in it
    found = k.FindResourceW(module, 1, VERSION)
    version = ctypes.string_at(k.LockResource(k.LoadResource(module, found)), k.SizeofResource(module, found))
    k.FreeLibrary(module)
    old, new = "Electron\0".encode("utf-16le"), "ARCON\0\0\0\0".encode("utf-16le")
    assert old in version, "Electron's own name is not where it was"
    data = ico.read_bytes()
    count = struct.unpack_from("<HHH", data)[2]
    pictures = [struct.unpack_from("<BBBBHHII", data, 6 + 16 * i) for i in range(count)]
    group = struct.pack("<HHH", 0, 1, count) + b"".join(struct.pack("<BBBBHHIH", *p[:7], i + 1) for i, p in enumerate(pictures))
    change = k.BeginUpdateResourceW(str(exe), False)
    done = [k.UpdateResourceW(change, VERSION, 1, ENGLISH, version.replace(old, new), len(version)), k.UpdateResourceW(change, GROUP, 1, ENGLISH, group, len(group))]
    done += [k.UpdateResourceW(change, ICON, i + 1, ENGLISH, data[p[7] : p[7] + p[6]], p[6]) for i, p in enumerate(pictures)]
    if not all(done) or not k.EndUpdateResourceW(change, False):
        raise ctypes.WinError(ctypes.get_last_error())


if __name__ == "__main__":
    page()
    if "--page" not in sys.argv:
        program()
        print(f"Made {DIST / 'ARCON.exe'}")
