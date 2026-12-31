"""Dry remarks after what ARCON has done: rarely, never where they would hurt, and none twice in a week.

They are ready-made lines, so an answer is not a moment slower. The brain makes its own (brain/workspace/SOUL.md); both follow the
level the user sets by voice: "be serious" 0, "less humour" and "more humour" between 1 and 3.
"""

import json
import os
import random
import re
import time
from pathlib import Path

import manner

STATE = Path(os.environ.get("ARCON_HUMOUR") or manner.STATE.with_name("humour.json"))
WEEK = 7 * 86400
AFTER = {0: 0, 1: 14, 2: 7, 3: 4}  # so many answers lie between two remarks at least

LINES: dict[str, tuple[str, ...]] = {  # the step -> what may follow it
    "handy coin": ("I'd call it fate, but I know the random number generator personally.", "The coin has spoken. It rarely explains itself."),
    "handy dice": ("No appeals.", "I rolled fairly. I have no pockets."),
    "handy stopwatch_start": ("No pressure.", "I'll count. You do the rest."),
    "lists add": ("The list grows. Lists do.", "Noted. The list was looking thin anyway."),
    "lists done": ("One fewer. The others are getting nervous.", "Crossed out with some ceremony."),
    "lists clear": ("A clean slate. Enjoy it while it lasts.",),
    "calendar add": ("I'll act surprised when it comes.", "Your future self has been informed."),
    "calendar cancel": ("The time is yours again. Spend it unwisely.",),
    "remind add": ("One of us will remember, and it's my job.", "You may now forget it with a clear conscience."),
    "settings dark": ("Much better. I was squinting.", "Easier on the eyes. Yours, mainly."),
    "settings light": ("Let there be light. Reluctantly.",),
    "settings empty_bin": ("I won't ask what was in there.",),
    "apps close": ("It had a good run.",),
    "apps close_all": ("Ah, silence.", "I can hear the fans thinking."),
    "tidy_files tidy": ("I found the floor.",),
    "screen shot": ("Saved for posterity.",),
    "screen password": ("I've forgotten it already. That is rather the point.",),
    "window desktop": ("There is your wallpaper. I'd begun to wonder.",),
    "phone find": ("My money is on the sofa.",),
    "phone selfie": ("The good side, please. Either one.",),
    "pc uptime": ("Not one complaint from me in all that time.",),
    "pc specs": ("I say that with a certain pride of residence.",),
    "music shuffle": ("Chaos, but tasteful.",),
    "music repeat": ("Again, then. I'll pretend it's new.",),
    "repos changes": ("I looked twice, out of professional doubt.",),
    "home_server status": ("It sends its regards. As far as servers do.",),
    "write new": ("I kept the best line for you to add.",),
    "count log": ("Counted. I'm good at that part.",),
    "routines make": ("Habits by appointment. Very civilised.",),
    "record stop": ("That's a wrap.",),
}
GOOD = {  # these steps can also bring bad news, so a remark only follows the good kind
    "repos changes": re.compile(r"^Everything is committed"), "home_server status": re.compile(r"^All is well"),
}  # fmt: skip
GRAVE = re.compile(
    r"\b(?:can't|cannot|couldn't|didn't|not|no|nothing|sorry|failed|fails?|error|wrong|lost|broken|overdue|warning|unfortunately|only|already"
    r"|money|rupees?|dollars?|euros?|bank|loan|rent|salary|tax|bill|invoice|payment|insurance|fee|debt"
    r"|doctors?|dentist|hospital|clinic|medicine|tablets?|pills?|sick|ill|pain|surgery|blood|health|therap\w+|pregnan\w+|scan|test results?"
    r"|funeral|died|dead|death|grave|mourning|condolences?|accident|police|court|lawyer|divorce|rejected|rejection|fired|layoff|resign\w*|interview|exam|emergency|urgent|sad|cry\w*|alone|sorry)\b|\?",
    re.I,
)


class Kept:
    def __init__(self):
        try:
            self.used: dict[str, float] = json.loads(STATE.read_text("utf-8"))
        except (OSError, ValueError):
            self.used = {}
        self.since = 3  # answers since the last remark; a new start does not begin with a joke

    def take(self, line: str):
        now = time.time()
        self.used = {k: t for k, t in self.used.items() if now - t < WEEK} | {line: now}
        self.since = 0
        STATE.write_text(json.dumps(self.used, ensure_ascii=False), "utf-8")


kept = Kept()


def after(step: str, said: str, heard: str, done: bool = True, private: bool = False) -> str:
    """A remark to put behind this answer, or ""."""
    level = manner.humour()
    kept.since += 1
    if not level or not done or kept.since <= AFTER[level] or not said.strip() or len(said.split()) > 28 or GRAVE.search(f"{said} {heard}"):
        return ""
    if private and step != "screen password" or step in GOOD and not GOOD[step].search(said):
        return ""
    now = time.time()
    lines = [line for line in LINES.get(step, ()) if now - kept.used.get(line, 0) >= WEEK]
    if not lines:
        return ""
    line = random.choice(lines)
    kept.take(line)
    return line
