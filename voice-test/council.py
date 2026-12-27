"""The council: for a question that has to be worked out, several models think about it before ARCON answers.

One quick model is right about small talk and wrong about "when do I have to leave?". Here two different models think it
through at the same time, each with its own part: for a decision one looks for what speaks for it and one for what can go wrong.
If they agree, that is the answer; if not, a third look decides who is right. Models of other makers are asked too whenever
they answer in time; the free cloud lets them sleep for hours. Measured with ten tricky questions: the quick model got 6 right,
one that thinks 10.

Only the question and the talk around it go to the cloud, never what is private; see lookup.without_private.
"""

import asyncio
import os
import random
import re
import time
from datetime import datetime

from loguru import logger

import lookup
import manner
from skills import Skill, Turns, bare, shape

FIRST = os.environ.get("ARCON_CLOUD_MODEL", "") or lookup.CLOUD_MODEL
SECOND = os.environ.get("ARCON_COUNCIL_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning")
GUESTS = ["moonshotai/kimi-k3.1-pro", "z-ai/glm-5.3-flash", "minimaxai/minimax-m3.1-flash", "stepfun-ai/step-5-preview"]
PATIENCE, SHORT = 18, 4  # seconds for the first opinion, and how much longer the others get
SLEEPS = 3 * 3600  # a guest that did not answer is left alone for so long
resting: dict[str, float] = {}

SPEAK = "Your answer is read aloud: plain spoken sentences, no lists, no formulas. Write numbers and times as digits, like 1600 or 9:35 AM."
WORK_OUT = f"You are a voice assistant. Answer in one to three spoken sentences, with the result first. {SPEAK}"  # told to check itself, it thinks three times as long and is no better
FOR = f"You are one adviser of a council that helps one person decide. Your part: what speaks for each choice, and which one you would take. Be concrete about this person's case, at most 90 words. If something decisive is unknown, name it. {SPEAK}"
AGAINST = f"You are the sceptic in a council that helps one person decide. Your part: what can go wrong, what is overlooked, what it costs, and when the other choice is better. Be concrete, at most 90 words. {SPEAK}"
WEIGH = (
    "You speak for a council. You get a question and what its advisers said. If they agree, give their answer. If not, work out yourself who is right, and give only the right answer. "
    "For a decision or a plan: say clearly what you would do and the strongest reason, then the biggest risk or the condition under which you would decide otherwise. "
    f"Two to four sentences, 70 words at most. Never mention the advisers. Call the user \"you\". {SPEAK}"
)


async def _asked(model: str, system: str, question: str, patience: float, think: bool = True, warm: float = 0.2, tokens: int = 1800) -> str:
    reply = await lookup.web().post(
        f"{lookup.CLOUD}/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['NVIDIA_API_KEY']}"},
        timeout=patience,
        json={"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}], "temperature": warm, "max_tokens": tokens, "chat_template_kwargs": {"enable_thinking": think}},
    )
    reply.raise_for_status()
    text = reply.json()["choices"][0]["message"].get("content") or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if not text:
        raise ValueError("nothing but thoughts")
    return text


async def _guest(system: str, question: str) -> str:
    """A model of another maker, if one is awake."""
    awake = [g for g in GUESTS if resting.get(g, 0) < time.time()]
    if not awake:
        raise ValueError("nobody is awake")
    guest = random.choice(awake)
    try:
        return await _asked(guest, system, question, PATIENCE)
    except BaseException:  # also when the others were quicker
        resting[guest] = time.time() + SLEEPS
        raise


NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


def _numbers(text: str) -> set[str]:
    first = re.split(r"(?<=[a-z\d%][.!?])\s", text.strip())[0]
    return {n.replace(",", "").rstrip(".") for n in NUMBER.findall(first)}


def agree(one: str, two: str) -> bool:
    """Whether two worked-out answers plainly say the same: the same numbers in their first sentence."""
    a, b = _numbers(one), _numbers(two)
    return bool(a) and (a <= b or b <= a)


