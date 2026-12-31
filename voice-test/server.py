"""ARCON voice server: browser audio <-> speech <-> OpenClaw brain."""

import asyncio
import io
import json
import os
import random
import re
import sys
import threading
import time
import uuid
import wave
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from datetime import date, datetime, timedelta
from functools import lru_cache, partial
from itertools import cycle
from pathlib import Path

import av
import ctranslate2
import edge_tts
import httpx
import numpy as np
import onnxruntime
import pipecat.services.kokoro.tts as kokoro_tts
import pipecat.services.whisper.stt as whisper_stt
import uvicorn
from fastapi import BackgroundTasks, Body, Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from loguru import logger
from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    ErrorFrame,
    Frame,
    InputAudioRawFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    TranscriptionFinalizedFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSSpeakFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.observers.user_bot_latency_observer import UserBotLatencyObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.kokoro.tts import KokoroTTSService
from pipecat.services.openclaw.client import OpenClawGatewayClient, collect_result
from pipecat.services.settings import TTSSettings
from pipecat.services.tts_service import TTSService
from pipecat.services.whisper.stt import WhisperSTTService
from pipecat.processors.frameworks.rtvi import RTVIObserverParams
from pipecat.processors.frameworks.rtvi import models as RTVI
from pipecat.utils.time import time_now_iso8601
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.request_handler import (
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.turns.user_start import BaseUserTurnStartStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies
from pipecat.utils.text.base_text_aggregator import Aggregation, TextType
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator
from pipecat.workers.runner import WorkerRunner
from starlette.middleware.trustedhost import TrustedHostMiddleware

import elsewhere  # noqa: I001 (before everything that needs Windows)
import agenda
import board
import hands
import handy
import glance
import applications
import butler
import captions
import card
import catchup
import coach
import alerts
import announce
import outside
import settings
import comingpage
import council
import selfcheck
import week
import wordbook
import homelab
import keeper
import label
import locked
import lookup
import manner
import moments
import routines
import runner
import music
import names
import phone
import places
import research
import roomy
import rough
import share
import skills
import standin
import swift
import tasks
import tidy
import tongues
import unchecked  # noqa: F401 (why some actions have no look)
import voiceprint
import wake
import writing
from alerts import Alerts
from agenda import Agenda
from agenda import book as agenda_book
from apps import Apps, list_apps
from apps import find as find_app
from browse import Browse
from claude_app import Claude
from day import Briefing, Day
from day import calendar as calendars
from ears import AGAIN, ANSWERS, CALLS as CALLED, Patient, WholeSentences, notices_speech, quicker_on_a_processor, replace_pieces
from files import Files, keep_scanning
from filing import Filing
from followup import heard_right, points_back
from fullspeed import full_speed
from handy import Handy
from jam import Jam, watch_jam
from jobs import Jobs, desk, unfinished
from lookup import decide, keep_private, weather, with_facts, with_time
import hearing
import interpret
import talks
from counts import Counts
from counts import names as counted
from memory import CALLS, Memory, keep_call
from messages import Messages
from money import Money
from music import Music, duck
from news import News
from notes import Notes
from obs import Recorder, put_back
from pc import Computer, full_screen, gauges
from phone import Phone
from papers import Papers
from places import Places
from reader import Reader
from reminders import Reminders, comes_on
from repos import Repos
from research import Research
from routines import Routines
from screen import Screen
from screen import warm as warm_eyes
from second_thoughts import cleaned, meant
from settings import Settings
from skills import REQUEST, bare, on_com
from spotify import Spotify
from standin import stand
from talk import Talk
from tasks import MORE, Crew, Work, desk as work_desk
from tongues import Tongues
from verdict import verdict
from videos import Videos
from documents import Documents
from writing import Writing
from voiceprint import Heard, Voices, listen, sound_from, together
from voiceprint import voice as users_voice
from voiceprint import warm as warm_voiceprint
from wake import STOP, Attention, Listening, called, kept_mode
from windowing import Dictation, Windowing

ON_PC = elsewhere.ON_PC
if not ON_PC:  # on the home server: the PC does what needs Windows
    import far
    import push

    far.take_over()
    Browse, Jam, Spotify, Music, Recorder, Computer = map(far.on_pc, (Browse, Jam, Spotify, Music, Recorder, Computer))
    Jobs, Repos, Reader, Screen, Files, Filing, Windowing, Settings, Messages, Papers, Alerts, Videos, Documents, Apps, Claude = map(far.on_pc, (Jobs, Repos, Reader, Screen, Files, Filing, Windowing, Settings, Messages, Papers, Alerts, Videos, Documents, Apps, Claude))
    duck, gauges = far.Duck(), far.gauges

ROOT = Path(__file__).resolve().parent
# Speech recognition runs on the NVIDIA card with the CUDA files Ollama ships.
CUDA_DIR = ROOT / "ollama" / "bin" / "lib" / "ollama" / "cuda_v12"
if CUDA_DIR.is_dir():
    os.environ["PATH"] = f"{CUDA_DIR};{os.environ['PATH']}"
USE_GPU = CUDA_DIR.is_dir() and ctranslate2.get_cuda_device_count() > 0
# Measured in README.md, "How well it hears". Without a card the bigger one takes as long as a 30-second sentence of the smallest.
STT_MODEL = os.environ.get("ARCON_STT", "large-v3-turbo" if USE_GPU else "small.en")
if not USE_GPU:
    quicker_on_a_processor()
# Label shown on the page -> (engine, voice id)
VOICES = {
    "Kokoro George": ("kokoro", "bm_george"),
    "Kokoro Emma": ("kokoro", "bf_emma"),
    "Kokoro Michael": ("kokoro", "am_michael"),
    "Edge Christopher": ("edge", "en-US-ChristopherNeural"),
    "Edge Ryan": ("edge", "en-GB-RyanNeural"),
    "Edge Prabhat": ("edge", "en-IN-PrabhatNeural"),
}
DEFAULT_VOICE = "Kokoro George"
MAIN_CHAT = "agent:main:main"
# Phrases that claim a search. If none was made, the model only pretended.
OFFERS_SEARCH = re.compile(
    r"\b(?:not sure|don't (?:know|have|remember)|no idea|can't say|offhand|couldn't)\b.*\b(?:would you like|do you want|want|shall i|should i|i can|i could)\b(?: me to)? (?:look (?:it|that|them|this) up|look up|check|search|find out)\b(?! (?:your|the (?:pc|battery|calendar|list)))",
    re.I | re.S,
)
STILL_ON_IT = re.compile(r"\b(?:still|being) (?:working|worked|going|running|looking|planning|researching)\b|\b(?:in the background|(?:let you know|tell you|be back) (?:when|once|as soon as))\b", re.I)
CLAIMS_SEARCH = re.compile(
    r"\b(let me (check|look|search)|(I'll|I will|I need to) (check|look|search)|checking"
    r"|could(n't| not) (find|look)|my search|search results)\b",
    re.IGNORECASE,
)
# Seconds without a word from the brain before ARCON says "One moment."
SLOW = 3.0
# Phrases that say a reminder was saved. If none was, the user would wait for it in vain.
CLAIMS_REMINDER = re.compile(
    r"\b((I'll|I will) (remind|wake) you|(reminder|alarm|timer) (is|has been|was) (set|saved)"
    r"|(I've|I have) (set|saved|added) (a|an|your|the|that) (reminder|alarm|timer))\b",
    re.IGNORECASE,
)
# The same for what ARCON's own code does: opening apps, playing music.
NO_TOPIC = set("what how why who which the and but you your yours think thought thoughts opinion say about that this them would should could can will did does was are have any idea ideas honestly really mean means recommend suggest advice for better best one now then tell then okay".split())
DOERS = {"Phone", "Music", "Spotify", "Jam", "Recorder", "Computer", "Notes", "Apps", "Browse", "Files"}  # abilities that change something, not only tell something
CLAIMS_DONE = re.compile(
    r"(^|[.!] )(your |the )?(\w+ )?(volume|sound|brightness|music|reminder|alarm|timer|wi-?fi|bluetooth|mic(rophone)?|speed|file|folder|window|app|queue|list|note|recording|message|event)s? "
    r"((is |are )?now |(has|have) been |back )?(back to|to normal|set (to|for)|turned (up|down|on|off)|paused|stopped|muted|unmuted|closed|opened|restored|reset|cancell?ed|deleted|removed|saved|moved|renamed|sent|added|normal)\b|"
    r"((^|[.!] )(now )?|\b(I'm|I am) (now )?)(opening|closing|launching|playing|pausing|muting|locking|restarting|shutting|turning|switching)\b"
    r"|\b(I've|I have|I'll|I will) (now |just |go ahead and )?(open(ed)?|closed?|launch(ed)?|paused?|resumed?|mute[d]?|lock(ed)?|turn(ed)?|switch(ed)?|set (the|your|up)|cancel(l?ed)?|removed?|deleted?|add(ed)?|saved?|moved?|changed?|updated?|play(ed)?"
    r"|start(ed)?|stop(ped)?|cop(y|ied)|schedul(e|ed)|book(ed)?|creat(e|ed)|keep (watching|track|an eye)|let you know|tell you when|make a note|write (it|that) down)\b"
    r"|\bI (just |also |now |already )?(deleted|moved|renamed|copied|zipped|removed|added|saved|set|cancell?ed|closed|opened|turned|switched|changed|typed|sent|created|booked|stopped|started|kept)\b"
    r"|\b(added|noted|ticked|removed)\b.*\b(list|to-?do|notes?)\b"
    r"|\blet me (now |just |go ahead and )?(open|close|play|pause|start|stop|set|turn|switch|add|save|send|move|delete|remove|mute|lock|restart) \w"
    r"|\b(I'll|I will|I've|I have|I'm|I am) (now |just |go ahead and )?(slow(ed|ing)?|speed(ing)?|sped|lower(ed|ing)?|rais(e|ed|ing)|dim(med|ming)?|skip(ped|ping)?|queu(e|ed|ing)|call(ed|ing)?|dial(l?ed|l?ing)?|text(ed|ing)?|messag(e|ed|ing)|e-?mail(ed|ing)?|send(ing)?|sent|order(ed|ing)?|buy(ing)?|bought|pay(ing)?|paid|put(ting)? (on|it on)|print(ed|ing)?|upload(ed|ing)?|download(ed|ing)?|install(ed|ing)?) (?!you (a|an|the)\b)\w"
    r"|\b(I'm|I am) (still |now |currently )?(working on|running|searching|building|testing|looking (for|into|up)|checking)\b|\b(I'll|I will) (now |first )?(look (for|into)|run|search|find|check)\b|(^|[.!] )(still )?(searching|looking|running) (for|into|the|your)\b"
    r"|\blet me (just |quickly |now )?(open|close|launch|play|pause|mute|set|add|start|stop|switch|turn|remove|delete|move|save|cancel)\b",
    re.IGNORECASE,
)
THANKS = re.compile(r"\W*(?:(?:okay|ok|oh|ah|great|perfect|nice|cool|good|alright|awesome|wonderful|yes|yeah|no)[\s,.!]+)*(?:thanks|thank you|thank u|thx|cheers)(?: (?:a lot|so much|very much|a ton|man|mate|buddy|arcon|for (?:that|this|it|your help|the help)))*\W*(?:arcon\W*)?", re.I)
# A timer that needs no reading.
LENGTH = r"(?:(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty[- ]five|half an) (?:seconds?|minutes?|hours?)|half an hour)"
TIMER = re.compile(rf"(?:set |start |put on )?(?:an? )?(?:(?:{LENGTH})[- ]timer|timer (?:for |of )?(?:{LENGTH}))", re.I)
# What asks for something to be done or looked up, so the brain need not start before that is known.
TO_DO = re.compile(
    r"(open|close|quit|start|stop|launch|switch|find|search|google|look|read|add|set|remind|wake|turn|play|pause|lock|run|check|put|take|note|save|remove|delete|clear|mute|unmute"
    r"|resume|skip|next|cancel|copy|queue|record|show|move|change|go|make it|make a|make the|research|compare|keep)\b"
    r"|.*\b(remind|alarm|timer|weather|temperature|forecast|news|headlines|price|prices|score|who won|latest|my (list|notes|calendar|reminders))\b",
    re.I,
)
# Longest silence before ARCON answers when it isn't sure you have finished.
MAX_PAUSE = float(os.environ.get("ARCON_MAX_PAUSE", "0.8"))

full_speed(os.getpid())

# The voice runs on the card too.
if USE_GPU:
    onnxruntime.preload_dlls()
    onnxruntime.set_default_logger_severity(3)
    os.environ.setdefault("ONNX_PROVIDER", "CUDAExecutionProvider")

roomy.lean_voice(USE_GPU)

# The voice always runs on one thread of its own. The card's library sets itself up again for every new
# thread, and Kokoro takes another one for each sentence: 0.6 s in a call instead of 0.15 s.
_voice_thread = ThreadPoolExecutor(1, "voice")
_create_batch = kokoro_tts.Kokoro._create_batch


def _on_voice_thread(*args, **kwargs):
    if threading.current_thread().name.startswith("voice"):
        return card.first(_create_batch, *args, **kwargs)
    return _voice_thread.submit(card.first, _create_batch, *args, **kwargs).result()


kokoro_tts.Kokoro._create_batch = _on_voice_thread
if not ON_PC:
    kokoro_tts.Kokoro._create_batch = far.speak_on_pc(_on_voice_thread, [name for engine, name in VOICES.values() if engine == "kokoro"])
    whisper_stt.WhisperModel = far.ears(whisper_stt.WhisperModel)
    interpret.far_ears = far.hear_two
    hands.pc_there = lambda: far.pc.quick

# Both services load their model on every new connection; share one copy instead.
kokoro_tts.Kokoro = lru_cache(kokoro_tts.Kokoro)
whisper_stt.WhisperModel = lru_cache(whisper_stt.WhisperModel)


def unsaid(said: str, final: str) -> str:
    """The end of the final answer that was not streamed, ignoring differences in spacing."""
    i = 0
    for char in said:
        if char.isspace():
            continue
        while i < len(final) and final[i].isspace():
            i += 1
        if i == len(final) or final[i] != char:
            return ""
        i += 1
    return final[i:]


class Gateway(OpenClawGatewayClient):
    """OpenClaw client that also notices web searches and history summaries."""

    def __init__(self, session_key: str, on_summary=None, on_search=None):
        super().__init__(
            url=os.environ["ARCON_GATEWAY_URL"],
            token=os.environ["ARCON_GATEWAY_TOKEN"],
            session_key=session_key,
            run_timeout=180,
        )
        self.tidies = False  # it is the one that shortens the chat
        self._on_summary = on_summary
        self._on_search = on_search
        self._summary_run = None
        self._summary_over = asyncio.Event()
        self._summary_over.set()

    @property
    def summarising(self) -> bool:
        return not self._summary_over.is_set()

    async def summary_over(self):
        await asyncio.wait_for(self._summary_over.wait(), 120)

    async def start(self, message, *, session_key=None):
        if not self.tidies and (session_key or self.session_key) == tidier.key:
            await tidier.stop()
        return await super().start(message, session_key=session_key)

    async def _request(self, method, params=None):
        if method == "connect":
            # Without this OpenClaw does not report when a search starts.
            params = {**params, "caps": ["tool-events"]}
        return await super()._request(method, params)

    def _dispatch(self, frame):
        payload = frame.get("payload")
        if frame.get("type") == "event" and isinstance(payload, dict):
            data = payload.get("data") or {}
            if (
                self._on_search
                and payload.get("stream") == "tool"
                and data.get("phase") == "start"
                and payload.get("runId") in self._runs
            ):
                self._on_search()
            if payload.get("stream") == "compaction" and data.get("phase") == "start" and not tidier.running:  # that one stops by itself
                self._summary_run = payload.get("runId")
                self._summary_over.clear()
                if self._on_summary:
                    self._on_summary()
            elif payload.get("runId") == self._summary_run and (
                payload.get("stream") == "compaction"
                or payload.get("state") in ("final", "aborted", "error")
            ):
                self._summary_over.set()
        super()._dispatch(frame)


def tidying(session_key: str) -> Gateway:
    client = Gateway(session_key)
    client.tidies = True
    return client


tidier = tidy.Tidier(MAIN_CHAT, tidying)


def kept_private(record: dict) -> bool:
    """Leaves out what was heard before it is known whether it was said to ARCON. The brain logs what was."""
    return not record["message"].startswith("Transcription: [") and not ("TTS [" in record["message"] and label.CODE.search(record["message"]))


logger.remove()
logger.add(sys.stderr, level="DEBUG", filter=kept_private)


recorder = Recorder()  # for all calls: a recording goes on when a call ends


rough.working = work_desk.busy_with
places.home_city = lookup.home = lambda: memory.home


def abilities() -> list:
    """What ARCON's own code can do, in the order in which it is asked."""
    if not ON_PC:
        far.new_call()
    window, papers = Windowing(), Papers()
    talks.on_forget = lambda: setattr(memory, "forgot", True)
    talks.open_now = lambda: {brain.record.stem for brain in calls if brain.record}
    others = [glance.Glance(lambda: memory.home), talks.Talks(), manner.Manner(), applications.Applications(), homelab.HomeServer(), butler.Butler(), council.Council(), keeper.Keeper(), coach.Coach(), wordbook.Wordbook(), selfcheck.SelfCheck(), week.Week(), Claude(), Browse(), Jam(), Spotify(), Music(), recorder, Computer(), Day(briefing), Agenda(), Routines(), Notes(), Jobs(), Repos(), Research(), Reader(), Screen(), Files(), Filing(), window, Dictation(window), Settings(), Places(), Money(), News(), Counts(), Messages(), Alerts(), Videos(), Documents(), Tongues(), Handy(), papers, Writing(papers), outside.Outside(), Apps()]
    recorder.question = None  # nobody can answer the last call's question any more
    handset = Phone()
    handset.others = {type(s).__name__: s for s in others}
    return [handset, rough.Rough(lambda text: any(s.knows(text) for s in others)), *others]


async def look_around(note: str = "", device: str = "") -> tuple[str, list[dict]]:
    """What hands.py has to know besides the conversation, and the reminders its numbers are about. device: the one they speak to."""
    (facts, _), (jobs, told) = await asyncio.gather(memory.read(), reminders.listed())
    writing.known = facts
    plans = rough.book.plans()
    more = "\n\n".join(filter(None, [agenda_book.text(datetime.now()), routines.book.text(), handy.running(), plans and f"What ARCON will do later by itself:\n{plans}", work_desk.text(), counted(), keeper.for_brain(), note]))
    return hands.about_now(facts, told, memory.home, more, device=device), jobs


async def go_on_after_restart():
    """Take up the work that a restart cut off."""
    for _ in range(20):
        await asyncio.sleep(6)  # the PC may connect meanwhile
        try:
            await look_around()
            return await work_desk.resume(look_around, lambda: memory.home)
        except Exception as e:
            logger.warning(f"Not ready to go on with earlier work yet: {e!r}")


async def by_itself(able: list, command: str, sure: bool) -> str:
    """Do a request while nobody is there to answer a question; returns what there is to say. sure: they said yes to it."""
    if not sure:
        try:
            now, jobs = await look_around("The user planned this earlier, and now it is time for it. They are not there to answer a question.")
            turns = [("user", command)]
            steps = await hands.plan(turns, now, MORE, {"ask", "later"}, 10)
            if any(s.tool != "talk" for s in steps):
                crew = Crew(able, reminders)
                work = Work(crew, command, turns, steps, jobs, now, memory.home, aside=True)
                work.told = True
                await work.run()
                asked = any(s.asked for s in able)
                crew.dropped()
                return f"I had to ask you first, so I didn't do this: {command}." if asked else " ".join(text for text, _ in work.untold)
        except Exception as e:
            logger.warning(f"Read the old way: {e!r}")
    said, left, before = [], command, ""
    while left and left != before:
        before = left
        for skill in sorted(able, key=lambda s: not s.knows(left)):
            try:
                reply, rest, _ = await skill.handle([("user", left)])
                if skill.asked:
                    answer = await skill.handle([("user", left), ("user", "Yes." if sure else "No.")])
                    reply = answer[0] if sure else f"I had to ask you first, so I didn't do this: {left}."
            except elsewhere.NotHere:
                reply, rest = far.AWAY, ""
            except Exception as e:
                logger.warning(f"{type(skill).__name__} could not do it alone: {e!r}")
                continue
            if reply:
                said.append(reply)
            left = rest
            if not left:
                break
    if left:
        said.append(f"You wanted this now: {left}.")
    return " ".join(said)


class OpenClawBrain(FrameProcessor):
    """Sends what the user said to OpenClaw and streams the answer into speech.

    OpenClaw keeps the conversation history, so only the newest message is sent.
    """

    def __init__(self, session_key: str):
        super().__init__()
        self._client = Gateway(
            session_key, on_summary=self._ask_for_patience, on_search=self._searching
        )
        self.chat = session_key
        self._keeps = session_key == MAIN_CHAT or "keeper" in session_key  # whether the keeper reads along
        self._reading: asyncio.Task | None = None
        self.quiet = False  # answer on the screen only
        self._silent = False  # whether the answer being given is not spoken
        self._typed = False  # whether the newest message was typed
        self.written: captions.Written | None = None  # for the words on the page
        self._last_said = -999.0  # when ARCON last stopped talking
        self._did = 0.0  # when the last request was carried out
        self._cut_in = False  # whether ARCON was talking when the user began
        self._spoke = False  # whether the newest message was spoken, not typed
        self.asked_to_wait = False
        self.news: list[str] = []  # what the brain has not heard about yet
        self._hello: asyncio.Task | None = None  # the silent note that starts a call
        # What ARCON's own code does, asked in this order. Each takes its part of a message.
        self.attention = Attention(lambda state: self.tell({"attention": state}))
        self.tell: Callable[[dict], None] = lambda news: None  # sends something to the page
        self.show: Callable[[str, bool], None] = lambda text, final: None  # shows the page what is being heard
        self.ears: WholeSentences | None = None
        self.patient: Patient | None = None
        self._mannered = False  # whether the brain knows in this call what they want to be called
        self._sounds: list[Heard] = []  # the voices in the newest message
        self._voice_now: Heard | None = None
        self._user_at = -999.0  # when the user's own voice was last heard
        self._unsure = False  # whether the newest message was too short to tell who said it
        self.voices = Voices(lambda: self._voice_now, lambda news: self.tell(news))
        self.listening = Listening(self.attention)
        self._skills = [self.voices, self.listening, *abilities()]
        self.phone = next(s for s in self._skills if isinstance(s, Phone))
        self._crew = Crew(self._skills, reminders)
        self._work: Work | None = None  # the newest message that needed something done or looked up
        self._doing: asyncio.Future | None = None  # a plain request that is being carried out
        self._ear: bytearray | None = None  # what the microphone hears while ARCON listens to a song
        self._ear_rate = 16000
        self._lost_words = ""  # how the answer began that was not spoken
        self.locked = locked.Locked()  # whether the phone they speak to is locked
        self._took_back = False  # whether they said "stop" before their last request was answered
        self.reader = next(s for s in self._skills if isinstance(s, Reader))
        self._dictation = next(s for s in self._skills if isinstance(s, Dictation))
        self.voice_ends = 0.0  # when everything spoken so far has been heard
        self.talk = Talk(lambda text: any(s.knows(text) for s in self._skills))
        self.record: Path | None = None  # where this call is kept until it is learned from
        self._started = datetime.now()
        self._user_talking = self._bot_talking = False
        self.heard = time.monotonic()  # when somebody last spoke in this call
        self._said = ""  # what this answer has said so far
        self._line = ""  # the same, for the conversation the app shows
        self._new_part = False  # a search came between two parts of the answer
        self._space = False  # the next words follow something already said
        self._searched = False
        self._made_true, self._made_true_at = (0, ""), 0.0  # the message for which a claim was made true, and when
        self._search_lines = cycle(["Let me check.", "Looking that up.", "Let me look."])
        self._reply = ""  # everything said to the user's newest question
        self._left = ""  # what is still to do of a request with several parts
        self._run: asyncio.Task | None = None  # gives the OpenClaw run being answered
        self._task: asyncio.Task | None = None
        self._ready: asyncio.Task | None = None  # must finish before the next answer

    @property
    def summarising(self) -> bool:
        return self._client.summarising

    def _ask_for_patience(self):
        # Only when someone is waiting for an answer, not while the greeting plays.
        waiting = self._task and not self._task.done()
        if waiting and not self._said and not self.asked_to_wait:
            self.asked_to_wait = True
            self._say_meanwhile("One moment.")

    def _say_meanwhile(self, text: str):
        if self._silent:
            return
        # Kept out of the conversation: it is not an answer to what the user said.
        self.create_task(self.push_frame(TTSSpeakFrame(text, append_to_context=False)))

    def _searching(self):
        self._new_part = self._searched = True
        # The model sometimes announces the search itself; once is enough.
        if self._task and not self._task.done() and not self._said and not self.asked_to_wait:
            self.asked_to_wait = True
            self._say_meanwhile(next(self._search_lines))

    def get_ready(self):
        """Load the model and this chat's history while the greeting plays.

        Without this, the first question waits several seconds for it.
        """
        self._ready = self.create_task(self._get_ready())
        asyncio.ensure_future(self._warm_spare())
        if memory.home:  # the question asked most; it is then answered without waiting for the internet
            asyncio.ensure_future(weather(memory.home))

    async def _warm_spare(self):
        """While the PC is off, the server's own graphics card reads the user's notes. It needs 15 s to load the model."""
        if not ON_PC and not far.pc.on:
            await lookup.warm_spare()

    async def _wait_until_ready(self):
        await asyncio.wait([self._ready], timeout=0 if self._client.summarising else 0.4)
        if self._client.summarising:
            self._ask_for_patience()
        elif self._hello and not self._ready.done():
            # The cloud sometimes stalls on that first note. The question must not wait behind it.
            logger.info("Not waiting for the brain to get ready")
            await self._abort(self._hello)
        await asyncio.wait([self._ready])

    async def _get_ready(self):
        try:
            await decide([("user", "Hello.")], patience=60)  # it may have left the card since the last call
            note = "(The voice call just connected and the user has been greeted. They have not spoken yet, and nobody hears this answer. Say one dry sentence to yourself, as the butler you are, about waiting for them.)"
            self._hello = self.create_task(self._client.start(note))
            await collect_result(self._client.events(await self._hello))
        except Exception as e:
            logger.warning(f"Could not get the brain ready early: {e}")

    async def setup(self, setup):
        await super().setup(setup)
        await self._client.setup(setup.task_manager)
        await self._client.connect()

    async def cleanup(self):
        await self._stop()
        if self._ready and not self._ready.done():
            await self.cancel_task(self._ready)
        await self._client.cleanup()
        await super().cleanup()

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            await self._stop()
            if whole := self._heard_again(frame.context):
                self.talk.retold()
            turns = spoken_turns(frame.context)
            if turns and turns[-1][0] == "user" and self._spoke:
                self._voice_now, self._sounds = together(self._sounds), []
                stranger = self._stranger()
                if stranger:
                    request = None
                elif self.voices.learning:
                    request = turns[-1][1]
                else:
                    known = lambda text: any(s.knows(text) for s in self._skills)  # noqa: E731
                    wrongly = self.attention.mistaken(turns[-1][1], known)
                    request = None if wrongly else self.attention.meant(turns[-1][1], known)
                    if wrongly:
                        self.tell({"bye": True})
                self.show(turns[-1][1], True)
                self.tell({"meant": request is not None, "stranger": stranger, "again": whole})
                if request is None:  # forget it: it was said to somebody else
                    messages = frame.context.get_messages()[:-1]
                    if self._unsure and messages and messages[-1].get("role") == "user":
                        messages.pop()  # their "Hey ARCON" was too short to tell whose it was
                        self.talk.forget_last()
                    frame.context.set_messages(messages)
                    self._spoke = self._unsure = False
                    return
                self._unsure = users_voice.known and users_voice.only and not self._voice_now
                logger.info(f"Heard: {turns[-1][1]}")
                turns[-1] = ("user", request)
            if turns and turns[-1][0] == "user":
                self.asked_to_wait = False
                self._said, self._searched, self._space = "", False, False
                self._silent, typed, self._spoke = self.quiet, not self._spoke, False
                self._typed = typed
                newest = turns[-1][1]
                turns, new = self.talk.take(turns, typed)
                if new and self.record:
                    board.conversation.add("You", newest, whole)
                self._took_back = False
                if new and self.talk.added and not self.talk.done_before and STOP.fullmatch(newest.strip()):
                    # "Look into flights to Goa ..." "Stop." They no longer want an answer to that.
                    self.talk.text, turns[-1] = newest, ("user", newest)
                    self._took_back = bool(re.search(r"\b(stop|cancel|never ?mind|enough|skip)\b", newest, re.I))
                work = self._work if self._work and not self._work.told else None
                if new:
                    self._reply = ""
                    if work and self.talk.added:  # it was only the first half of what they want; the whole is read again
                        work_desk.stop(work)
                # A noise cut in: what was done already is said again, not done again.
                again = self.talk.done and not new
                going = work and work.status == "running" and not new
                self._task = self.create_task(self._go_on(work) if going else self._read_aloud() if again and self.reader.cut_off else self._repeat() if again else self._answer(turns))
                if self.record:
                    keep_call(self.record, self._started, self.theirs(turns))  # in case ARCON stops mid-call
            return
        if isinstance(frame, BotStartedSpeakingFrame):
            self._bot_talking = True
            self.talk.reply_starts()
        if isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_talking, self._last_said = False, time.monotonic()
            self.attention.answered()
        if isinstance(frame, UserStoppedSpeakingFrame):
            self._user_talking = False
        if isinstance(frame, UserStartedSpeakingFrame):
            self._cut_in = self._bot_talking  # "stop it" is then about ARCON's talking
            self._user_talking = self._spoke = True
            self.heard = time.monotonic()
            self.talk.user_starts()
        if isinstance(frame, (InterruptionFrame, EndFrame, CancelFrame)):
            await self._stop()
            if self._line:  # they talked over the rest
                board.conversation.add("ARCON", self._line)
                self._line = ""
        # Music would drown out both sides of the talk. But the singer is not the user.
        if isinstance(frame, BotStartedSpeakingFrame) or isinstance(frame, UserStartedSpeakingFrame) and not self.attention.needs_name:
            duck.down()
        elif isinstance(frame, (UserStoppedSpeakingFrame, BotStoppedSpeakingFrame)):
            duck.up(4 if self._task and not self._task.done() else 1.5)
        elif isinstance(frame, (EndFrame, CancelFrame)):
            duck.up(0)
        await self.push_frame(frame, direction)

    async def push_frame(self, frame: Frame, direction: FrameDirection = FrameDirection.DOWNSTREAM):
        if isinstance(frame, (LLMTextFrame, LLMFullResponseStartFrame, LLMFullResponseEndFrame)):
            frame.skip_tts = self._silent
            if self.written and isinstance(frame, LLMTextFrame) and not self._silent:
                self.written.add(frame.text)
            if self.record and direction == FrameDirection.DOWNSTREAM:
                self._line += frame.text if isinstance(frame, LLMTextFrame) else ""
                if isinstance(frame, LLMFullResponseEndFrame):
                    board.conversation.add("ARCON", self._line)
                    self._line = ""
            if self._silent and isinstance(frame, LLMFullResponseEndFrame):
                self.talk.over()  # read, not heard: the next message is a new one
        await super().push_frame(frame, direction)

    def theirs(self, turns: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """The talk without what was said to a locked phone, which need not have been the user."""
        kept, strange = [], False
        for role, text in turns:
            strange = text in self.locked.heard if role == "user" else strange
            if not strange:
                kept.append((role, text))
        return kept

    def hear(self, sound: Heard):
        self._sounds.append(sound)

    @staticmethod
    def _heard_again(context: LLMContext) -> bool:
        """They went on before they had an answer, and the whole was heard again: it takes the place of the first half."""
        messages = [*context.get_messages()]
        last = messages[-1] if messages else None
        if not isinstance(last, dict) or last.get("role") != "user" or AGAIN not in str(last.get("content")):
            return False
        messages[-1] = {**last, "content": last["content"].replace(AGAIN, "").strip()}
        before = next((i for i in range(len(messages) - 2, -1, -1) if isinstance(messages[i], dict) and messages[i].get("role") in ("user", "assistant")), None)
        found = before is not None and messages[before]["role"] == "user"
        if found:
            del messages[before]
        context.set_messages(messages)
        return found

    def _thanks_fits(self) -> bool:
        """Whether there was something to thank for. Whisper likes to write "Thank you." for a noise, so in doubt ARCON says nothing."""
        if self._typed:  # nobody mishears that
            return True
        if time.monotonic() - self._last_said > 45:
            return False
        return not (users_voice.known and self._voice_now) or users_voice.fits(self._voice_now, True)

    def _stranger(self) -> bool:
        """Whether somebody else is talking, when ARCON answers only the user."""
        if not (users_voice.known and users_voice.only) or self.voices.learning:
            return False
        lately = time.monotonic() - self._user_at < 60
        if not self._voice_now:  # "Yes." says too little about a voice, so it counts only in a talk with the user
            return not lately
        if users_voice.fits(self._voice_now, lately):
            if self._voice_now.seconds >= 0.6:
                self._user_at = time.monotonic()
            if self._keeps and not self.locked.on and not self._ear and users_voice.add(self._voice_now, f"{date.today()}"):
                logger.debug("One more sample of the user's voice")
            return False
        return True

    # While ARCON answers, the TV or somebody else must not cut it off. See TurnStart.

    @property
    def careful(self) -> bool:
        """Whether speech has to be looked at before it may stop what ARCON is doing."""
        busy = self._bot_talking or self._task and not self._task.done()
        return bool(busy) and not self.voices.learning and (self.only_user or self.attention.crowded or self._ear is not None)

    # "What song is this?": the singer is not the user. See hearing.py.

    async def start_to_overhear(self):
        self.asked_to_wait = True  # it says itself what it is doing
        await self._say("Let me listen.\n")
        self._ear = bytearray()
        await self._until(lambda: self._bot_talking, 2)
        await self._until(lambda: not self._bot_talking, 4)
        self.tell({"room": True})  # the page's filters take music for noise
        self._ear = bytearray()

    def overhear(self, frame: InputAudioRawFrame):
        if self._ear is not None and len(self._ear) < 30 * frame.sample_rate * 2:
            self._ear += frame.audio
            self._ear_rate = frame.sample_rate

    def overheard(self) -> float:
        return len(self._ear or b"") / 2 / self._ear_rate

    def overhearing(self) -> tuple[bytes, int]:
        return bytes(self._ear or b""), self._ear_rate

    def stop_overhearing(self):
        if self._ear is not None:
            self.tell({"room": False})
        self._ear = None

    @property
    def only_user(self) -> bool:
        return users_voice.known and users_voice.only

    def may_interrupt(self, sound: np.ndarray) -> bool:
        """Whether the user is talking, judged by the voice alone. Takes about 30 ms."""
        heard = listen(sound)
        return bool(heard and heard.seconds >= 0.6 and users_voice.fits(heard))

    def may_interrupt_with(self, text: str) -> bool:
        """Whether these words may stop ARCON. If not, they are forgotten."""
        if self._ear is not None:
            self._sounds = []
            return bool(STOP.fullmatch(text.strip()) or called(text) is not None)
        voice_now = together(self._sounds)
        lately = time.monotonic() - self._user_at < 60
        if self.only_user:
            stranger = not users_voice.fits(voice_now, lately) if voice_now else not (lately and STOP.fullmatch(text.strip()))
            allowed = not stranger
        else:
            stranger = False
            reply = any(s.asked for s in self._skills) and bool(verdict(text)[0])
            allowed = bool(called(text) is not None or STOP.fullmatch(text.strip()) or reply or any(s.knows(text) for s in self._skills))
        if not allowed:
            self._sounds = []
            self.tell({"meant": False, "stranger": stranger})
        return allowed

    async def _stop(self):
        self.voice_ends = 0.0
        run, self._run = self._run, None
        task, self._task = self._task, None
        if task and not task.done():
            await self.cancel_task(task)
        if run:
            if self._client.summarising:
                # Stopping now would throw the summary away and start it again next time.
                self._ready = self.create_task(self._abort_after_summary(run))
            else:
                await self._abort(run)

    async def _abort_after_summary(self, run):
        try:
            await self._client.summary_over()
        except TimeoutError:
            logger.warning("The summary took too long")
        await self._abort(run)

    async def _abort(self, starting: asyncio.Task):
        try:
            run = await starting
            if not run.done:
                await self._client.abort(run, "not needed")
        except Exception as e:
            logger.warning(f"Could not stop the brain: {e}")

    async def remind(self, text: str, gentle: bool = False, ring: bool = False, private: bool = False) -> bool:
        """Say a due reminder in this call, once nobody is talking. False if it could not.

        gentle: it is long, so the user may talk over it. ring: a reminder is due, so the app offers "5 more minutes".
        """

        if private and self.locked.on:
            return False  # maybe somebody else holds the phone
        await self._until(lambda: not self._busy, 30)
        text = manner.by_itself(text)
        self.tell({"said": text, "ring": ring})
        if self.record:
            board.conversation.add("ARCON", text)
        if self.quiet:  # the user switched the voice off
            notices.waiting.append(text)
            if not gentle:  # they asked for this one, and "Do not disturb" hides notifications
                await asyncio.to_thread(play_aloud, "")
            self.news.append(f'At {datetime.now():%I:%M %p} you showed the user by yourself: "{lookup.without_private(text) if private else text}"')
            return True
        frame = TTSSpeakFrame(text)
        frame.interruptible = gentle  # a cough must not swallow a reminder
        await self.push_frame(frame)
        if not await self._until(lambda: self._bot_talking, 5):
            return False
        self.news.append(f'At {datetime.now():%I:%M %p} you said by yourself, aloud: "{lookup.without_private(text) if private else text}"')
        return True

    @property
    def _busy(self) -> bool:
        return bool(self._user_talking or self._bot_talking or self._task and not self._task.done())

    async def _until(self, done: Callable[[], bool], seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not done() and time.monotonic() < end:
            await asyncio.sleep(0.1)
        return done()

    def lock(self, on: bool):
        """The phone they speak to was locked or unlocked."""
        if on == self.locked.on:
            return
        self.locked.set(on)
        self.phone.locked = on
        if on:  # nobody but the user may answer what was asked, or hear the last answer again
            self._crew.dropped()
            self._reply = ""
        logger.info(f"Their phone is {'locked' if on else 'unlocked'}")

    async def _while_locked(self, text: str):
        """Only what is fine for whoever holds the phone. The rest is done as soon as it is unlocked."""
        slow = asyncio.get_running_loop().call_later(SLOW, self._ask_for_patience)
        try:
            say, waits = await self.locked.answer(text, self._crew, memory.home)
        finally:
            slow.cancel()
        if waits:
            self.tell({"unlock": waits})
        await self._tell(say)
        self.talk.over()

    async def do_now(self, command: str, why: str, sure: bool) -> bool:
        """Do what the user asked for earlier, once nobody is talking. False if this call could not."""
        here, self.phone.here = self.phone.here, False  # a plan for the phone names it, see Phone.for_later
        try:
            return await self._do_now(command, why, sure)
        finally:
            self.phone.here = here

    async def _do_now(self, command: str, why: str, sure: bool) -> bool:
        if sure:
            return await self.remind(f"{why} {await by_itself(self._skills, command, True)}".strip(), gentle=True)
        if why:
            await self.remind(why, gentle=True)
        finished = []

        async def work():
            await self._answer([("user", command)])
            finished.append(True)

        for _ in range(3):  # the user may talk over it; what was done already is not done twice
            if not await self._until(lambda: not self._busy, 60):
                return False
            self.asked_to_wait, self._silent, self._reply = False, self.quiet, ""
            self._said, self._searched, self._space = "", False, False
            self._task = task = self.create_task(work())
            await asyncio.wait([task])
            if finished:
                return True
        return True

    @property
    def device(self) -> str:
        """What the user speaks to."""
        return "phone" if self.phone.here else "pc"

    def heard_elsewhere(self) -> bool:
        """Whether the user's other device is there to answer to its own name."""
        return any(not brain.phone.here for brain in calls if brain is not self) if self.phone.here else phone.link.on

    def _notes(self) -> str:
        """What the brain missed since its last answer, to go before the user's words."""
        if spoken_on.get(self.chat, "pc") != self.attention.device:  # the conversation is the same one on both
            spoken_on[self.chat] = self.attention.device
            self.news.insert(0, f"The user speaks to you on their {'phone' if self.attention.device == 'phone' else 'PC'} now. What they want opened, played or changed happens there, unless they name the other")
        if (wanted := manner.for_brain()) and not self._mannered:
            self._mannered = True
            self.news.insert(0, wanted)
        news = [*self.news, *filter(None, [rough.book.for_brain(), work_desk.for_brain(), self._keeps and keeper.for_brain()])]
        self.news.clear()  # the same list always: running work writes into it
        return "".join(f"[{note}]\n" for note in news)

    async def _handle_reminder(self, turns: list[tuple[str, str]]) -> bool:
        """Set, change or list reminders. False if the user meant something else."""
        slow = asyncio.get_running_loop().call_later(SLOW, self._ask_for_patience)
        try:
            reply = await reminders.handle(turns)
        except Exception as e:
            logger.warning(f"Reminder failed: {e!r}")
            reply = "Sorry, that didn't work. Please try again."
        finally:
            slow.cancel()
        if reply:
            self.news.append(f'The user said: "{turns[-1][1]}" You did it and answered: "{reply}"')
            hands.journal.add(f"{turns[-1][1]}: {reply}", kind="remind add" if re.search(r"\b(?:set for|I'll remind you|will ring|alarm set|timer set)\b", reply, re.I) else "remind")
            self._did = time.monotonic()
            await self._tell(reply)
        return bool(reply)

    async def _handle_skills(
        self, turns: list[tuple[str, str]], sure: bool = False, whole: str = ""
    ) -> tuple[bool, str]:
        """Do what the user asked for: (whether anything was done, what is left to answer).

        whole: the user's own words, if this is a command made from them.
        """
        request, said = turns[-1][1], ""
        whole = whole or request
        left, before = request, ""
        await self._finish_first()
        while left and left != before:  # what is left after one request can be another one
            before = left
            self._left = left if said else ""
            # A skill that asked something back gets the answer first, then one that knows these words by
            # heart, so nobody waits for the model to read a message for all the others.
            for skill in sorted(self._skills, key=lambda s: (not s.asked, not s.knows(left))):
                if self.phone.keeps(type(skill).__name__, left) and not skill.asked and not skill.knows(left):
                    continue  # they speak to the phone, so nothing is guessed for the PC
                slow = asyncio.get_running_loop().call_later(SLOW, self._ask_for_patience)
                try:
                    with skills.seeing_before() as was, runner.request(wish=left) as scope:
                        job = asyncio.ensure_future(skill.handle([*turns[:-1], ("user", left)], sure))
                        if type(skill).__name__ in DOERS and skill.knows(left):  # it is being done already, so it is finished even if they talk on
                            self._doing = job
                            reply, rest, note = await asyncio.shield(job)
                        else:
                            reply, rest, note = await job
                except asyncio.CancelledError:
                    if job is self._doing:
                        job.add_done_callback(partial(self._done_unheard, left, was))
                    else:
                        job.cancel()
                    raise
                except elsewhere.NotHere:
                    reply, rest, note = far.AWAY, "", ""
                except Exception as e:
                    logger.warning(f"{type(skill).__name__} could not read a request: {e!r}")
                    continue
                finally:
                    slow.cancel()
                if reply:
                    secret = getattr(skill, "hide", False)
                    hands.journal.add(f"{left}: {'(private)' if secret else reply}{' (on the phone)' if skill is self.phone else ''}" + (f" [before: {'; '.join(was)}]" if was else ""), kind=hands.kind_of(skill))
                if reply and reply not in said:
                    await self._tell(f" {reply}" if said else reply)
                    runner.told(scope.number)
                    if getattr(skill, "hide", False):
                        keep_private(reply)
                        skill.hide, reply = False, "(the user\'s own text, read to them; you do not see it)"
                    said = f"{said} {reply}".strip()
                if note:
                    self.news.append(note)
                left = rest
                if not left:
                    break
        if said:
            note = f'The user said: "{whole}" You handled that and already answered: "{said}"'
            if left:
                note += " Do not repeat it. Only answer what is left, which follows."
                self._space = True
            self.news.append(note)
        return bool(said) or left != request, left

    @staticmethod
    def _done_unheard(request: str, was: list[str], job: asyncio.Future):
        """The user talked on while this was being done. It is done all the same, and must not be done again."""
        if not job.cancelled() and not job.exception() and (reply := job.result()[0]):
            hands.journal.add(f"{request}: {reply} (done; the user did not hear the answer)" + (f" [before: {'; '.join(was)}]" if was else ""))

    async def _finish_first(self):
        """Wait a moment for what is still being done, so the journal has it."""
        if self._doing and not self._doing.done():
            await asyncio.wait([self._doing], timeout=4)
            await asyncio.sleep(0)

    async def _follow_up(self, turns: list[tuple[str, str]], command: str) -> tuple[bool, str]:
        """Do what a message like "put it at 50" means: like _handle_skills."""
        logger.info(f"Read as: {command}")
        return await self._handle_skills([*turns[:-1], ("user", command)], whole=turns[-1][1])

    async def _repeat(self):
        await self.push_frame(LLMFullResponseStartFrame())
        await self.push_frame(LLMTextFrame(self._reply))
        await self.push_frame(LLMFullResponseEndFrame())

    async def _answer(self, turns: list[tuple[str, str]]):
        self.reader.wanted, self.reader.mute, self.listening.bye = False, self._silent, False
        hands.journal.begin()
        await self._answer_to(turns)
        self.talk.done, self._left = True, ""
        if self._keeps and not self.locked.on and turns[-1][1].strip():  # a second model reads along, so that no wish gets lost
            going = [w.title for w in work_desk.running]
            self._reading = asyncio.create_task(keeper.after(turns[-1][1], hands.journal.together() if hands.journal.fresh(60) else [], self._said, going, self))
        if self.patient:  # whoever dictates, stops to think
            self.patient.long_talk = self._dictation.on or any(getattr(s, "long", False) for s in self._skills)
        if self.reader.wanted:
            await self._read_aloud()
        if self.listening.bye:
            await self._hang_up()

    async def _hang_up(self):
        """End the call once the goodbye was heard. If the user talks on, this task is stopped and the call stays."""
        await asyncio.sleep(0.8)  # until there is sound
        while self.voice_ends > time.monotonic():
            await asyncio.sleep(0.1)
        await asyncio.sleep(1.2)
        logger.info("The user said goodbye")
        self.tell({"bye": True})

    async def _read_aloud(self):
        """Speak the page the user asked for, piece by piece, until it ends or they say something."""
        reader = self.reader
        try:
            for n in range(reader.at, len(reader.aloud)):
                before = max(self.voice_ends, time.monotonic())
                # Kept out of the conversation, which would become long and slow, and out of the memory.
                await self.push_frame(TTSSpeakFrame(reader.aloud[n], append_to_context=False))
                async with asyncio.timeout(20):
                    while self.voice_ends <= before:
                        await asyncio.sleep(0.05)
                await asyncio.sleep(before - time.monotonic())  # the piece before this one is still being heard
                reader.at = n
                while self.voice_ends - time.monotonic() > 1.2:  # the next one is made in time, so there is no gap
                    await asyncio.sleep(0.1)
            await asyncio.sleep(self.voice_ends - time.monotonic())
            reader.at = len(reader.aloud)
        except TimeoutError:
            logger.warning("The voice did not read on")
        finally:
            reader.stopped()

    async def _answer_to(self, turns: list[tuple[str, str]]):
        hearing.here = self
        await self.push_frame(LLMFullResponseStartFrame())
        try:
            if not turns[-1][1].strip():  # only its name
                await self._tell("Yes?")
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if self._dictation.on and not self.locked.on:
                try:
                    say = await self._dictation.take(turns[-1][1])
                except elsewhere.NotHere:
                    self._dictation.on, say = False, far.AWAY
                if not self._dictation.on:
                    self.news.append("The user dictated a text, and you typed it into the window in front of them. That is over now.")
                await self._tell(say)
                self.talk.over()
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if await self._only_hush(turns):
                if self._work and re.search(r"\b(stop|cancel|never ?mind|forget)\b", turns[-1][1], re.I):
                    work_desk.stop(self._work)
                if self._took_back:
                    await self._tell("Okay.")
                self.news.append(f'The user said: "{turns[-1][1]}" You stopped {"working on what they asked before that" if self._took_back else "talking"}.')
                if self._left:
                    rough.book.jot(rough.Entry("left", self._left))
                self.talk.over()  # there is no answer to hear, but the next message is a new one
                await self.push_frame(LLMFullResponseEndFrame())
                return
            text = whole = heard_right(cleaned(turns[-1][1]))
            wordbook.overheard(text)
            self._answers = text
            if THANKS.fullmatch(text) and not any(s.asked for s in self._skills):
                if not self._thanks_fits():
                    logger.info("A thanks for nothing: probably nobody said it")
                    self.talk.over()
                    await self.push_frame(LLMFullResponseEndFrame())
                    return
                await self._say(manner.thanked())
                self.news.append(f'The user said: "{text}" You answered that already.')
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if self.locked.on:
                self.locked.heard.add(turns[-1][1])
                await self._while_locked(text)
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if moments.BACK.fullmatch(text) and (waited := moments.back()):
                await self._tell("Welcome back.")
                for entry in waited:
                    self._space = True
                    if entry.say:
                        await self._say(f"You wanted me to bring this up: {entry.say}")
                if commands := [e.do for e in waited if e.do]:
                    await self._with_hands([*turns[:-1], ("user", ". ".join(commands))])
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if routine := routines.book.said(text):
                text = whole = routines.as_request(routine)
                logger.info("A routine was asked for")
                turns = [("user", text)]
            if hands.take_back([("user", text)]) and not any(s.asked for s in self._skills):
                with suppress(TimeoutError, httpx.HTTPError):
                    if await self._with_hands([*turns[:-1], ("user", text)]):
                        await self.push_frame(LLMFullResponseEndFrame())
                        return
            if not any(s.asked for s in self._skills) and not reminders.takes(text):
                text, taken_back = meant(text, lambda t: any(s.knows(t) for s in self._skills))
                done = self.talk.done_before or (time.monotonic() - self._did < 60 or hands.journal.fresh(60)) and re.search(r"\b(scratch|undo|cancel|forget|drop|scrap)\b", text, re.I)
                if taken_back and (not done or self._work and self._work.status == "running"):  # else it has to be undone, and hands.py knows how
                    if self._work:
                        work_desk.stop(self._work)
                    say = "Okay, never mind then." if len(text.split()) > 3 else "Okay."
                    self.news.append(f'The user said: "{turns[-1][1]}" They took it back, and you answered: "{say}"')
                    await self._tell(say)
                    await self.push_frame(LLMFullResponseEndFrame())
                    return
            turns = [*turns[:-1], ("user", text)]
            if not any(s.asked for s in self._skills) and reminders.takes(text) and await self._handle_reminder(turns):
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if any(s.asked for s in self._skills):
                acted, left = await self._handle_answer(turns)
                if acted and not left:
                    await self.push_frame(LLMFullResponseEndFrame())
                    return
                text = whole = left
                turns = [*turns[:-1], ("user", left)]
            if len(whole.split()) > 9 and len(text.split()) * 2 < len(whole.split()) or not self._by_heart(turns):  # of "the day after, at eleven, no, half eleven" not only the end counts
                try:
                    done = await self._with_hands([*turns[:-1], ("user", whole)])
                except (TimeoutError, httpx.HTTPError, KeyError, ValueError) as e:
                    logger.warning(f"No steps from the cloud, so this is read the old way: {e!r}")
                    done = False
                if done:
                    await self.push_frame(LLMFullResponseEndFrame())
                    return
            acted, question, decided = False, turns[-1][1], None
            if points_back(turns) and not any(s.asked or s.knows(question) for s in self._skills):
                decided = await decide(turns, home=memory.home)
                if decided[0] == "DO":
                    acted, question = await self._follow_up(turns, decided[1])
                    decided = "NO", ""
            if not acted:
                acted, question = await self._handle_skills(turns)
            self._did = time.monotonic() if acted else 0.0
            if not question:
                await self.push_frame(LLMFullResponseEndFrame())
                return
            if question != turns[-1][1]:
                decided = None  # that was about the whole message
            turns = [*turns[:-1], ("user", question)]
            if self._ready and not self._ready.done():
                await self._wait_until_ready()
            notes = self._notes()
            text = notes + with_time(question)
            # Most questions need no search, so the brain starts while that is being decided.
            deciding = None if decided else self.create_task(decide(turns, home=memory.home))
            self._start(text)
            if deciding:
                await asyncio.wait([deciding])
                decided = deciding.result()
            kind, query = decided
            if kind == "DO":
                acted, left = await self._follow_up(turns, query)
                if acted:
                    unneeded, self._run = self._run, None
                    await asyncio.wait([self.create_task(self._abort(unneeded))])
                    if not left:
                        await self.push_frame(LLMFullResponseEndFrame())
                        return
                if acted or self.news:  # or it was tried, and there is something to tell about it
                    if not acted:
                        unneeded, self._run = self._run, None
                        await asyncio.wait([self.create_task(self._abort(unneeded))])
                    text = self._notes() + with_time(left if acted else question)
                    self._start(text)
            elif kind != "NO":
                unneeded, self._run = self._run, None
                stopping = self.create_task(self._abort(unneeded))
                if kind == "REMIND":
                    if await self._handle_reminder(turns):
                        await self.push_frame(LLMFullResponseEndFrame())
                        return
                else:
                    text = notes + await with_facts(question, kind, query, self._searching)
                await asyncio.wait([stopping])
                self._start(text)
            # Small models sometimes answer with silence. On a call that sounds broken.
            if not await self._speak_run():
                logger.warning("The brain gave no answer; asking once more")
                self._start(f"{text}\n(Please answer that out loud.)")
                if not await self._speak_run():
                    await self.push_frame(LLMTextFrame("Sorry, I lost that. Please say it again."))
            elif not self._searched and CLAIMS_SEARCH.search(self._said.replace("\u2019", "'")):
                logger.warning(f"The brain only claimed to search: {self._said!r}")
                self._space = True
                self._start(await with_facts(question, "SEARCH", question, self._searching))
                await self._speak_run()
            elif CLAIMS_REMINDER.search(self._said.replace("\u2019", "'")):
                logger.warning(f"The brain only claimed to set a reminder: {self._said!r}")
                self._space = True
                if not await self._handle_reminder(turns):
                    await self._say(" But I haven't saved a reminder. Please say it again, with a time.")
            elif not acted and CLAIMS_DONE.search(self._said.replace("\u2019", "'")):
                logger.warning(f"The brain only claimed to do something: {self._said!r}")
                self._space = True
                if not (await self._handle_skills(turns, sure=True))[0]:
                    await self._say(" But I haven't done it. Please say it again in other words.")
        except Exception as e:
            logger.exception("Brain error")
            await self.push_error(f"Brain error: {e}", exception=e)
            await self.push_frame(LLMTextFrame(" Sorry, I can't reach my brain right now."))
        await self.push_frame(LLMFullResponseEndFrame())

    def _by_heart(self, turns: list[tuple[str, str]]) -> bool:
        """Whether this is one short, plain request that needs no reading."""
        text = turns[-1][1]
        if any(isinstance(s, (keeper.Keeper, applications.Applications)) and s.knows(text) for s in self._skills):
            return True  # "I have to look at the assignment some time, no rush" looks like a search for a file, "got back" like a word that points back
        if len(text.split()) > 9 or points_back(turns) or glance.elsewhere(turns) or hearing.WHICH_SONG.search(text) or hands.playing() or hands.PLAY.search(text) or hands.INTERPRET.search(text) or hands.THE_DESKTOP.fullmatch(text) or hands.another_day(turns) or hands.guiding(turns) or re.search(r"\b(and|then|but|except|both|again|back)\b|[.,;!?].*\w", text, re.I):
            return False
        return any(s.knows(text) for s in self._skills) or bool(TIMER.fullmatch(bare(text)))

    async def _handle_answer(self, turns: list[tuple[str, str]]) -> tuple[bool, str]:
        """Let the ability that asked something hear the answer: (whether it was one, what is left of the message)."""
        heard = turns[-1][1]
        for skill in [s for s in self._skills if s.asked]:
            try:
                with skills.seeing_before() as was, runner.request(wish=heard):
                    reply, rest, note = await skill.handle(turns)
            except elsewhere.NotHere:
                reply, rest, note = far.AWAY, "", ""
            except Exception as e:
                logger.warning(f"{type(skill).__name__} did not understand the answer: {e!r}")
                continue
            if note:
                self.news.append(note)
            if reply:
                secret = getattr(skill, "hide", False)
                shown = "(the user's own text, read to them; you do not see it)" if secret else reply
                hands.journal.add(f"{heard}: {'(private)' if secret else reply}" + (f" [before: {'; '.join(was)}]" if was else ""))
                if secret:
                    keep_private(reply)
                    skill.hide = False
                self._did = time.monotonic()
                self.news.append(f'The user said: "{heard}" You handled that and already answered: "{shown}"')
                await self._tell(reply)
                self._space = bool(rest)
                return True, rest
        return False, heard

    async def _with_hands(self, turns: list[tuple[str, str]]) -> bool:
        """Let the cloud model turn the message into steps, and do them. False if they are only talking and nobody answered."""
        question = turns[-1][1]
        planning = asyncio.ensure_future(self._plan(turns))
        early, noted, game = not TO_DO.match(bare(question)), list(self.news), hands.play_note()
        try:
            if early:
                if self._ready and not self._ready.done():
                    await self._wait_until_ready()
                self._start(self._notes() + with_time(question) + game)
            await asyncio.wait([planning])
            steps, jobs, now = planning.result()
        except BaseException:
            planning.cancel()
            await self._not_needed(early, noted)
            raise
        if all(s.tool == "talk" for s in steps):
            hint = next((a for s in steps if re.match(r"They |Nothing |There ", a := s.want.get("about") or "")), "")
            if hint and early:  # the brain began without knowing this
                await self._not_needed(early, noted)
                early = False
            if not early:
                if self._ready and not self._ready.done():
                    await self._wait_until_ready()
                self._start(self._notes() + with_time(question) + (game if hands.playing() else "") + (f"\n(A note from ARCON's code, not from the user: {hint})" if hint else ""))
            await self._talk(turns, question, " ".join(filter(None, (s.want.get("about") or s.wish for s in steps))))
            return True
        await self._not_needed(early, noted)
        await self._do_steps(turns, steps, jobs, now)
        return True

    async def _plan(self, turns: list[tuple[str, str]], note: str = "") -> tuple[list, list[dict], str]:
        if self._work and (doing := self._work.crew.doing) and not doing.done():
            await asyncio.wait([doing], timeout=1.5)  # so the journal has it
        await self._finish_first()
        now, jobs = await look_around(note, self.device)
        return await hands.plan(turns, now, MORE), jobs, now

    async def _not_needed(self, started: bool, noted: list[str]):
        """Stop the brain's early answer, and keep the news it was told for the real one."""
        if started:
            self.news[:0] = noted
            unneeded, self._run = self._run, None
            if unneeded:
                await asyncio.wait([self.create_task(self._abort(unneeded))])

    async def _do_steps(self, turns: list[tuple[str, str]], steps: list, jobs: list[dict], now: str):
        """Begin the work and tell what comes of it. It goes on when the user talks about something else."""
        work = Work(self._crew, turns[-1][1], turns, steps, jobs, now, memory.home, news=self.news)
        self._work = work_desk.add(work)
        if any(s.tool not in ("search", "weather", "talk", "ask") for s in steps):
            self._did = time.monotonic()
        self.talk.done = True  # from here on it is not forgotten, and what follows is a new message
        work.task = asyncio.create_task(work.run())
        await self._follow(work)
        if all(s.tool in ("search", "weather", "talk") for s in steps) and (said := (work.heard or "").replace("\u2019", "'")):
            await self._make_true(turns, said)

    async def _go_on(self, work: Work):
        """A noise cut in while the user waited for this."""
        await self.push_frame(LLMFullResponseStartFrame())
        work.back()
        await self._follow(work)
        await self.push_frame(LLMFullResponseEndFrame())

    async def _follow(self, work: Work):
        """Say what a piece of work brings, until it is done or the user says something else."""
        ended = False
        slow = asyncio.get_running_loop().call_later(SLOW, self._ask_for_patience)
        try:
            while not ended:
                kind, text, last = await work.out.get()
                if kind == "end":
                    ended = True
                elif kind == "searching":
                    self._searching()
                elif kind == "say":
                    self._space = bool(self._said)
                    await self._tell(text + "\n")
                elif kind == "answer":
                    slow.cancel()
                    began = 0.0
                    try:
                        if self._ready and not self._ready.done():
                            await self._wait_until_ready()
                        self._space = bool(self._said)
                        text = self._notes() + text
                        for trial in (text, f"{text}\n(Please answer that out loud.)"):
                            self._start(trial)
                            began = time.monotonic()
                            if await self._speak_run():
                                break
                        else:
                            await self._say(" Sorry, I found no answer to that.")
                        await self._say("\n")
                        work.heard = self._said
                        last.set_result(True)
                    finally:
                        if not last.done():  # cut off: was any of it heard?
                            last.set_result(bool(self._said.strip()) and self._bot_talking and time.monotonic() - began > 1.5)
        finally:
            slow.cancel()
            if not ended:
                work.set_aside()

    async def _talk(self, turns: list[tuple[str, str]], question: str, meaning: str = ""):
        """Speak the brain's own answer. It cannot do anything, so what it claims to do is really done after it."""
        # "How old is he?": the planner may know who that is when the brain has lost it.
        helps = bool(turns[:-1]) and bool(set(re.findall(r"\w{4,}", meaning.lower())) - set(re.findall(r"\w{4,}", question.lower())))
        spoke = await self._speak_run(LOST_OR_NOT_LOOKED if helps else NOT_LOOKED)
        if self._lost and NOT_LOOKED.match(self._lost_words):  # "I haven't looked that up. Want me to check?" It just does.
            logger.info("The brain would have to look that up, so it is looked up")
            query = re.sub(r"\b(?:the user's |their |his |her |my )?(?:friend|sister|brother|mother|mom|father|dad|wife|husband|boss|colleague)(?: [A-Z][\w'-]+)?(?: (?:says?|thinks?|told \w+)(?: that)?)?", "", meaning or question)
            if set(re.findall(r"[a-z]{3,}", query.lower())) <= NO_TOPIC:  # "What do you think?"
                self._start(f"{with_time(question)}\n(Nothing has to be looked up for this. Say in one or two sentences what you think yourself, from what was said and what you know.)")
            else:
                self._start(await with_facts(question, "SEARCH", " ".join(query.split()) or question, self._searching))
            spoke = await self._speak_run()
        elif self._lost:
            logger.info("The brain did not know who or what is meant, so it is told")
            self._start(f"{with_time(question)}\n(What they mean: {meaning}. Answer that.)")
            spoke = await self._speak_run()
        # Small models sometimes answer with silence. On a call that sounds broken.
        if not spoke:
            logger.warning("The brain gave no answer; asking once more")
            self._start(f"{with_time(question)}\n(Please answer that out loud.)")
            if not await self._speak_run():
                await self.push_frame(LLMTextFrame("Sorry, I lost that. Please say it again."))
            return
        said = self._said.replace("\u2019", "'")
        if not self._searched and (CLAIMS_SEARCH.search(said) or OFFERS_SEARCH.search(said)):  # it need not ask, it just does it
            logger.warning(f"The brain only claimed to search, or offered it: {self._said!r}")
            self._space = True
            self._start(await with_facts(question, "SEARCH", meaning or question, self._searching))
            await self._speak_run()
        else:
            await self._make_true(turns, said)

    async def _make_true(self, turns: list[tuple[str, str]], said: str):
        """If the brain claimed to do something, which it cannot, do it now."""
        if hands.tasks_going():  # "I'm still working on your trip. I'll tell you when it's ready." is no claim, it is so
            said = " ".join(s for s in re.split(r"(?<=[.!?])\s+", said) if not STILL_ON_IT.search(s))
        if CLAIMS_REMINDER.search(said) or CLAIMS_DONE.search(said):
            this = sum(1 for who, _ in turns if who == "user"), turns[-1][1]
            if self._made_true == this and time.monotonic() - self._made_true_at < 90:
                return  # once for a message is enough: what is done now may sound like a claim again
            self._made_true, self._made_true_at = this, time.monotonic()
            logger.warning(f"The brain only claimed to do something: {said!r}")
            note = f'ARCON has just answered the newest message with: "{said.strip()}" But nothing was done for it. If the user wants that, call the steps for it now, or ask for what is missing. If ARCON only told about something done before, or they want nothing done, call talk.'
            steps, jobs, now = await self._plan(turns, note)
            steps = [s for s in steps if s.tool not in (("talk", "search", "weather") if self._searched else ("talk",))]
            if steps:
                await self._do_steps(turns, steps, jobs, now)

    async def _only_hush(self, turns: list[tuple[str, str]]) -> bool:
        """Whether "stop" or "wait" only means that ARCON should be quiet, which it already is."""
        text, before = turns[-1][1], next((t for who, t in reversed(turns[:-1]) if who == "assistant"), "")
        if not STOP.fullmatch(text.strip()) or any(s.asked for s in self._skills):
            return False
        if self.reader.cut_off:
            return True  # not the music in the background
        if re.search(r"\bcancel\b", text, re.I) and not self._took_back and (not self._cut_in or hands.journal.fresh()):
            return False  # "Timer set." - "Cancel that."
        if handy.running() and re.search(r"stopwatch|\d seconds?\b" if not re.search(r"\bit\b", text, re.I) else "", before, re.I) and not self._cut_in:
            return False
        try:
            return not any(music.playing(p) for p in await music.players())
        except Exception as e:  # Windows sometimes takes a player away in the middle of the question
            logger.debug(f"Could not see what is playing: {e!r}")
            return False

    def _start(self, text: str):
        # A task of its own, so a run can still be stopped if the user speaks while it is sent.
        self._run = self.create_task(self._client.start(text))

    async def _speak_run(self, unless: re.Pattern | None = None) -> bool:
        """Speak one answer as it arrives. False if there was nothing to say, or if it begins with what "unless" describes."""
        self._said, self._new_part, self._lost = "", False, False
        held = "" if unless else None  # the beginning, until it is clear
        opens = ""  # a greeting that nobody asked for, maybe
        await asyncio.wait([self._run])
        run = self._run.result()
        slow = asyncio.get_running_loop().call_later(SLOW, self._ask_for_patience)
        try:
            async for event in self._client.events(run):
                if held is not None and event.kind in ("text_delta", "completed"):
                    held = event.text if event.kind == "completed" and event.text else held + (event.text or "")
                    if event.kind == "text_delta" and len(held) < 48 and not re.search(r"[.!?]\s*$", held):
                        continue
                    if unless.match(held.replace("\u2019", "'")):
                        self._lost, self._lost_words, run_now, self._run = True, held.replace("\u2019", "'"), self._run, None
                        if event.kind != "completed":
                            await asyncio.wait([self.create_task(self._abort(run_now))])
                        return False
                    text, held = held, None
                    await self._say(manner.opening(text, self._answers))
                elif event.kind == "text_delta" and event.text:
                    if not self._said.strip() and manner.may_open(opens + event.text):
                        opens += event.text
                        continue
                    text, opens = opens + event.text, ""
                    await self._say(text if self._said.strip() else manner.opening(text, self._answers))
                elif event.kind == "completed" and event.text:
                    # The stream can end before its last words; the final text has them all.
                    await self._say(unsaid(self._said, manner.opening(event.text, self._answers)))
                elif event.kind == "failed":
                    logger.error(f"Brain failed: {event.text}")
                    await self._say(" Sorry, my brain hit a problem.")
                elif event.kind == "cancelled":
                    return True
        finally:
            slow.cancel()
        self._run = None
        return bool(self._said.strip())

    async def _tell(self, text: str):
        """Say something that ARCON's code has worded: with the "sir" that the brain adds by itself."""
        if not self._said and not hands.playing().get("to"):  # while interpreting, the words are somebody else's
            text = manner.address(text)
        await self._say(text)

    async def _say(self, text: str):
        if not text:
            return
        if self._space or self._new_part and self._said:
            text = " " + text.lstrip()  # else "Let me check." and the answer run together
        self._new_part = self._space = False
        self._said += text
        self._reply += text
        await self.push_frame(LLMTextFrame(text))


LOST = re.compile(r"\W*(?:(?:i'm |i am )?sorry,? )?(?:but )?(?:i'm not sure|i am not sure|i don't know|not sure|could you (?:tell me|clarify)|can you (?:tell me|clarify)|who|what|which)\b.{0,30}\b(?:you mean|you're (?:talking|referring|asking)|you are (?:talking|referring|asking)|do you mean|are you (?:talking|referring|asking))", re.I)


NOT_LOOKED = re.compile(r"\W*(?:(?:sorry|honestly|well)\W+)?(?:i (?:haven't|have not) (?:looked|checked|ridden|tried|verified|read|seen|used)|i(?:'d| would) (?:have|need) to (?:check|look)|i can't (?:say|confirm|verify)\b.{0,25}\b(?:for sure|without (?:looking|checking)|from experience)|(?:do you )?want me to (?:check|look))", re.I)
LOST_OR_NOT_LOOKED = re.compile(f"(?:{LOST.pattern})|(?:{NOT_LOOKED.pattern})", re.I)
INNER = re.compile(r"\b(?:the |a |my )?(?:message|web_search|session\w*|exec|function|\w+_\w+) tool\b|\btool calls?\b|\b(?:isn't|is not|aren't) (?:allowed|available) (?:on|in|for) this turn\b|\bcouldn't send my reply\b|\bNO_REPLY\b", re.I)  # the brain's own workings, which nobody wants to hear


class EarlyTextAggregator(SimpleTextAggregator):
    """Starts speaking a very long sentence at a comma instead of waiting for its end."""

    FIRST, LATER = 90, 200  # characters

    _started = False

    async def _check_sentence_with_lookahead(self, char: str, *, protected_end: int = 0):
        result = await super()._check_sentence_with_lookahead(char, protected_end=protected_end)
        limit = self.LATER if self._started else self.FIRST
        if not result and char == "\n" and self._text.strip():  # a whole sentence of ARCON's own; more may take a while
            result = Aggregation(text=self._text.strip(), type=TextType.SENTENCE)
            await super().reset()
        if not result and char == " " and len(self._text) > limit and self._text[-2] in ",;:":
            result = Aggregation(text=self._text.strip(" "), type=TextType.SENTENCE)
            await super().reset()
        if result and INNER.search(result.text):
            logger.info("The brain talked about its own workings, which is not said aloud")
            return None
        if result:
            self._started = True
        return result

    async def handle_interruption(self):
        self._started = False
        await super().handle_interruption()

    async def flush(self):
        self._started = False
        rest = await super().flush()
        return None if rest and INNER.search(rest.text) else rest


class VoiceLength(BaseObserver):
    """Tells the brain how long what it said takes to be heard."""

    def __init__(self, brain: OpenClawBrain):
        super().__init__()
        self._brain = brain

    async def on_push_frame(self, data: FramePushed):
        if isinstance(data.frame, TTSAudioRawFrame) and isinstance(data.source, TTSService) and data.direction == FrameDirection.DOWNSTREAM:
            length = data.frame.num_frames / data.frame.sample_rate
            self._brain.voice_ends = max(self._brain.voice_ends, time.monotonic()) + length


def spoken_turns(context: LLMContext) -> list[tuple[str, str]]:
    """What was said in this call so far, as (role, text)."""
    turns = []
    for message in context.get_messages():
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
        if content.strip():
            turns.append((message["role"], content.strip()))
    return turns


class EdgeTTSService(TTSService):
    """Microsoft Edge's online voices. Free but unofficial, so it may stop working."""

    written: captions.Written | None = None

    def __init__(self, voice: str):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            settings=TTSSettings(model=None, voice=voice, language=None),
        )
        self._edge_voice = voice

    def can_generate_metrics(self) -> bool:
        return True

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        async for frame in captions.with_words(text, self._sound(text, context_id), written=self.written):
            yield frame

    async def _sound(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        decoder = av.CodecContext.create("mp3", "r")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=self.sample_rate)

        def decode(data: bytes) -> bytes:
            pcm = b""
            for packet in decoder.parse(data):
                for frame in decoder.decode(packet):
                    for out in resampler.resample(frame):
                        pcm += out.to_ndarray().tobytes()
            return pcm

        try:
            await self.start_tts_usage_metrics(text)
            async for chunk in edge_tts.Communicate(text, self._edge_voice).stream():
                if chunk["type"] != "audio":
                    continue
                if pcm := decode(chunk["data"]):
                    await self.stop_ttfb_metrics()
                    yield TTSAudioRawFrame(pcm, self.sample_rate, 1, context_id=context_id)
            if pcm := decode(b""):
                yield TTSAudioRawFrame(pcm, self.sample_rate, 1, context_id=context_id)
        except Exception as e:
            yield ErrorFrame(error=f"Edge voice failed: {e}")
        finally:
            await self.stop_ttfb_metrics()


class OwnVoice(KokoroTTSService):
    """ARCON's voice, which knows only English. Sentences in other languages get a voice of their own."""

    written: captions.Written | None = None

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        self._known = USE_GPU and len(text) < roomy.PIECE * 0.7  # whether the first piece of sound is all of it: only long texts are made in several
        async for frame in captions.with_words(text, self._sound(text, context_id), lambda: self._known, self.written):
            yield frame

    async def _sound(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        code, slowly = tongues.language_of(text)
        if code:
            spoken = False
            try:
                async with asyncio.timeout(12):
                    async for sound in tongues.speech(text, code, slowly, self.sample_rate):
                        await self.stop_ttfb_metrics()
                        spoken = True
                        yield TTSAudioRawFrame(sound, self.sample_rate, 1, context_id=context_id)
            except Exception as e:
                logger.warning(f"No voice for another language: {e!r}")
            if spoken:
                return
        self._settings.speed = wake.speed()
        key = (text.strip(), self._settings.voice, self._settings.speed)
        if sound := swift.said.get(key):
            await self.start_tts_usage_metrics(text)
            await self.stop_ttfb_metrics()
            self._known = True
            yield TTSAudioRawFrame(sound, 24000, 1, context_id=context_id)
            return
        made, whole = [], False
        async for frame in super().run_tts(text, context_id):
            if isinstance(frame, TTSAudioRawFrame):
                made.append(frame.audio)
            whole = isinstance(frame, TTSAudioRawFrame)
            yield frame
        if whole:  # not after an error or an interruption
            swift.said.keep(key, b"".join(made))


class Ears(WholeSentences):
    """Speech recognition that is ready the moment the user stops talking.

    It also reports a sound with no words in it. See ears.py for how it listens.
    """

    _awake: asyncio.Task | None = None
    _awake_until = 0.0
    brain: OpenClawBrain | None = None  # is told whose voice it is

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        if isinstance(frame, VADUserStartedSpeakingFrame) and fast():
            self._awake_until = float("inf")
            if not self._awake or self._awake.done():
                self._awake = self.create_task(self._keep_awake())
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._awake_until = time.monotonic() + 4  # the voice needs the card next
        elif isinstance(frame, BotStartedSpeakingFrame):
            # "Let me check." is not the answer yet.
            self._awake_until = time.monotonic() + 8 if self.brain and self.brain.asked_to_wait else 0.0
        elif isinstance(frame, (EndFrame, CancelFrame)) and self._awake:
            await self.cancel_task(self._awake)
            self._awake = None
        await super().process_frame(frame, direction)

    async def _keep_awake(self):
        """Give the graphics card a tiny job now and then, from the user's first sound to ARCON's.

        It slows down within 2 seconds of rest. Recognition then takes 0.4 s, not 0.15 s, and so does the voice.
        """
        shape = (self._model.feature_extractor.mel_filters.shape[0], 3000)
        silence = np.zeros(shape, np.float32)
        while time.monotonic() < self._awake_until:
            await asyncio.to_thread(self._model.encode, silence)
            await asyncio.sleep(0.4)

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if language := hands.playing().get("to"):  # interpreting: two languages, one of them not English
            try:
                text, code = await asyncio.to_thread(interpret.hear, sound_from(audio), language)
            except Exception as e:
                logger.warning(f"Could not hear for the interpreter: {e!r}")
            else:
                logger.debug(f"Interpreting, heard: {code}")
                yield TranscriptionFrame(self.whole(text), self._user_id, time_now_iso8601()) if text else TranscriptionFinalizedFrame()
                return
        # Both take about as long, so finding out who talks adds no wait.
        whose = asyncio.create_task(self._whose_voice(audio)) if self.brain and (users_voice.known or self.brain.voices.learning) else None
        async for frame in super().run_stt(audio):
            if whose:
                await whose
            # The hint with ARCON's name in capitals sometimes makes it write everything that way.
            if isinstance(frame, TranscriptionFrame) and frame.text.isupper() and len(frame.text.split()) > 2:
                frame.text = re.sub(r"\barcon\b", "ARCON", re.sub(r"\bi\b", "I", frame.text.strip().capitalize()))
            if isinstance(frame, TranscriptionFrame) and self.brain:
                self.brain.show(frame.text.strip(AGAIN), False)
            yield frame

    async def _whose_voice(self, audio: bytes):
        try:
            if heard := await asyncio.to_thread(listen, sound_from(audio)):
                self.brain.hear(heard)
        except Exception as e:
            logger.warning(f"Could not tell whose voice that is: {e!r}")


class TurnStart(BaseUserTurnStartStrategy):
    """Starts the user's turn, which stops whatever ARCON is saying.

    Normally that happens at the first sound. When ARCON answers only one voice or only to its name, and
    is just answering, the sound has to be from the user (known after 0.6 s) or the words for ARCON.
    """

    PIECE = 0.3  # seconds between two looks at the voice

    def __init__(self, brain: OpenClawBrain):
        super().__init__()
        self._brain = brain
        self._sound, self._waiting = bytearray(), False
        self._unheard = 0.0  # seconds of sound until the next look

    @property
    def requires_vad(self) -> bool:
        return True

    async def handle_user_turn_started(self):
        self._waiting = False

    async def process_frame(self, frame: Frame):
        if isinstance(frame, InputAudioRawFrame):
            await self._listen(frame)
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            if self._brain.careful:
                self._waiting, self._unheard = True, 0.4
            else:
                await self.report_user_turn_started()
        elif isinstance(frame, TranscriptionFrame):
            waited, self._waiting = self._waiting, False
            if not (waited or self._brain.careful) or self._brain.may_interrupt_with(frame.text):
                await self.report_user_turn_started()
            else:
                await self.trigger_reset_aggregation()
                if self._brain.ears:
                    self._brain.ears.forget()

    async def _listen(self, frame: InputAudioRawFrame):
        self._brain.overhear(frame)
        self._sound += frame.audio
        second = frame.sample_rate * 2
        # Half a second before the user was noticed belongs to it. More than 3 seconds tell nothing new.
        del self._sound[: -(3 * second if self._waiting else second // 2)]
        if not self._waiting:
            return
        self._unheard -= len(frame.audio) / second
        if not self._brain.careful:
            await self.report_user_turn_started()  # ARCON is done, so there is nothing to protect
        elif self._brain.only_user and self._unheard <= 0:
            self._unheard = self.PIECE
            if await asyncio.to_thread(self._brain.may_interrupt, sound_from(bytes(self._sound))):
                await self.report_user_turn_started()


def fast() -> bool:
    """Whether a good graphics card does the listening and speaking: this PC's, or the PC's as seen from the server."""
    return USE_GPU if ON_PC else far.pc.quick


def make_stt() -> WhisperSTTService:
    return Ears(
        device="cuda" if USE_GPU else "cpu",
        compute_type="int8_float16" if USE_GPU else "int8",
        ttfs_p99_latency=0.5 if fast() else 0.7 if ON_PC else 1.2,  # measured
        settings=WhisperSTTService.Settings(model=STT_MODEL, initial_prompt=CALLED),
    )


def make_tts(label: str) -> TTSService:
    engine, voice = VOICES.get(label, VOICES[DEFAULT_VOICE])
    if engine == "edge":
        tts = EdgeTTSService(voice)
    else:
        tts = OwnVoice(settings=KokoroTTSService.Settings(voice=voice))
    tts._text_aggregator = EarlyTextAggregator(aggregation_type=TextType.SENTENCE)
    return tts


async def run_session(connection, voice: str, session_key: str, quiet: bool = False, named: bool | None = None, device: str = "", is_locked: bool = False):
    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    patient = Patient(turn_analyzer=LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=MAX_PAUSE)))
    brain = OpenClawBrain(session_key)
    brain.quiet = quiet
    brain.phone.here = device == "phone"
    brain.lock(is_locked and brain.phone.here)
    brain.attention.device, brain.attention.elsewhere = brain.device, brain.heard_elsewhere
    if named is not None:
        brain.attention.by_name(named, called=not quiet)
    context = LLMContext()
    user, assistant = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                start=[TurnStart(brain)],
                stop=[patient]
            ),
            user_turn_stop_timeout=4.5,  # the last resort if speech recognition fails; ears.Patient waits for the rest of a sentence
            vad_analyzer=await asyncio.to_thread(notices_speech),
        ),
    )
    replace_pieces(user)
    latency = UserBotLatencyObserver()
    started = datetime.now()
    if session_key == MAIN_CHAT:
        brain.record = CALLS / f"{started:%Y%m%d-%H%M%S-%f}.json"
    ears = make_stt()
    ears.brain, brain.ears, brain.patient = brain, ears, patient
    patient.sure = brain.phone.whole
    ears.unanswered = lambda: brain.talk.unanswered and not brain.quiet
    ears.my_words = lambda: [*(ANSWERS if any(s.asked for s in brain._skills) else []), *brain.phone.words(), *wordbook.expected(), *names.words()][:36]
    ears.taught = wordbook.book.fix
    speech = make_tts(voice)
    speech.written = brain.written = captions.Written()
    worker = PipelineWorker(
        Pipeline(
            [
                transport.input(),
                ears,
                user,
                brain,
                speech,
                transport.output(),
                captions.Shows(lambda news: brain.tell(news)),
                assistant,
            ]
        ),
        params=PipelineParams(enable_metrics=True),
        observers=[latency, VoiceLength(brain)],
        rtvi_observer_params=RTVIObserverParams(user_transcription_enabled=False),  # brain.show does that, once per sentence
        idle_timeout_secs=None,
    )
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)

    @latency.event_handler("on_latency_measured")
    async def on_latency(_observer, seconds: float):
        if brain.asked_to_wait:
            # That was only "One moment" or "Let me check", so it would flatter the average.
            logger.info(f"Asked the user to wait after {seconds:.2f}s")
            return
        logger.info(f"LATENCY {seconds:.2f}s")
        await worker.rtvi.send_server_message({"latency": round(seconds, 2)})

    @latency.event_handler("on_latency_breakdown")
    async def on_breakdown(_observer, breakdown):
        logger.info(f"BREAKDOWN {breakdown.model_dump_json(exclude_none=True)}")

    brain.tell = lambda news: asyncio.ensure_future(worker.rtvi.send_server_message(news)) and None

    def show(text: str, final: bool):
        said = RTVI.UserTranscriptionMessageData(text=text, user_id="", timestamp=time_now_iso8601(), final=final)
        asyncio.ensure_future(worker.rtvi.push_transport_message(RTVI.UserTranscriptionMessage(data=said)))

    brain.show = show
    looking = asyncio.create_task(brain.attention.look_around())
    ready = asyncio.create_task(brain.phone.get_ready())
    showing: list[asyncio.Task] = []  # tells the app about the tasks

    @transport.event_handler("on_client_connected")
    async def on_connected(_transport, _client):
        brain.get_ready()
        brain.tell({"captions": True, "attention": brain.attention.state, "voice": {"known": users_voice.known, "only": users_voice.only}})
        if device == "phone":  # the microphone as it is; a file called "phone-cleaned" here goes back to Android's sound for calls
            brain.tell({"clear": not (Path(__file__).parent / "phone-cleaned").exists()})
        if not brain.quiet:
            away = stand.linked and session_key == MAIN_CHAT and not brain.locked.on  # otherwise the server would have taken this call
            await worker.queue_frames([TTSSpeakFrame(manner.greeting(news=away, keep=session_key == MAIN_CHAT) + (" The home server is not answering, so I am running on your PC." if away else ""))])
        if session_key == MAIN_CHAT:
            brain.news += spoken_alone
            spoken_alone.clear()
            rough.book.untold = True
        calls.append(brain)
        showing.append(asyncio.create_task(board.keep(brain, brain._skills)))
        if session_key == MAIN_CHAT and work_desk.untold and not brain.locked.on:
            await asyncio.sleep(2)  # after the greeting, and after what they called for
            await work_desk.catch_up(lambda text: brain.remind(text, gentle=True))

    @worker.rtvi.event_handler("on_client_message")
    async def on_message(_rtvi, message):
        if message.type == "quiet":
            brain.quiet = bool(message.data)
        elif message.type == "attention":
            brain.attention.set_mode(str(message.data))
        elif message.type == "named":
            brain.attention.by_name(bool(message.data))
        elif message.type == "way" and isinstance(message.data, dict):
            way = {k: int(message.data.get(k) or 0) for k in ("lost", "sent", "delay", "clear")}
            logger.info(f"The way from their {device or 'pc'}: {way['lost']} of {way['sent']} pieces of sound lost, {way['delay']} ms{', ' + str(way['clear']) + '% of it clear' if 'clear' in message.data else ''}")
        elif message.type == "locked":
            brain.lock(bool(message.data) and brain.phone.here)
        elif message.type == "wake":
            brain.attention.pressed(by_name=message.data == "name")
        elif message.type == "sleep":
            brain.attention.sleep()

    @transport.event_handler("on_client_disconnected")
    async def on_disconnected(_transport, _client):
        if brain in calls:
            calls.remove(brain)
        await runner.cancel()

    try:
        await runner.run()
    finally:
        for job in (looking, *showing):
            job.cancel()
        if brain in calls:
            calls.remove(brain)
    if session_key == MAIN_CHAT:
        keep_call(brain.record, started, brain.theirs(spoken_turns(context)))
        tidier.used = time.monotonic()
        await learn()


