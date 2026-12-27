"""The switches of the user's phone, and what is on its screen: "location on", "close Chrome", "go back", "press Search".

Its app switches directly what Android lets an app switch; for the rest, and for everything on the screen, the user has to have
switched ARCON on in the phone's accessibility settings (phone/src/arcon/phone/Touch.java). What the screen shows is read on the
user's own machines only, and is private: neither the cloud nor the log gets it.
"""

import json
import re

from loguru import logger

import apps
import clicking
import skills
from lookup import ask_local
from skills import Turns, shape
from sounds import closest
from windowing import SERIOUS

# What people call a switch -> its name in the app (Switches.java). "Night mode" is the dark one, "night light" the warm one.
SWITCHES = {
    "hotspot": r"(?:mobile |personal |portable |wi-?fi |internet )?hot ?spot|tethering",
    "wifi": r"wi[- ]?fi|w ?lan|wireless",
    "bluetooth": r"blue ?tooth",
    "mobile data": r"(?:mobile |cellular |cell )?data(?: connection)?|(?:mobile )?internet(?: connection)?|cellular|[45] ?g",
    "airplane mode": r"(?:air|aero)?plane(?: mode)?|flight(?: mode)?",
    "location": r"location(?: services?| access| tracking)?|g\.? ?p\.? ?s\.?",
    "dark mode": r"(?:dark|night|black)(?: (?:mode|theme|screen))?",
    "reading mode": r"read(?:ing|er) mode|eye (?:comfort|protection|care|saver)(?: mode)?|blue ?light(?: filter)?|night ?(?:light|shift)|warm (?:screen|light)",
    "battery saver": r"(?:battery|power|energy)[ -]?sav(?:er|ing)(?: mode)?|low power(?: mode)?",
    "nfc": r"n\.? ?f\.? ?c\.?|contactless|tap (?:to|and) pay",
    "auto-rotate": r"(?:auto(?:matic)?(?:ally)?[ -]*)?(?:screen )?rotat(?:e|ion)|(?:screen |rotation |orientation |portrait )+lock|lock (?:the )?(?:rotation|orientation)",
    "automatic brightness": r"(?:auto(?:matic)?|adaptive)[ -]*brightness|brightness (?:to |on )?auto(?:matic)?",
    "sync": r"(?:auto(?:matic)?[ -]*)?(?:account )?sync(?:ing|hroni[sz]ation)?",
}
SAY = {"wifi": "Wi-Fi", "nfc": "N F C", "hotspot": "the hotspot", "location": "location", "battery saver": "battery saver", "sync": "syncing"}
PAGE = {"reading mode": "night light", "automatic brightness": "display", "auto-rotate": "display", "sync": "accounts"}  # where its page is, if it is not called the same
LOCKS = re.compile(r"\block\b", re.I)  # "rotation lock on" is auto-rotate off
OFFLINE = "Then your phone is offline, and I can't hear you there until you switch it back by hand. Shall I do it?"
FRAME = re.compile(r"(?:navigate up|more options|battery .*|.* percent.*|\d{1,2}:\d{2}.*)", re.I)
KINDS = {  # what the app calls a thing -> how the PC's understanding of "the second link" knows it
    "box": {clicking.EDIT, clicking.COMBO}, "check": {clicking.CHECK}, "switch": {clicking.CHECK, clicking.BUTTON}, "option": {clicking.RADIO}, "tab": {clicking.TAB, clicking.BUTTON},
    "item": {clicking.ITEM, clicking.TREE, clicking.DATA, clicking.LINK, clicking.BUTTON}, "icon": {clicking.BUTTON, clicking.PICTURE, clicking.LINK}, "button": {clicking.BUTTON, clicking.LINK, clicking.SPLIT, clicking.MENU_ITEM, clicking.ITEM}, "text": set(),
}  # fmt: skip
SECRET = "I don't look into banking, payment and password apps."
UNLOCK = "Your phone is locked. Unlock it, then ask me again."


def switch_named(name: str) -> tuple[str, bool]:
    """(the switch they mean, or ""; whether "on" means off for it)."""
    said = " ".join(re.sub(r"\b(?:the|my|on|of|this|phone(?:'s)?|mobile(?= (?:hot|data))|setting|switch|button)\b", " ", name, flags=re.I).split()).strip(" .?!")
    for text in (name.strip(" .?!"), said):
        for key, words in SWITCHES.items():
            if text and re.fullmatch(words, text, re.I):
                return key, key == "auto-rotate" and bool(LOCKS.search(text))
    near = closest(said, list(SWITCHES)) if len(said) > 3 else []
    return (near[0][1], False) if near and near[0][0] >= 0.8 else ("", False)