async def ask(question: str, talk: str = "", kind: str = "work_out") -> tuple[str, str]:
    """(the answer, how it came about: "agreed", "alone" or "weighed"). Raises if nobody answered."""
    decide = kind in ("decide", "plan")
    text = f"It is {datetime.now():%A, %d %B %Y, %I:%M %p}, in India.\n" + (f"What was said before:\n{talk}\n\n" if talk else "") + f"The question: {question}"
    text = lookup.without_private(text)
    seats = [
        asyncio.ensure_future(_asked(FIRST, FOR if decide else WORK_OUT, text, PATIENCE)),
        asyncio.ensure_future(_asked(SECOND, AGAINST if decide else WORK_OUT, text, PATIENCE, warm=0.3)),
        asyncio.ensure_future(_guest(AGAINST, text) if decide else _asked(FIRST, WORK_OUT, text, PATIENCE, warm=0.7)),
    ]
    said: list[str] = []
    began, end = time.monotonic(), None
    try:
        left = set(seats)
        while left and (end is None or time.monotonic() < end):
            done, left = await asyncio.wait(left, timeout=(end or began + PATIENCE + 1) - time.monotonic(), return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            for seat in (s for s in seats if s in done):  # the first seat's words are the ones that are said if they agree
                if error := seat.exception():
                    logger.info(f"One of the council did not answer: {type(error).__name__}")
                else:
                    said.append(seat.result())
            if said and end is None:
                end = time.monotonic() + (SHORT + 3 if decide else SHORT)
            if not decide and (same := next((a for n, a in enumerate(said) for b in said[n + 1 :] if agree(a, b)), "")):
                return same, "agreed"
            if kind == "check" and said:  # a second look is one look; three would take half a minute
                return said[0], "alone"
            if len(said) >= 2 and decide:
                break
    finally:
        for seat in seats:
            seat.cancel()
    if not said:
        raise TimeoutError("nobody of the council answered")
    if len(said) == 1 and not decide:
        return said[0], "alone"
    opinions = "\n\n".join(f"Adviser {n}: {s}" for n, s in enumerate(said, 1))
    try:
        return await _asked(FIRST, WEIGH, f"{text}\n\n{opinions}", 14, think=not decide, tokens=1500 if not decide else 260), "weighed"
    except Exception as e:
        logger.warning(f"The council's answer could not be weighed: {type(e).__name__}")
        return said[0], "alone"


# -- the ability ------------------------------------------------------------------------------------

SURE = re.compile(r"(?:are you (?:really |absolutely |quite )?sure|is that (?:really )?(?:right|correct|true)|(?:please )?(?:double[- ]?check|check|recheck|think)(?: about)? (?:that|it)(?: again| once more)?|(?:that|this) (?:doesn't|does not|can't|cannot) (?:sound|seem|be) right)(?: about (?:that|it))?", re.I)
WORKED_OUT = re.compile(r"\d|\b(?:percent|hours?|minutes?|rupees|because|therefore|so you|would)\b", re.I)


class Council(Skill):
    SHAPE = shape(do=("think", "check", "none"), question=str, kind=("work_out", "decide", "plan"))

    def __init__(self):
        super().__init__()
        self._answered: tuple[float, str, str] = (-1e9, "", "")  # when, the question, and the answer

    def plain(self, text: str) -> dict | None:
        """Only "are you sure?" about something it worked out itself a moment ago; the planner sends the rest."""
        if SURE.fullmatch(bare(text)) and time.monotonic() - self._answered[0] < 180:
            return {"do": "check", "question": "", "kind": "work_out"}
        return None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        if not lookup.CLOUD:
            return "", "Think about this step by step before you answer, and give only the result and the reason."
        question = want["question"] or turns[-1][1]
        before = turns[:-1][-6:]
        if want["do"] == "check":
            asked = self._answered[1] or next((t for who, t in reversed(before) if who == "user"), "")
            answer = self._answered[2] or next((t for who, t in reversed(before) if who == "assistant"), "")
            if not asked or not answer:
                return "", "The user doubts what you said last. Look at it again carefully, and say whether it holds."
            question = f"{asked}\nSomebody answered: \"{answer}\" Is that right? If it is, say so in a few words. If not, begin with \"I was wrong\" and give the right answer."
            before = []
        talk = "\n".join(f"{'User' if who == 'user' else 'Assistant'}: {t[:500]}" for who, t in before)
        named = re.search(r"\bcouncil\b", turns[-1][1], re.I)
        began = time.monotonic()
        try:
            say, how = await ask(question, talk, "check" if want["do"] == "check" else want["kind"] or "work_out")
        except Exception as e:
            logger.warning(f"The council could not answer: {type(e).__name__}")
            return "", "Think about this step by step before you answer, and give only the result and the reason."
        logger.info(f"The council answered after {time.monotonic() - began:.1f}s ({how})")
        say = re.sub(r"[*_`#]+", "", " ".join(say.split()))
        self._answered = (time.monotonic(), question if want["do"] == "think" else self._answered[1], say)
        if named and want["do"] == "think":
            say = ("The council agrees. " if how == "agreed" else "The council was not of one mind, but here is its verdict. " if how == "weighed" and manner.jokes() else "") + say
        return say, ""
