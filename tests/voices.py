"""Does ARCON know its user among others: near, far, tired, loud, over a phone, and after a change of machine?

The voices are made ones, so this compares ways of remembering a voice; how well it knows a real person shows only in use.
Nothing is played, and the user's own voice is not touched.
"""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

FOLDER = Path(tempfile.mkdtemp())
os.environ["ARCON_VOICE_FILE"] = str(FOLDER / "voice.json")
os.environ.setdefault("OMP_NUM_THREADS", "4")
os.environ["ONNX_PROVIDER"] = "CPUExecutionProvider"
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "voice-test")]

import sound  # noqa: E402

import voiceprint  # noqa: E402

RATE, good, bad = 16000, 0, []
KOKORO = Path.home() / ".cache" / "pipecat" / "kokoro-onnx"
OTHERS = ("am_adam", "am_michael", "am_eric", "af_bella", "af_sarah", "af_nova", "bf_emma", "bm_george", "bm_lewis", "hf_alpha", "hm_omega", "hm_psi")


def ok(what: str, right: bool, more=""):
    global good
    good += right
    if not right:
        bad.append(what)
    print(f"{'ok ' if right else 'BAD'} {what}" + (f"   {more}" if not right else ""), flush=True)


def faster(x: np.ndarray, by: float) -> np.ndarray:
    """Quicker and higher, or slower and lower, as an excited or a tired voice is."""
    return np.interp(np.arange(0, len(x) - 1, by), np.arange(len(x)), x).astype(np.float32)


def phone(x: np.ndarray) -> np.ndarray:
    part = np.fft.rfft(x)
    hertz = np.fft.rfftfreq(len(x), 1 / RATE)
    part[(hertz < 300) | (hertz > 3400)] = 0
    return np.fft.irfft(part, len(x)).astype(np.float32)


MOODS = {"near": lambda x: x, "across the room": sound.far, "over a phone": phone, "tired": lambda x: faster(x, 0.94), "excited": lambda x: faster(x, 1.06), "tired and far": lambda x: sound.far(faster(x, 0.95))}


def strangers() -> list[np.ndarray]:
    if not KOKORO.is_dir():
        return []
    from kokoro_onnx import Kokoro

    model = Kokoro(str(next(KOKORO.glob("*.onnx"))), str(next(KOKORO.glob("*voices*"))))
    out = []
    for name in OTHERS:
        for text in ("Turn on the flashlight and open the front door.", "What did we talk about yesterday evening?"):
            x, rate = model.create(text, voice=name, speed=1.0, lang="en-us")
            out.append(np.interp(np.arange(0, len(x) - 1, rate / RATE), np.arange(len(x)), x).astype(np.float32))
    return out


async def main():
    said = {s: [await sound.spoken(t, s) for t in sound.SENTENCES] for s in sound.SPEAKERS}
    heard = {(s, mood): [voiceprint.listen(change(x)) for x in xs[5:]] for s, xs in said.items() for mood, change in MOODS.items()}
    others = [h for x in strangers() for h in (voiceprint.listen(x), voiceprint.listen(sound.far(x))) if h]
    totals = {way: [0, 0, 0, 0] for way in ("one average", "several samples")}
    worst = {}
    for user in sound.SPEAKERS:
        voice = voiceprint.Voice()
        assert voice.learn([voiceprint.voice_of(x) for x in said[user][:5]])
        for day in range(4):  # four days on which they talk to it in different ways
            mood = MOODS[("across the room", "tired", "over a phone", "excited")[day]]
            voice.add(voiceprint.listen(mood(np.concatenate(said[user][5:7]))), f"day {day}")
        ok(f"{user}: {len(voice._samples)} samples, {voice._own} of them taught", voice._own < len(voice._samples) <= voiceprint.MOST and voice._own >= 4)
        for way in totals:
            kept = voice._samples
            voice._samples = kept if way == "several samples" else []
            for (who, mood), those in heard.items():
                for h in (those[2:] if who == user else those):
                    if h.seconds >= 1.5:
                        fits, at = voice.fits(h), 0 if who == user else 2
                        totals[way][at] += fits
                        totals[way][at + 1] += 1
                        if who == user and way == "several samples":
                            right, all_ = worst.get(mood, (0, 0))
                            worst[mood] = right + fits, all_ + 1
            for h in others:
                if h.seconds >= 1.5:
                    totals[way][2] += voice.fits(h)
                    totals[way][3] += 1
            voice._samples = kept
        stranger = next(s for s in sound.SPEAKERS if s != user)
        before = len(voice._samples)
        for day in range(40):
            for h in heard[stranger, "near"]:
                voice.add(h, f"another day {day}")
        ok(f"{user}: another voice is never added", len(voice._samples) == before)
        voice.forget()
    for way, (yes, of, wrong, among) in totals.items():
        print(f"    {way}: the user known {yes}/{of}, somebody else let in {wrong}/{among}")
    print("    by mood:", ", ".join(f"{mood} {a}/{b}" for mood, (a, b) in worst.items()))
    yes, of, wrong, among = totals["several samples"]
    ok(f"known in {yes / of:.0%} of sentences", yes / of >= 0.95)
    ok(f"others let in: {wrong / among:.1%}", wrong / among <= 0.02)
    ok("at least as good as one average", yes >= totals["one average"][0])

    # -- keeping it
    voice = voiceprint.Voice()
    voice.learn([voiceprint.voice_of(x) for x in said["en-IN-PrabhatNeural"][:5]])
    voice.set_only(True)
    ok("known after a restart", voiceprint.Voice().mark() == voice.mark())
    voiceprint.STATE.write_text('{"voice": [0.1', "utf-8")
    ok("a broken file: the copy is used, and it is mended", voiceprint.Voice().mark() == voice.mark() and json.loads(voiceprint.STATE.read_text("utf-8"))["only"])
    voiceprint.STATE.unlink()
    ok("the file is gone: the copy is used", voiceprint.Voice().known)
    old = {k: voice.kept()[k] for k in ("voice", "shift", "only")}
    voice.take_over(old | {"only": False})
    ok("an older ARCON on the other machine sends no samples: they stay", len(voice._samples) >= 4 and not voice.only)
    voiceprint.STATE.write_text(json.dumps(old), "utf-8")
    ok("a voice kept by an older ARCON still works", voiceprint.Voice().fits(heard["en-IN-PrabhatNeural", "near"][3]))
    skill = voiceprint.Voices(lambda: None, lambda m: None)
    voiceprint.voice.forget()
    say = (await skill._do({"do": "only"}, [("user", "only answer me")]))[0]
    ok("it asks before it starts to learn", not skill.learning and "Shall I" in say)
    voice.forget()
    ok("forgotten means every copy", not [f for f in FOLDER.iterdir()], list(FOLDER.iterdir()))
    print(f"\n{good} right, {len(bad)} wrong")
    raise SystemExit(bool(bad))


asyncio.run(main())