def fitting(wish: clicking.Wish, things: list[dict], size: list[int]) -> list[int]:
    """The numbers of the things that fit "the second result" or "Search", best first; more than one only if they fit equally well."""
    width, height = size
    middle = lambda t: ((t["b"][0] + t["b"][2]) / 2 / width, (t["b"][1] + t["b"][3]) / 2 / height)
    pool = [n for n, t in enumerate(things) if t.get("use") or t["k"] != "text" or wish.name]
    if wish.places:
        where = {"top": lambda x, y: y < 0.35, "bottom": lambda x, y: y > 0.65, "left": lambda x, y: x < 0.45, "right": lambda x, y: x > 0.55, "middle": lambda x, y: 0.25 < x < 0.75 and 0.25 < y < 0.75}
        pool = [n for n in pool if all(where[p](*middle(things[n])) for p in wish.places)]
    if wish.box and (boxes := [n for n in pool if things[n]["k"] == "box"]):
        named = [n for n in boxes if wish.name and re.search(rf"\b{re.escape(wish.name)}\b", f"{things[n]['n']} {things[n].get('hint', '')}", re.I)]
        return (named or boxes)[:1]
    if not wish.name:
        kinds = [n for n in pool if things[n].get("use") and not FRAME.fullmatch(things[n]["n"]) and (not wish.kinds or KINDS[things[n]["k"]] & wish.kinds)]
        if wish.kinds & {clicking.LINK, clicking.ITEM}:  # "the third result" is one of the large rows, not a small icon
            kinds = [n for n in kinds if things[n]["b"][2] - things[n]["b"][0] > 0.4 * width and things[n]["b"][3] - things[n]["b"][1] > 0.035 * height] or kinds
        if wish.nth:
            return kinds[wish.nth - 1 : wish.nth] if wish.nth > 0 and len(kinds) >= wish.nth else kinds[-1:] if wish.nth < 0 else []
        return kinds[:1] if len(kinds) == 1 or wish.places else []
    wanted, scored = apps.words(wish.name), []
    for n in pool:
        called = apps.words(things[n]["n"])
        if not called:
            continue
        score = 1.0 if called == wanted else 0.95 - min(len(called) - len(wanted), 80) / 200 if re.match(rf"{re.escape(wanted)}\b", called) else 0.88 - min(len(called) - len(wanted), 80) / 200 if re.search(rf"\b{re.escape(wanted)}\b", called) else 0
        if score:
            scored.append((score + (0.04 if things[n].get("use") else 0) + (0.03 if KINDS[things[n]["k"]] & wish.kinds else 0), n))
    if not scored and not wish.nth:
        names = {things[n]["n"][:50]: n for n in reversed(pool)}
        scored = [(s, names[near]) for s, near in closest(wanted, list(names))[:1] if s >= 0.8]
    if wish.nth and len(scored) < abs(wish.nth):  # "the second chat": no chat is called that, but the rows are chats
        return fitting(wish._replace(name="", kinds={clicking.ITEM}), things, size)
    if not scored:
        return []
    scored.sort(key=lambda s: (-s[0], s[1]))
    good = [n for s, n in scored if s > scored[0][0] - 0.02]
    if wish.nth:
        return good[wish.nth - 1 : wish.nth] if wish.nth > 0 else good[-1:]
    # A word that lies on a button is found twice: the button and its word are one thing.
    one: list[int] = []
    for n in good:
        x, y = middle(things[n])
        if not any(things[m]["b"][0] / width <= x <= things[m]["b"][2] / width and things[m]["b"][1] / height <= y <= things[m]["b"][3] / height for m in one):
            one.append(n)
    return one


PICK = """\
You help somebody use their phone by voice. You get a numbered list of what can be tapped on the screen, and what they want to tap.
Reply as JSON: {"number": ...}, the number of the one they mean, or 0 if none of them fits well."""


async def picked(wish: str, things: list[dict], size: list[int]) -> int | None:
    """The model at home reads the list, when what they call it is not what is written on it."""
    some = [n for n, t in enumerate(things) if t.get("use") and t["n"]][:90]
    if not some:
        return None
    place = lambda t: ("top" if t["b"][3] < 0.3 * size[1] else "bottom" if t["b"][1] > 0.7 * size[1] else "middle") + " " + ("left" if t["b"][2] < 0.5 * size[0] else "right" if t["b"][0] > 0.5 * size[0] else "")
    lines = "\n".join(f'{i}. {things[n]["k"]} "{things[n]["n"][:60]}" {place(things[n])}' for i, n in enumerate(some, 1))
    try:
        said = json.loads(await ask_local([{"role": "system", "content": PICK}, {"role": "user", "content": f"The list:\n{lines}\n\nThey want to tap: {wish}"}], 12, 20, shape(number=int)))
        number = int(said["number"])
    except Exception as e:
        logger.warning(f"The local model picked nothing on the phone: {e!r}")
        return None
    return some[number - 1] if 0 < number <= len(some) else None


