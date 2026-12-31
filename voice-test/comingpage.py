"""The page "Coming days" in the user's Obsidian vault: the next two weeks from every calendar and the reminders, on one page.

Only to look at. ARCON writes it anew when something changes; to change a date they say it, or edit the page Calendar.
"""

import asyncio
from datetime import date, datetime, timedelta

from loguru import logger

import agenda
import vault

DAYS = 14
OFTEN = 5  # seconds between two looks whether the calendar's page was changed
AT_LEAST = 120  # seconds until it is written anew anyway: a connected calendar or a reminder may be new
HEAD = "# Coming days\n\nARCON writes this page. To change a date, say it or edit [[Calendar]]; for reminders [[Reminders]].\n"


def _hours(event: agenda.Event) -> str:
    return "All day" if event.all_day else f"{event.start:%H:%M}" + (f"-{event.end:%H:%M}" if event.end > event.start else "")


def text(events: list[agenda.Event], reminders: list[tuple[datetime, str]], today: date) -> str:
    parts = [HEAD]
    for n in range(DAYS):
        day = today + timedelta(days=n)
        start, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time())
        lines = [(e.start if e.start > start else start, not e.all_day, f"- {_hours(e)} {e.name}") for e in events if e.start < end and (e.end > start or e.start >= start)]
        lines += [(t, True, f"- {t:%H:%M} Reminder {what}") for t, what in reminders if start <= t < end]
        if lines:
            name = "Today, " if n == 0 else "Tomorrow, " if n == 1 else ""
            parts += [f"## {name}{day:%A} {day.day} {day:%B}", "", *[line for *_, line in sorted(lines)], ""]
    return "\n".join(parts if len(parts) > 1 else [HEAD, "Nothing is planned for the next two weeks.", ""])


async def write(now: datetime | None = None) -> bool:
    """True if the page had to be changed."""
    now = now or datetime.now()
    first = datetime.combine(now.date(), datetime.min.time())
    end = first + timedelta(days=DAYS)
    own = [*await asyncio.to_thread(agenda.book.between, first, end), *[e for e in await asyncio.to_thread(agenda.applications_on, first) if e.start < end]]
    connected = await agenda.connected(first, end)  # an error here leaves the page as it is: half a calendar would look like a free week
    new = text(sorted({*own, *connected}, key=lambda e: (e.start, e.name)), await agenda.reminders_on(now.date(), end.date() - timedelta(days=1)), now.date())
    file = vault.page(vault.COMING)
    if await asyncio.to_thread(vault.read, file) == new:
        return False
    await asyncio.to_thread(vault.write, file, new)
    return True


async def keep():
    """Runs as long as ARCON does, on the machine that leads."""
    seen, left = -1.0, 0.0
    while True:
        file = vault.page(vault.CALENDAR)
        at = file.stat().st_mtime if file.exists() else 0.0
        if at != seen or left <= 0:
            try:
                await write()
                seen, left = at, AT_LEAST
            except Exception as e:
                logger.warning(f"Could not write the page of the coming days: {type(e).__name__}")
                seen, left = at, 60
        await asyncio.sleep(OFTEN)
        left -= OFTEN
