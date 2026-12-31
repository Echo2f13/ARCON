"""Tidying up on the PC: making folders, moving, renaming, copying, zipping and deleting files.

Nothing is ever lost: deleting puts things into the Recycle Bin, nothing is written over, and "undo that" takes the last
change back. Whatever moves, renames or deletes something says first exactly what it would do, and waits for a yes. Only
the user's own folders are touched: never programs, hidden folders, the insides of a project, or the Obsidian vault.
"""

import asyncio
import ctypes
import os
import re
import shutil
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from loguru import logger

import files
import runner
import skills
import vault
from files import KINDS, likeness, spoken_name
from runner import How, Result
from skills import Skill, Turns, on_com, shape

ROOTS = [files.HOME]  # where something may be changed
MANY = 400  # more files than this at once are too many for one sentence
GROUPS = {  # for tidying up a folder
    "Pictures": KINDS["image"], "Videos": KINDS["video"], "Music": KINDS["audio"],
    "Documents": KINDS["document"] | KINDS["word"] | KINDS["spreadsheet"] | KINDS["slides"],
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".iso"}, "Programs": {".exe", ".msi", ".msix", ".appx", ".apk"},
}  # fmt: skip


class No(Exception):
    """It cannot be done; the text says why."""


# -- what may be touched, and what is meant --------------------------------------------------------


def allowed(path: Path) -> Path:
    """The path, if ARCON may change something there."""
    path = Path(os.path.abspath(path))
    root = next((r for r in ROOTS if path.is_relative_to(r)), None)
    if not root or path == root:
        raise No("I only change things in your own folders.")
    inside = [part.lower() for part in path.relative_to(root).parts]
    if any(part in files.SKIP or part.startswith((".", "$")) for part in inside[:-1]) or inside[0] in files.SKIP or inside[0].startswith("."):
        raise No("That belongs to a program or a project, so I leave it alone.")
    if vault.VAULT and path.is_relative_to(vault.VAULT):
        raise No("That is in your Obsidian vault. Please move it in Obsidian, so its links stay right.")
    for above in path.parents:
        if above == root:
            break
        if (above / ".git").exists():
            raise No(f"That is part of your project {above.name}, so I leave it alone.")
    return path


def folder_called(name: str, make: bool = False) -> Path:
    """The folder that is meant by "Downloads", "the Invoices folder" or "Documents/Invoices"."""
    name = re.sub(r"^(?:my|the|a|new)\s+|\s+(?:folder|directory)$", "", name.strip(" .\"'"), flags=re.I)
    parts = [p.strip() for p in re.split(r"[\\/]+", name) if p.strip()]
    if re.match(r"[a-z]:|[\\/~%]", name, re.I) or ".." in parts:
        raise No("Tell me the folder by its name, like Documents. I only change things in your own folders.")
    if not parts:
        raise No("Which folder do you mean?")
    base = files.known_folder(parts[0].lower())
    if base:
        parts = parts[1:]
    elif found := files.find_folder(parts[0]):
        base, parts = Path(found[0].path), parts[1:]
    else:
        base = files.known_folder("documents") or files.HOME
        if not make:
            raise No(f"I can't find a folder called {parts[0]}.")
    for part in parts:
        same = next((e for e in base.iterdir() if e.is_dir() and likeness(e.name, part) > 0.9), None) if base.is_dir() else None
        if not same and not make:
            raise No(f"There is no folder {part} in {base.name}.")
        base = same or base / re.sub(r'[<>:"/\\|?*]', " ", part).strip(" .")
    return base