ABOUT_SCREEN = """\
You are ARCON, a voice assistant. The user asks about what their phone shows right now. You get the texts on it, from top to bottom.
Answer in one to three short spoken sentences, only from these texts. No lists, no formatting. If the answer is not there, say so."""


def page_text(things: list[dict], most: int = 6000) -> str:
    lines, seen = [], set()
    for t in things:
        text = t["n"].strip()
        if text and text not in seen and not FRAME.fullmatch(text):
            seen.add(text)
            lines.append(text + (f" ({'on' if t['on'] else 'off'})" if "on" in t else ""))
    return "\n".join(lines)[:most]


class Hands:
    """A part of phone.Phone, like Does: ask() brings an order to the phone."""

    # -- switches --------------------------------------------------------------------------------------------------

    async def _switch(self, want: dict, name: str, on: bool | None) -> str:
        """Bring a switch of the phone to on or off, or tell how it is."""
        called = SAY.get(name, name)
        cuts = name == "airplane mode" and on or name in ("mobile data", "wifi") and on is False
        later = 0
        if cuts and self.here:
            now = await self.ask("state")
            other = "wifi" if name == "mobile data" else "mobile data"
            if name == "airplane mode" or now.get("net") == ("mobile" if name == "mobile data" else "wifi") and not now.get("switches", {}).get(other):
                if not want.get("yes"):
                    self.question = {"ability": "Settings", "do": "switch", "name": name, "switch": "on" if on else "off"}
                    return OFFLINE
                later = 5  # until this answer has been heard
        done = await self.ask("flip", wait=26, name=name, **({} if on is None else {"on": on}), **({"after": later} if later else {}))
        say = f"{called[:1].upper()}{called[1:]}"
        if done.get("none"):
            return f"Your phone has no switch for {called}."
        if later:
            return f"{say} goes {'on' if on else 'off'} in a moment. I'm back once you've switched it {'off' if on else 'on'} again."
        if on is None:
            return f"{say} is {'on' if done['now'] else 'off'}."
        if done["now"] == on:
            if done["was"] == on:
                return f"{say} is {'on' if on else 'off'} already."
            skills.before(f"the phone's {name} was {'off' if on else 'on'}")
            return f"{say} is {'on' if on else 'off'}."
        if done.get("why") == "secret":
            return SECRET
        if done.get("why") == "locked":
            return f"I can't reach the switch for {called} while your phone is locked. Unlock it, then ask me again."
        return await self._page(PAGE.get(name, name), f"The switch for {called} didn't move, so I've opened its page.")

    # -- the screen ------------------------------------------------------------------------------------------------

    async def _touch(self, do: str, wait: float = 10, **order) -> dict:
        done = await self.ask("touch", wait=wait, do=do, **order)
        if done.get("locked"):
            raise ValueError(UNLOCK)
        if done.get("secret"):
            raise ValueError(SECRET)
        return done

    async def _look(self) -> dict:
        there = await self._touch("look")
        if not there.get("things"):
            raise ValueError("I can't make out anything on your phone's screen right now.")
        return there

    async def _press(self, want: dict) -> str:
        """Press what they mean, and tell what came of it."""
        wish = (want.get("button") or "").strip()
        if not wish:
            return "What should I press?"
        there = await self._look()
        things, app, guessed = there["things"], there["app"], False
        exact = [n for n, t in enumerate(things) if t["n"] == wish][:1]
        found = exact or fitting(clicking.understood(wish), things, there["size"])
        if not found and (one := await picked(wish, things, there["size"])) is not None:
            found, guessed = [one], True
        self.hide = True  # names from the user's screen
        if not found:
            near = list(dict.fromkeys(t["n"][:30] for t in things if t.get("use") and t["n"] and len(t["n"]) < 30 and not FRAME.fullmatch(t["n"])))[:3]
            return f"I see nothing like {wish} in {app}." + (f" There is {', '.join(near[:-1])} and {near[-1]}, for example." if len(near) > 2 else "")
        if len(found) > 1:
            names = list(dict.fromkeys(things[n]["n"] for n in found[:4]))
            if len(names) > 1:
                self.question = want | {"ability": "Windowing", "among": names}
                return f"There are several: {', '.join(x[:40] for x in names)}. Which one?"
        thing = things[found[0]]
        name = thing["n"][:60] or wish
        serious = SERIOUS.search(name) and thing["k"] not in ("box", "check", "text") and len(name.split()) < 6
        if (serious or guessed and name.lower() not in wish.lower()) and not want.get("yes"):
            self.question = want | {"ability": "Windowing", "button": thing["n"] or wish}
            return f"Shall I press {name} in {app}?" if serious else f"Do you mean {name} in {app}?"
        done = await self._touch("press", id=found[0], how="long" if want.get("how") == "right" else "")
        if done.get("gone"):
            return f"{name} is gone from the screen. Say it again, please."
        if done.get("typing"):
            return f"The cursor is in {name}." if thing["n"] else "The cursor is in the text field."
        if "on" in done:
            return f"{name} is {'on' if done['on'] else 'off'} now."
        if not done.get("done"):
            return f"I couldn't press {name}."
        return f"Pressed {name}." + (f" {done['app']} is open now." if done.get("app") and done["app"] != app else "")

    async def _write(self, want: dict) -> str:
        text = (want.get("text") or "").strip()
        if not text:
            return "What should I type?"
        order = {}
        if want.get("button"):
            there = await self._look()
            if box := fitting(clicking.understood(f"{want['button']} box"), there["things"], there["size"]):
                order = {"id": box[0]}
        done = await self._touch("type", text=text, more=bool(want.get("more")), **order)
        if done.get("none"):
            return "I see no text field on your phone. Tap into one, then say it again."
        if done.get("password"):
            return "I don't type into password fields."
        if not done.get("done"):
            return "That field doesn't let me type."
        self._wrote = {"before": done.get("before", "")}
        return "Typed it. I haven't sent anything."

    async def _windowing(self, want: dict, turns: Turns) -> str:
        do = want["do"]
        if do == "desktop":
            await self.ask("home", wait=8)
            return "Here is your home screen."
        if do in ("click", "press_button"):
            return await self._press(want)
        if do == "type":
            return await self._write(want)
        if do in ("erase", "undo"):
            done = await self._touch("type", text=(self._wrote or {}).get("before", ""))
            return "It's gone again." if done.get("done") else "There is nothing I could take back."
        if do == "send":
            return await self._press(want | {"do": "click", "button": "Send"})
        if do in ("enter", "find"):
            return "Done." if (await self._touch("enter")).get("done") else "That field has no such key."
        if do in ("back", "escape", "close_tab"):
            await self._touch("back")
            return "Back."
        if do in ("page_down", "page_up", "bottom", "top"):
            for _ in range(12 if do in ("top", "bottom") else min(max(int(want.get("times") or 1), 1), 10)):
                if not (await self._touch("scroll", way="down" if do in ("page_down", "bottom") else "up")).get("done"):
                    break
            return {"top": "At the top.", "bottom": "At the end."}.get(do, "Okay.")
        if do in ("next_tab", "previous_tab"):
            await self._touch("scroll", way="right" if do == "next_tab" else "left")
            return "Okay."
        if do in ("minimize", "windows_back"):
            await (self.ask("home", wait=8) if do == "minimize" else self._touch("recents"))
            return "Okay."
        return "I can't do that on a phone."

    async def _screen_shown(self, question: str) -> str:
        """An answer about what the phone shows. Only the model at home reads it."""
        there = await self._look()
        self.hide = True
        text = page_text(there["things"])
        try:
            say = await ask_local([{"role": "system", "content": ABOUT_SCREEN}, {"role": "user", "content": f"The app: {there['app']}\nWhat it shows:\n{text}\n\nThe user asks: {question or 'What is on my screen?'}"}], 20, 160, None)
        except Exception as e:
            logger.warning(f"Nobody at home could read the phone's screen: {e!r}")
            say = ""
        return " ".join(say.split()) or f"You have {there['app']} open. It starts with: {' '.join(text.split()[:30])}."

    async def _aloud(self) -> str:
        """The page in front of them, read out."""
        there = await self._look()
        self.hide = True
        long = [t["n"].strip() for t in there["things"] if len(t["n"].split()) > 5 and t["k"] in ("text", "item", "button")]
        text = " ".join(dict.fromkeys(long)) or page_text(there["things"]).replace("\n", ". ")
        words = text.split()
        return " ".join(words[:220]) + (" And so on. Say scroll down and read on, and I go on from there." if len(words) > 220 else "")