async def learn() -> bool:
    """Remember what the finished calls said about the user. True if the chat was started afresh."""
    await memory.learn(busy={brain.record for brain in calls})
    if memory.forgot and not any(brain.record for brain in calls):
        try:
            await memory.new_chat(MAIN_CHAT)
            return True
        except Exception as e:
            logger.warning(f"Could not start a new chat: {e!r}")
    return False


async def keep_learning(every: float = 60):
    """Try again later when the cloud was down at the end of a call."""
    while True:
        await asyncio.sleep(every)
        if all(time.monotonic() - brain.heard > 120 for brain in calls) and {*CALLS.glob("*.json")} - {brain.record for brain in calls}:
            await learn()


calls: list[OpenClawBrain] = []  # the calls going on now
spoken_on: dict[str, str] = {}  # by chat: the device that the brain believes they speak to
spoken_alone: list[str] = []  # reminders spoken outside a call, for the brain to know next time


async def say_reminder(text: str, gentle: bool = False, private: bool = False, ring: bool = False, tried: bool = False) -> bool:
    """Speak a due reminder in the call, or through this PC's speakers when there is none. tried: the server did not take it."""
    if private:
        keep_private(text)
    if share.for_server.get() and not tried:
        return await share.tell_server(text, gentle, private)  # the server had this PC do something, and this is about it
    if not tried and stand.linked and stand.near and not calls and await share.tell_server(text, gentle, private):
        return True  # the server knows whether a call is open, and reaches the phone
    for brain in reversed(calls):
        if await brain.remind(text, gentle, ring, private):
            if time.monotonic() - brain.heard > 120:  # the call is open, but maybe nobody is there
                await to_phones(text)
            return True
    text = manner.by_itself(text)
    if text not in notices.waiting:  # it comes again if nobody could be reached
        notices.waiting.append(text)  # they may be away, and read it later
    pc = await around()
    if pc and pc["idle"] < butler.THERE:  # they sit at the PC: once is enough
        aloud = await out_loud(text)
        sent = 0 if aloud else await to_phones(text)
    elif ring:  # nobody knows where they are, and a reminder must not be missed
        aloud, sent = await asyncio.gather(out_loud(text), to_phones(text))
    else:
        sent = await to_phones(text)
        aloud = False if sent else await out_loud(text)
    if aloud or sent:
        how = "said by yourself, aloud" if aloud else "sent to the user's phone as a notification"
        spoken_alone.append(f'At {datetime.now():%I:%M %p} you {how}: "{lookup.without_private(text) if private else text}"')
    return bool(aloud or sent)


