"""Other languages: translates what the user wants to say, and says it with a voice of that language.

ARCON's own voice only knows English. For the rest it borrows Microsoft Edge's online voices, which are free. Only the
translated sentence goes there. Without internet ARCON says it with its own voice.
"""

import json
import re
from collections import OrderedDict
from collections.abc import AsyncGenerator

import av
import edge_tts
import httpx
from loguru import logger

from lookup import ask_cloud, ask_local
from numerals import as_digits
from skills import Skill, Turns, shape

VOICES = {
    "hi": "hi-IN-MadhurNeural", "te": "te-IN-MohanNeural", "ta": "ta-IN-ValluvarNeural", "kn": "kn-IN-GaganNeural", "ml": "ml-IN-MidhunNeural", "mr": "mr-IN-ManoharNeural", "bn": "bn-IN-BashkarNeural", "gu": "gu-IN-NiranjanNeural", "ur": "ur-IN-SalmanNeural",
    "ja": "ja-JP-KeitaNeural", "zh": "zh-CN-YunxiNeural", "ko": "ko-KR-InJoonNeural", "fr": "fr-FR-HenriNeural", "de": "de-DE-ConradNeural", "es": "es-ES-AlvaroNeural", "it": "it-IT-DiegoNeural", "pt": "pt-BR-AntonioNeural", "ar": "ar-SA-HamedNeural", "ru": "ru-RU-DmitryNeural",
    "nl": "nl-NL-MaartenNeural", "tr": "tr-TR-AhmetNeural", "th": "th-TH-NiwatNeural", "id": "id-ID-ArdiNeural", "vi": "vi-VN-NamMinhNeural", "pl": "pl-PL-MarekNeural", "sv": "sv-SE-MattiasNeural", "el": "el-GR-NestorasNeural", "he": "he-IL-AvriNeural", "uk": "uk-UA-OstapNeural",
}  # fmt: skip
SCRIPTS = (  # letters that tell the language
    ("hi", "\u0900-\u097f"), ("bn", "\u0980-\u09ff"), ("gu", "\u0a80-\u0aff"), ("ta", "\u0b80-\u0bff"), ("te", "\u0c00-\u0c7f"), ("kn", "\u0c80-\u0cff"), ("ml", "\u0d00-\u0d7f"),
    ("th", "\u0e00-\u0e7f"), ("ar", "\u0600-\u06ff"), ("he", "\u0590-\u05ff"), ("el", "\u0370-\u03ff"), ("ru", "\u0400-\u04ff"), ("ko", "\uac00-\ud7af"), ("ja", "\u3040-\u30ff"), ("zh", "\u4e00-\u9fff"),
)  # fmt: skip
_known: OrderedDict[str, tuple[str, bool]] = OrderedDict()  # sentences ARCON is about to say: their language, and whether slowly


def squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def remember(text: str, code: str, slowly: bool = False):
    _known[squash(text)] = code, slowly
    while len(_known) > 40:
        _known.popitem(last=False)


def language_of(text: str) -> tuple[str, bool]:
    """(the language a sentence has to be spoken in, whether slowly). "" is English."""
    said = squash(text)
    if len(said) > 1:
        for known, found in reversed(_known.items()):
            if said == known or len(said) > 5 and said in known:  # a long text is spoken sentence by sentence
                return found
    letters = len(re.findall(r"[^\W\d_]", text))
    for code, letters_of in SCRIPTS:
        if letters and len(re.findall(f"[{letters_of}]", text)) > letters * 0.5:
            return code, False
    return "", False


async def speech(text: str, code: str, slowly: bool, rate: int) -> AsyncGenerator[bytes, None]:
    """The sentence as sound: 16 bit, one channel."""
    decoder, resampler = av.CodecContext.create("mp3", "r"), av.AudioResampler(format="s16", layout="mono", rate=rate)

    def decoded(data: bytes) -> bytes:
        return b"".join(out.to_ndarray().tobytes() for packet in decoder.parse(data) for frame in decoder.decode(packet) for out in resampler.resample(frame))

    async for chunk in edge_tts.Communicate(text, VOICES[code], rate="-35%" if slowly else "+0%").stream():
        if chunk["type"] == "audio" and (sound := decoded(chunk["data"])):
            yield sound
    if sound := decoded(b""):
        yield sound


ASK = """\
Translate what the user wants to say into the language they name, the way a native speaker would say it in everyday life, not word for word. Every number, price, time and name stays exactly the same.
Reply as JSON: {"code": the two-letter code of the language, "text": the translation in its own script, "latin": how it sounds in Latin letters if its script is not Latin, else ""}"""


async def translated(text: str, to: str) -> tuple[str, str, str]:
    """(two-letter code, the translation, how it sounds in Latin letters)"""
    by_ear = " (written down by ear, so a word can be wrong or misspelt: take what makes sense)" if to == "English" else ""
    messages = [{"role": "system", "content": ASK}, {"role": "user", "content": f"Into {to or 'Hindi'}{by_ear}: {as_digits(text)}"}]
    form = shape(code=str, text=str, latin=str)
    try:
        found = json.loads(await ask_cloud(messages, 8, 500, form))
    except (httpx.HTTPError, KeyError, ValueError):
        found = json.loads(await ask_local(messages, 12, 500, form))
    return found["code"].lower()[:2], found["text"].strip(), found["latin"].strip()


class Tongues(Skill):
    SHAPE = shape(do=str, text=str, to=str, slowly=bool)

    _last_one: dict | None = None  # for "say that again slowly"

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Languages: {want['do']} {want['to']}")
        if want["do"] == "again":
            if not self._last_one:
                return "What should I say, and in which language?", ""
            remember(self._last_one["text"], self._last_one["code"], bool(want["slowly"]))
            return f"{self._last_one['text']}\n", ""
        if not want["text"]:
            return f"What should I say in {want['to'] or 'that language'}?", ""
        code, text, latin = await translated(want["text"], want["to"])
        self._last_one = {"code": code, "text": text}
        if code == "en":
            return (text if want.get("plain") else f'In English: "{text}"'), ""
        if code not in VOICES:
            return f"In {want['to']}: {latin or text}. I have no voice for that language, so I don't say it well.", ""
        remember(text, code, bool(want["slowly"]))
        return f"{text}\n", ""