def meant(want: dict) -> list[Path]:
    """The files and folders a step is about."""
    kind, names = want["kind"], [n for n in want["names"] if n.strip()]
    ends = KINDS.get(kind, {".zip", ".rar", ".7z"} if kind == "archive" else {".exe", ".msi"} if kind == "installer" else set())
    place = folder_called(want["from"]) if want["from"] else None
    if want["which"] == "all":
        names = [n for n in names if telling(n)]
    if want["which"] == "selected":
        if not (chosen := selected()):
            raise No("Nothing is selected in File Explorer.")
        return chosen
    if want["which"] == "newest":
        found = files.newest(place or files.known_folder("downloads"), kind if kind in KINDS else "")
        if not found:
            raise No("There is nothing there.")
        return [Path(found[0].path)]
    if want["which"] == "all" or not names and (kind or want["older_days"] > 0):
        if not place:
            place = files.known_folder("downloads")
        before = datetime.now() - timedelta(days=want["older_days"]) if want["older_days"] > 0 else None
        found = []
        for entry in place.iterdir():
            if entry.is_file() and entry.name.lower() != "desktop.ini" and not entry.name.startswith(".") and (not ends or entry.suffix.lower() in ends):
                if (not before or datetime.fromtimestamp(entry.stat().st_mtime) < before) and (not names or any(has(entry.stem, n) for n in names)):
                    found.append(entry)
        if not found:
            raise No(elsewhere_then(names, ends, place) or f"There are no such files in {place.name}.")
        return sorted(found)
    if not names:
        raise No("Which file do you mean?")
    found = list(dict.fromkeys(path for name in names for path in called(name, kind, place)))
    if len(found) < len(names):  # "the two invoices": each name led to the same one
        found = sorted(p for p in found[0].parent.iterdir() if p.is_file() and any(has(p.stem, n) for n in names))
    return found


SEVERAL = re.compile(r"\b(all|both|two|three|four|five|these|those|every)\b|[^s\W]s\W*$", re.I)


def called(name: str, kind: str, place: Path | None) -> list[Path]:
    """The one file with this name, or all of "the two invoices"."""
    places = [place] if place else usual_places()
    ends = KINDS.get(kind, set())
    alike = []
    for spot in places:
        alike = sorted(e for e in (spot.iterdir() if spot.is_dir() else []) if has(e.stem, name) and (not ends or e.suffix.lower() in ends) and (kind != "folder" or e.is_dir()) and e.name.lower() != "desktop.ini")
        if alike:
            break
    if not alike and not place and kind != "folder" and SEVERAL.search(name):
        alike = deeper([name], ends)[2]
    if alike and SEVERAL.search(name):
        return alike
    try:
        return [one_called(name, kind, place, len(alike) > 1)]
    except No:
        if len(alike) == 1:
            return alike
        if alike:
            raise No(f"There are {len(alike)} of them: {', '.join(spoken_name(p.name) for p in alike[:4])}. Which one?") from None
        raise


def elsewhere_then(names: list[str], ends: set[str], place: Path) -> str:
    """Where such files are, if not in this folder: "None in Downloads, but 2 in Bills, in Documents: ... Do you mean those?" "" if nowhere."""
    folder, spot, there = deeper(names, ends, place)
    if not there:
        return ""
    where = folder.name if folder == spot else f"{folder.name}, in {spot.name}"
    some = ", ".join(spoken_name(p.name) for p in there[:3]) + (f" and {len(there) - 3} more" if len(there) > 3 else "")
    return f"None in {place.name}, but {len(there)} in {where}: {some}. Do you mean {'those' if len(there) > 1 else 'that one'}?"


def deeper(names: list[str], ends: set[str], but: Path | None = None) -> tuple[Path | None, Path | None, list[Path]]:
    """The first of the usual places, or a folder in it, that has such files."""
    if not any(telling(n) for n in names) and not ends:
        return None, None, []
    fits = lambda e: any(has(e.stem, n) for n in names) if any(telling(n) for n in names) else True
    for spot in usual_places():
        folders = [spot, *(e for e in (spot.iterdir() if spot.is_dir() else []) if e.is_dir() and not e.name.startswith(".") and not e.is_symlink())]
        for folder in folders[:200]:
            if folder == but:
                continue
            try:
                there = sorted(e for e in folder.iterdir() if e.is_file() and fits(e) and (not ends or e.suffix.lower() in ends))
            except OSError:
                continue
            if there:
                return folder, spot, there
    return None, None, []


def usual_places() -> list[Path]:
    return [p for p in map(files.known_folder, ("downloads", "desktop", "documents", "pictures", "videos")) if p]