async def out_loud(text: str) -> bool:
    try:
        await asyncio.to_thread(play_aloud, text)
        return True
    except Exception as e:
        logger.warning(f"Could not play the reminder: {e!r}")
        return False


async def to_phones(text: str) -> int:
    """Only the home server's ARCON sends notifications, because it is always on."""
    return 0 if ON_PC else await push.send(text)


async def carry_out(command: str, why: str = "", sure: bool = False):
    """Do what the user asked for earlier, in the call or without one."""
    for brain in reversed(calls):
        if await brain.do_now(command, why, sure):
            return
    able = [s for s in abilities() if not isinstance(s, Reader)]
    await say_reminder(f"{why} {await by_itself(able, command, sure)}".strip())


async def begin_watching(what: str) -> tuple[str, str]:
    if not ON_PC:
        name, problem = await far.watch_for(what)
        if name:
            rough.EVENTS[f"watch {name}"] = (lambda: far.watching(name), lambda: far.seen(name))
        return name and f"watch {name}", problem
    task, problem = await Screen.watch_for(what)
    if not task:
        return "", problem
    name = f"watch {what} {id(task)}"
    rough.EVENTS[name] = (lambda: not task.done(), lambda: task.result() if not task.cancelled() and not task.exception() else None)
    return name, ""


