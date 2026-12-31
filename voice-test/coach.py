"""The interview coach: practice interviews by voice.

"Let's practise for an interview", "quiz me on machine learning", "ask me HR questions". ARCON asks, listens as long as the user
talks, gives points from 1 to 5, says what was good and what would make it better, and goes on. What went badly comes again after
a day, three days, a week. Every answer gets a line on ARCON's own page "Interview practice" in the vault.

"What should I revise today?" also looks at the user's own mistake bank. That page is only read, and nothing of it goes to the cloud:
the questions and what belongs into a good answer are in questions.py.
"""

import json
import random
import re
import time
from datetime import date, datetime, timedelta

from loguru import logger

import lookup
import pagefile
import vault
from questions import AREAS, BANK
from skills import Skill, Turns, bare, shape

PAGE = vault.HOME / "Interview practice.md"
HEAD = "# Interview practice\n\nWhat you practised with ARCON. Points go from 1 to 5; what got 3 or less comes again soon.\n\n| Date | Area | Topic | Points | What would make it better | Again on |\n|---|---|---|---|---|---|\n"
AGAIN = {1: 1, 2: 1, 3: 3, 4: 10, 5: 30}  # days until a question comes again
ROLES = (
    (re.compile(r"\b(?:ai|a\.i\.|genai|gen ai|llm|prompt)\b", re.I), ("ai", "ml", "project", "coding", "hr")),
    (re.compile(r"\b(?:machine learning|ml|data scien\w+|data analyst)\b", re.I), ("ml", "ai", "project", "coding", "hr")),
    (re.compile(r"\b(?:software|developer|backend|front ?end|full ?stack|python|sde|engineer|coding|technical)\b", re.I), ("coding", "project", "coding", "ai", "hr")),
)
TOPICS = {
    "hr": r"\b(?:hr|human resources|behaviou?ral|personal|about (?:me|myself)|soft skills?)\b", "project": r"\bprojects?\b", "ai": r"\b(?:gen(?:erative)? ?ai|llms?|language models?|rag|agents?|transformers?|embeddings?|ai)\b",
    "ml": r"\b(?:machine learning|ml|deep learning|data science|statistics)\b", "coding": r"\b(?:coding|code|programming|python|algorithms?|data structures?|dsa|sql|computer science|technical)\b",
}  # fmt: skip

JUDGE = """\
You are a fair, experienced interviewer who coaches a fresher. You get a question, what belongs in a good answer, and what they said (written down from speech, so ignore spelling and odd words). Answer only with JSON:
{"points": 1-5, "good": "...", "better": "...", "sample": "..."}
points: 5 accurate, concrete, well structured; 4 good with a small gap; 3 mostly right but vague or a main point is missing; 2 a big gap or a mistake; 1 wrong or no real answer. Judge the content first, then how clear it was.
good: what was really good, at most 15 words; empty if nothing was.
better: the one thing that would help most, concrete, at most 30 words, and correct it if something was wrong. Only call something wrong if it surely is; when the wording is loose, take the meaning that makes sense. Speak to them as "you".
sample: how one could say the missing part in the interview, one or two spoken sentences.
Plain words that can be read aloud: no lists, no symbols, no formulas."""


def plain_words(text: str) -> str:
    return " ".join(re.sub(r"[*_`#|]+", " ", str(text)).split())


def lines() -> list[dict]:
    """What was practised, the oldest first."""
    found = []
    for line in vault.read(PAGE).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else []
        if len(cells) >= 6 and re.fullmatch(r"\d{4}-\d\d-\d\d", cells[0]) and cells[3].isdigit():
            found.append({"on": cells[0], "area": next((k for k, v in AREAS.items() if v == cells[1]), cells[1]), "topic": cells[2], "points": int(cells[3]), "better": cells[4], "again": cells[5]})
    return found


def write_down(area: str, topic: str, points: int, better: str):
    text = vault.read(PAGE) or HEAD
    again = date.today() + timedelta(days=AGAIN[points])
    pagefile.write(PAGE, f"{text.rstrip()}\n| {date.today()} | {AREAS[area]} | {topic} | {points} | {better.replace('|', '/')} | {again} |\n")


