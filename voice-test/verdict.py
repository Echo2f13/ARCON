"""Yes, no, or something else? One judge for every question ARCON asks.

"Yes, close them" is a yes, "Okay, what's the time?" is not, "Yeah sure, why not" is no no,
and "No, open Firefox instead" is a no with something left to do.
"""

import re

FILL = re.compile(r"(?:\W|\b(?:uh+|um+|er+|oh|ah|well|so|hmm+|hm|arcon|hey|actually|i said|i mean|just|like)\b)+", re.I)
NOS = re.compile(
    r"(?:no way|no,? thank you|no,? thanks|no|nope|nah|(?:neither|none)(?: of (?:them|those|these|the two))?|not (?:really|now|yet|today|at all|this time|right now)|(?:absolutely|definitely|certainly|of course|probably|maybe|better|rather) not"
    r"|i(?:'d| would) rather not|i don't think so|i don't want (?:that|to|it)|never ?mind|forget (?:it|that|about it)|(?:please )?(?:don't|do not)(?: do (?:it|that|so)| bother)?|hold on|wait|changed my mind"
    r"|(?:cancel|stop|skip|drop)(?: (?:it|that|this))?(?=\W*$|[,.;!])|(?:leave|keep) (?:it|them|that|those|everything)(?: (?:open|alone|on|running|there|as (?:it|they) (?:is|are)))?)\b",
    re.I,
)
YESES = re.compile(
    r"(?:yes|yeah|yep|yup|yea|ya|sure thing|sure|okay|ok|alright|all right|that's fine|that is fine|fine|please do(?: (?:it|that|so))?|please|do (?:it|that|so)|go ahead|go for it|go on"
    r"|confirm(?:ed)?|definitely|of course|that's right|that is right|right|correct|absolutely|exactly|certainly|i (?:guess|think|suppose) so|why not|sounds (?:good|great|fine)|m+-? ?hm+|uh-? ?huh"
    r"|perfect|be my guest|you (?:can|may)|i do|i'm sure|i am sure|thanks|thank you|now)\b",
    re.I,
)
AGAIN = re.compile(r"\W*(?:what|huh|sorry|pardon(?: me)?|excuse me|come again|say (?:that|it) again|(?:can|could) you (?:repeat|say) (?:that|it)(?: again)?|repeat (?:that|it)|what did you (?:just )?(?:say|ask)|what was (?:that|the question)|i didn't (?:hear|get|catch) (?:that|you|it))(?: please)?\W*", re.I)
SMALL = set("it them they that this those these all both everything the a an my your now please go ahead do so again for me right away just then too to and thanks arcon i you mean meant one ones is are".split())
ACTIONS = set("close end stop shut restart reboot delete remove clear empty open start run cancel quit exit kill send add put save record turn switch lock sleep share play move change replace rename use take do keep make".split())
JOIN = re.compile(r"\W*(?:and then|and also|and|then|also|after that)\b\W*", re.I)
ASKS = re.compile(
    r"\W*(?:(?:can|could|would) you |please |just |rather |instead )*(?:open|close|play|pause|stop|start|show|tell|search|find|look|read|remind|set|turn|put|add|take|run|make|mute|skip|go to|google|what|who|when|where|why|how|which|is|are|do|does|did|give|write|note|check|lock|restart|record|research|call|use)\b",
    re.I,
)


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))


def like(word: str, others: set[str]) -> bool:
    return word in others or len(word) > 2 and any(len(o) > 2 and (o.startswith(word) or word.startswith(o)) for o in others)


ONLY_THANKS = re.compile(r"\W*(?:(?:thanks|thank you|thank you (?:so|very) much|thanks a lot|arcon|sir)\W*)+", re.I)


def verdict(text: str, question: str = "", request: str = "") -> tuple[str, str]:
    """("yes" | "no" | "again" | "", what else they asked for). "" is neither: they talk about something else.

    question: what ARCON asked. request: what they had asked for; saying that once more is not a yes.
    """
    text = text.replace("\u2019", "'").strip()
    if AGAIN.fullmatch(text):
        return "again", ""
    if ONLY_THANKS.fullmatch(text):
        return "", ""  # Whisper writes "Thank you." for a hum or a sigh, and that must never delete anything
    asked, left, kind, sure = set(tokens(question)), text, "", False
    while left:
        left = left[m.end() :] if (m := FILL.match(left)) else left
        if m := NOS.match(left):
            kind = "no"
        elif m := YESES.match(left):
            strong = m[0].lower().strip(" ,.!") not in ("right", "now", "please", "thanks", "thank you", "fine", "okay", "ok", "right now", "alright", "good", "cool")
            if kind != "no" or strong:  # "no, not now please" stays a no
                kind, sure = "yes", sure or strong
        else:
            break
        left = left[m.end() :]
    rest = tokens(left)
    if kind and AGAIN.fullmatch(left):
        return "again", ""  # "Wait, what?"
    if not rest:
        return kind, ""
    known = all(word in SMALL or like(word, asked) for word in rest)
    if not kind:
        if known and rest != tokens(request) and (any(w in ACTIONS and like(w, asked) for w in rest) or re.search(r"\bmean\b", question) and any(w not in SMALL for w in rest)):
            return "yes", ""  # "Close them."
        if "?" not in text and len(rest) < 7 and re.search(r"\b(no|nope|nah|not|never ?mind)\b", text, re.I) and not re.search(r"\b(but|only|except|and)\b", text, re.I):
            return "no", ""
        return "", ""
    more = re.sub(r"\W*\binstead\b\W*$", "", left[m.end() :] if (m := JOIN.match(left)) else left).strip(" ,.;")
    if kind == "no" and len(rest) > 2 and re.search(r"\b(keep|only|just|but|except|others?|rather|leave|instead)\b", more, re.I) and any(w in ACTIONS for w in rest):
        return "", ""  # "No, keep the song, delete just the others" is a new wish
    if kind == "no":
        if ASKS.match(more) and not known:
            return "no", more[:1].upper() + more[1:]
        return ("no", "") if len(rest) < 8 else ("", "")
    if re.search(r"\b(but|not|don't|only|except|instead|first|second|unless|if|later|wait)\b", left, re.I):
        return "", ""  # "Yes, but not the first one" needs thinking
    if known:
        return "yes", ""
    if JOIN.match(left) and sure and ASKS.match(more):
        return "yes", more[:1].upper() + more[1:]
    return "", ""


QUESTION = re.compile(r"\W*(?:what|what's|who|who's|when|where|where's|why|how|which|is|are|do|does|did|can you|could you|will|tell me|play|open|close|show me|search|turn|stop the|pause)\b", re.I)


def content(text: str) -> str:
    """What an answer to "What should I note?" or "Which song?" is: "no", "again", "other" for a new request, or "" for the thing itself."""
    if AGAIN.fullmatch(text):
        return "again"
    if verdict(text)[0] == "no" or re.fullmatch(r"\W*(?:nothing|none|no one|i don't know|i forgot|doesn't matter)(?: (?:really|yet))?\W*", text.replace("\u2019", "'"), re.I):
        return "no"
    return "other" if QUESTION.match(text) else ""


def last_question(turns: list[tuple[str, str]]) -> str:
    return turns[-2][1] if len(turns) > 1 and turns[-2][0] == "assistant" else ""


def last_request(turns: list[tuple[str, str]]) -> str:
    return next((text for role, text in reversed(turns[:-1]) if role == "user"), "")


def once_more(turns: list[tuple[str, str]]) -> str:
    """Our question again, without what came before it if that makes sense alone."""
    return last_question(turns) or "Shall I?"
