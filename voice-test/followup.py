"""Follow-ups: "put it at 50 percent", "open it", "I said Riot", which only make sense with what came before.

The features read one message at a time, so the local model first rewrites such a message as a complete
command (DECIDE in lookup.py). It gets only what the user and ARCON said, never web pages or text from the
screen, and what it writes has to come from the conversation. So a page cannot make ARCON do something.
"""

import difflib
import re

# Points at something said before.
POINTS = re.compile(
    r"\b(it|its|them|they|these|those|(?<!wrong )here|there|again|both|the (?:same|other|first|second|last)(?: one)?)\b|\bthat\W*$|\b(?:this|that) (?:one|project|app|file|folder|song|list|page)\b",
    re.I,
)
# Asks what ARCON did, not to do it: "Did you open Riot?"
ASKS_BACK = re.compile(
    r"\W*((so|and|but|wait|no|oh|okay|ok|hey|well|arcon|i'?m asking(?: you)?|i asked(?: you)?|tell me|if|what|why|when|where|how)\b\W*)*"
    r"(did|didn't|have|haven't|had|were|are|aren't) you\b(?! able)",
    re.I,
)
# What would annoy if it was only guessed: the user has to have said it, in one word or another.
CAREFUL = {
    "lock": r"lock",
    "close": r"clos|quit|exit|shut|kill|end\b",
    "stop": r"stop|end\b|cancel|quit|kill|enough",
    "clear": r"clear|empty|wipe|delete|remove",
    "remove": r"remov|delet|take|off\b|cross|drop",
    "restart": r"restart|reboot|again",
    "off": r"off\b|disable|out\b",
}
# Turning off, restarting or putting to sleep the PC itself: only if the user has just talked about the PC.
MACHINE = r"\b(pc|computer|laptop|machine|system|windows)\b"
POWER = re.compile(rf"(\b(off|down|restart|reboot|sleep)\b.*{MACHINE}|{MACHINE}.*\b(off|down|restart|reboot|sleep)\b|\b(shut ?down|reboot|hibernate|(log|sign) ?(out|off))\b)", re.I)
HOW_TO = re.compile(r"\bhow to\b|^\W*(so |and |but )?(how|why) (do|does|did|can|should|would|is|are)\b", re.I)
# "Don't stop the music" asks for nothing; "don't research that any more" does.
NOT_THAT = re.compile(r"(?:don't|do not|never|no need to|you (?:don't|do not) (?:have|need) to)\b(?!.*[,.;] ?(?:just |but |please |instead )*(?:open|play|set|add|put|show|tell|take|make|start|turn|use)\b)", re.I)
# "What's on the screen of my phone?", "My screen is broken."
ELSEWHERE = re.compile(r"\b(?:my|the|his|her) (?:phone|tv|television|tablet|ipad|watch|mobile|kindle)\b|^\W*my (?:\w+ )?(?:screen|monitor|display) (?:is|has|was|looks|keeps|got)\b", re.I)
NOT_THIS = re.compile(r"\b(?:could|can|would|will) you (?:maybe |please |just |kindly |perhaps )*not (?:to )?(?:open|close|quit|start|launch|kill|shut|exit|end)\b", re.I)
OWN_WORK = re.compile(r"\W*(?:i|we)(?:'m| am|'ve| have)? (?:have|need|got|had|must|should|supposed|going) (?:to )?(?:write|finish|do|hand in|submit|make|study|prepare|run)\b", re.I)
# Words a command may have without anybody having said them.
COMMON = set(
    """a about above active add after again all already an and any app application apps are as at back battery be brightness by
    can check clear clipboard close computer copy dev disk do does doing done down everything file files folder folders for free
    from full get go going have health how i in internet into is it its latest level list lists lock look me memory mute music my
    new next note notes now of off on open out page pause pc percent percentage play playing please previous program project projects
    put queue read remove report research restart resume run running say screen server set show skip song songs space spotify start status stop switch
    task tasks tell test tests text that the them then there these this to todo turn up usage use used using volume website what
    which whole window with write""".split()
)


def heard_right(text: str) -> str:
    """Speech recognition writes "add it to the queue too" as "to the Q2"."""
    return re.sub(r"(\b(?:add|put|throw|place)\b.* (?:in|into|to|on) (?:the|my) )q ?2(?=\W*$)", r"\1queue too", text, flags=re.I)


def words(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?|[a-z]+", text.lower().replace("\u2019", "'").replace("to-do", "todo"))


def points_back(turns: list[tuple[str, str]]) -> bool:
    """Whether the newest message may need the ones before it."""
    text = turns[-1][1]
    return len(turns) > 1 and len(text.split()) < 25 and bool(POINTS.search(text)) and not asks(text)


def asks(text: str) -> bool:
    """Whether it asks about what was done, or how something is done, so there is nothing to do."""
    text = text.replace("\u2019", "'")
    return bool(ASKS_BACK.match(text) or HOW_TO.search(text))


def believable(command: str, turns: list[tuple[str, str]]) -> bool:
    """Whether a rewritten command says what the user said, no more and no less."""
    newest = turns[-1][1]
    if asks(newest) or not command:
        return False
    if NOT_THIS.search(newest) and not re.search(r"\b(?:but|instead|just|and|then)\b|[.;!?].*\w", newest, re.I):
        return False  # "Could you maybe not close Spotify?"
    if OWN_WORK.match(newest) and re.match(r"(?:write|research|make|do|finish|run|start|open a report)\b", command, re.I):
        return False  # "I have to write a report for school" asks for nothing
    if ELSEWHERE.search(newest) and re.search(r"\b(?:look|check|read|see)\b.*\bscreen\b", command, re.I):
        return False
    if NOT_THAT.match(newest.strip()) and not re.match(r"(?:stop|cancel|pause|close|leave|remove|mute|end)\b", command, re.I):
        return False  # "Don't stop the music" is not "play music"
    # "What GPU do I have?" is not "how is my PC doing", and "make it 40" is not "set it to 50".
    exact = re.findall(r"\b[A-Z]{2,}\b|\d+(?:\.\d+)?", newest)
    if any(word.lower() not in command.lower() for word in exact if word not in ("ARCON", "OK")):
        return False
    asked_for = " ".join(text for role, text in turns[-5:] if role == "user").lower()
    if any(word in CAREFUL and not re.search(rf"\b(?:{CAREFUL[word]})", asked_for) for word in words(command)):
        return False
    lately = " ".join([text for role, text in turns if role == "user"][-2:])
    if POWER.search(command) and not re.search(MACHINE + r"|\b(shut ?down|reboot|hibernate|(log|sign) ?(out|off))\b", lately, re.I):
        return False
    said = set(words(" ".join(text for _, text in turns[-7:])))
    return all(
        word in COMMON or word in said or (len(word) > 3 and difflib.get_close_matches(word, said, 1, 0.75))
        for word in words(command)
        if len(word) > 1
    )
