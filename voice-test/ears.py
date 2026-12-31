"""Listening well: the whole sentence instead of its pieces, quiet voices too, and no answer into an unfinished sentence.

The voice library cuts at every pause of 0.2 seconds and has each piece understood on its own. "Remind me to ... call the
bank ... at eight" was three small sentences then, and the short ones were guesses. Here each piece is heard together with
everything said before it in the same breath of thought, and the new text takes the place of the old one.
"""

import asyncio
import re
import time
from functools import lru_cache

import numpy as np
from loguru import logger
from pipecat.audio.speech_segment_buffer import SpeechSegmentBuffer
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import Frame, TranscriptionFinalizedFrame, TranscriptionFrame, UserStoppedSpeakingFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.turns.user_stop.turn_analyzer_user_turn_stop_strategy import TurnAnalyzerUserTurnStopStrategy
from pipecat.utils.time import time_now_iso8601

import card
from verdict import verdict
from wake import BYE, STOP

# What Whisper is told was said before. With only "ARCON." it left the name out when a sentence began with it: from across
# a room it then heard 1 of 8 calls, with this 6 of 8 (see README, "How well it hears").
CALLS = "Hey ARCON, are you there? Okay ARCON, thank you."  # with it the name was heard in 36 of 36 recordings, with "Hey ARCON. Okay ARCON." in 27
WORDS = ["Claude", "Obsidian", "VS Code", "Spotify", "Naukri", "Infosys"]
ANSWERS = ["yes", "no", "send it", "go ahead", "cancel", "stop", "do it"]  # expected while ARCON waits for one: 32 of 40 short words from across a room were right, before 27
TOGETHER = 26.0  # seconds; Whisper hears 30 at once. What was said before is kept as text
BEFORE = 2.0  # seconds of sound kept from before somebody was noticed: in a noisy room that can come late
APART = 3.0  # seconds of silence after which the next words are a new thought
AGAIN = "\u2060"  # starts a text that also holds the message before it: they went on before they got an answer
RATE = 16000  # what Whisper hears, in 16-bit mono

# Speech that the voice library threw away, because it was not as loud as it expects. The voice model alone decides now
# whether it is speech; the loudness only keeps out what can hardly be heard at all.
QUIET_TOO = VADParams(confidence=0.45, start_secs=0.2, stop_secs=0.2, min_volume=0.12)


class Attentive(SileroVADAnalyzer):
    """Notices soft voices as well: the voice model gets them louder, as if somebody turned up a hearing aid."""

    MOST = 12.0  # times louder
    GOAL = 0.25  # of the loudest possible

    def __init__(self, **how):
        super().__init__(**how)
        self._peak = self.GOAL

    def voice_confidence(self, buffer: bytes) -> float:
        sound = np.frombuffer(buffer, np.int16).astype(np.float32) / 32768
        loudest = float(np.abs(sound).max(initial=0))
        # At once down when it gets loud, within some seconds up when it stays soft.
        self._peak = max(loudest, self._peak * 0.985, self.GOAL / self.MOST)
        if self._peak < self.GOAL:
            buffer = (np.clip(sound * self.GOAL / self._peak, -1, 1) * 32767).astype(np.int16).tobytes()
        return super().voice_confidence(buffer)


def notices_speech() -> SileroVADAnalyzer:
    return Attentive(params=QUIET_TOO)


# "Remind me to", "open the", "and then uh": nobody ends like this. "Turn it on" and "what is it for" are fine.
HANGS = re.compile(
    r"\b(?:to|the|an?|and|or|but|with|of|my|your|because|if|when|plus|from|into|called|named|saying|u+h+|u+m+|e+r+m*|hm+|let's say|i mean|you know|(?<!think )(?<!guess )(?<!hope )(?<!said )so)"
    r"[\s,.\u2026-]*$|(?:,|\.\.\.|\u2026)\s*$",
    re.I,
)
WHOLE = re.compile(r"\b(?:what|who|where|which|how)\b.*\b(?:to|of|with|from|called|named|like|that)\W*$|\b(?:like|do|say|said|about|is|was|not|after|before|than) that\W*$|\bi(?:'d| would) (?:like|love) to\W*$|^\W*(?:and|so|but|then|or|like|that|also)\W*$", re.I)


def unfinished(text: str) -> bool:
    """Whether the words so far cannot be the end of a sentence."""
    text = text.strip()
    return bool(text) and not text.endswith("?") and bool(HANGS.search(text)) and not WHOLE.search(text)


