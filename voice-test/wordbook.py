"""The words ARCON learns from the user: names it kept hearing wrong.

"Learn the word Xylem." "When I say haki, you hear hockey." "I said Nubes, not new bees." Two lists, like in good dictation programs:
words speech recognition should expect, and words that are always put right. Something is only always put right after a yes,
because "hockey" can also be hockey. The companies the user is in talks with are expected too, as long as it lasts.
"""

import json
import re
import time
from functools import lru_cache

from loguru import logger

import pagefile
import vault
from skills import Skill, Turns, bare, shape

STATE = vault.STATE / "words.json"
MOST = 12  # expected words; many more, and speech recognition hears them where they are not
SPELLED = re.compile(r"(?:(?:it(?:'s| is)|that(?:'s| is)) )?(?:spelled|spelt|written)(?: (?:like )?(?:this|that))?\W+(?P<letters>(?:[a-z]\b[\s.,-]*){3,})", re.I)
SAID = re.compile(r"\W*(?:(?:no|sorry|arcon|hey|okay|wait)\W+)*i (?:said|meant|mean)\W+(?P<right>.{2,30}?)(?:,| and| but)? not (?P<wrong>.{2,30}?)[.!?]*", re.I)


EVERYDAY = re.compile(r"\b(?:i|you|he|she|it|we|they|me|my|your|that|this|the|a|an|to|on|off|up|down|in|at|for|and|or|not|now|play|pause|stop|open|close|yes|no|today|tomorrow|(?:mon|tues|wednes|thurs|fri|satur|sun)day|one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)


class Book:
    def __init__(self):
        self.read()

    def read(self):
        try:
            kept = json.loads(STATE.read_text("utf-8"))
        except (OSError, ValueError):
            kept = {}
        self.words: list[str] = kept.get("words", [])
        self.swaps: dict[str, str] = kept.get("swaps", {})
        self._made = None

    def save(self):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        pagefile.write(STATE, json.dumps({"words": self.words, "swaps": self.swaps}, ensure_ascii=False))
        self._made = None

    def learn(self, word: str):
        self.words = [word, *(w for w in self.words if w.lower() != word.lower())][:200]
        self.save()

    def swap(self, wrong: str, right: str):
        self.swaps[wrong.lower()] = right
        self.learn(right)

    def forget(self, word: str) -> bool:
        kept = len(self.words) + len(self.swaps)
        self.words = [w for w in self.words if w.lower() != word.lower()]
        self.swaps = {a: b for a, b in self.swaps.items() if word.lower() not in (a, b.lower())}
        self.save()
        return len(self.words) + len(self.swaps) < kept

    def fix(self, text: str) -> str:
        if not self.swaps:
            return text
        if not self._made:
            self._made = re.compile(r"\b(" + "|".join(re.escape(w) for w in sorted(self.swaps, key=len, reverse=True)) + r")\b(?!')", re.I)
        return self._made.sub(lambda m: self.swaps[m[1].lower()], text)


book = Book()
pagefile.card("Wordbook", ("learn", "swap", "forget"), "learns names and words it should listen for", undo=False)


@lru_cache(1)
def _companies(_ten_minutes: int) -> list[str]:
    """Those that answered, or whose test or interview is still to come."""
    import applications

    try:
        soon = [r.company for _, _, r in applications.ahead()]
        going = [r.company for r in applications.records() if r.stage not in ("applied", "rejected", "no")]
        return [c.split(" (")[0] for c in dict.fromkeys([*soon, *going])][:5]
    except Exception as e:
        logger.warning(f"No companies for the word list: {e!r}")
        return []


def expected() -> list[str]:
    """What speech recognition should be ready for, besides the names of apps and projects."""
    return list(dict.fromkeys([*book.words[:MOST], *_companies(int(time.monotonic() // 600))]))


def tidy(word: str) -> str:
    return re.sub(r"^(?:the (?:word|name) |a |the )", "", word.strip(" .,!?\"'“”"), flags=re.I).strip(" \"'“”")


def overheard(text: str):
    """ "No, I said haki, not hockey": the word is expected from now on. The request itself goes on as usual."""
    if not (m := SAID.fullmatch(text)):
        return
    right, wrong = tidy(m["right"]), tidy(m["wrong"])
    if EVERYDAY.search(right):
        return
    if not right or right.lower() == wrong.lower() or len(right.split()) > 3 or right[:1].isdigit():
        return
    try:
        import sounds

        if sounds.alike(right, wrong) < 0.5:
            return  # "I said Tuesday, not the weekend" is no mishearing
    except Exception as e:
        logger.warning(f"The sound could not be compared: {e!r}")
        return
    if right.lower() not in (w.lower() for w in book.words):
        book.learn(right)
        logger.info("A word was learned from a correction")


LEARN = re.compile(r"(?:(?:please|arcon|hey|can you|could you)\W+)*(?:learn|remember|add|save) (?:the |this |a )?(?:(?:new )?(?:word|name) )(?!of |for |that |this |on |in )(?P<word>.{2,40}?)(?: (?:to|in|into) (?:your|the|my) (?:words?|dictionary|vocabulary|word list))?", re.I)
ADD = re.compile(r"(?:(?:please|arcon)\W+)*(?:add|put) (?P<word>.{2,40}?) (?:to|in|into) (?:your|the|my) (?:dictionary|vocabulary|word ?(?:list|book))", re.I)
HEARS = re.compile(
    r"(?:when(?:ever)? i say (?P<r1>.{2,30}?),? you (?:always |keep |often )?(?:hear(?:ing)?|write|writing|understand(?:ing)?|think(?: i said)?) (?P<w1>.{2,30}?)"
    r"|you (?:always |keep |often )(?:hear(?:ing)?|writ(?:e|ing)|understand(?:ing)?) (?P<w2>.{2,30}?) (?:when i say|instead of|for) (?P<r2>.{2,30}?))", re.I)
ALWAYS = re.compile(r"(?:when(?:ever)?|if) you hear (?P<w>.{2,30}?),? (?:i (?:always )?mean|write|it(?:'s| is)|understand|that(?:'s| means)) (?P<r>.{2,30}?)(?: instead)?", re.I)
FORGET = re.compile(r"(?:forget|remove|delete|unlearn) (?:the )?(?:word|name) (?P<word>.{2,40}?)(?: (?:from|in) (?:your|the|my) (?:words?|dictionary|vocabulary|word list))?", re.I)
LIST = re.compile(r"(?:what|which) (?:words|names) (?:have you learn(?:ed|t)|did you learn|do you know from me|are in your (?:dictionary|vocabulary|word list))(?: (?:from me|so far))?|(?:show|read|tell)(?: me)? your (?:dictionary|vocabulary|word list)", re.I)


class Wordbook(Skill):
    SHAPE = shape(do=("learn", "swap", "forget", "list", "none"), word=str, heard=str)

    def plain(self, text: str) -> dict | None:
        said = bare(text).replace("’", "'")
        if LIST.fullmatch(said):
            return {"do": "list", "word": "", "heard": ""}
        if m := FORGET.fullmatch(said):
            return {"do": "forget", "word": m["word"], "heard": ""}
        if m := HEARS.fullmatch(said):
            return {"do": "swap", "word": m["r1"] or m["r2"], "heard": m["w1"] or m["w2"]}
        if m := ALWAYS.fullmatch(said):
            return {"do": "swap", "word": m["r"], "heard": m["w"], "yes": True}
        if (m := LEARN.fullmatch(said) or ADD.fullmatch(said)) and not re.search(r"\bfor\b|\bshopping\b", m["word"], re.I):
            return {"do": "learn", "word": m["word"], "heard": ""}
        return None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do, heard = want["do"], turns[-1][1]
        if do == "list":
            if not book.words and not book.swaps:
                return "I haven't learned any words from you yet. Say \"learn the word\", and then the word; you can spell it too.", ""
            text = f"I listen for {', '.join(book.words[:10])}." if book.words else ""
            fixed = [f"{b} when I hear {a}" for a, b in list(book.swaps.items())[:6]]
            return f"{text}{' And I write ' + ', '.join(fixed) + '.' if fixed else ''}".strip(), ""
        word = tidy(want["word"])
        if m := SPELLED.search(heard):  # "learn the word haki, spelled H A K I"
            letters = "".join(re.findall(r"[a-z]", m["letters"], re.I))
            word = letters[:1].upper() + letters[1:].lower()
        else:
            word = tidy(SPELLED.sub("", word))
        if not word:
            return "Which word?", ""
        if do == "forget":
            return (f"Forgotten: {word}." if book.forget(word) else f"I hadn't learned {word}."), ""
        if do == "swap":
            wrong = tidy(want["heard"])
            if not wrong or wrong.lower() == word.lower():
                do = "learn"  # it was heard the same, so there is nothing to put right
            elif not want.get("yes"):
                self.question = {**want, "word": word, "heard": wrong, "yes": True}
                return f"Shall I always write {word} when I hear {wrong}? Then you can't say {wrong} to me any more.", ""
            else:
                book.swap(wrong, word)
                return f"Learned. {wrong[:1].upper()}{wrong[1:]} is {word} from now on.", ""
        book.learn(word)
        return f"Learned: {word}. I'll listen for it from now on.", ""
