"""Puts together what the user says in several breaths.

A pause can end a message in the middle of a sentence: "Open the portfolio project" ... "in VS Code". What
follows belongs to it then. But when a message has been dealt with, whether aloud or not, the next one is a
new one, or an old sentence sticks to everything said later.
"""

import re
import time
from collections.abc import Callable

from skills import REQUEST, bare
from wake import FIRST, called

# Talking on sooner than this after a reply starts is not a reaction to it (seconds).
REACTION = 0.6
# The longest pause in a sentence, when ARCON has answered the first half already (seconds).
PAUSE = 2.5
# "I would like you to..." and "can you please" wait for more, whatever that is.
OPEN_END = re.compile(
    r"\b(to|the|an?|and|or|in|on|at|for|with|of|my|your|is|are|please|add|open|play|search|about|from|like|because|if|u+h+|u+m+|e+r+|hm+)\W*$"
    r"|(\.\.\.|,|\u2026)\s*$",
    re.I,
)
# What goes on with a sentence, not what starts one.
GOES_ON = re.compile(
    r"\W*(and|or|in|on|at|for|to|with|without|under|over|from|about|of|by|than|because|but|which|that|who|not|as|until|between|instead|the|an?)\b",
    re.I,
)


class Talk:
    """The user's words that still need an answer."""

    def __init__(self, knows: Callable[[str], bool] = lambda text: False):
        self._knows = knows  # whether a text is a complete request, known by heart
        self.text = ""
        self.done = False  # whether it was dealt with to the end
        self.done_before = False  # whether that was so when the user added something to it
        self._parts = 0  # how many of the user's messages it spans
        self._before = ""  # the words before the newest message, if it went on with them
        self._retold = False  # whether the newest message holds the one before it, heard again as a whole
        self._messages = 0  # how many messages the user has sent in this call
        self._asked_at = 0.0
        self._pause = 0.0  # from the last message until the user talked again
        self._sound_at = 0.0  # when the reply became audible
        self._heard = False  # whether the user spoke after hearing it

    def user_starts(self):
        now = time.monotonic()
        self._pause = now - self._asked_at
        self._heard = bool(self._sound_at) and now - self._sound_at > REACTION

    def reply_starts(self):
        self._sound_at = self._sound_at or time.monotonic()

    def over(self):
        """The next message is a new one."""
        self.text = ""

    def forget_last(self):
        """The newest message was not meant for ARCON."""
        self._messages -= 1
        self.text = ""

    @property
    def unanswered(self) -> bool:
        """Whether the last message still waits for its answer, now that the user talks again. See ears.py."""
        return bool(self.text) and not self._heard and self._pause <= PAUSE and (not self.done or not self._sound_at)

    def retold(self):
        """The next message holds the last one, which was heard again as a whole."""
        self._messages -= 1
        self._retold = True

    @property
    def added(self) -> bool:
        """Whether the newest message went on with the one before it."""
        return self._parts > 1 or self._retold

    def _goes_on(self, new: str) -> bool:
        """Whether the newest message belongs to the one before it."""
        if not self.text or self._heard:
            return False
        if FIRST.match(new) and called(new):  # "ARCON, open WhatsApp" starts anew
            return False
        if not self.done:
            return True  # still unanswered
        if self._pause > PAUSE or not new.strip():
            return False
        if not self._sound_at:
            return True  # answered, but not a sound of it was heard yet
        if OPEN_END.search(self.text) or GOES_ON.match(new):
            return True
        return not (self._knows(new) or REQUEST.match(bare(new)))

    def take(self, turns: list[tuple[str, str]], typed: bool = False) -> tuple[list[tuple[str, str]], bool]:
        """The turns, with everything that still needs an answer as the last one; and whether that is new.

        It is not new when a noise cut in: the question still stands then.
        """
        messages = sum(role == "user" for role, _ in turns)
        new = messages > self._messages
        whole, self._retold = self._retold and new and bool(self._parts), False
        if whole:
            self.done_before, self._retold = self.done, True
            self.text = f"{self._before} {turns[-1][1]}".strip()
            self.done, self._asked_at = False, time.monotonic()
        elif new:
            goes_on = not typed and self._goes_on(turns[-1][1])
            self.done_before = goes_on and self.done
            self._before = self.text if goes_on else ""
            self.text = f"{self.text} {turns[-1][1]}".strip() if goes_on else turns[-1][1]
            self._parts = self._parts + 1 if goes_on else 1
            self.done, self._asked_at = False, time.monotonic()
        self._messages, self._sound_at, self._heard = messages, 0.0, False
        return [*turns[: -self._parts or None], ("user", self.text)], new