# Ways Whisper writes the name when it is not sure; after "hey" or "okay" none of them is anything else.
ALMOST = re.compile(r"(?P<call>\b(?:hey|hay|ok|okay|o\.k\.)[\s,.!]+)(?:the )?(?:or[ck]h?[aeio]*i?n?s?|ori[ck]+[ao]n|ar[ckg]h?[aeiou]n?[ts]?|ark[ao]m|orphan|orkin|akon|aircon|alcon|our (?:con|cone|corn)|r\.?[ -]?con|are con|(?<=hey )icon|(?<=hey, )icon|oregon|organ)(?=[\s,.!?]|$)", re.I)
FIRST = re.compile(r"^\W*(?:or[ck]h?[aeio]n|ori[ck]+[ao]n|orkin|ar[ck]h?[aeio]n|aircon|orphan)(?=[,.!?])", re.I)
MEANT = [
    (re.compile(r"\b(open|in|on|with|to|into|using|start|launch|close) (?:the )?(?:versus|verses|vs\.?|v\.?s\.?|we as|bs) ?-?(?:code|court|go)\b", re.I), r"\1 VS Code"),
    (re.compile(r"\b(open|ask|tell|start|launch|prompt|use|using|in|into|to|with|close|type (?:this |that )?(?:in|into|to)) (?:the )?(?:cloud|clod|claw|clawed|klaud[ei]?|clawd|clyde|claud)(?: (code|app|chat|desktop))?(?=[\s,.!?]|$)(?! (?:storage|service|provider|computing|server|backup|account|console|platform))", re.I), lambda m: f"{m[1]} Claude{' ' + m[2].capitalize() if m[2] else ''}"),
    (re.compile(r"\b(tell|ask|then ask|have) (?:the )?(?:clock|cloth|plot|claw|clot|glad|cloud) (to|if|whether|what|how|why|about)\b", re.I), r"\1 Claude \2"),
    (re.compile(r"\b(?:now ?cry|no ?cry|nowkri|nokri|naukari|naukry|nock ?ree|now kree|knockery|naucle)\b(?= |[.,?!]|$)", re.I), "Naukri"),
    (re.compile(r"\b(?:infosis|in for sis|infoses|infosys?'?s)\b", re.I), "Infosys"),
    (re.compile(r"\b((?:turn|switch|put) (?:on|off) (?:the |my )?)(?:d ?(?:&|and|n|in) ?d|the ending|dnt|d and t|tnd|dmd|dandy|dnd)\b", re.I), r"\1DND"),
    (re.compile(r"\b((?:turn|switch|put) (?:the |my )?)(?:d ?(?:&|and|n|in) ?d|dnt|tnd|dmd|dandy)(?= (?:on|off)\b)", re.I), r"\1DND"),
    (re.compile(r"\bobsidian(?:s|'s)? (?:wolt|fault|volt)\b", re.I), "Obsidian vault"),
    (re.compile(r"^(?:but|foot|pull|puts?) (?=(?:the |my )?(?:brightness|volume) (?:to|at|up|down|on)\b)", re.I), "Put "),
    (re.compile(r"\b((?:turn|switch|put) (?:on|off) (?:the |my )?)(?:hard|hearts?|heart's|hots) ?(?:spot|pot)s?\b", re.I), r"\1hotspot"),
    (re.compile(r"^((?:turn|switch|put) (?:on |off )?(?:the |my ))(?:class|glass|flask|flesh|flush|slash|splash|flashes|flash ?like)(?= ?(?:on|off)?\W*$)", re.I), r"\1flash"),
]
# What Whisper makes up when there is only noise.
NOTHING = re.compile(r"\W*(?:(?:thank you|thanks)(?: (?:so much |very much )?for (?:watching|listening|your (?:time|attention)))\W*|(?:please )?(?:like and )?subscribe\b.*|subtitles? by.*|\[.*\]|\(.*\)|you|bye[ -]?bye|\.+)\W*", re.I)


# For a cough, keys, a fan or a hum, Whisper writes "Thank you.", "Okay." or the hint it was given, "Hey ARCON, are you there?",
# and is as sure as for the real thing. So for these words, and only these, a voice has to be in the sound: made equally loud, noises had
# none of it, and real words 288 ms and more, also from across a room. Every other short word is believed: a real "No." came with -1.1 and "Stop." with -0.9,
# and with one limit for all, 18 of 83 well understood answers were thrown away.
FROM_NOISE = re.compile(r"\W*(?:(?:thank you(?: (?:very|so) much)?|thanks|bye|you|oh?|hm+|um+|uh+|so|i|the|okay|ok|amen|hey arcon|okay arcon|arcon|are you there)\W*)+", re.I)
VOICE = 120  # thousandths of a second
# Somebody humming has a voice too, but the voice model is never quite sure of it: at most 32 ms, against 128 and more in a real "thanks".
CLEAR_VOICE = 64


