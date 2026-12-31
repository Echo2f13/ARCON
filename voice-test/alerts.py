"""What came in on the PC: "do I have any notifications?", "what did Priya write?", "tell me when Priya writes".

Windows keeps the notifications of all programs in its notification centre, and lets programs read them if the user allows
it in the privacy settings. ARCON only looks when it is asked, or while it waits for somebody's message. Nothing of it is
sent to the cloud, and nothing is written down.
"""

import asyncio
import re
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from loguru import logger

import announce
import elsewhere
import screen
import sight
from reminders import clock_words, day_words
from skills import Skill, Turns, bare, shape
from sounds import closest

OWN = re.compile(r"\barcon\b", re.I)
_turn = threading.Lock()


class NotAllowed(OSError):
    """Windows does not let programs read the notifications."""


@dataclass(frozen=True)
class Alert:
    id: int
    at: datetime
    app: str
    title: str
    text: str


def everything() -> list[Alert]:
    """What is in the notification centre, the newest first. Blocks for a moment."""
    if not elsewhere.ON_PC:
        raise elsewhere.NotHere("notifications")
    from winrt.windows.ui.notifications import KnownNotificationBindings, NotificationKinds
    from winrt.windows.ui.notifications.management import UserNotificationListener, UserNotificationListenerAccessStatus

    with _turn:
        listener = UserNotificationListener.current
        if listener.get_access_status() != UserNotificationListenerAccessStatus.ALLOWED:
            raise NotAllowed("notifications")
        found = []
        for one in listener.get_notifications_async(NotificationKinds.TOAST).get():
            try:
                app = one.app_info.display_info.display_name if one.app_info else ""
                binding = one.notification.visual.get_binding(KnownNotificationBindings.toast_generic)
                words = [e.text.strip() for e in binding.get_text_elements()] if binding else []
                at = one.creation_time.astimezone().replace(tzinfo=None)
            except OSError:
                continue  # it has just gone
            title, text = (words + ["", ""])[0], " ".join(filter(None, words[1:]))
            if not OWN.search(app) and not OWN.fullmatch(title) and (title or text):
                found.append(Alert(one.id, at, app or "Windows", title, text))
    return sorted(found, key=lambda a: a.at, reverse=True)


def clear(alerts: list[Alert]):
    from winrt.windows.ui.notifications.management import UserNotificationListener

    for alert in alerts:
        try:
            UserNotificationListener.current.remove_notification(alert.id)
        except OSError:
            continue


def fresh(seconds: float = 90) -> list[list]:
    """For moments.py: who wrote just now and how many seconds ago, without what they wrote."""
    try:
        return [[a.id, a.app, a.title, (datetime.now() - a.at).total_seconds()] for a in everything() if a.at > datetime.now() - timedelta(seconds=seconds)]
    except OSError:
        return []


def about(alert_app: str, title: str, name: str) -> bool:
    """Whether a notification is from this person or program."""
    name = re.sub(r"\b(the|my|messages?|notifications?|chat|group|app|from|on)\b", " ", name.lower()).strip()
    if not name or name in ("somebody", "someone", "anyone", "anybody"):
        return True
    there = [title, *re.findall(r"\w+", title), alert_app]
    return name in title.lower() or name in alert_app.lower() or bool((near := closest(name, there)[:1]) and near[0][0] >= 0.86)


def told(alert: Alert) -> str:
    if announce.secret(alert.app, alert.title, alert.text):
        return "something private; please look at it yourself"
    text = re.sub(r"https?://\S+", "a link", alert.text)
    text = " ".join(text.split())
    text = text if len(text) < 220 else text[:200].rsplit(" ", 1)[0] + ", and so on"
    return f"{alert.title}: {text}" if alert.title and text else alert.title or text


def ended(text: str) -> str:
    return text if text.endswith(("?", "!", "\u2026")) else text.rstrip(".") + "."


WAITS = re.compile(r"\b(wait(?:s|ing)? (?:for|on)|(?:have|need|got) to (?:answer|reply|respond)|should i (?:answer|reply)|who(?:'s| is) waiting|by when|until when|wants? (?:something |anything )?from me|what does \w+ want)\b", re.I)
ANNOUNCE = re.compile(r"(?:please )?(?:announce|(?:always )?tell me about|read out who writes on) (?:my |the |new |all )*(?P<app>[\w .]{2,25}?)(?:'s)? (?:messages?|notifications?|mails?)(?: (?:when|while) we(?:'re| are)? talk(?:ing)?| by yourself| from now on)?", re.I)
SILENCE = re.compile(r"(?:please )?(?:stop announcing|don't announce|do not announce|no longer announce) (?:my |the |new |any |all )*(?P<app>[\w .]{2,25}?)?(?:'s)? ?(?:messages?|notifications?|mails?)?(?: any ?more)?", re.I)
ANNOUNCED = re.compile(r"(?:which|what) (?:messages|apps|notifications) do you announce|what do you announce", re.I)
MAILS = re.compile(r"\b(inbox|\w*mail|outlook|slack|teams|whatsapp|telegram|discord|messenger|messages|linkedin|chat|signal)\b", re.I)