COUNTED = "two|three|four|five|six|seven|eight|nine|ten"
KIND_WORDS = {"pdf", "word", "document", "spreadsheet", "slide", "image", "picture", "photo", "video", "audio", "song", "recording", "zip", "archive", "installer", "folder", "movie", "screenshot"}
GENERIC = {"files", "file", "things", "stuff", "of", "that", "this", "it", "them", "the", "my", "those", "these", "documents", "folders", "everything", "older", "from", "in"}


def only_those(words: str) -> list[str]:
    """ "all my invoices" -> ["invoices"], for when a step forgot which files are meant. Better too few files than too many."""
    match = re.search(rf"\b(?:(?:all|every)\s+(?:of\s+)?(?:(?:my|the|those|these|our)\s+)?(?:(?:{COUNTED})\s+)?(?:(?:old|new|other|big)\s+)?([a-z]+)|(?:the|my|both|those|these)\s+(?:(?:{COUNTED})\s+)?(?:(?:old|new|other|big)\s+)?([a-z]+s))\b", words, re.I)
    match = match and [None, match[1] or match[2]]
    if match and match[1].lower() not in GENERIC and match[1].lower().rstrip("s") not in KIND_WORDS:
        return [match[1]]
    return []


def telling(name: str) -> list[str]:
    """The words of a name that say which file it is."""
    return [w.removesuffix("s") for w in re.findall(r"\w+", name.lower()) if w not in ("the", "my", "all", "files", "file", "others", "rest", "everything", "two", "three", "four", "five", "both", "these", "those", "that", "this", "of", "called", "named", "folder")]


def has(stem: str, name: str) -> bool:
    """Whether a file is one of "the invoices"."""
    wanted = telling(name)
    return bool(wanted) and all(w in files.squash(stem) for w in wanted)


def one_called(name: str, kind: str, place: Path | None, near: bool = False) -> Path:
    """The one file or folder with this name; the usual places come before the rest of the PC."""
    wanted = re.sub(r"\b(the|my|file|folder|called|named)\b", " ", name, flags=re.I).strip()
    places = [place] if place else usual_places()
    ends = KINDS.get(kind, set())
    good: list[tuple[float, float, Path]] = []
    for spot in places:
        for entry in spot.iterdir() if spot.is_dir() else []:
            if ends and entry.suffix.lower() not in ends or kind == "folder" and not entry.is_dir() or entry.name.lower() == "desktop.ini":
                continue
            score = max(likeness(entry.stem, wanted), likeness(entry.name, wanted))
            if score >= 0.72:
                good.append((round(score, 2), entry.stat().st_mtime, entry))
    if good and (not near or max(good)[0] >= 0.9):
        return max(good)[2]
    if near:
        raise No("There are several.")  # in the usual places, so the rest of the PC is not meant
    if not place and kind != "folder" and (found := files.find_files(wanted, kind if kind in KINDS else "")):
        return Path(found[0].path)
    if not place and (folders := files.find_folder(wanted)):
        return Path(folders[0].path)
    raise No(place and elsewhere_then([name], ends, place) or f"I can't find {wanted or 'that'}{f' in {place.name}' if place else ''}.")


def selected() -> list[Path]:
    """What is selected in the File Explorer window in front."""
    import comtypes.client

    front = ctypes.windll.user32.GetForegroundWindow()
    for window in comtypes.client.CreateObject("Shell.Application", dynamic=True).Windows():
        try:
            if window.HWND == front or len(list(window.Document.SelectedItems())):
                return [Path(item.Path) for item in window.Document.SelectedItems()]
        except Exception:  # a browser of another kind
            continue
    return []


# -- doing it, and taking it back ------------------------------------------------------------------


def free(path: Path) -> Path:
    """The path itself, or with a number if there is something already."""
    n, first = 2, path
    while path.exists():
        path = first.with_name(f"{first.stem} ({n}){first.suffix}")
        n += 1
    return path