def choose(areas: list[str], number: int, topic: str = "") -> list[tuple]:
    """What is due again first, then what they never had, one area after the other."""
    newest = {line["topic"]: line for line in lines()}
    pool = [q for q in BANK if q[0] in areas]
    if topic and (fits := [q for q in BANK if all(w in f"{q[1]} {q[2]}".lower() for w in re.findall(r"\w{3,}", topic.lower()))]):
        pool = [*fits, *(q for q in pool if q not in fits)]
        return pool[:number]
    today = f"{date.today()}"
    due = sorted((q for q in pool if q[1] in newest and newest[q[1]]["again"] <= today), key=lambda q: newest[q[1]]["points"])
    new = [q for q in pool if q[1] not in newest]
    random.shuffle(new)
    rest = sorted((q for q in pool if q not in due and q not in new), key=lambda q: newest[q[1]]["again"])
    chosen, order = due[: (number + 1) // 2], list(dict.fromkeys(areas))
    left = [*new, *rest]
    while len(chosen) < number and left:
        for area in order:
            if (q := next((q for q in left if q[0] == area), None)) and len(chosen) < number:
                chosen.append(q)
                left.remove(q)
        if not any(q[0] in order for q in left):
            break
    return sorted(chosen, key=lambda q: list(AREAS).index(q[0]))  # an interview begins with the person


def mistakes_due() -> list[str]:
    """The topics of the user's own mistake bank that are to be looked at again by now."""
    if not vault.VAULT:
        return []
    due = []
    for file in vault.VAULT.glob("Interview Preparation/**/Mistake Bank.md"):
        for line in vault.read(file).splitlines():
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))] if line.startswith("|") else []
            if len(cells) >= 9 and cells[0].isdigit() and (when := next((c for c in cells[5:] if re.fullmatch(r"\d{4}-\d\d-\d\d", c)), "")) and when <= f"{date.today()}" and not re.search(r"\[x\]|yes", cells[-1], re.I):
                due.append(cells[3])
    return due


STOP = re.compile(r"(?:(?:okay|ok|please|arcon|let's|let us|can we|we can)\W+)*(?:(?:stop|end|finish|quit|cancel|close)\b(?: (?:the|this|our))?(?: (?:practice|mock))?(?: (?:interview|practice|quiz|session|questions?|here|now|it))?(?: now| here| please)?|that(?:'s| is) (?:enough|all)(?: for (?:today|now))?|enough(?: for (?:today|now))?|i(?:'m| am) done(?: for (?:today|now))?)", re.I)
SKIP = re.compile(r"(?:(?:okay|please|arcon|let's|can we|no idea)\W+)*(?:skip(?: (?:it|this|that|this one|this question|the question))?|next(?: (?:one|question))?|another (?:one|question)|pass)(?: please)?", re.I)
UNKNOWN = re.compile(r"(?:(?:um|uh|well|sorry|honestly|okay)\W+)*(?:i (?:really )?(?:don't|do not) know(?: (?:that|this|it|the answer))?(?: one)?|no idea|i have no idea|no clue|tell me(?: the answer)?|what(?:'s| is| would be) (?:the|a good) answer)", re.I)
REPEAT = re.compile(r"(?:(?:sorry|okay|please|can you|could you|arcon)\W+)*(?:repeat|say|ask)(?: (?:the question|that|it|me))*(?: (?:again|once more))?(?: please)?|(?:sorry,? )?(?:what was|what's) the question(?: again)?|pardon|come again", re.I)
ELSE = re.compile(r"\W*(?:hey |okay |ok )?(?:arcon\W+)?(?:open|close|play|pause|resume|turn (?:on|off|up|down)|mute|set|remind me|volume|call|what time is it|how much time)\b", re.I)

START = re.compile(
    r"(?:(?:let's|let us|can we|could we|shall we|i want to|i'd like to|help me(?: to)?|we should|please|hey|arcon|okay)\W+)*"
    r"(?:(?:practi[sc]e|prepare|rehearse|do|start|begin|hold|run|have)\b(?: with me)?(?: for)?(?: (?:a|an|my|the|some|another))? ?(?P<a>.{0,40}?)\b(?:mock |practice )?interviews?(?: questions?)?(?: practice)?(?P<b>(?: (?:for|on|about|with|at) .{2,60})?)"
    r"|(?:quiz|test|interview|grill|examine|question) me(?P<c>(?: (?:on|about|in|for|like) .{2,60})?)"
    r"|ask me (?:some |a few |an? )?(?P<d>.{0,40}?)\b(?:interview )?questions?(?P<e>(?: (?:on|about|for|in|from) .{2,60})?))(?: (?:please|now|today|with me))*", re.I)