class Alerts(Skill):
    SHAPE = shape(do=str, name=str, minutes=float)
    LOOKS = True  # whether a mail program that is open in front of them can be read too

    def __init__(self):
        super().__init__()
        self._those: list[Alert] = []

    def plain(self, text: str) -> dict | None:
        said = bare(text).replace("\u2019", "'")
        for do, pattern in (("announced", ANNOUNCED), ("silence", SILENCE), ("announce", ANNOUNCE)):
            if m := pattern.fullmatch(said):
                app = (m.groupdict().get("app") or "").strip()
                return {"do": do, "name": "" if re.fullmatch(r"messages?|notifications?|new|my|", app, re.I) else app, "minutes": 0}
        return None

    async def _found(self) -> list[Alert]:
        return await asyncio.to_thread(everything)

    async def _clear(self, those: list[Alert]):
        await asyncio.to_thread(clear, those)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Notifications: {want['do']}")  # never what is in them
        if self.LOOKS and want["do"] == "read" and WAITS.search(turns[-1][1]) and (here := await asyncio.to_thread(sight.in_front)) and MAILS.search(f"{here.exe} {here.title}"):
            look = screen.Screen()  # their mails or a chat are open in front of them
            say, note = await look.act({"do": "screen", "question": turns[-1][1]}, turns)
            self.hide = look.hide
            return say, note
        if want["do"] in ("announce", "silence", "announced"):
            if not self.LOOKS:
                return "I can do that for your PC's notifications so far, not yet for your phone's.", ""
            app = " ".join(want["name"].split())
            app = app if app != app.lower() else app.title().replace("Whatsapp", "WhatsApp")
            if want["do"] == "announce" and not app:
                return "From which app should I announce messages?", ""
            return announce.on(app) if want["do"] == "announce" else announce.off(app) if want["do"] == "silence" else announce.which(), ""
        if want.get("yes"):
            await self._clear(self._those)
            for wait in (0.1, 0.4, 0.8):  # they go one after the other
                await asyncio.sleep(wait)
                if not (left := {a.id for a in await self._found()} & {a.id for a in self._those}):
                    break
            return f"Cleared {len(self._those) - len(left)}." + (f" {len(left)} couldn't be cleared." if left else ""), ""
        try:
            found = await self._found()
        except NotAllowed:
            return "Windows doesn't let me read notifications. You can allow it in the settings, under Privacy, Notifications.", ""
        name = want["name"].strip()
        if name.lower() in ("she", "her", "he", "him", "they", "them", "it", "that"):  # whoever they asked about before
            before = [m[1] for who, text in turns[:-1] if who == "user" for m in re.finditer(r"\b(?:from|did|has|does|when|is|if|by) (?:my )?([A-Z][a-z]+)\b", text)]
            name = before[-1] if before else ""
        found = [a for a in found if about(a.app, a.title, name)]
        if want["minutes"] > 0:
            found = [a for a in found if a.at > datetime.now() - timedelta(minutes=want["minutes"])]
        who = f" from {name}" if name else ""
        if not found:
            return f"Nothing new{who}.", ""
        if want["do"] == "clear":
            self._those, self.question = found, {"do": "clear"}
            return f"Clear {'the notification' if len(found) == 1 else f'all {len(found)} notifications'}{who}?", ""
        self.hide = True  # the brain in the cloud does not see it
        if want["do"] == "who":
            apps = Counter(a.app for a in found)
            return f"{len(found)} notification{'s' * (len(found) != 1)}: " + ", ".join(f"{n} from {app}" for app, n in apps.most_common(5)) + ".", ""
        shown = list(reversed(found[:4]))  # in the order in which they came
        now = datetime.now()
        parts, last_app = [], ""
        for alert in shown:
            when = "" if now - alert.at < timedelta(minutes=30) else f", {day_words(alert.at.date(), now) + ' ' if alert.at.date() != now.date() else ''}at {clock_words(alert.at)}"
            parts.append((f"{alert.app}{when}. " if alert.app != last_app else "") + ended(told(alert)))
            last_app = alert.app
        more = f"You have {len(found)}{who}. The newest: " if len(found) > 4 else ""
        return more + " ".join(parts), ""
