"""The week in review: "how was my week?". On Sunday evening ARCON offers it by itself.

Only what is written down somewhere counts: applications and answers, practice interviews, visits to the website, finished tasks,
and what is in the calendar for the next week. All of it is private and only read to the user.
"""

import re
from collections import Counter
from datetime import datetime, timedelta

from loguru import logger

import applications
import homelab
from skills import Skill, Turns, bare, shape

ASKED = re.compile(r"(?:(?:so|please|arcon|hey|okay)\W+)*(?:how (?:was|did) my week(?: go)?|(?:give me |tell me |do )?(?:a |the |my )?(?:weekly (?:review|report|summary|recap)|(?:review|report|summary|recap) of (?:my|the|this|last) week)|what did i (?:do|get done|achieve|manage) (?:this|last) week|sum up my week|week in review)(?: please)?", re.I)


def number(n: int, one: str, many: str = "") -> str:
    return f"{n or 'no'} {one if n == 1 else many or one + 's'}"


async def text(now: datetime | None = None) -> str:
    """The last seven days, compared with the seven before."""
    now = now or datetime.now()
    week, before = now - timedelta(days=7), now - timedelta(days=14)
    parts = []

    def part(make):
        try:
            if said := make():
                parts.append(said)
        except Exception as e:
            logger.warning(f"A part of the week is missing: {e!r}")

    def sent():
        dates = [a.on for a in applications.applied() if a.on]
        new, old = sum(week.date() < d <= now.date() for d in dates), sum(before.date() < d <= week.date() for d in dates)
        if not new and not old:
            return ""
        more = "" if not old else f", {'the same as' if new == old else 'more than' if new > old else 'fewer than'} the week before{'' if new == old else f' with {old}'}"
        return f"You sent {number(new, 'application')}{more}."

    def answers():
        news = [t for at, t in applications.history() if week < at <= now and "your application arrived" not in t]
        steps = applications.ahead(now)
        said = f"{number(len(news), 'answer')} came back." if news else ""
        return said + (f" Next: {applications.step_words(*steps[0])}." if steps else "")

    def practice():
        import coach

        lines = [x for x in coach.lines() if x["on"] > f"{week:%Y-%m-%d}"]
        if not lines:
            return ""
        weak = Counter(x["topic"] for x in lines if x["points"] < 4).most_common(1)
        return f"You practised {number(len(lines), 'interview question')}, {sum(x['points'] for x in lines) / len(lines):.1f} out of 5 on average" + (f"; {weak[0][0]} needs another look." if weak else ".")

    def visits():
        those = [v for v in homelab.kept.get("visits", []) if not homelab.mine(v) and week.timestamp() < v["at"] <= now.timestamp()]
        return f"Your website had {number(len(those), 'visit')}." if those else ""

    def done():
        import tasks

        names = [w.name or " ".join(w.goal.split()[:8]) for w in tasks.desk.works if w.goal and w.status == "done" and week.timestamp() < w.ended]
        return f"I finished {number(len(names), 'task')} for you, the last one was {names[-1]}." if names else ""

    for make in (sent, answers, practice, visits, done):
        part(make)
    try:
        from day import calendar

        if ahead := await calendar.all(now, now + timedelta(days=7)):
            first = ahead[0]
            parts.append(f"The next seven days have {number(len(ahead), 'appointment')}, the first is {first.name} on {first.start:%A}.")
    except Exception as e:
        logger.warning(f"No calendar for the week: {type(e).__name__}")
    return " ".join(parts)


class Week(Skill):
    SHAPE = shape(do=("review", "none"))

    def plain(self, text: str) -> dict | None:
        return {"do": "review"} if ASKED.fullmatch(bare(text).replace("’", "'")) else None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        self.hide = True
        return await text() or "Nothing is written down for this week: no applications, no appointments, no practice.", ""