REVISE = re.compile(r"what (?:should|do|must|shall) i (?:revise|review|study|practi[sc]e|repeat|learn)(?: (?:today|now|next|this evening))?|what(?:'s| is) (?:due|up) for (?:revision|review)(?: today)?", re.I)
HOW = re.compile(r"how (?:am i|did i|have i been) do(?:ing|ne)? (?:in|with|at|on) (?:my |the |our )?(?:mock |practice )?(?:interviews?|practice|quiz(?:zes)?|preparation)(?: (?:practice|preparation|lately|so far))?|how(?:'s| is) my (?:interview )?(?:practice|preparation)(?: going)?", re.I)


NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


class Coach(Skill):
    SHAPE = shape(do=("start", "revise", "progress", "none"), about=str, role=str, number=int)

    def __init__(self):
        super().__init__()
        self.left: list[tuple] = []  # the questions still to come
        self.now: tuple | None = None  # the one that waits for an answer
        self.points: list[tuple[str, int]] = []
        self._failed = 0
        self._at = 0.0

    @property
    def asked(self) -> bool:
        if self.now and time.monotonic() - self._at > 1200:
            self.now, self.left = None, []  # they went away in the middle
        return bool(self.now)

    @property
    def long(self) -> bool:
        """An answer in an interview is long, with pauses to think."""
        return bool(self.now)

    def plain(self, text: str) -> dict | None:
        said = bare(text).replace("’", "'")
        if REVISE.fullmatch(said):
            return {"do": "revise", "about": "", "role": "", "number": 0}
        if HOW.fullmatch(said):
            return {"do": "progress", "about": "", "role": "", "number": 0}
        if (m := START.fullmatch(said)) and not re.search(r"\b(?:tips?|when|remind|calendar|schedule|tomorrow at|move|cancel)\b", said, re.I):
            about = " ".join(filter(None, (m[g] for g in "abcde"))).strip()
            if m["c"] is not None and not about and not re.match(r"(?:.*\b)?(?:quiz|interview|grill)", said, re.I):
                return None  # "test me" could be anything
            many = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\b(?= )", said, re.I)
            number = 0 if not many else int(many[1]) if many[1].isdigit() else ("zero", *NUMBERS).index(many[1].lower()) if many[1].lower() in NUMBERS else 12
            return {"do": "start", "about": re.sub(r"^(?:\d+|" + "|".join(NUMBERS) + r"|twelve)\b ?", "", about, flags=re.I), "role": "", "number": number}
        return None

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        if not self.asked:
            return await super().handle(turns, sure)
        heard, said = turns[-1][1], bare(turns[-1][1]).replace("’", "'")
        self._at = time.monotonic()
        if STOP.fullmatch(said):
            return self._end(), "", ""
        if REPEAT.fullmatch(said):
            return self.now[2], "", ""
        if SKIP.fullmatch(said):
            return self._next("Very well."), "", ""
        if ELSE.match(heard) and len(heard.split()) < 9:
            return "", heard, ""  # something else in between; the question waits
        if UNKNOWN.fullmatch(said) or UNKNOWN.match(said) and len(said.split()) < 9:
            return await self._judge("I don't know."), "", ""
        return await self._judge(heard), "", ""

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        if want["do"] == "revise":
            self.hide = True
            return self._revise(), ""
        if want["do"] == "progress":
            self.hide = True
            return self._progress(), ""
        about = f"{want['about']} {want['role']}".strip()
        areas = [a for a, pattern in TOPICS.items() if re.search(pattern, about, re.I)]
        if re.search(r"\b(?:role|job|position|engineer|developer|analyst|scientist|at|with)\b", about, re.I) or not areas:
            areas = list(next((r for p, r in ROLES if p.search(about)), ("hr", "project", "ai", "ml", "coding")))
        number = min(max(int(want["number"]), 1), 12) if int(want["number"] or 0) > 0 else 5
        topic = "" if any(re.search(p, about, re.I) for p in TOPICS.values()) else re.sub(r"\b(?:on|about|for|in|a|an|the|some|my|questions?|with|job|interview|mock|practice)\b", " ", about).strip()
        chosen = choose(areas, number, topic)
        if not chosen:
            return "I have no questions about that yet.", ""
        self.now, self.left, self.points, self._at = chosen[0], chosen[1:], [], time.monotonic()
        return f"With pleasure. {len(chosen)} questions, and I'll be honest. Take your time; say \"skip\", \"repeat\" or \"stop the interview\" whenever you like. The first one: {self.now[2]}", ""

    def _next(self, before: str) -> str:
        if not self.left:
            return f"{before} {self._end()}"
        self.now = self.left.pop(0)
        return f"{before} {'The last one' if not self.left else 'Next'}: {self.now[2]}"

    async def _judge(self, answer: str) -> str:
        area, topic, question, points = self.now
        messages = [{"role": "system", "content": JUDGE}, {"role": "user", "content": f"The question: {question}\n\nWhat belongs in a good answer: {points}\n\nWhat they said: {answer}"}]
        try:
            raw = await (lookup.ask_cloud(messages, 14, 320, "json") if lookup.CLOUD else lookup.ask_local(messages, 40, 320, shape(points=int, good=str, better=str, sample=str)))
            got = json.loads(raw)
            score = 1 if answer == "I don't know." else min(max(int(got["points"]), 1), 5)
        except Exception as e:
            logger.warning(f"The answer could not be judged: {type(e).__name__}")
            self._failed += 1
            return self._next(f"I couldn't judge that one just now. What belongs in it: {points.replace(';', ',')}.")
        good, better, sample = (plain_words(got.get(k) or "").strip() for k in ("good", "better", "sample"))
        self.points.append((topic, score))
        write_down(area, topic, score, better)
        if answer == "I don't know.":
            return self._next(f"No shame in that. {(sample or better).rstrip('.')}. It comes again tomorrow.")
        parts = [f"{score} out of 5."]
        if good and score > 1:
            parts.append(f"{good[0].upper()}{good[1:].rstrip('.')}.")
        if better and score < 5:
            parts.append(f"{better[0].upper()}{better[1:].rstrip('.')}.")
        if sample and score < 4:
            parts.append(f"You could say: {sample.rstrip('.')}.")
        return self._next(" ".join(parts))

    def _end(self) -> str:
        self.now, self.left = None, []
        if not self.points:
            return "Then we stop here."
        mean = sum(p for _, p in self.points) / len(self.points)
        worst = min(self.points, key=lambda x: x[1])
        verdict = "I would hire you" if mean >= 4.3 else "That is a solid base" if mean >= 3.3 else "There is work to do, and that is what practice is for"
        weak = f" The weakest was {worst[0]}; I'll ask it again {'tomorrow' if worst[1] < 3 else 'in a few days'}." if worst[1] < 4 else ""
        return f"That was it: {mean:.1f} out of 5 on average over {len(self.points)} answer{'s' if len(self.points) > 1 else ''}. {verdict}.{weak} It's all on the page Interview practice."

    def _revise(self) -> str:
        newest = {line["topic"]: line for line in lines()}
        today = f"{date.today()}"
        mine = [t for t, line in newest.items() if line["again"] <= today]
        bank = mistakes_due()
        if not mine and not bank:
            return "Nothing is due today. If you like, we do a short practice interview."
        parts = []
        if mine:
            parts.append(f"From our practice {len(mine)} {'topics are' if len(mine) > 1 else 'topic is'} due: {', '.join(mine[:3])}.")
        if bank:
            topics = list(dict.fromkeys(bank))
            parts.append(f"In your mistake bank {len(bank)} {'entries are' if len(bank) > 1 else 'entry is'} due for review, starting with {', '.join(topics[:3])}.")
        return " ".join(parts) + " Say \"quiz me\", and we begin."

    def _progress(self) -> str:
        all_ = lines()
        if not all_:
            return "We haven't practised yet. Say \"let's do a practice interview\", and we begin."
        week = [x for x in all_ if x["on"] > f"{date.today() - timedelta(days=7)}"]
        areas = {a: [x["points"] for x in all_ if x["area"] == a][-8:] for a in {x["area"] for x in all_}}
        means = sorted(((sum(p) / len(p), a) for a, p in areas.items()), reverse=True)
        text = f"You have answered {len(all_)} question{'s' if len(all_) > 1 else ''} so far, {len(week)} of them in the last seven days."
        text += f" Your best area is {AREAS.get(means[0][1], means[0][1])} with {means[0][0]:.1f} out of 5" + (f", and {AREAS.get(means[-1][1], means[-1][1])} needs the most work, with {means[-1][0]:.1f}." if len(means) > 1 else ".")
        return text