def recycle(paths: list[Path]):
    """Put things into the Recycle Bin."""

    class Operation(ctypes.Structure):
        _fields_ = [("window", ctypes.c_void_p), ("do", ctypes.c_uint), ("from_", ctypes.c_wchar_p), ("to", ctypes.c_wchar_p), ("flags", ctypes.c_ushort), ("stopped", ctypes.c_int), ("names", ctypes.c_void_p), ("title", ctypes.c_wchar_p)]

    # Undo is allowed, no questions, no window; but Windows must ask before it destroys what does not fit into the bin.
    flags = 0x40 | 0x10 | 0x4 | 0x400 | 0x4000
    text = "\0".join(map(str, paths)) + "\0"
    step = Operation(None, 3, text, None, flags, 0, None, None)
    if (code := ctypes.windll.shell32.SHFileOperationW(ctypes.byref(step))) or step.stopped or any(p.exists() for p in paths):
        raise OSError(f"the Recycle Bin did not take it ({code})")


def restore(paths: list[Path]) -> int:
    """Take things out of the Recycle Bin again; how many came back."""
    import comtypes.client

    bin_ = comtypes.client.CreateObject("Shell.Application", dynamic=True).NameSpace(10)
    wanted, back = {str(p).lower() for p in paths}, 0
    for item in sorted(bin_.Items(), key=lambda i: str(i.ExtendedProperty("System.Recycle.DateDeleted")), reverse=True):
        came_from = os.path.join(str(item.ExtendedProperty("System.Recycle.DeletedFrom")), os.path.basename(str(item.Name)))
        name = next((w for w in wanted if w == came_from.lower() or w.startswith(came_from.lower() + ".")), None)  # Windows may hide the ending
        if name:
            wanted.discard(name)
            home, now = next(p for p in paths if str(p).lower() == name), Path(str(item.Path))
            if now.exists() and not home.exists():
                shutil.move(now, home)
                back += 1
    return back


class Undo:
    """The last changes, newest last: what was done, and with what."""

    def __init__(self):
        self.steps: list[tuple[str, list[tuple[Path, Path]]]] = []
        self.at = 0.0

    def add(self, do: str, pairs: list[tuple[Path, Path]]):
        self.steps, self.at = [*self.steps[-9:], (do, pairs)], time.monotonic()

    def long_ago(self) -> str:
        """The question before something older is undone; "" if it was just now."""
        if not self.steps or time.monotonic() - self.at < 180:
            return ""
        do, pairs = self.steps[-1]
        what = named([a for a, _ in pairs])
        minutes = round((time.monotonic() - self.at) / 60)
        ago = f"{minutes} minutes ago" if minutes < 60 else "an hour ago" if minutes < 90 else f"{round(minutes / 60)} hours ago"
        return f"The last thing I did with your files was {ago}: {what} {'went into the Recycle Bin' if do == 'deleted' else 'was ' + do if len(pairs) == 1 else 'were ' + do}. Should I undo that?"

    def last(self) -> str:
        if not self.steps:
            return "There is nothing to undo with your files."
        do, pairs = self.steps.pop()
        self.at = time.monotonic()  # "undo that", and once more
        if do == "deleted":
            back = restore([a for a, _ in pairs])
            if back == len(pairs) <= 3:
                what = named([a for a, _ in pairs])
                return f"{what[:1].upper()}{what[1:]} {'is' if back == 1 else 'are'} back where {'it was' if back == 1 else 'they were'}."
            return f"{told(back)} back where {'it was' if back == 1 else 'they were'}." if back else "I couldn't get it out of the Recycle Bin. It is still in there."
        done = 0
        for was, now in reversed(pairs):
            if do == "made":
                if now.is_dir() and not any(now.iterdir()):
                    now.rmdir()
                    done += 1
                elif now.is_file():
                    recycle([now])
                    done += 1
            elif now.exists() and not was.exists():
                was.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(now, was)
                done += 1
        if do == "made" and done == len(pairs) == 1:
            return f"{'The folder ' + pairs[0][1].name if not pairs[0][1].suffix else spoken_name(pairs[0][1].name)} is gone again."
        if do == "moved":  # folders that were made only for this
            for folder in {now.parent for _, now in pairs}:
                if folder.is_dir() and not any(folder.iterdir()) and folder not in {files.known_folder(k) for k in files.KNOWN}:
                    folder.rmdir()
        return f"{told(done)} back as {'it was' if done == 1 else 'they were'}." if done else "That is different by now, so I left it."