def job_went_well(kind: str) -> bool | None:
    job = next((j for j in reversed(desk.jobs) if j.do == kind), None)
    return None if not job or job.stopped else job.process.returncode == 0


rough.carry_out, rough.begin_watching, rough.timers = carry_out, begin_watching, lambda: reminders.waiting()
tasks.make_crew = lambda: Crew(abilities(), reminders)
tasks.in_call = lambda: bool(calls)


async def reminders_on(first: date, last: date) -> list[tuple[datetime, str]]:
    """The reminders on some days, for "what do I have on Monday"."""
    now, found = datetime.now(), []
    for job in await reminders.waiting():
        due = datetime.fromtimestamp(job["state"]["nextRunAtMs"] / 1000)
        for n in range(min((last - first).days, 31) + 1):
            if not job["name"].endswith("timer") and comes_on(job, first + timedelta(days=n), now):
                found.append((datetime.combine(first + timedelta(days=n), due.time()), job["name"]))
    return found


agenda.reminders_on = reminders_on


async def true_now(condition: str) -> str:
    """Whether something in the world is so right now: the facts, or nothing."""
    now, jobs = await look_around()
    goal = f"Find out only whether this is true right now: {condition}. Look it up, twice at most, and do nothing else. Then call finished; its report begins with YES or NO, and after YES comes one spoken sentence with the facts and numbers."
    work = Work(tasks.make_crew(), condition, [("user", condition)], [], jobs, now, memory.home, goal=goal)
    work.told = True  # it is not announced as a task
    await work.run()
    match = re.match(r"\W*yes\W+(.+)", work.result, re.I | re.S)
    logger.info(f"Looked whether something is so: {'yes' if match else 'not yet'}")
    return match[1].strip() if match else ""