def made_up(part) -> bool:
    """Whether Whisper wrote words for a sound that has none."""
    sure = part.avg_logprob
    return sure < (-1.15 if len(part.text.split()) < 3 else -0.85) or part.no_speech_prob > 0.6 and sure < -0.6


@lru_cache(1)
def _voice_finder():
    from faster_whisper.vad import get_vad_model

    return get_vad_model()


def voice_in(sound: np.ndarray, sure: float = 0.5) -> int:
    """For how many thousandths of a second somebody speaks in this sound. sure: how certain the voice model has to be."""
    sound = np.pad(sound.astype(np.float32), (0, -len(sound) % 512)) * 0.3 / max(float(np.abs(sound).max(initial=0)), 1e-4)
    return int((np.asarray(_voice_finder()(sound)).ravel() > sure).sum()) * 32


def corrected(text: str) -> str:
    """The names that speech recognition keeps writing in other ways."""
    text = ALMOST.sub(lambda m: m["call"] + "ARCON", text)
    text = FIRST.sub("ARCON", text)
    for wrong, right in MEANT:
        text = wrong.sub(right, text)
    return text


def shorter(seconds: float) -> int:
    """How many hundredths of a second the encoder looks at. It normally looks at 30 seconds, however short the sentence."""
    return min(3000, max(1500, int(seconds * 100) + 300) // 2 * 2)


def quicker_on_a_processor():
    """Whisper fills every sentence up to 30 seconds. On a processor that is most of the work: 15 seconds are enough."""
    import faster_whisper.transcribe as whole

    if getattr(whole, "arcon", None):
        return
    fill = whole.pad_or_trim
    whole.arcon = whole.pad_or_trim = lambda sound, length=3000, *, axis=-1: fill(sound, min(length, shorter(sound.shape[axis] / 100)), axis=axis)


class WholeSentences(WhisperSTTService):
    """Speech recognition that hears every piece together with what came before it."""

    # Whether their last message still waits for an answer, so that what they say now belongs to it.
    unanswered = staticmethod(lambda: False)
    # The user's own names: apps and projects. Whisper expects them then.
    my_words = staticmethod(lambda: [])
    # What the user taught ARCON to put right.
    taught = staticmethod(lambda text: text)

    def __init__(self, **how):
        super().__init__(**how)
        self._earlier = b""  # the sound of this turn so far
        self._over = True  # whether the next piece starts a new turn
        self._began = self._stopped = 0.0
        self._speech_buffer = SpeechSegmentBuffer(pre_speech_secs=BEFORE)
        # Piece number -> "new" turn, "more" of the same, "again": with the turn before it, which has no answer yet, or
        # "long": too long to hear again, so what came before stays text.
        self._how: dict[int, str] = {}
        self._seconds: dict[int, float] = {}  # how long that piece alone is
        self._kept = self._text = ""  # the words of the part that is not heard again, and of the whole turn
        self._again = False

    def forget(self):
        """The turn is over, or was not meant for ARCON."""
        self._over = True

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, UserStoppedSpeakingFrame):
            self.forget()
        await super().process_frame(frame, direction)

    async def _handle_user_started_speaking(self, frame: VADUserStartedSpeakingFrame):
        self._began = time.monotonic() - frame.start_secs
        await super()._handle_user_started_speaking(frame)

    async def _handle_user_stopped_speaking(self, frame: VADUserStoppedSpeakingFrame):
        now, second = time.monotonic(), self.sample_rate * 2
        if piece := bytes(self._speech_buffer._buffer):
            fits = len(self._earlier) + len(piece) <= TOGETHER * second
            if self._began - self._stopped > APART:
                how = "new"
            elif self._over:
                how = "again" if fits and self.unanswered() else "new"
            else:
                how = "more" if fits else "long"
            self._how[self._segment_count], self._seconds[self._segment_count] = how, now - self._began
            self._earlier = (self._earlier if how in ("more", "again") else b"") + piece
            self._speech_buffer._buffer[:] = self._earlier
            self._over, self._stopped = False, now
        await super()._handle_user_stopped_speaking(frame)

    def understand(self, audio: bytes) -> str:
        """The words in this sound, or "" if there are none."""
        sound = np.frombuffer(audio, np.int16).astype(np.float32) / 32768
        words = ", ".join(dict.fromkeys([*WORDS, *self.my_words()]))
        parts, _ = self._model.transcribe(sound, language="en", initial_prompt=CALLS, hotwords=words, condition_on_previous_text=False)
        text = corrected(" ".join(part.text.strip() for part in parts if not made_up(part)).strip())
        if NOTHING.fullmatch(text) or FROM_NOISE.fullmatch(text) and (voice_in(sound) < VOICE or voice_in(sound, 0.85) < CLEAR_VOICE):
            return ""
        return self.taught(text)

    async def run_stt(self, audio: bytes):
        number = self._transcribing_segment
        if self._how.get(number + 1) in ("more", "again"):
            return  # a longer piece that holds this one is waiting already
        text = ""
        if self._how.get(number) == "again" and self._seconds.get(number, 9) < 1.4:
            # "Stop", "yes" and "thanks" are not the end of the sentence before.
            alone = await asyncio.to_thread(card.first, self.understand, audio[-int((self._seconds[number] + 0.8) * RATE) * 2 :])
            if STOP.fullmatch(alone) or BYE.fullmatch(alone.strip(" .!")) or verdict(alone)[0]:
                text, self._how[number] = alone, "new"
                self._earlier = b""
        text = text or await asyncio.to_thread(card.first, self.understand, audio)
        if not text:
            yield TranscriptionFinalizedFrame()
            return
        text = self.whole(text)
        logger.debug(f"Transcription: [{text}]")
        yield TranscriptionFrame(text, self._user_id, time_now_iso8601(), "en")

    def whole(self, text: str) -> str:
        """Everything said in this turn, now that its newest pieces were understood as this."""
        for piece in sorted(k for k in self._how if k <= self._transcribing_segment):
            how = self._how.pop(piece)
            self._seconds.pop(piece, None)
            self._again = how == "again" or self._again and how != "new"
            self._kept = "" if how == "new" else self._text if how == "long" else self._kept
        self._text = f"{self._kept} {text}".strip()
        return (AGAIN if self._again else "") + self._text


