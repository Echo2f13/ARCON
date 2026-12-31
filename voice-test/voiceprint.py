"""Recognises the user's voice, so ARCON can ignore everyone else.

A small model turns a few seconds of speech into numbers that describe the voice, not the words
(WeSpeaker ResNet34, Apache 2.0 code, CC BY 4.0 model). It runs on the processor in this PC. What it
learned is one file, brain/state/voice.json, kept on this PC and the user's home server and deleted by "forget my voice".

This keeps other people and the TV from being answered. It is no lock: a recording of the user, or
somebody who sounds alike, can pass.
"""

import asyncio
import hashlib
import json
import os
import re
import threading
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from itertools import cycle
from pathlib import Path

import numpy as np
from loguru import logger

from skills import Skill, Turns, bare

STATE = Path(os.environ.get("ARCON_VOICE_FILE") or Path(__file__).resolve().parent / "brain" / "state" / "voice.json")
BEFORE = STATE.with_name("voice-before.json")  # the last one, in case the new one is worse
BACKUP = STATE.with_name("voice-backup.json")  # the same once more, in case the file breaks
MOST = 12  # samples of the voice: tired, loud, from across the room, over the phone
# A sample is added by itself only if it surely is the user, says enough, and sounds different from what is there.
SURE, LONG, NEW = 0.52, 2.5, 0.85
MODEL = Path.home() / ".cache" / "arcon" / "voiceprint-resnet34.onnx"
SOURCE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx"
SHA256 = "ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b"
RATE = 16000
SHORTEST = 0.4  # seconds of speech; less says too little about a voice

_session = None
_lock = threading.Lock()


def _mel_filters() -> np.ndarray:
    """80 triangles from 20 to 7600 Hz, as Kaldi makes them."""

    def mel(hertz):
        return 1127 * np.log(1 + hertz / 700)

    low, high = mel(20.0), mel(7600.0)
    centres = low + np.arange(82) * (high - low) / 81
    bins = mel(np.arange(257) * RATE / 512)
    up = (bins[None] - centres[:-2, None]) / (centres[1:-1] - centres[:-2])[:, None]
    down = (centres[2:, None] - bins[None]) / (centres[2:] - centres[1:-1])[:, None]
    return np.maximum(0, np.minimum(up, down)).astype(np.float32)


MELS = _mel_filters()
WINDOW = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85


def features(sound: np.ndarray) -> np.ndarray:
    """What the model listens to: loudness in 80 bands, every 10 ms. sound: 16 kHz, -1 to 1."""
    count = (len(sound) + 80) // 160
    sound = np.pad(sound.astype(np.float64) * 32768, (120, 400), mode="symmetric")
    frames = np.lib.stride_tricks.sliding_window_view(sound, 400)[::160][:count]
    frames = frames - frames.mean(1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], 1) * WINDOW
    power = np.abs(np.fft.rfft(frames, 512)) ** 2
    bands = np.log(np.maximum(power @ MELS.T, 1.2e-7)).astype(np.float32)
    return bands - bands.mean(0)


