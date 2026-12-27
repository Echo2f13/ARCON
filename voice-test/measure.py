"""Call a running ARCON like a browser would, speak questions, and time the replies.

Run (while start.py is running):  uv run measure.py ["Edge Ryan"]
Delay = your last spoken sound until ARCON's first sound.
"""

import asyncio
import fractions
import io
import json
import statistics
import sys
import time
import wave

import av
import httpx
import numpy as np
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription

URL = "http://localhost:7870"
RATE = 48000
FRAME = RATE // 50
QUESTIONS = [
    "Hello, who are you?",
    "What is the capital of Japan?",
    "My favourite colour is green. Please remember that for this chat.",
    "What is my favourite colour?",
    "Why is the sky blue?",
]
LOUD = 300


async def spoken(text: str) -> np.ndarray:
    import edge_tts

    data = b"".join(
        [c["data"] async for c in edge_tts.Communicate(text, "en-IN-NeerjaNeural").stream() if c["type"] == "audio"]
    )
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    parts = [o.to_ndarray()[0] for f in av.open(io.BytesIO(data)).decode(audio=0) for o in resampler.resample(f)]
    pcm = np.concatenate(parts)
    loud = np.flatnonzero(np.abs(pcm) > LOUD)
    return pcm[loud[0] : loud[-1] + 1]


class Mic(MediaStreamTrack):
    kind = "audio"

    def __init__(self):
        super().__init__()
        self.pending = np.zeros(0, np.int16)
        self.n = 0
        self.start = time.perf_counter()
        self.ended = 0.0

    async def recv(self):
        await asyncio.sleep(max(0, self.start + self.n * 0.02 - time.perf_counter()))
        chunk, self.pending = self.pending[:FRAME], self.pending[FRAME:]
        if len(chunk):
            self.ended = time.perf_counter() + 0.02
        chunk = np.pad(chunk, (0, FRAME - len(chunk)))
        frame = av.AudioFrame.from_ndarray(chunk[None, :], format="s16", layout="mono")
        frame.sample_rate, frame.pts, frame.time_base = RATE, self.n * FRAME, fractions.Fraction(1, RATE)
        self.n += 1
        return frame


async def main() -> None:
    voice = sys.argv[1] if len(sys.argv) > 1 else "Kokoro George"
    clips = await asyncio.gather(*(spoken(q) for q in QUESTIONS))
    mic, pc = Mic(), RTCPeerConnection()
    pc.addTrack(mic)
    channel = pc.createDataChannel("chat")
    said, heard, recording, loud_at = [], [], [], []
    idle = asyncio.Event()

    @channel.on("message")
    def on_message(raw):
        m = json.loads(raw)
        kind, data = m.get("type"), m.get("data") or {}
        if kind == "user-transcription" and data.get("final"):
            heard.append(data["text"])
        elif kind == "bot-llm-text":
            said.append(data["text"])
        elif kind == "bot-stopped-speaking":
            idle.set()
        elif kind == "error":
            print("ERROR", data)

    @pc.on("track")
    def on_track(track):
        async def listen():
            resampler = av.AudioResampler(format="s16", layout="mono", rate=24000)
            while True:
                try:
                    frame = await track.recv()
                except Exception:
                    return
                for out in resampler.resample(frame):
                    pcm = out.to_ndarray()[0]
                    recording.append(pcm)
                    if np.abs(pcm).max() > LOUD:
                        loud_at.append(time.perf_counter())

        asyncio.ensure_future(listen())

    await pc.setLocalDescription(await pc.createOffer())
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{URL}/api/offer",
            json={"sdp": pc.localDescription.sdp, "type": "offer", "request_data": {"voice": voice, "test": True}},
        )
        r.raise_for_status()
    answer = r.json()
    await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))

    await asyncio.wait_for(idle.wait(), 40)  # "ARCON online."
    delays = []
    for question, clip in zip(QUESTIONS, clips):
        await asyncio.sleep(0.7)
        idle.clear(), said.clear(), heard.clear(), loud_at.clear()
        mic.pending = clip
        try:
            await asyncio.wait_for(idle.wait(), 45)
        except TimeoutError:
            print(f"NO REPLY to: {question}  heard={heard}")
            continue
        first = next((t for t in loud_at if t > mic.ended), None)
        if first:
            delays.append(first - mic.ended)
        print(f"{delays[-1] if first else -1:5.2f}s  heard: {' '.join(heard)!r}\n        reply: {''.join(said).strip()!r}")
    # Talk over a long answer: ARCON should go quiet.
    await asyncio.sleep(0.7)
    loud_at.clear()
    mic.pending = clips[-2]
    while not loud_at and time.perf_counter() - mic.start < 150:
        await asyncio.sleep(0.02)
    mic.pending = clips[-1]
    started = time.perf_counter()
    await asyncio.sleep(len(clips[-1]) / RATE)
    during = [t for t in loud_at if t > started]
    last = max(during, default=started) - started
    print(f"Interrupted: ARCON went quiet {last:.2f}s after you started talking")
    await pc.close()
    if delays:
        print(f"\n{voice}: median {statistics.median(delays):.2f}s, slowest {max(delays):.2f}s, {len(delays)}/{len(QUESTIONS)} answered")
    with wave.open("logs/last-call.wav", "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes(np.concatenate(recording).tobytes())


if __name__ == "__main__":
    asyncio.run(main())