def replace_pieces(aggregator):
    """Let each new text take the place of the one before it in the same turn, instead of being added to it."""
    add = aggregator._handle_transcription

    async def instead(frame: TranscriptionFrame):
        if frame.text.strip():
            aggregator._aggregation.clear()
        await add(frame)

    aggregator._handle_transcription = instead


class Patient(TurnAnalyzerUserTurnStopStrategy):
    """Ends the user's turn, but not in the middle of a sentence.

    It ends it after a cough or an "uh" too. Without that it waits for words that never come, and ARCON goes quiet for
    5 seconds.
    """

    WAIT = 1.5  # seconds more for "remind me to ..."
    long_talk = False  # somebody dictates: give them more time everywhere
    sure = staticmethod(lambda text: False)  # whether these words are a whole command, whatever their melody sounds like

    def __init__(self, **how):
        super().__init__(**how)
        self._waiting: asyncio.Task | None = None
        self._waited = False
        self._pause = self._turn_analyzer._stop_ms
        self._began = 0.0

    async def _handle_vad_user_started_speaking(self, frame):
        self._began = self._began or time.monotonic()
        # Who explains something for a while also thinks for longer in between.
        talked = time.monotonic() - self._began
        self._turn_analyzer._stop_ms = self._pause + (1700 if self.long_talk else min(700, max(0, talked - 6) * 70))
        await super()._handle_vad_user_started_speaking(frame)

    async def handle_user_turn_stopped(self):
        self._began = 0.0
        await super().handle_user_turn_stopped()

    async def _discard_pending_end_of_turn(self):
        self._waited = False
        if self._waiting:
            waiting, self._waiting = self._waiting, None
            await self.task_manager.cancel_task(waiting)
        await super()._discard_pending_end_of_turn()

    async def _handle_transcription(self, frame: TranscriptionFrame):
        # Words of an earlier piece that come late. The turn ended with them sometimes, and the last words were lost.
        if frame.finalized:
            await super()._handle_transcription(frame)

    async def _handle_transcription_finalized(self):
        self._text = self._text or " "
        await super()._handle_transcription_finalized()

    async def _maybe_report_user_turn_stopped(self):
        if not self._turn_complete and self._transcript_finalized and not self._vad_user_speaking and not self.long_talk and self.sure(self._text):
            self._turn_complete = True  # "turn off Wi-Fi": waiting for more took up to 3 seconds
        if self._turn_complete and self._text.strip() and not self._waited and (self.long_talk or unfinished(self._text)):
            if not self._waiting:
                logger.debug("Not finished yet, so ARCON waits")
                self._waiting = self.task_manager.create_task(self._wait(), f"{self}::patience")
            return
        await super()._maybe_report_user_turn_stopped()

    async def _wait(self):
        await asyncio.sleep(self.WAIT)
        self._waiting, self._waited = None, True
        await self._maybe_report_user_turn_stopped()

    async def cleanup(self):
        await super().cleanup()
        if self._waiting:
            await self.task_manager.cancel_task(self._waiting)
            self._waiting = None


def level(sound: np.ndarray) -> float:
    """How loud a sound is, in decibels below the loudest possible."""
    return float(20 * np.log10(np.sqrt(np.mean(sound**2)) + 1e-9))
