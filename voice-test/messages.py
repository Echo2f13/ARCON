"""Messages to people, written for the user but never sent: WhatsApp opens with the text in it, and they press send themselves.

The numbers are on the page "People" in the user's vault: "- Divya: +91 98765 43210". Nothing else sees them.
"""

import re
import time
from urllib.parse import quote

from loguru import logger

import apps
import lookup
import pagefile
import runner
import skills
import tongues
import vault
from skills import Skill, Turns, on_com, shape
from sounds import closest

PAGE = vault.PEOPLE
TITLE = "# People\n\nNumbers for messages. ARCON writes them here, and you can too: - Name: +91 98765 43210\n\n"
LINE = re.compile(r"[-*] (?P<name>[^:]+): (?P<number>\+?[\d][\d \-()]{6,20})\s*$")
CODE = "91"  # for numbers without a country


def people() -> dict[str, str]:
    """Names and numbers, only digits."""
    found = {}
    for line in vault.read(vault.page(PAGE)).splitlines():
        if match := LINE.match(line.strip()):
            found[match["name"].strip()] = digits(match["number"])
    return found


def digits(number: str) -> str:
    only = re.sub(r"\D", "", number)
    if number.strip().startswith("+") or len(only) > 10:
        return only.removeprefix("00")
    return CODE + only.removeprefix("0")


def number_of(name: str) -> tuple[str, str] | None:
    known = people()
    for own in known:
        if own.lower() == name.lower() or name.lower() in own.lower().split():
            return own, known[own]
    near = closest(name, list(known))[:1] if known else []
    return (near[0][1], known[near[0][1]]) if near and near[0][0] >= 0.85 else None


def open_chat(text: str, number: str = ""):
    """WhatsApp with the text ready; without a number it asks who should get it."""
    installed = any(a.name.lower().startswith("whatsapp") for a in apps._apps.values())
    if installed:
        address = "whatsapp://send?" + (f"phone={number}&" if number else "") + f"text={quote(text)}"
    else:
        address = f"https://wa.me/{number}?text={quote(text)}"
    apps.launch(apps.Site("WhatsApp", address))


CHANGE = "You change a message that the user is about to send to somebody. Make exactly the change they ask for and keep everything else as it is. Reply with the new message only: no quotes, no introduction."


pagefile.card("Messages", ("save_number",), "keeps numbers on the page People")
runner.UNSEEN["Messages draft"] = "WhatsApp does not tell what is in its text field; the user sees it and presses send"


class Messages(Skill):
    SHAPE = shape(do=str, to=str, text=str, number=str, language=str, how=str)
    _drafted = 0.0
    _hinted: set[str] = set()  # for whom it was said already that a number would help
    _draft = ("", "", "")  # to whom, the text in the user's words, the language

    async def _open(self, text: str, name: str, found: tuple[str, str] | None) -> str:
        """Open the message: for whom, or "" if they have to be chosen there."""
        await on_com(open_chat, text, found[1] if found else "")
        return found[0] if found else ""

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Messages: {want['do']}")
        name = want["to"].strip(" .")
        if want["do"] == "save_number":
            only = re.sub(r"\D", "", want["number"])
            if not name or not 7 <= len(only) <= 15:
                return "Tell me the name and the whole number, please.", ""
            text = vault.read(vault.page(PAGE)) or TITLE
            lines = [line for line in text.rstrip("\n").split("\n") if not ((m := LINE.match(line.strip())) and m["name"].strip().lower() == name.lower())]
            pagefile.write(vault.page(PAGE), "\n".join([*lines, f"- {name}: +{digits(want['number'])}"]) + "\n")
            skills.before("a number was saved on the page People")
            self.hide = True
            return f"Saved. {name}'s number ends in {' '.join(only[-3:])}.", ""
        changed = want["do"] == "change" and not name
        if want["do"] == "change":
            to, old, language = self._draft
            if not old or time.monotonic() - self._drafted > 900:
                return "I have no message that I could change. Tell me what to write, and to whom.", ""
            new = old
            if want["how"] or not name:
                say = [{"role": "system", "content": CHANGE}, {"role": "user", "content": f"The change: {want['how'] or turns[-1][1]}\n\nThe message:\n{old}"}]
                new = (await lookup.ask_cloud(say, 12, 500)).strip().strip('"')
            want = want | {"do": "draft", "to": name or to, "text": new or old, "language": want["language"] or language}
            name = want["to"].strip(" .")
        text = want["text"].strip()
        if not text and re.search(r"\b(call|phone|ring|dial|video call)\b", turns[-1][1], re.I):
            return f"I can't make calls yet. I can write to {name or 'them'} on WhatsApp, if you tell me what.", ""
        only_send = not want["how"] and re.fullmatch(r"\W*(?:(?:yes|yeah|okay|ok|please|now|just|go ahead and)\W+)*send (?:it|that|this|the message|them)(?: now| please| off| already)*\W*", turns[-1][1], re.I)
        if (not text or only_send) and time.monotonic() - self._drafted < 600:
            return "It's ready in WhatsApp. Please press send there. I never send a message by myself.", ""
        if not text:
            return f"What should I write to {name}?" if name else "What should I write, and to whom?", ""
        read = f'with: "{text}"' + ("" if text[-1] in ".!?" else ".")
        self._draft = (name, text, want["language"])
        if (language := want["language"].strip()) and language.lower() != "english":
            code, text, _ = await tongues.translated(text, language)
            tongues.remember(text, code)
            read = f"with this, in {language}.\n{text}\n"  # said by a voice of that language
        found = number_of(name) if name else None
        whom = await self._open(text, name, found)
        self._drafted = time.monotonic()
        if changed:
            return f"WhatsApp is open again {read} Press send when it's right.", ""
        if whom:
            return f"WhatsApp is open for {whom} {read} Press send when it's right.", ""
        if name.islower():
            name = f"your {re.sub(r'^(?:my|the|your) ', '', name)}"
        hint = f" If you tell me {name}'s number once, I can open the right chat next time." if name and name not in self._hinted else ""
        self._hinted.add(name)
        return f'WhatsApp is open {read} Choose {name or "who should get it"} there and press send.{hint}', ""
