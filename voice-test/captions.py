"""Shows words when they are heard, not when they are written.

In front of every piece of sound goes a note with its words and when each one begins. The note waits in the same line as the
sound, so it reaches the page with it, and whatever the user cuts off never gets there. The voice does not say when it speaks
which word; that is worked out from the length of the sound and of the words, and gets better with each sentence.
"""

import re
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass, field

from pipecat.frames.frames import DataFrame, Frame, TTSAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

LATER = 120  # thousandths of a second: rather a blink after the word than before it
REST = {",": 3, ";": 4, ":": 4, ".": 7, "!": 7, "?": 7}  # a pause, as many letters long


@dataclass
class Words(DataFrame):
    words: list[tuple[str, int]] = field(default_factory=list)  # the word, and after how many thousandths of a second it is spoken


def weights(text: str) -> list[tuple[str, float]]:
    """Each word and about how long it takes to say, in letters."""
    found = []
    for word in re.findall(r"\S+", text):
        letters = sum(4 if c.isdigit() else 1 for c in word if c.isalnum())
        found.append((word, max(letters, 1) + 1.5 + REST.get(word.rstrip("\"')\u201d")[-1:], 0)))
    return found


class Pace:
    """Letters a second, learned from what was said before."""

    def __init__(self):
        self.letters = 19.0  # measured with ARCON's voice

    def learn(self, letters: float, seconds: float):
        if letters > 15 and seconds > 0.5:
            self.letters += 0.3 * (min(max(letters / seconds, 8), 40) - self.letters)


pace = Pace()


class Written:
    """What the newest answers say. Greetings and reminders are spoken too, but the page shows them in its own way, or not at all."""

    def __init__(self):
        self._text = ""

    def add(self, text: str):
        self._text = (self._text + self._plain(text))[-20000:]

    def has(self, text: str) -> bool:
        return self._plain(text) in self._text

    @staticmethod
    def _plain(text: str) -> str:
        return re.sub(r"[\W_]+", "", text).lower()


async def with_words(text: str, sound: AsyncGenerator[Frame | None, None], whole: Callable[[], bool] = lambda: False, written: Written | None = None) -> AsyncGenerator[Frame | None, None]:
    """The same sound, with a note about its words in front of each piece. whole: whether the first piece is all there is."""
    if written and not written.has(text):
        async for frame in sound:
            yield frame
        return
    words = weights(text)
    letters = sum(w for _, w in words)
    seconds, at, played = 1.06 * letters / pace.letters, 0.0, 0.0  # a little long: words must not run ahead
    async for frame in sound:
        if isinstance(frame, TTSAudioRawFrame) and words:
            length = len(frame.audio) / 2 / frame.sample_rate / max(frame.num_channels, 1)
            if whole() and not played:
                seconds = length
            now = []
            while words and (begins := at / letters * seconds) < played + length - 0.02:
                now.append((words[0][0], round(max(begins - played, 0) * 1000) + (LATER if at else 0)))
                at += words.pop(0)[1]
            if now:
                yield Words(words=now)
            played += length
        yield frame
    if played:
        pace.learn(letters, played)
        if words:  # it was spoken faster than expected
            yield Words(words=[(w, 0) for w, _ in words])


class Shows(FrameProcessor):
    """Stands behind the loudspeaker: what gets here is being heard."""

    def __init__(self, tell: Callable[[dict], None]):
        super().__init__()
        self.tell = tell

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, Words):
            self.tell({"words": frame.words})
            return
        await self.push_frame(frame, direction)
