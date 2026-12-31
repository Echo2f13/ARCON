"""Does ARCON stay silent for noise, hear real thanks and understand sentences? Straight into its hearing, nothing is played."""

import asyncio
import io
import json
import os
import re
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
VOICE = HERE.parent / "voice-test"
SOUNDS = HERE / "sounds"
RATE = 16000
sys.path.insert(0, str(VOICE))
os.environ["PATH"] = f"{VOICE / 'ollama/bin/lib/ollama/cuda_v12'};{os.environ['PATH']}"

from loguru import logger  # noqa: E402

logger.remove()
import ears  # noqa: E402
from pipecat.audio.vad.vad_analyzer import VADState  # noqa: E402

SPEAKERS = ["en-IN-NeerjaNeural", "en-IN-PrabhatNeural", "en-US-GuyNeural", "en-GB-SoniaNeural"]
THANKS = ["Thank you.", "Thanks.", "Thank you, ARCON.", "Okay, thank you so much.", "Thanks a lot."]
SENTENCES = [
    "Remind me at eight to call the bank.", "Add milk and eggs to my shopping list.", "Set the volume to thirty.", "Open WhatsApp and Notepad.",
    "What is the weather like tomorrow?", "Turn on the flashlight.", "Play some music by Coldplay.", "Close Chrome and lock the computer.",
    "How is my home server doing?", "Put a dentist appointment on Tuesday at three.", "Delete the reminder about the bank.", "What did we talk about yesterday?",
]  # fmt: skip


def read_wav(file: Path) -> np.ndarray:
    import av

    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    parts = [o.to_ndarray()[0] for f in av.open(str(file)).decode(audio=0) for o in resampler.resample(f)]
    return np.concatenate(parts).astype(np.float32) / 32768


async def spoken(text: str, speaker: str) -> np.ndarray:
    """A sentence by one of the free voices, made once and kept."""
    file = SOUNDS / "spoken" / f"{speaker}-{re.sub('[^a-z]+', '-', text.lower()).strip('-')}.mp3"
    if not file.exists():
        import edge_tts

        file.parent.mkdir(parents=True, exist_ok=True)
        for trial in range(5):  # the free service sometimes hangs up
            try:
                data = b"".join([c["data"] async for c in edge_tts.Communicate(text, speaker).stream() if c["type"] == "audio"])
                break
            except Exception:
                if trial == 4:
                    raise
                await asyncio.sleep(3 * (trial + 1))
        file.write_bytes(data)
    return read_wav(file)


# -- made noises: the same ones every time -----------------------------------------------------------------


def noises() -> dict[str, np.ndarray]:
    rng, long = np.random.default_rng(3), 60 * RATE
    t = np.arange(long) / RATE
    hiss = rng.standard_normal(long).astype(np.float32)
    low = np.convolve(hiss, np.ones(40) / 40, "same")
    low /= low.std()

    def bursts(every: float, make) -> np.ndarray:
        out, at = np.zeros(long, np.float32), 0.5
        while at < 59:
            piece = make()
            i = int(at * RATE)
            out[i : i + len(piece)] += piece[: long - i]
            at += every * rng.uniform(0.6, 1.4)
        return out

    def key():
        n = int(0.03 * RATE)
        return rng.standard_normal(n) * np.exp(-np.arange(n) / 90) * rng.uniform(0.1, 0.35)

    def cough():
        n = int(rng.uniform(0.25, 0.5) * RATE)
        x = np.convolve(rng.standard_normal(n), np.ones(6) / 6, "same") * np.exp(-np.arange(n) / (0.12 * RATE))
        return x / np.abs(x).max() * 0.5

    def knock():
        n = int(0.15 * RATE)
        return np.sin(2 * np.pi * rng.uniform(80, 180) * np.arange(n) / RATE) * np.exp(-np.arange(n) / 500) * 0.6

    def hum():  # a voice without words: tone with overtones that moves, as when somebody hums or sighs
        n = int(rng.uniform(0.3, 0.9) * RATE)
        pitch = np.cumsum(np.linspace(rng.uniform(100, 160), rng.uniform(100, 160), n)) / RATE * 2 * np.pi
        return sum(np.sin(k * pitch) / k**1.5 for k in range(1, 9)) * np.hanning(n) * 0.2

    chords = sum(np.sin(2 * np.pi * f * t) for f in (220, 277, 330, 440)) * (0.6 + 0.4 * np.sin(2 * np.pi * 2 * t)) * 0.08
    return {
        "silence": np.zeros(long, np.float32), "faint hiss": hiss * 0.002, "fan": low * 0.03, "loud fan": low * 0.12 + hiss * 0.01,
        "typing": bursts(0.18, key) + hiss * 0.002, "coughs": bursts(3, cough) + hiss * 0.002, "knocks": bursts(1.5, knock) + hiss * 0.002,
        "humming": bursts(2.5, hum) + low * 0.005, "chords": chords + hiss * 0.002, "fan and typing": low * 0.04 + bursts(0.25, key),
    }  # fmt: skip


