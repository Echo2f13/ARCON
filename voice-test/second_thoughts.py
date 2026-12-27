"""People do not talk in clean sentences: "Turn off the, um, Wi-Fi... actually no, leave it."

Before any feature reads a message, this takes out the "um", keeps only the corrected part of "Open Chrome. No wait, open
Spotify", and notices when the whole request was taken back.
"""

import re
from collections.abc import Callable

from skills import CONDITION, REQUEST, bare

UM = re.compile(r"(?P<comma>,?)\s*\b(?:(?:u+h+m*(?! ?-?huh)|u+m+|erm+|h+m+)\b[,.\u2026]*|(?:er+|ah+)\b[,.\u2026]+)\s*", re.I)
LIKE = re.compile(r",\s*(?:but |and )?(?:like|you know|sort of|kind of|let me think|let's see)\s*,\s*", re.I)
TAG = re.compile(r"(?<=\w)[,.]\s*(?:okay|ok|alright|all right|yeah|will you|would you|can you|could you|if you can|if possible)\s*[?.!]*$", re.I)
SOFT = re.compile(r"(?<=\w),?\s*(?:but )?(?:like,? )?(?:roughly|more or less|or so|or something(?: like that)?|or whatever|real(?:ly)? (?:quick|fast)|(?:just )?for (?:a|one) (?:sec|second|moment|bit))\s*[?.!]*$", re.I)
# "Research cheap laptops, no, cheap phones": the verb is said only once.
SWAP = re.compile(r"(?P<verb>(?:please |can you |could you )?(?:cancel|delete|research|look into|google|look up|search (?:the web |google |youtube )?for|do (?:some )?research (?:on|about)|find out about)) (?P<old>[^,.;]+?)[,.;]+\s*(?:no|nope|wait|sorry|actually|i mean|i meant)(?:[\s,.]+(?:no|wait|sorry|actually|i mean|i meant))*[\s,.]+(?P<new>[^,.;!?]+)[.!?]*", re.I)
TWICE = re.compile(r"\W*(stop|skip|next|pause|play|mute|unmute|louder|quieter|wait|resume|read)(?:\W+\1)+\W*", re.I)

HMM = r"(?:no|nope|wait|actually|sorry|oh|hold on|on second thought|you know what|please)"
BACK = r"(?:never ?mind(?: (?:about )?(?:that|it))?|forget (?:about )?(?:it|that)|leave (?:it|that)(?: (?:alone|be|as it is|like that))?|(?:don't|do not)(?: do (?:it|that))?|no|wait|scratch that|cancel (?:that|it)|not now)"
TAKEN_BACK = re.compile(rf"(?P<first>.+?)(?:\s*[,.;!?\u2026-]+\s*|\s+(?=(?:no,? wait|wait,? no|actually,? no)\b))(?:{HMM}[\s,.!]+)*(?:{BACK}|(?:no|actually|wait)[\s,.!]+(?:leave (?:it|that) (?:on|off|open)|(?:stop|cancel|skip|drop) (?:it|that)))[\s.!]*", re.I)
CHANGE = r"(?:no|nope|wait|actually|sorry|i mean|i meant|hold on|scratch that|oh|make that|never ?mind|rather|on second thought)"
CHANGED = re.compile(rf"(?P<first>.+?)\s*(?P<end>[,.;!?\u2026-]+)\s*(?:{CHANGE}[\s,.!]+)+(?P<new>.+)", re.I)
ASKING = re.compile(r"(?:what|who|whose|when|where|why|how|which|is|are|am|do|does|did|has|have|was|were|if|i|he|she|they|we|you)\b", re.I)

MORE = re.compile(r"(?:end|shut|restart|record|queue|enable|disable|dim|lower|raise|kill|move|copy|cancel|research|google|tick|list|create|build|test)\b", re.I)


def cleaned(text: str) -> str:
    """The message without what people say while they think."""
    pause = ", " if CONDITION.match(bare(text)) else " "  # "When it is done, um, open it"
    new = SOFT.sub("", TAG.sub("", LIKE.sub(" ", UM.sub(lambda m: pause if m["comma"] else " ", text)).strip()))
    if match := TWICE.fullmatch(new):
        new = f"{match[1].capitalize()}."
    new = re.sub(r"\s+,", ",", re.sub(r"\s{2,}", " ", new)).strip(" ,")
    return f"{new[0].upper()}{new[1:]}" if re.search(r"\w", new) else text


ONLY_BACK = re.compile(rf"\W*(?:{HMM}[\s,.!]+)*(?:scratch (?:that|it)|never ?mind(?: (?:about )?(?:that|it))?|forget (?:about )?(?:it|that)|(?:cancel|undo) (?:that|it))[\s.!]*", re.I)


def meant(text: str, knows: Callable[[str], bool]) -> tuple[str, bool]:
    """(what the user wants after all, whether they took it back). `knows`: it is a request known by heart."""
    said = text.replace("\u2019", "'").strip()
    if ONLY_BACK.fullmatch(said) and not knows(text):
        return text, True
    if match := TAKEN_BACK.fullmatch(said):
        first = bare(match["first"])
        if not ASKING.match(first) and (REQUEST.match(first) or MORE.match(first) or knows(first)):
            return text, True
    if (match := SWAP.fullmatch(said)) and not REQUEST.match(match["new"]) and not MORE.match(match["new"]) and len(match["new"].split()) < 9:
        return f"{match['verb']} {match['new']}.", False
    if match := CHANGED.fullmatch(said):
        new, first = match["new"].strip(), match["first"]
        whole = re.search(r"[.!?\u2026]", match["end"]) or knows(first)
        if knows(new) or whole and REQUEST.match(bare(new)) and not ASKING.match(first):
            return meant(f"{new[0].upper()}{new[1:]}", knows)
    return text, False
