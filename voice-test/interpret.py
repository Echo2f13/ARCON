"""Interpreting between the user and somebody who speaks another language.

"Be my interpreter, she speaks Spanish": from then on ARCON hears both languages, and says in each what was said in the
other. The usual speech recognition only knows English, so a second model from the same makers is loaded for as long as it
is needed. Like the first one it runs at home: no voice leaves it. See played() in hands.py for the talk itself.
"""

import os
import re
import threading
import time

import numpy as np
from loguru import logger

import elsewhere

CODES = {
    "Spanish": "es", "French": "fr", "Italian": "it", "Japanese": "ja", "Portuguese": "pt", "Chinese": "zh", "Mandarin": "zh", "Hindi": "hi", "Telugu": "te", "Tamil": "ta", "Kannada": "kn", "Malayalam": "ml", "Marathi": "mr",
    "Bengali": "bn", "Gujarati": "gu", "Punjabi": "pa", "Urdu": "ur", "German": "de", "Dutch": "nl", "Arabic": "ar", "Korean": "ko", "Russian": "ru", "Turkish": "tr", "Polish": "pl", "Greek": "el", "Swedish": "sv", "Thai": "th",
    "Vietnamese": "vi", "Indonesian": "id",
}  # fmt: skip
KEEP = 660  # seconds without use, then the model gives its memory back

ROUGHLY = {"ml"} if elsewhere.ON_PC else {"ml", "te", "kn", "bn", "gu", "mr", "pa", "ta"}  # heard badly, tried with the voices of tongues.py
PC_HEARS = {"te", "kn", "bn", "gu", "mr", "pa", "ta"}  # but well on the PC's card

UNCLEAR = "(not understood)"
far_ears = None  # on the server: asks the PC's card, see far.py. None as the answer: the PC is not there
last: tuple[str, str] = ("", "")  # what was heard last, and the code of its language
_model, _lock, _used = None, threading.Lock(), 0.0


def ears():
    """The model for many languages."""
    global _model, _used
    with _lock:
        _used = time.monotonic()
        if _model is None:
            from faster_whisper import WhisperModel

            began = time.monotonic()
            name = os.environ.get("ARCON_STT_MANY", "large-v3-turbo" if elsewhere.ON_PC else "base")
            try:
                if not elsewhere.ON_PC:
                    raise RuntimeError("no card here")
                _model = WhisperModel(name, device="cuda", compute_type="int8_float16")
            except (RuntimeError, ValueError, MemoryError):  # no card, or no room left on it
                _model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4)
            logger.info(f"Ears for other languages are ready after {time.monotonic() - began:.1f}s: {name} on {_model.model.device}")
            threading.Thread(target=_rest, daemon=True).start()
        return _model


def in_use() -> bool:
    return _model is not None and time.monotonic() - _used < 120


def put_away():
    """The card is needed for something else."""
    global _model
    with _lock:
        _model = None


def _rest():
    """Give the memory back when nobody has needed it for a while."""
    global _model
    while True:
        time.sleep(20)
        with _lock:
            if _model is None or time.monotonic() - _used > KEEP:
                _model = None
                logger.info("Ears for other languages are put away")
                return


def prepare():
    """They want to begin: the model takes some seconds to load, while ARCON still speaks."""
    if far_ears:
        threading.Thread(target=far_ears, args=(np.zeros(8000, np.float32), "Spanish"), daemon=True).start()
    else:
        threading.Thread(target=ears, daemon=True).start()


def roughly(language: str, pc_there: bool = False) -> bool:
    """Whether this language is only understood badly."""
    code = CODES.get(language, "")
    return code in ROUGHLY and not (pc_there and code in PC_HEARS)


COMMON = {  # words that give a typed sentence away, where the letters are the same as in English
    "English": "no yes okay ok hello hi the is are you i a an of to and in it that what where how do does for my your we he she have not this with on can much please thank",
    "Spanish": "el la los las de que y es está en un una por con para no al se su gracias dónde cuánto cómo del lo muy pero sí hay",
    "French": "le la les de des et est en un une pour avec pas je vous nous il elle merci où combien comment du au très mais oui c'est à",
    "German": "der die das und ist in ein eine für mit nicht ich sie wir er danke wo wie viel von zu auf sehr aber ja es den dem",
    "Italian": "il la lo gli le di che e è in un una per con non si grazie dove quanto come del al molto ma sì ci sono",
    "Portuguese": "o a os as de que e é em um uma por com para não ao se obrigado obrigada onde quanto como do da muito mas sim está",
    "Dutch": "de het een en is in van voor met niet ik je wij hij zij dank waar hoe veel op zeer maar ja dat er",
    "Indonesian": "yang di dan ini itu ke dari untuk dengan tidak saya anda kami dia terima kasih mana berapa bagaimana sangat tapi ya ada",
    "Turkish": "bir ve bu da de için ile değil ben sen siz biz o teşekkürler nerede ne kadar nasıl çok ama evet var mı",
}


def is_foreign(text: str, language: str = "") -> bool:
    """Whether this message was heard, or is written, in the other language."""
    if "".join(last[0].split()) != "".join(text.split()) or not last[1]:
        letters = [c for c in text if c.isalpha()]
        if letters and sum(ord(c) > 0x24F for c in letters) > len(letters) / 2:
            return True  # another script
        words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.lower())
        here, there = (sum(w in COMMON.get(name, "").split() for w in words) for name in ("English", language))
        return there > here
    return bool(last[1]) and last[1] != "en" and "".join(last[0].split()) == "".join(text.split())


ended = 0.0


def done():
    """They have stopped interpreting."""
    global _used, ended
    _used, ended = time.monotonic() - KEEP, time.time()


def hear(sound: np.ndarray, language: str) -> tuple[str, str]:
    """(what was said, the code of its language): in English or in this language, whichever it sounds more like."""
    global last
    last = (far_ears and far_ears(sound, language)) or _hear(sound, language)
    return last


def _hear(sound: np.ndarray, language: str) -> tuple[str, str]:
    global _used
    from faster_whisper.vad import get_speech_timestamps

    if not get_speech_timestamps(sound):
        return "", ""  # from silence and noise it makes up sentences such as "Thanks for watching"
    model, to = ears(), CODES.get(language, "")
    _, _, chances = model.detect_language(sound)
    # It often takes one Indian language for another, but it knows English when it hears it.
    code = "en" if not to or dict(chances).get("en", 0) >= 0.5 else to
    parts, _ = model.transcribe(sound, language=code, beam_size=5, condition_on_previous_text=False, initial_prompt="ARCON." if code == "en" else None)
    parts = [p for p in parts if p.no_speech_prob < 0.6]
    text = " ".join(p.text.strip() for p in parts if p.compression_ratio < 2.4)
    _used = time.monotonic()
    if parts and code != "en" and (min(p.avg_logprob for p in parts) < -0.85 or not text):
        return UNCLEAR, code
    return text.strip(), code