moments.true_now = true_now
rough.EVENTS |= {
    "recording": (lambda: recorder.busy if ON_PC else far.pc.now["recording"], lambda: True),
    "research": (lambda: research.desk.now is not None, lambda: None if research.desk.failed else True),
    "download": (lambda: bool(unfinished()) if ON_PC else far.pc.now["download"], lambda: True),
    **{kind: (lambda kind=kind: bool(desk.find(kind)) if ON_PC else far.job_runs(kind), lambda kind=kind: job_went_well(kind) if ON_PC else far.job_went_well(kind)) for kind in ("build", "test", "lint")},
}


class Notices:
    """What the icon next to the clock shows as a Windows notification. It asks for news every 2 seconds."""

    def __init__(self):
        self.waiting: list[str] = []

    def take(self) -> list[str]:
        taken, self.waiting = self.waiting[-5:], []
        return taken


notices = Notices()


def play_aloud(text: str):
    """A chime, then the text."""
    if not ON_PC:
        return far.play_aloud(text)
    import winsound

    speech, rate = np.zeros(0), 24000
    if text:
        speech, rate = make_tts(DEFAULT_VOICE)._kokoro.create(text, voice=VOICES[DEFAULT_VOICE][1])
    t = np.arange(int(rate * 0.35)) / rate
    chime = [0.2 * np.sin(2 * np.pi * note * t) * np.exp(-9 * t) for note in (660, 880)]
    # The quiet start gives speakers that switch themselves off time to wake up.
    sound = np.concatenate([np.zeros(rate // 2), *chime, np.zeros(rate // 5), speech])
    file = io.BytesIO()
    with wave.open(file, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((np.clip(sound, -1, 1) * 32767).astype(np.int16).tobytes())
    winsound.PlaySound(file.getvalue(), winsound.SND_MEMORY)


def notify(text: str):
    """What the server's ARCON has to say while no call is open there."""
    notices.waiting.append(text)
    play_aloud(text)


async def quietly(text: str, where: str, private: bool) -> bool:
    """News that could wait for a good moment: in the call or at the PC, or as a notification on the phone."""
    if private:
        keep_private(text)
    if where == "phone":
        text = manner.by_itself(text)
        if not await to_phones(text):
            return False
        how = "sent to the user's phone as a notification"
    else:
        for brain in reversed(calls):
            if time.monotonic() - brain.heard < 240 or len(calls) == 1:
                return await brain.remind(text, True, False, private)
        text = manner.by_itself(text)
        if not await out_loud(text):
            return False
        how = "said by yourself, aloud"
    spoken_alone.append(f'At {datetime.now():%I:%M %p} you {how}: "{lookup.without_private(text) if private else text}"')
    return True


async def around() -> dict | None:
    """How things stand at the PC, or None if it is off or away."""
    if ON_PC:
        now, numbers = await asyncio.to_thread(moments.look), await asyncio.to_thread(gauges)
        try:
            others = await asyncio.to_thread(wake.others_listening)
        except OSError:
            others = False
        return now | {"full": numbers["full"], "others": others}
    if not far.pc.on or not (now := far.pc.now.get("moment")):
        return None
    return now | {"full": far.pc.now["gauges"].get("full", ""), "others": far.pc.now.get("others", False)}


async def how_is_the_phone() -> dict | None:
    if not phone.link.on:
        return None
    try:
        return await phone.link.do("state")
    except phone.Gone:
        return None


async def first_today(now: datetime) -> datetime | None:
    """When the first thing of the day begins."""
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    events = [*await calendars.all(now, end), *await asyncio.to_thread(agenda.applications_on, now)]
    return min((e.start for e in events if not e.all_day and now < e.start < end), default=None)


butler.calls, butler.say, butler.around = calls, quietly, around
butler.home = lambda: memory.home
selfcheck.pc, selfcheck.server = lambda: ON_PC or far.pc.on, lambda: not stand.linked or not stand.here
selfcheck.ears = lambda: "I listen and speak with your PC's graphics card" if fast() else "I listen and speak with the server's processor, a little slower than usual"
butler.urgent = lambda text, private: say_reminder(text, private=private)
reminders = Reminders(partial(say_reminder, ring=True))
skills.speak_up = butler.speak_up
butler.now_or_later = partial(say_reminder, tried=True)


async def pass_on(item: dict) -> bool:
    """On the PC: the server does the talking, because it knows whether a call is open, and reaches the phone."""
    for_server = share.for_server.get()
    if not for_server and not (stand.linked and stand.near and not calls):
        return False
    for _ in range(2):  # it has a number, so asking again never says it twice
        if await share.tell_server(item["text"], item["gentle"], item["private"], must=item["must"], number=item["id"]):
            return True
    return False


butler.pass_on = pass_on


async def tell_message(text: str):
    """Somebody wrote, on the PC. Only who, and only in a talk or with earphones: see announce.py."""
    if stand.linked and stand.near and not calls:
        await share.tell_server(text, True, True, "soon", "messages", number=butler.new_number())
    else:
        await butler.tell(text, "soon", "messages", private=True)
briefing = Briefing(lambda: memory.home, reminders.waiting)
memory = Memory()
stand.reminders, stand.say, stand.calls = reminders, say_reminder, calls
reminders.here = briefing.here = lambda: stand.here
rough.mine = stand.mine
if not ON_PC:
    rough.ready = lambda: reminders.settled.wait()
catchup.BOOKS["rough"].reload, catchup.BOOKS["words"].reload, catchup.BOOKS["open"].reload = rough.book.read, wordbook.book.read, keeper.ledger.read
if stand.linked:
    memory.also = standin.FOR_SERVER


def warm_speech():
    """The first use of each model is slow, so do it before anyone is waiting."""
    ears, voice = make_stt(), make_tts(DEFAULT_VOICE)
    segments, _ = ears._model.transcribe(np.zeros(16000, np.float32), language="en")
    list(segments)
    voice._kokoro.create("Warming up the voice now.", voice=VOICES[DEFAULT_VOICE][1])
    logger.info(f"Voice runs on {voice._kokoro.sess.get_providers()[0]}")
    return voice._kokoro


async def brain_is_up(seconds: float = 90):
    """start.py starts the brain at the same time as this server; wait until it answers."""
    health = os.environ["ARCON_GATEWAY_URL"].replace("ws", "http", 1) + "/healthz"
    async with httpx.AsyncClient(timeout=2) as http:
        for _ in range(int(seconds * 4)):
            try:
                (await http.get(health)).raise_for_status()
                return
            except httpx.HTTPError:
                await asyncio.sleep(0.25)
    logger.warning("The brain has not answered yet")


async def warm_brain():
    """Load the model and its long instructions now, not during the first question."""
    client = Gateway("agent:main:warmup")
    try:
        await decide([("user", "Hello.")], patience=60)
        for _ in range(60):
            try:
                run = await client.start("Reply with: ready")
                break
            except Exception as e:  # it says that it is up a little before it takes messages
                if "startup" not in str(e) and "closed" not in str(e):
                    raise
                await asyncio.sleep(0.5)
        else:
            raise TimeoutError("it takes no messages yet")
        result = await collect_result(client.events(run))
        logger.info(f"Brain warm-up: {result.status}")
    except Exception as e:
        logger.warning(f"Brain warm-up failed: {e}")
    finally:
        await client.cleanup()


webrtc = SmallWebRTCRequestHandler()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Loading speech models (the first start downloads them)")
    keeping = [] if ON_PC else [asyncio.create_task(far.pc.keep())]
    eyes = asyncio.create_task(warm_eyes()) if ON_PC else None
    try:
        await asyncio.to_thread(warm_voiceprint)
    except Exception as e:
        logger.warning(f"The model that recognises voices is missing: {e!r}")
    kokoro = await asyncio.to_thread(warm_speech)
    if ON_PC:
        try:
            await asyncio.to_thread(list_apps)
            await asyncio.to_thread(find_app, "a first name")  # looks up how every app sounds
        except Exception as e:
            logger.warning(f"Could not list the apps on this PC: {e!r}")
        await on_com(duck.restore)
        await asyncio.to_thread(put_back)
    await brain_is_up()
    try:
        await memory.read()
    except Exception as e:
        logger.warning(f"Could not read the memory: {e!r}")
    await warm_brain()
    await learn()
    butler.after_restart()
    label.book.tidy()
    jobs = [roomy.measure(), roomy.watch(lambda: any(time.monotonic() - brain.heard < 120 for brain in calls)), reminders.watch(), keep_learning(), tidier.keep(lambda: max((brain.heard for brain in calls), default=0)), briefing.watch(), rough.keep(), stand.keep(), stand.keep_copies()]
    if VOICES[DEFAULT_VOICE][0] == "kokoro":
        jobs.append(swift.get_ready(kokoro, VOICES[DEFAULT_VOICE][1], wake.speed(), lambda: all(time.monotonic() - brain.heard > 8 for brain in calls)))
    if not stand.linked:
        jobs += [reminders.page.keep(), comingpage.keep()]  # two ARCONs with the same page would cancel each other's reminders
    if ON_PC:
        try:
            await eyes
        except Exception as e:
            logger.warning(f"The local model could not look at a picture: {e!r}")
        jobs += [announce.watch.keep(alerts.everything, partial(on_com, settings.earphones), tell_message), keep_scanning(), watch_jam(), music.keep_heard(), card.Games(full_screen).keep()]
        ears, voice = make_stt(), make_tts(DEFAULT_VOICE)  # the ones that are loaded already
        share.abilities, share.gauges, share.recording, share.play = abilities, gauges, lambda: recorder.busy, notify
        share.model, share.voice, share.voice_thread = ears._model, voice._kokoro, _voice_thread
        if (Path(__file__).parent / "link.json").exists():
            voiceprint.other_copy = ("your home server", share.forget_voice_there)
    here = lambda: briefing.here()  # noqa: E731
    jobs += [butler.watch.keep(here), butler.notice(here, how_is_the_phone, first_today), homelab.watch(here)]
    jobs += [go_on_after_restart(), applications.watch(lambda: briefing.here()), moments.watch.keep(), routines.keep(lambda: briefing.here())]
    background = [*keeping, *(asyncio.create_task(job) for job in jobs)]
    logger.info("Ready")
    yield
    for job in background:
        job.cancel()
    await desk.stop_all()
    await webrtc.close()
    if ON_PC:
        await on_com(duck.restore)


app = FastAPI(lifespan=lifespan)
# Refuse other host names, so a website cannot reach this server through DNS tricks.
# ARCON_HOST: the home server's name in the user's private network (Tailscale), which the phone uses.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", *filter(None, [os.environ.get("ARCON_HOST")])])


@app.get("/api/voices")
def voices():
    if stand.linked and stand.near and stand.about:
        return {"app": 0} | stand.about | {"server": False, "leads": "server"}  # this PC's window, with the server's settings
    return {"voices": list(VOICES), "default": DEFAULT_VOICE, "attention": kept_mode(), "voice": {"known": users_voice.known, "only": users_voice.only}, "server": not ON_PC, "leads": "pc" if stand.linked else "", "app": 1}


@app.get("/api/pc")
async def pc_now():
    """The numbers ARCON's window shows."""
    return await asyncio.to_thread(gauges)


@app.post("/api/offer")
async def offer(request: SmallWebRTCRequest, background: BackgroundTasks):
    data = request.request_data or {}
    if not data.get("here") and (answer := await stand.call(asdict(request))):
        return answer  # "here" is for tests of this one
    voice = data.get("voice", DEFAULT_VOICE)
    # Timing runs use a throwaway chat, so they stay out of the user's own.
    session_key = MAIN_CHAT
    if test := data.get("test"):
        name = test if isinstance(test, str) and test.isalnum() else uuid.uuid4().hex
        session_key = f"agent:main:test-{name}"

    async def start(connection):
        background.add_task(run_session, connection, voice, session_key, bool(data.get("quiet")), data.get("named"), str(data.get("device", "")), bool(data.get("locked")))

    return await webrtc.handle_web_request(request, start)


@app.patch("/api/offer")
async def ice(request: SmallWebRTCPatchRequest):
    await webrtc.handle_patch_request(request)
    return {"status": "success"}


if ON_PC:
    app.include_router(share.router)
else:

    @app.post("/api/from-pc", dependencies=[Depends(share.allowed)])
    async def from_pc(text: str = Body(), gentle: bool = Body(False), private: bool = Body(False), weight: str = Body(""), kind: str = Body(""), must: bool = Body(False), number: str = Body("")) -> bool:
        """The PC has news about something it was asked to do from here. weight: it can wait for a good moment."""
        if weight:
            await butler.tell(text, weight, kind, private, number=number)
            return True
        return await butler.speak_up(text, gentle, private, must, number)

    app.post("/api/forget-voice", dependencies=[Depends(share.allowed)])(share.forget_voice)
    app.include_router(standin.router)


def from_our_page(request: Request):
    """Other websites cannot add this header, so they cannot use these addresses."""
    if "x-arcon" not in request.headers:
        raise HTTPException(403)


if not ON_PC:
    app.include_router(push.router, dependencies=[Depends(from_our_page)])
    app.include_router(phone.router, dependencies=[Depends(from_our_page)])


@app.get("/api/notices", dependencies=[Depends(from_our_page)])
def take_notices():
    return notices.take()


@app.post("/api/only-me", dependencies=[Depends(from_our_page)])
async def only_me(only: bool = Body()):
    await stand.only_me(only)
    if users_voice.known:
        users_voice.set_only(only)
    return {"known": users_voice.known, "only": users_voice.only}


@app.get("/api/conversation", dependencies=[Depends(from_our_page)])
async def conversation() -> dict:
    """What was said lately, on this device or another one."""
    if stand.linked and stand.near:
        try:
            return await stand._ask("GET", "/api/conversation")
        except (httpx.HTTPError, ValueError):
            return {"lines": None}  # an older ARCON there; the app then shows what it knows itself
    return {"lines": board.conversation.lines()}


@app.post("/api/forget-conversation", dependencies=[Depends(from_our_page)])
async def forget_conversation() -> bool:
    if stand.linked and stand.near:
        with suppress(httpx.HTTPError, ValueError):
            await stand._ask("POST", "/api/forget-conversation")
    board.conversation.clear()
    return True


@app.post("/api/open-note", dependencies=[Depends(from_our_page)])
async def open_note(note: str = Body(embed=True)):
    """Show the page with a task's whole result, on the PC the app runs on."""
    if ON_PC:
        await share.open_here(note, "")


@app.post("/api/stop", dependencies=[Depends(from_our_page)])
async def stop():
    """Stop ARCON; start.py then stops the other parts."""
    main_server.should_exit = True
    for brain in list(calls):
        await brain.push_error("ARCON was stopped.")
    return {"status": "stopping"}




class FreshFiles(StaticFiles):
    """The page. The browser asks each time whether it changed, or it would show an old one after an update."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", FreshFiles(directory=ROOT / "web", html=True))

if __name__ == "__main__":
    main_server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=int(os.environ.get("ARCON_VOICE_PORT", "7870")),
            timeout_graceful_shutdown=5,
            access_log=False,  # the page and the icon ask something every few seconds
        )
    )
    main_server.run()