def speech_in(sound: np.ndarray) -> np.ndarray:
    """The sound without its silent parts."""
    size = RATE // 50
    blocks = sound[: len(sound) // size * size].reshape(-1, size)
    if not len(blocks):
        return sound[:0]
    loud = np.sqrt((blocks**2).mean(1))
    return blocks[loud > max(np.percentile(loud, 95) * 0.08, 0.002)].reshape(-1)


def load():
    """Get the model ready; the first time it is downloaded (26 MB) and checked."""
    global _session
    with _lock:
        if _session:
            return
        if not MODEL.exists():
            logger.info("Downloading the model that recognises voices (26 MB)")
            MODEL.parent.mkdir(parents=True, exist_ok=True)
            with urllib.request.urlopen(SOURCE, timeout=60) as reply:
                data = reply.read()
            if hashlib.sha256(data).hexdigest() != SHA256:
                raise ValueError("the downloaded model is not the right file")
            part = MODEL.with_suffix(".part")
            part.write_bytes(data)
            part.replace(MODEL)
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        _session = onnxruntime.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"])


CLOSER = 0.02  # two samples fit a stranger by chance a little better than the whole voice does; measured in tests/voices.py


def different(voices: list[np.ndarray], most: int) -> list[np.ndarray]:
    """So many of them, as unlike each other as possible."""
    chosen = voices[:1]
    while len(chosen) < min(most, len(voices)):
        chosen.append(min((v for v in voices if not any(v is c for c in chosen)), key=lambda v: max(float(v @ c) for c in chosen)))
    return chosen


@dataclass(frozen=True)
class Heard:
    voice: np.ndarray
    seconds: float


def together(parts: list[Heard]) -> Heard | None:
    """One voice out of the parts of a message."""
    if not parts:
        return None
    mean = sum(p.voice * p.seconds for p in parts)
    return Heard(mean / np.linalg.norm(mean), sum(p.seconds for p in parts))


def listen(sound: np.ndarray) -> Heard | None:
    voice = voice_of(sound)
    return None if voice is None else Heard(voice, len(speech_in(sound)) / RATE)


def voice_of(sound: np.ndarray) -> np.ndarray | None:
    """The voice in a piece of sound as numbers, or None if there is too little speech."""
    speech = speech_in(sound)
    if len(speech) < SHORTEST * RATE:
        return None
    load()
    name = _session.get_inputs()[0].name
    found = _session.run(None, {name: features(speech[: 10 * RATE])[None]})[0][0]
    return found / np.linalg.norm(found)


class Voice:
    """The user's voice, once it is learned."""

    def __init__(self):
        self.only = False  # answer nobody else
        self._mean: np.ndarray | None = None
        self._samples: list[np.ndarray] = []
        self._own = 0  # the first so many samples are from when they taught it their voice; they always stay
        self._added = ""  # the day on which the last one was added
        self.shift = 0.0
        for file in (STATE, BACKUP):
            try:
                self._use(json.loads(file.read_text("utf-8")))
                if file == BACKUP:
                    logger.warning("The file with the user's voice was broken or gone, so the copy of it is used")
                    self.keep()
                return
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def _use(self, kept: dict):
        mean = np.array(kept["voice"], np.float32)
        samples = [np.array(s, np.float32) for s in kept.get("samples", [])]
        if any(v.shape != (256,) or not 0.9 < float(np.linalg.norm(v)) < 1.1 for v in (mean, *samples)):
            raise ValueError("this is no voice")
        self._mean, self.shift, self.only = mean, float(kept["shift"]), bool(kept["only"])
        self._samples, self._own, self._added = samples, int(kept.get("own", len(samples))), str(kept.get("added", ""))

    @property
    def known(self) -> bool:
        return self._mean is not None

    def learn(self, examples: list[np.ndarray]) -> bool:
        """False if the examples do not sound like one person."""
        voices = np.array(examples)
        mean = voices.mean(0)
        mean /= np.linalg.norm(mean)
        # How well each example fits the others tells how well later sentences will.
        fits = []
        for i in range(len(voices)):
            others = np.delete(voices, i, 0).mean(0)
            fits.append(float(voices[i] @ others / np.linalg.norm(others)))
        logger.info(f"Learned a voice; its examples fit each other by {min(fits):.2f} to {max(fits):.2f}")
        if np.median(fits) < 0.4:
            return False
        # In tests with 15 people examples fitted by 0.73. Somebody whose do less gets a lower limit.
        if STATE.exists():
            os.replace(STATE, BEFORE)
        self._mean, self.shift = mean, float(np.clip((np.median(fits) - 0.73) / 2, -0.08, 0))
        self._samples = different(list(voices), MOST - 4)  # four places are left for other days
        self._own, self._added = len(self._samples), ""
        self.keep()
        return True

    def add(self, heard: "Heard", today: str) -> bool:
        """Another sample of the user's voice, from a talk in which it surely was theirs. At most one a day, so one odd evening changes little."""
        if not self.known or heard.seconds < LONG or self._added == today:
            return False
        # Compared with what they taught it themselves, never with samples added later, or it could wander off to somebody else.
        taught = [self._mean, *self._samples[: self._own]]
        if float(heard.voice @ self._mean) < SURE + self.shift / 2 or max(float(heard.voice @ s) for s in (*taught, *self._samples)) > NEW:
            return False
        self._samples.append(heard.voice.astype(np.float32))
        if len(self._samples) > MOST:
            self._samples.pop(self._own)  # the oldest of those added later
        self._added = today
        self.keep()
        logger.info(f"Added a sample of the user's voice, now {len(self._samples)}")
        return True

    def alike(self, heard: "Heard") -> float:
        """How much it sounds like the user: like the voice as a whole, or like the closest two samples of it."""
        whole = float(heard.voice @ self._mean)
        if len(self._samples) < 2:
            return whole
        nearest = sorted((float(heard.voice @ s) for s in self._samples), reverse=True)[:2]
        return max(whole, sum(nearest) / 2 - CLOSER)

    def set_only(self, only: bool):
        self.only = only
        self.keep()

    def forget(self):
        self._mean, self.only, self._samples, self._own = None, False, [], 0
        for file in (STATE, BEFORE, BACKUP):
            file.unlink(missing_ok=True)

    def kept(self) -> dict | None:
        """For the user's other machine."""
        if not self.known:
            return None
        numbers = lambda v: [round(float(x), 5) for x in v]  # noqa: E731
        return {"voice": numbers(self._mean), "shift": round(self.shift, 6), "only": self.only, "samples": [numbers(s) for s in self._samples], "own": self._own, "added": self._added}

    def mark(self) -> str:
        """Tells two voices apart without sending them."""
        return hashlib.sha256(json.dumps(self.kept()).encode()).hexdigest()[:16]

    def take_over(self, kept: dict):
        """The voice as the user's other machine learned it. The one from before stays next to it."""
        old = STATE.read_bytes() if STATE.exists() else b""
        if "samples" not in kept and self.known and np.allclose(kept["voice"], self._mean, atol=1e-4):  # from an older ARCON
            if self.only != bool(kept["only"]):
                self.set_only(bool(kept["only"]))
            return
        self._use(kept)
        if old:
            BEFORE.write_bytes(old)
        self.keep()

    def keep(self):
        for file in (STATE, BACKUP):
            new = file.with_suffix(".new")
            new.write_text(json.dumps(self.kept()), "utf-8")
            os.replace(new, file)

    def fits(self, heard: "Heard", lately: bool = False) -> bool:
        """Whether this is the user. The less was said, the less alike it has to be.

        lately: they talked a moment ago, so a word or two is probably theirs too.
        """
        alike = self.alike(heard)
        limit = 0.37 if heard.seconds >= 1.5 else 0.32 if heard.seconds >= 1.0 else 0.26
        if heard.seconds < 0.6:
            limit = 0.14 if lately else 0.22
        limit += self.shift
        logger.info(f"A voice like the user's by {alike:.2f}, needed {limit:.2f}, {heard.seconds:.1f}s of speech")
        return alike >= limit


def warm():
    """Load the model at the start if it will be needed."""
    if MODEL.exists() and STATE.exists():
        if voice.known and not BACKUP.exists():
            voice.keep()
        load()
        voice_of(np.random.default_rng(0).normal(0, 0.1, RATE).astype(np.float32))


voice = Voice()
# The home server and the PC each have a copy. This deletes the other one: (where it is, how).
other_copy: tuple[str, Callable[[], Awaitable[bool]]] | None = None

LEARN = re.compile(r"(?:learn|remember|get to know|memori[sz]e|save|train(?: on)?|record|study|register) (?:my|the sound of my) voice(?: again)?|(?:start )?voice training", re.I)
ONLY = re.compile(r"(?:only|just) (?:answer|listen to|respond to|react to|obey|talk to) (?:me|my voice)(?:,? (?:and )?(?:nobody|no one|not anyone|not anybody) else)?(?:,? (?:from now on|ever|please))?|(?:ignore|don't (?:answer|listen to|respond to)) (?:everyone|everybody|anyone|anybody|people|voices|the) ?(?:else|others?|other (?:people|voices))?|ignore other (?:people|voices)", re.I)
ALL = re.compile(r"(?:answer|listen to|respond to|talk to) (?:everyone|everybody|anyone|anybody|all of us|other people too|all voices)(?: again| too)?|(?:anyone|everyone|everybody) (?:can|may) talk to you|stop ignoring (?:everyone|everybody|others|other people|people)(?: else)?", re.I)
FORGET = re.compile(r"(?:forget|delete|remove|erase) (?:my voice(?: ?print)?|what my voice sounds like)", re.I)
WHO = re.compile(r"(?:(?:do you |can you )?(?:recogni[sz]e|know|hear) (?:me by my voice|my voice|who (?:i am|is talking))|do you (?:recogni[sz]e|know) me|is this my voice|who(?:'s| is) (?:talking|speaking)(?: to you)?|whose voice is this|do i sound like me)(?: now)?", re.I)
ENOUGH = 12  # seconds of speech


class Voices(Skill):
    """ "Learn my voice", "only answer me", "answer everyone", "forget my voice"."""

    def __init__(self, heard: Callable[[], Heard | None], tell: Callable[[dict], None]):
        super().__init__()
        self._heard, self._tell = heard, tell
        self._examples: list[Heard] | None = None  # while learning
        self._then_only = False

    @property
    def asked(self) -> bool:
        return bool(self.question) or self.learning

    @property
    def learning(self) -> bool:
        return self._examples is not None

    def plain(self, text: str) -> dict | None:
        request = bare(text)
        for pattern, do in ((LEARN, "learn"), (ONLY, "only"), (ALL, "all"), (FORGET, "forget"), (WHO, "who")):
            if pattern.fullmatch(request):
                return {"do": do}
        return None

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        if self.learning:
            return await self._example(turns[-1][1]), "", ""
        return await super().handle(turns, sure)

    async def _example(self, text: str) -> str:
        if re.fullmatch(r"\W*(stop|cancel|never ?mind|forget it|quit|not now|no)( (it|that|learning))?\W*", text, re.I):
            self._examples = None
            return "Okay, I stopped learning."
        if (heard := self._heard()) and heard.seconds >= 0.8:
            self._examples.append(heard)
        got = sum(e.seconds for e in self._examples)
        self._tell({"learning": min(round(got / ENOUGH, 2), 1)})
        if got < ENOUGH or len(self._examples) < 4:
            return next(self._nods)  # people pause in the middle of a story
        examples, self._examples = self._examples, None
        if not await asyncio.to_thread(voice.learn, [e.voice for e in examples]):
            return "Those didn't sound like one person to me. Say learn my voice to try again, somewhere quiet."
        if self._then_only:
            return self._only(True)
        self.question = {"do": "only"}
        self._tell({"voice": {"known": True, "only": voice.only}})
        return "I know your voice now. Should I ignore everyone else?"

    def _only(self, only: bool) -> str:
        voice.set_only(only)
        self._tell({"voice": {"known": voice.known, "only": only}})
        return "Okay, from now on I only answer you." if only else "Okay, I answer everyone."

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do = want["do"]
        if do == "only" and not voice.known and not want.get("yes"):  # it never begins to learn by itself
            self.question = want
            return "I don't know your voice yet. Shall I learn it now? You would talk to me for a little while.", ""
        if do == "learn" or do == "only" and not voice.known:
            self._then_only = do == "only"
            try:
                await asyncio.to_thread(load)
            except Exception as e:
                logger.warning(f"No voice model: {e!r}")
                return "I couldn't get the model that recognises voices. Is the internet working?", ""
            self._examples, self._nods = [], cycle(["Go on.", "And then?", "Keep going.", "I'm listening."])
            return "Okay. Just talk to me for a little while, for example about your day. I'll tell you when I have enough.", ""
        if do == "only":
            return self._only(True), ""
        if do == "all":
            return (self._only(False) if voice.known else "I already answer everyone."), ""
        if do == "who":
            heard = self._heard()
            if not voice.known:
                return "I haven't learned your voice yet. Say learn my voice.", ""
            if not heard:
                return "That was too short to tell.", ""
            return ("Yes, that's you." if voice.fits(heard) else "No, I don't know this voice."), ""
        if not voice.known and not other_copy:
            return "I don't know your voice yet, so there is nothing to forget.", ""
        if not want.get("yes"):
            self.question = want
            return "Should I forget your voice?", ""
        voice.forget()
        self._tell({"voice": {"known": False, "only": False}})
        if other_copy and not await other_copy[1]():
            return f"Forgotten here. There may be a copy on {other_copy[0]}, which I can't reach now. Ask me again when it's on.", ""
        return "Forgotten. I answer everyone now.", ""


def sound_from(data: bytes) -> np.ndarray:
    return np.frombuffer(data, np.int16).astype(np.float32) / 32768


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    load()
    print("The voice model is ready:", MODEL)