def far(x: np.ndarray) -> np.ndarray:
    """From across a room with a fan."""
    rng, n = np.random.default_rng(5), 4800
    echo = rng.standard_normal(n) * np.exp(-np.arange(n) / 1100) * 0.28
    echo[0] = 1
    size = 1 << int(np.ceil(np.log2(len(x) + n)))
    y = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(echo, size), size)[: len(x) + 1600]
    fan = np.convolve(rng.standard_normal(len(y)), np.ones(24) / 24, "same")
    y /= np.sqrt((y[np.abs(y) > 0.01] ** 2).mean())
    return ((y + fan / fan.std() * 0.32) * 0.02).astype(np.float32)


# -- as in a call: first the part that notices speech, then the one that writes it down ------------------------


async def pieces(sound: np.ndarray) -> list[np.ndarray]:
    """What ARCON takes for speech, with the moment before it."""
    notices = ears.notices_speech()
    notices.set_sample_rate(RATE)
    data = (np.clip(sound, -1, 1) * 32767).astype(np.int16)
    step, start, found = RATE // 50, None, []
    for i in range(0, len(data), step):
        state = await notices.analyze_audio(data[i : i + step].tobytes())
        if state == VADState.SPEAKING and start is None:
            start = max(0, i - int((ears.BEFORE + 0.2) * RATE))
        elif state == VADState.QUIET and start is not None:
            found.append(data[start : i + step])
            start = None
    if start is not None:
        found.append(data[start:])
    return found


def words(text: str) -> list[str]:
    text = text.lower().replace("30", "thirty").replace(" 8", " eight").replace(" 3", " three")
    return re.sub(r"[^a-z' ]", " ", text).split()


def wrong_words(wanted: str, got: str) -> int:
    a, b = words(wanted), words(got)
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        p, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            p, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, p + (x != y))
    return d[-1]


async def main() -> dict:
    from faster_whisper import WhisperModel

    model = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
    hearing = SimpleNamespace(_model=model, my_words=lambda: [], taught=lambda text: text)
    took = []

    async def heard(sound: np.ndarray) -> list[str]:
        said = []
        for piece in await pieces(sound):
            began = time.perf_counter()
            said.append(ears.WholeSentences.understand(hearing, piece.tobytes()))
            took.append(time.perf_counter() - began)
        return said

    quiet = np.zeros(int(0.7 * RATE), np.float32)
    await heard(np.concatenate([quiet, await spoken(SENTENCES[0], SPEAKERS[0]), quiet]))  # the first one is slow
    took.clear()

    own = sorted(p for p in (SOUNDS / "room").glob("*") if p.suffix in (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm"))
    noise = noises() | {f"room: {p.stem}": read_wav(p) for p in own}
    false, noticed, minutes = {}, 0, 0.0
    for name, sound in noise.items():
        said = await heard(sound)
        noticed, minutes = noticed + len(said), minutes + len(sound) / RATE / 60
        if any(said):
            false[name] = [s for s in said if s]

    calls = [(t, s) for s in SPEAKERS for t in THANKS]
    missed = []
    for text, speaker in calls:
        got = " ".join(await heard(np.concatenate([quiet, await spoken(text, speaker) * 0.5, quiet]))).strip()
        if not re.search(r"\bthank", got, re.I):
            missed.append({"said": text, "by": speaker, "got": got})

    errors, total, bad = {"close": 0, "across a room": 0}, 0, []
    for text in SENTENCES:
        for speaker in SPEAKERS:
            clean = await spoken(text, speaker)
            total += len(words(text))
            for how, sound in (("close", clean * 0.5), ("across a room", far(clean))):
                pad = quiet if how == "close" else quiet + np.random.default_rng(1).normal(0, 0.002, len(quiet)).astype(np.float32)
                got = " ".join(await heard(np.concatenate([pad, sound, pad])))
                if n := wrong_words(text, got):
                    errors[how] += n
                    bad.append({"said": text, "by": speaker, "how": how, "got": got})
    took.sort()
    return {
        "noise minutes": round(minutes, 1), "own recordings": len(own), "taken for speech": noticed, "false words": sum(map(len, false.values())), "false": false,
        "thanks heard": len(calls) - len(missed), "thanks of": len(calls), "missed thanks": missed,
        "wrong words of 100": {how: round(100 * n / total, 1) for how, n in errors.items()}, "misheard": bad,
        "middle": round(took[len(took) // 2], 2), "slowest tenth from": round(took[int(len(took) * 0.9)], 2),
    }  # fmt: skip


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main()), ensure_ascii=False))
