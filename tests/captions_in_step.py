"""No word is on the page before it is heard. The loudspeaker is a stand-in that takes as long as a real one; nothing makes a sound."""

import asyncio
import json
import time

import numpy as np
import shared_path as base

import captions
from pipecat.frames.frames import EndFrame, InterruptionFrame, LLMFullResponseEndFrame, LLMFullResponseStartFrame, LLMTextFrame, TTSAudioRawFrame, TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import TransportParams

ok, RATE, LETTER = base.ok, 24000, 0.055  # the stand-in voice takes this long for a letter
heard: list[tuple[float, str]] = []  # when each word really begins to sound
shown: list[tuple[float, str]] = []
due: dict[int, list] = {}


class Voice(TTSService):
    written = None

    def __init__(self):
        super().__init__(push_start_frame=True, push_stop_frames=True, sample_rate=RATE, settings=TTSSettings(model=None, voice="x", language=None))

    async def run_tts(self, text, context_id):
        async for frame in captions.with_words(text, self.sound(text, context_id), written=self.written):
            yield frame

    async def sound(self, text, context_id):
        for word, weight in captions.weights(text):
            n = int(weight * LETTER * RATE)
            Voice.count += 1
            due[Voice.count] = word
            yield TTSAudioRawFrame(np.full(n, Voice.count, np.int16).tobytes(), RATE, 1, context_id=context_id)
            await asyncio.sleep(0.01)

    count = 0


class Loudspeaker(BaseOutputTransport):
    def __init__(self):
        super().__init__(TransportParams(audio_out_enabled=True, audio_out_sample_rate=RATE))
        self.last, self.free = 0, 0.0

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def write_audio_frame(self, frame):
        now = time.monotonic()
        for number in dict.fromkeys(np.frombuffer(frame.audio, np.int16).tolist()):
            if number > self.last:
                self.last = number
                heard.append((now, due[number]))
        self.free = max(self.free, now) + len(frame.audio) / 2 / RATE
        await asyncio.sleep(max(self.free - now, 0))
        return True


def tell(news):
    now = time.monotonic()
    shown.extend((now + ms / 1000, word) for word, ms in json.loads(json.dumps(news))["words"])


async def main():
    voice = Voice()
    voice.written = captions.Written()
    worker = PipelineWorker(Pipeline([voice, Loudspeaker(), captions.Shows(tell)]), params=PipelineParams(audio_out_sample_rate=RATE), idle_timeout_secs=None)
    from pipecat.workers.runner import WorkerRunner

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    going = asyncio.create_task(runner.run())
    await asyncio.sleep(0.5)
    answers = ["Your next meeting is at three, sir. It is with the bank.", "I have put milk, eggs and bread on your shopping list. Anything else you want to add before I close it?"]
    for text in answers:
        voice.written.add(text)
        await worker.queue_frames([LLMFullResponseStartFrame(), LLMTextFrame(text), LLMFullResponseEndFrame()])
        size = sum(len(a.split()) for a in answers[: answers.index(text) + 1])
        async with asyncio.timeout(40):
            while len(heard) < size:
                await asyncio.sleep(0.05)
        await asyncio.sleep(0.6)
    ok("every word is shown, in order", [w for _, w in shown] == [w for _, w in heard], (shown, heard))
    early = [round(h - s, 2) for (s, _), (h, _) in zip(shown, heard)]
    ok(f"no word stands there more than a blink before it sounds: at most {max(early):.2f} s early", max(early) < 0.25, early)
    ok(f"and none much later: at most {-min(early):.2f} s late", min(early) > -0.8, early)

    n, long = len(shown), "This is a long answer that the user is going to cut off in the middle, because they have heard enough of it already."
    voice.written.add(long)
    await worker.queue_frames([LLMFullResponseStartFrame(), LLMTextFrame(long), LLMFullResponseEndFrame()])
    before = len(heard)
    while len(heard) < before + 5:
        await asyncio.sleep(0.02)
    cut = time.monotonic()
    await worker.queue_frames([InterruptionFrame()])
    await asyncio.sleep(1)
    after = [w for t, w in shown[n:] if t <= cut]
    ok("what is cut off never shows", len(shown) - n < len(long.split()) / 2 and len(after) <= len(heard) - before + 2, (shown[n:], len(heard) - before))
    n = len(shown)
    await worker.queue_frames([TTSSpeakFrame("Good evening, sir.")])
    await asyncio.sleep(2)
    ok("a greeting is only spoken, as before", len(shown) == n and heard[-1][1] == "sir.", shown[n:])
    await worker.queue_frames([EndFrame()])
    await asyncio.wait([going], timeout=8)
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    raise SystemExit(bool(base.bad))


asyncio.run(main())