undo = Undo()


def told(count: int) -> str:
    return "One file is" if count == 1 else f"{count} files are"


def named(paths: list[Path]) -> str:
    """ "the invoice march PDF and 3 more files" """
    called = [spoken_name(str(p)) if p.is_file() or p.suffix else f"the folder {p.name}" for p in paths]
    if len(called) == 1:
        return called[0]
    if len(called) <= 3:
        return f"{', '.join(called[:-1])} and {called[-1]}"
    return f"{len(called)} files, like {called[0]} and {called[1]}"


class Filing(Skill):
    SHAPE = shape(do=str, names=[str], keep=[str], kind=str, **{"from": str}, to=str, new_name=str, which=str, older_days=float)

    def __init__(self):
        super().__init__()
        self._ready: tuple[str, list[tuple[Path, Path]]] | None = None  # waits for a yes

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        logger.info(f"Filing: {do}")  # the names stay out of the log
        try:
            if want.get("yes"):
                do, pairs = self._ready
                return await on_com(self._carry_out, do, pairs), ""
            if do == "undo" and not undo.steps and (number := runner.newest("Filing")[0]):  # from before a restart
                return ("That is as it was again." if await runner.undo_number(number) else "That is different by now, so I left it."), ""
            if do == "undo":
                if ask := undo.long_ago():
                    self._ready, self.question = ("undo", []), {"do": "undo"}
                    return ask, ""
                return await on_com(undo.last), ""
            if want["which"] not in ("selected", "newest") and not any(n.strip() for n in want["names"]) and want["older_days"] <= 0:
                want["names"] = only_those(turns[-1][1])
            said = turns[-1][1].lower()  # "zip the two invoices" is not only one of them
            want["names"] = [f"{n}s" if re.search(rf"\b{re.escape(n.lower())}s\b", said) else n for n in want["names"]]
            say, waiting = await on_com(self._look, want)
        except No as e:
            return str(e), ""
        except (PermissionError, OSError) as e:
            logger.warning(f"Filing: {type(e).__name__}")
            return "That didn't work. Maybe a program has it open.", ""
        if waiting:
            self._ready, self.question = waiting, {"do": do}
        return say, ""

    def _look(self, want: dict) -> tuple[str, tuple[str, list[tuple[Path, Path]]] | None]:
        """What to say, and what waits for a yes."""
        do = want["do"]
        want["older_days"] = float(want["older_days"] or 0)
        if do == "new_folder":
            place = f"{want['to'] or want['from']}/" if want["to"] or want["from"] else ""
            folder = allowed(folder_called(place + (want["new_name"] or next(iter(want["names"]), "")), make=True))
            if folder.exists():
                return f"There is a folder {folder.name} in {folder.parent.name} already.", None
            runner.about_to(str(folder), None, str(folder))
            folder.mkdir(parents=True)
            undo.add("made", [(folder, folder)])
            return f"Made the folder {folder.name} in {folder.parent.name}.", None
        if do == "size":
            place = folder_called(want["from"] or next(iter(want["names"]), "downloads"))
            count, size, big = weigh(place)
            return f"{place.name} has {count} files, {gb(size)} together." + (f" The biggest is {spoken_name(str(big[1]))}, {gb(big[0])}." if big[0] > 1e8 else ""), None
        if do == "tidy":
            place = folder_called(want["from"] or next(iter(want["names"]), "downloads"))
            pairs = []
            for entry in place.iterdir():
                group = next((g for g, ends in GROUPS.items() if entry.suffix.lower() in ends), None)
                if group and entry.is_file() and not entry.name.startswith("."):
                    pairs.append((allowed(entry), place / group / entry.name))
            if not pairs:
                return f"{place.name} is tidy already.", None
            counts = {g: sum(b.parent.name == g for _, b in pairs) for g in GROUPS}
            parts = [f"{n} into {g}" for g, n in counts.items() if n]
            return f"I would sort {place.name} into folders: {', '.join(parts)}. Shall I?", ("moved", pairs)
        if do == "list":
            place = folder_called(want["from"] or "downloads")
            try:
                paths = [p for p in meant(want | {"which": "all", "from": want["from"] or "downloads"}) if not any(has(p.stem, k) for k in want["keep"] if k.strip())]
            except No:
                return f"No, nothing like that in {place.name}.", None
            whole = sum(p.stat().st_size for p in paths)
            if len(paths) in (2, 3):
                return f"{len(paths)} in {place.name}: {named(paths)}. {gb(whole)} together.", None
            return f"{named(paths)[:1].upper()}{named(paths)[1:]} in {place.name}, {gb(whole)}{' together' * (len(paths) > 1)}.", None
        paths = [allowed(p) for p in meant(want) if not any(has(p.stem, k) for k in want["keep"] if k.strip())]
        if not paths:
            raise No("Then nothing is left to do.")
        if len(paths) > MANY:
            raise No(f"That would be {len(paths)} files. That's too many for me to do at once.")
        if any(p in {files.known_folder(k) for k in files.KNOWN} for p in paths):
            raise No("That is one of Windows' own folders, so I leave it where it is.")
        if do == "delete":
            return f"I would put {named(paths)} into the Recycle Bin. Shall I?", ("deleted", [(p, p) for p in paths])
        if do == "rename":
            name = re.sub(r'[<>:"/\\|?*]', " ", want["new_name"]).strip(" .")
            if not name:
                return "What should it be called?", None
            old = paths[0]
            new = old.with_name(name if old.is_dir() or name.lower().endswith(old.suffix.lower()) else name + old.suffix)
            if new.exists():
                return f"There is a file {new.name} already.", None
            return f"I would rename {named([old])} to {new.stem if old.is_file() else new.name}. Shall I?", ("moved", [(old, new)])
        if do in ("zip", "unzip"):
            return self._pack(do, paths, want), None
        target = folder_called(want["to"], make=True) if want["to"] else None
        if not target:
            return "Into which folder?", None
        allowed(target / "x")
        pairs = [(p, target / p.name) for p in paths if p.parent != target]
        if not pairs:
            return f"{'It is' if len(paths) == 1 else 'They are'} in {target.name} already.", None
        new = "" if target.exists() else f", which I'd make in {target.parent.name}"
        if do == "copy":
            return self._carry_out("copied", pairs), None
        return f"I would move {named([a for a, _ in pairs])} to {target.name}{new}. Shall I?", ("moved", pairs)

    def _pack(self, do: str, paths: list[Path], want: dict) -> str:
        if do == "unzip":
            source = paths[0]
            if source.suffix.lower() != ".zip":
                raise No("I can only unpack zip files.")
            target = free(source.with_suffix(""))
            runner.about_to(str(target), None, str(target))
            with zipfile.ZipFile(source) as packed:
                if sum(i.file_size for i in packed.infolist()) > min(20e9, shutil.disk_usage(source.parent).free * 0.8):
                    raise No("That is too big to unpack here.")
                packed.extractall(target)  # Python keeps what is inside from leaving the folder
            return f"Unpacked it into the folder {target.name}, next to it."
        name = re.sub(r'[<>:"/\\|?*]', " ", want["new_name"]).strip(" .") or (paths[0].stem if len(paths) == 1 else f"{paths[0].parent.name} {datetime.now():%Y-%m-%d}")
        target = free(paths[0].parent / f"{name.removesuffix('.zip')}.zip")
        runner.about_to(str(target), None, str(target))
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as packed:
            for path in paths:
                for file in [path] if path.is_file() else (f for f in path.rglob("*") if f.is_file()):
                    packed.write(file, file.relative_to(path.parent))
        with zipfile.ZipFile(target) as packed:
            if packed.testzip() or not packed.namelist():
                target.unlink()
                raise No("The zip file came out broken, so I threw it away. Your files are as they were.")
        undo.add("made", [(target, target)])
        return f"Packed {named(paths)} into {target.stem}, {gb(target.stat().st_size)}."

    def _carry_out(self, do: str, pairs: list[tuple[Path, Path]]) -> str | Result:
        if do == "undo":
            return undo.last()
        if do == "deleted":
            for a, _ in pairs:
                runner.about_to(str(a), str(a), None)
            recycle([a for a, _ in pairs])
            undo.add(do, pairs)
            skills.before(f"{len(pairs)} files were not in the Recycle Bin; files undo brings them back")
            return f"Put {named([a for a, _ in pairs])} into the Recycle Bin."
        done, stuck = [], []
        for old, new in pairs:
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                new = free(new)
                runner.about_to(str(old), None if do == "copied" else str(old), str(new))
                if do == "copied":
                    shutil.copytree(old, new) if old.is_dir() else shutil.copy2(old, new)
                else:
                    shutil.move(old, new)
                done.append((old, new))
            except OSError as e:
                logger.warning(f"Filing: one file did not move: {type(e).__name__}")
                stuck.append(old)
        if done:
            undo.add("made" if do == "copied" else "moved", done)
            skills.before("files undo takes it back")
        problem = f" {named(stuck)} stayed, because a program has {'it' if len(stuck) == 1 else 'them'} open." if stuck else ""
        if not done:
            return Result(problem.strip(), how=How.NOT_DONE)
        same = len(done) == 1 and done[0][0].parent == done[0][1].parent
        names = named([b for _, b in done]) if len(done) < 4 else f"{len(done)} files"
        if stuck:  # part of it: said as it is, whatever a look finds
            return Result(f"{'Copied' if do == 'copied' else 'Moved'} {names}.{problem}", how=How.CANNOT_TELL)
        if same:
            return f"It's called {done[0][1].stem if done[0][1].is_file() else done[0][1].name} now.{problem}"
        places = {b.parent.name for _, b in done}
        return f"{'Copied' if do == 'copied' else 'Moved'} {names} to {places.pop() if len(places) == 1 else 'their folders'}.{problem}"


