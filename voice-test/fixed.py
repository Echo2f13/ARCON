"""Plain commands that mean the same thing every time: read here in a millisecond, not in the cloud in a second and a half.

Only a whole message that fits exactly counts. One word more, two wishes at once, or a word that points back, and the cloud reads
it as before. There is no guessing here and no "how sure am I": the small model of ARCON's own was wrong in 3 of its first 8 real
answers (trial.py), so it still only listens along.
"""

import re
from datetime import datetime, timedelta

import apps
from skills import bare

LIST = r"(?P<list>shopping|grocery|to-?do|todo|packing|reading|watch|movie|wish)"
ITEM = r"(?P<item>(?!(?:it|this|that|them|everything|something|these|those|what|the (?:first|last|other|same)|all)\b)[\w'% -]{2,40}?)"
H = r"(?P<h>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)(?:[:. ](?P<m>[0-5]\d))?"
NUMBER = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}

# (the whole message, the tool, what it has to do). Named groups become part of it.
BOTH = (
    (r"(?:start|begin|run)(?: the| a| my)? stop ?watch", "handy", {"do": "stopwatch_start"}),
    (r"(?:stop|end)(?: the| my)? stop ?watch", "handy", {"do": "stopwatch_stop"}),
    (r"reset(?: the| my)? stop ?watch", "handy", {"do": "stopwatch_reset"}),
    (r"(?:flip|toss) a coin|heads or tails", "handy", {"do": "coin"}),
    (r"(?:roll|throw) (?:a|the) (?:dice|die)", "handy", {"do": "dice"}),
    (r"(?:what|which) (?:song|track)(?:'s| is) (?:this|playing)(?: right now| now)?|what(?:'s| is) (?:this song|playing)(?: right now| now)?", "music", {"do": "what"}),
    (r"(?:what|which) reminders (?:do i have|are there|are set)|(?:show|read|list|tell)(?: me)? (?:all )?my reminders|what are my reminders", "remind", {"do": "list"}),
    (rf"(?:what(?:'s| is)|read(?: me)?) (?:on )?(?:my|the) {LIST} list", "lists", {"do": "read"}),
    (rf"(?:clear|empty) (?:my|the) {LIST} list", "lists", {"do": "clear"}),
    (rf"(?:add|put) {ITEM} (?:to|on|onto) (?:my|the) {LIST} list", "lists", {"do": "add"}),
    (rf"(?:take|remove|delete) (?:the )?{ITEM} (?:off|from) (?:my|the) {LIST} list", "lists", {"do": "remove"}),
    (r"undo the (?:latest|last) change (?:to|on|in) (?:my|the) (?P<list>shopping|to-?do|todo) list", "lists", {"do": "undo"}),
    (r"(?:do i have|are there|have i got) (?:any )?(?:new )?notifications|(?:read|check|what are)(?: me)? my notifications", "notifications", {"do": "read"}),
    (rf"wake me(?: up)? at {H}(?: ?(?P<half>[ap])\.?m\.?)?(?P<day> tomorrow| tomorrow morning)", "remind", {"do": "add", "kind": "alarm"}),
    (r"(?:make|let) my phone ring|ring my phone|(?:find|where(?:'s| is)) my phone|i can'?t find my phone", "phone", {"do": "find"}),
)
ON_PC = (
    (r"(?:open|launch|start) (?P<app>[\w.+' -]{2,30})", "apps", {"do": "open"}),
    (r"(?:close|quit|exit) (?P<app>[\w.+' -]{2,30})", "apps", {"do": "close"}),
    (r"scroll down|page down", "window", {"do": "page_down"}),
    (r"scroll up|page up", "window", {"do": "page_up"}),
    (r"scroll (?:all the way )?to the (?P<end>top|bottom)", "window", {}),
    (r"close (?:this|the|that) tab", "window", {"do": "close_tab"}),
    (r"(?:open )?(?:a )?new tab", "window", {"do": "new_tab"}),
    (r"(?:reopen|bring back) (?:the|that|my)(?: last| closed)* tab", "window", {"do": "reopen_tab"}),
    (r"(?:go to (?:the )?)?next tab", "window", {"do": "next_tab"}),
    (r"(?:go to (?:the )?)?(?:previous|last) tab", "window", {"do": "previous_tab"}),
    (r"(?:refresh|reload)(?: (?:the|this) (?:page|tab))?", "window", {"do": "refresh"}),
    (r"zoom in", "window", {"do": "zoom_in"}),
    (r"zoom out", "window", {"do": "zoom_out"}),
    (r"maximi[sz]e(?: (?:this|the|this window|the window|it))?", "window", {"do": "maximize"}),
    (r"minimi[sz]e(?: (?:this|the|this window|the window|it))?", "window", {"do": "minimize"}),
    (r"(?:turn|switch) on (?:the )?dark mode|(?:go|switch to) dark mode", "settings", {"do": "dark"}),
    (r"(?:turn|switch) on (?:the )?light mode|(?:turn|switch) off (?:the )?dark mode|(?:go|switch to) light mode", "settings", {"do": "light"}),
    (r"how (?:warm|hot) is my (?:pc|computer|laptop)(?: getting)?", "pc", {"do": "heat"}),
)
ON_PHONE = (
    (r"take a selfie", "phone", {"do": "selfie"}),
    (r"go back|back", "phone", {"do": "back"}),
    (r"(?:go )?(?:to (?:the )?)?home(?: screen)?", "phone", {"do": "home"}),
)
# "Open my notes" or "open settings" can mean several things, and "open it" needs the talk before.
NOT_AN_APP = re.compile(r"\b(?:it|this|that|them|these|those|my|the|a|an|and|all|everything|notes?|lists?|calendar|settings?|reminders?|messages?|files?|folders?|camera|mail|e-?mails?|report|window|windows|tab|tabs|link|page|app|apps|phone|on|in|with|recording|timer|stopwatch|music|video|last|new)\b", re.I)


