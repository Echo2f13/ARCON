"""A daily copy of what the home server's ARCON knows, kept on the PC in the folder backups/server.

It holds the memory, the chats, the reminders and the learned voice, no passwords. The PC keeps the last seven. When the PC's
ARCON starts, it takes over the newest chat, so it knows what was talked about if it has to step in: see standin.py.

On the server:  python copies.py pack > file      On the PC:  copies.fetch()
"""

import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BRAIN = ROOT / "brain"
CHATS = "state/agents/main/agent/openclaw-agent.sqlite"
SCHEDULE = "state/state/openclaw.sqlite"
SMALL = ["workspace/MEMORY.md", *(f"state/{name}.json" for name in ("voice", "rough", "briefing", "tidied", "attention", "reminders-page")), "state/talks"]
TALKS = "state/talks/"
KEPT = ROOT.parent / "backups" / "server"
TAKEN = BRAIN / "state" / "chats-from.txt"  # the copy whose chats this PC has taken over
KEEP = 7


def copy_database(old: Path, new: Path):
    """A complete copy, also while the original is in use."""
    with closing(sqlite3.connect(f"{old.as_uri()}?mode=ro", uri=True)) as a, closing(sqlite3.connect(new)) as b:
        a.backup(b)
        if (found := b.execute("PRAGMA integrity_check").fetchone()[0]) != "ok":
            raise ValueError(f"The copy of {old.name} is damaged: {found[:200]}")


def pack(out):
    with tempfile.TemporaryDirectory() as room, tarfile.open(fileobj=out, mode="w|gz") as tar:
        for name in (CHATS, SCHEDULE):
            copy_database(BRAIN / name, file := Path(room) / Path(name).name)
            tar.add(file, name)
        for name in SMALL:
            if (BRAIN / name).exists():
                tar.add(BRAIN / name, name)
        about = json.dumps({"root": str(ROOT), "at": time.time()}).encode()
        entry = tarfile.TarInfo("about.json")
        entry.size = len(about)
        tar.addfile(entry, io.BytesIO(about))


def newest() -> Path | None:
    return max(KEPT.glob("arcon-*.tar.gz"), default=None, key=lambda f: f.name)


def age() -> float:
    """Hours since the last copy."""
    last = newest()
    return (time.time() - last.stat().st_mtime) / 3600 if last else 1e6


def fetch() -> Path:
    """Get a copy from the server, check it and forget the oldest."""
    from link import NO_WINDOW, reach

    KEPT.mkdir(parents=True, exist_ok=True)
    file = KEPT / f"arcon-{time.strftime('%Y-%m-%d-%H%M')}.tar.gz"
    part = file.with_suffix(".part")
    try:
        with open(part, "wb") as f:
            command = "cd ~/arcon && nice .venv/bin/python copies.py pack"
            subprocess.run([*reach(), command], stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.PIPE, timeout=300, check=True, creationflags=NO_WINDOW)
        with tarfile.open(part) as tar:
            names = {m.name for m in tar if m.isfile() and tar.extractfile(m).read(1)}  # reads the whole file, so damage shows
        if not {CHATS, SCHEDULE, "about.json"} <= names:
            raise ValueError("the copy is not complete")
        os.replace(part, file)
    finally:
        part.unlink(missing_ok=True)
    for old in sorted(KEPT.glob("arcon-*.tar.gz"))[:-KEEP]:
        old.unlink()
    return file


def move_paths(file: Path, old: str, new: str):
    """The chats name the folder they were held in. Another machine has another one."""
    found = re.compile(re.escape(old) + r"[\\/\w.@-]*")
    slash = "\\" if re.match(r"[A-Za-z]:", new) else "/"

    def moved(value):
        if isinstance(value, dict):
            return {k: moved(v) for k, v in value.items()}
        if isinstance(value, list):
            return [moved(v) for v in value]
        return found.sub(lambda m: new + re.sub(r"[\\/]", lambda _: slash, m[0][len(old) :]), value) if isinstance(value, str) else value

    def text(value: str) -> str:
        return json.dumps(moved(json.loads(value)), ensure_ascii=False, separators=(",", ":"))

    mark = json.dumps(old)[1:-1]  # as it is written inside JSON
    with closing(sqlite3.connect(file)) as db, db:
        for session, seq, event in db.execute("SELECT session_id, seq, event_json FROM transcript_events WHERE instr(event_json, ?)", (mark,)).fetchall():
            event = text(event)
            db.execute("UPDATE transcript_events SET event_json = ?, event_utf8_bytes = ? WHERE session_id = ? AND seq = ?", (event, len(event.encode()), session, seq))
        for session, field, value in db.execute("SELECT session_key, field, value_json FROM session_entry_snapshots WHERE instr(value_json, ?)", (mark,)).fetchall():
            db.execute("UPDATE session_entry_snapshots SET value_json = ? WHERE session_key = ? AND field = ?", (text(value), session, field))


def put_chats(new: Path, brain: Path = BRAIN):
    """Use these chats from now on. The brain must not be running. The ones from before stay next to them."""
    there = brain / CHATS
    there.parent.mkdir(parents=True, exist_ok=True)
    if there.exists():
        copy_database(there, before := there.with_name("chats-before.sqlite.part"))
        os.replace(before, there.with_name("chats-before.sqlite"))
    for end in ("-wal", "-shm", ".seal"):  # they belong to the old one
        there.with_name(there.name + end).unlink(missing_ok=True)
    os.replace(new, there)


def put_talks(tar: tarfile.TarFile, brain: Path = BRAIN):
    """The earlier talks of the copy. What was deleted on the server since the last copy goes here too."""
    folder = brain / TALKS
    folder.mkdir(parents=True, exist_ok=True)
    inside = {m.name.rpartition("/")[2]: m for m in tar.getmembers() if m.isfile() and re.fullmatch(re.escape(TALKS) + r"[\w-]+\.json", m.name)}
    listed = folder / "from-server.txt"
    for name in set(listed.read_text("utf-8").split() if listed.exists() else ()) - set(inside):
        (folder / name).unlink(missing_ok=True)
    for name, member in inside.items():
        (folder / name).write_bytes(tar.extractfile(member).read())
    listed.write_text("\n".join(sorted(inside)), "utf-8")


def take_chats() -> str:
    """At the start of the PC's ARCON: take over the chats of the newest copy, once. Returns its name."""
    file = newest()
    if (BRAIN / "state" / "standing-in.json").exists():
        return ""  # it goes on with the chat it has
    if not file or TAKEN.exists() and TAKEN.read_text("utf-8") >= file.name:
        return ""
    room = Path(tempfile.mkdtemp(dir=BRAIN / "state"))
    try:
        with tarfile.open(file) as tar:
            root = json.load(tar.extractfile("about.json"))["root"]
            with open(room / "chats", "wb") as f:
                shutil.copyfileobj(tar.extractfile(CHATS), f)
            put_talks(tar)
        move_paths(room / "chats", root, str(ROOT))
        copy_database(room / "chats", room / "checked")
        put_chats(room / "checked")
        TAKEN.write_text(file.name, "utf-8")
        return file.name
    finally:
        shutil.rmtree(room, ignore_errors=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["pack"]:
        pack(sys.stdout.buffer)
    elif sys.argv[1:] == ["fetch"]:
        print(fetch())
    else:
        sys.exit(__doc__)