def weigh(place: Path) -> tuple[int, int, tuple[int, Path]]:
    """(how many files, how many bytes, the biggest one) in a folder."""
    count, size, big, end = 0, 0, (0, place), time.monotonic() + 8
    for folder, _, names in os.walk(place):
        for name in names:
            try:
                one = os.path.getsize(path := os.path.join(folder, name))
            except OSError:
                continue
            count, size, big = count + 1, size + one, max(big, (one, Path(path)))
        if time.monotonic() > end:
            break
    return count, size, big


def gb(size: float) -> str:
    return f"{size / 1e9:.1f} gigabytes" if size > 1e9 else f"{round(size / 1e6)} megabytes" if size > 1.5e6 else f"{round(size / 1000)} kilobytes" if size > 1500 else "1 kilobyte"


# -- looking ---------------------------------------------------------------------------------------


async def _in_place(change: dict) -> bool | None:
    """Whether a file is where it was meant to go, and no longer where it was."""
    was, now = (change[k] and Path(change[k]) for k in ("was", "now"))
    there, still = bool(now) and now.exists(), bool(was) and was.exists()
    if there == bool(now) and not still:
        return True
    return False if not there and still == bool(was) else None


async def _put_back(change: dict) -> bool:
    if await _in_place(change) is not True or not change["was"] or not change["now"]:
        return False
    Path(change["was"]).parent.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(shutil.move, change["now"], change["was"])
    return True


runner.card(ability="Filing", does=("move", "rename", "tidy"), can="moves and renames files", limits="no more than a few hundred at once, nothing of Windows itself", where="pc", risk="undo", within=600, private=True, look=_in_place, undo=_put_back, check=True)
runner.card(ability="Filing", does=("new_folder", "copy", "delete", "zip", "unzip"), can="makes folders, copies, packs, and puts files into the Recycle Bin", limits="never deletes for good", where="pc", risk="undo", within=600, private=True, look=_in_place, check=True)