def _compiled(table):
    return [(re.compile(pattern, re.I), tool, want) for pattern, tool, want in table]


BOTH, ON_PC, ON_PHONE = _compiled(BOTH), _compiled(ON_PC), _compiled(ON_PHONE)


def read(heard: str, device: str = "pc", now: datetime | None = None) -> tuple[str, dict] | None:
    """(the tool, what it has to do), or None: somebody who understands has to read it."""
    said = " ".join(bare(heard.replace("’", "'")).split()).strip(" .!?,")
    if not said or len(said.split()) > 10:
        return None
    for pattern, tool, want in [*BOTH, *(ON_PHONE if device == "phone" else ON_PC)]:
        if (match := pattern.fullmatch(said)) and (step := _filled(tool, dict(want), match, now or datetime.now())):
            return step
    return None


def _filled(tool: str, want: dict, match: re.Match, now: datetime) -> tuple[str, dict] | None:
    found = {k: v for k, v in match.groupdict().items() if v}
    if "app" in found:
        name = found["app"].strip()
        if NOT_AN_APP.search(name) or not (app := apps.exact(name)):
            return None
        want["names"] = [app.name]
    if "item" in found:
        if re.search(r"\b(?:and|or|but|except|then|with)\b", found["item"], re.I):
            return None
        want["items"] = [found["item"].strip()]
    if "list" in found:
        want["list"] = {"todo": "to-do", "grocery": "shopping"}.get(found["list"].lower(), found["list"].lower())
    if "end" in found:
        want["do"] = found["end"].lower()
    if "h" in found:
        hour, half = int(NUMBER.get(found["h"].lower(), found["h"]) if not found["h"].isdigit() else found["h"]), found.get("half", "").lower()
        if hour > 23 or half and not 1 <= hour <= 12 or now.hour < 5:  # after midnight "tomorrow" often means today
            return None
        if half:
            hour = hour % 12 + 12 * (half == "p")
        want |= {"time": f"{hour:02}:{int(found.get('m', 0)):02}", "date": (now.date() + timedelta(days=1)).isoformat(), "what": "wake up"}
    return tool, want
