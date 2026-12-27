"""What is said in a YouTube video: "summarise this video", "what does it say about batteries", "where do they show the price".

It uses the subtitles of the video, also the ones YouTube makes by itself. For the video in front of the user the model on
this PC does the reading, so it stays here what they watch.
"""

import asyncio
import re
import time

import httpx
from loguru import logger

import apps
import reader
import screen
from lookup import ask_cloud, ask_local, web
from skills import Skill, Turns, on_com, shape

ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/embed/|/live/)([\w-]{11})")
WANTED = ["en", "en-IN", "en-US", "en-GB", "hi", "te", "ta", "kn", "ml"]
MOST = 26000  # characters the model on the PC can read at once
ASK = """\
You are told what is said in a video: its subtitles, with the time in minutes and seconds now and then. They may be in another language, and full of misheard words.
Answer in English, in plain spoken sentences without lists or markdown, only from the subtitles.
- For a summary: what it is about, the main points in their order, and what comes out in the end. Five sentences at most.
- For a question: the answer in one to three sentences, and at which minute it is said. If they don't speak of it, say so."""


def address(window: apps.Window) -> str:
    """The address of the page in a browser window."""
    import uiautomation as auto

    root = auto.ControlFromHandle(window.handle)
    for document in reader._documents(root) if root else []:
        pattern = document.GetPattern(auto.PatternId.ValuePattern)
        if pattern and "://" in (pattern.Value or ""):
            return pattern.Value
    return ""


def in_browser() -> str:
    """The video in front of them, or in the topmost browser window."""
    for window in apps.windows():
        if window.exe in apps.BROWSERS and "youtube" in window.title.lower():
            return address(window)
    return ""


def subtitles(video: str) -> str:
    """What is said, with the time about every half minute."""
    from youtube_transcript_api import NoTranscriptFound, YouTubeTranscriptApi

    listed = YouTubeTranscriptApi().list(video)
    try:
        found = listed.find_transcript(WANTED)
    except NoTranscriptFound:
        found = next(iter(listed))
    parts, last = [], -99.0
    for piece in found.fetch():
        if piece.start - last > 30:
            last = piece.start
            parts.append(f"\n[{int(last // 60)}:{int(last % 60):02}]")
        parts.append(" ".join(piece.text.split()))
    return " ".join(parts).strip()


def shortened(text: str, most: int = MOST) -> str:
    """Of a long video, parts from the start to the end."""
    if len(text) <= most:
        return text
    lines = text.split("\n")
    keep = most / len(text)
    return "\n".join(line for n, line in enumerate(lines) if int((n + 1) * keep) > int(n * keep) or n < 4 or n > len(lines) - 4)


async def search(name: str) -> tuple[str, str]:
    """(the video's id, its title) for a video by its name."""
    reply = await web().get("https://www.youtube.com/results", params={"search_query": name, "hl": "en"}, headers={"User-Agent": "Mozilla/5.0"}, timeout=8, follow_redirects=True)
    reply.raise_for_status()
    match = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', reply.text, re.S)
    return (match[1], match[2].encode().decode("unicode_escape", "ignore") if "\\" in match[2] else match[2]) if match else ("", "")


class Videos(Skill):
    SHAPE = shape(do=str, question=str, name=str)

    def __init__(self):
        super().__init__()
        self._seen = ("", "", 0.0, False)  # (id, subtitles, when, whether it was in front of them)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Video: {want['do']}")
        name, mine, title = want["name"].strip(), True, ""
        try:
            if name:
                video, title = await search(name)
                mine = False
            else:
                seen = await on_com(in_browser)
                video = match[1] if (match := ID.search(seen)) else ""
                if not video and self._seen[0] and time.monotonic() - self._seen[2] < 1800:
                    video, mine = self._seen[0], self._seen[3]  # they still talk about the last one
            if not video:
                return ("I couldn't find that video." if name else "I see no YouTube video open. Open it, or tell me its name."), ""
            text = self._seen[1] if self._seen[0] == video else await asyncio.to_thread(subtitles, video)
        except httpx.HTTPError as e:
            logger.warning(f"No video: {type(e).__name__}")
            return "YouTube doesn't answer right now.", ""
        except Exception as e:  # the library has many of its own
            logger.warning(f"No subtitles: {type(e).__name__}")
            return "That video has no subtitles I could read, so I don't know what is said in it.", ""
        self._seen = (video, text, time.monotonic(), mine)
        question = want["question"].strip() if want["do"] == "ask" else "Summarise the video."
        messages = [{"role": "system", "content": ASK}, {"role": "user", "content": f"{f'The title: {title}' if title else ''}\n\nThe subtitles:\n{shortened(text)}\n\n{question}"}]
        self.hide = mine
        if mine:
            say = await ask_local(messages, 60, 260, None)
        else:
            say = await ask_cloud(messages, 25, 260)
        say = " ".join(re.sub(r"[*#`]", "", say).split())
        return f"{f'{re.sub(r"\s*[|#].*", "", title)[:80].strip(" .")}. ' if title and want['do'] != 'ask' else ''}{say}", ""
