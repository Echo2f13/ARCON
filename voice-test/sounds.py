"""Compares names by their sound: speech recognition writes "world tap" for "WhatsApp" and "hockey" for "haki"."""

import re
from functools import lru_cache

# First words that many names share or that say nothing: "Microsoft Edge", "Google Drive".
MAKERS = re.compile(r"(microsoft|windows|google|nvidia|intel|lenovo|visual|epic|python|file|game|task|system|control|hyper|voice|click)", re.I)
VOWELS = "aeiouæɑɒɔəɚɛɜɪʊʌᵻɐ"
ALIKE = [set(group) for group in ("tdɾθð", "pb", "kɡg", "fv", "szʃʒ", "mnŋ", "ɹrlɫ", "wv", "ʤʧʃʒ", "wʊu", "jiɪ")]


@lru_cache(4096)
def sound(text: str) -> str:
    """How a text sounds, in the signs of a dictionary, without stress and length."""
    text = re.sub(r"[-_.]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text))
    text = " ".join(word if word.isupper() and len(word) < 4 else word.lower() for word in text.split())
    text = re.sub(r"\bvs ?code\b", "V S code", text, flags=re.I)
    return re.sub(r"[^\w]|[ˈˌː]", "", _speaker().phonemize(text))


@lru_cache(1)
def _speaker():
    from kokoro_onnx.tokenizer import Tokenizer  # the voice uses it too

    return Tokenizer()


def _far(a: str, b: str) -> float:
    if a == b:
        return 0
    if a in VOWELS and b in VOWELS:
        return 0.35
    if any(a in group and b in group for group in ALIKE):
        return 0.35
    return 0.7 if a in "tdsz" and b in "tdsz" else 1


def _drop(a: str) -> float:
    return 0.4 if a in VOWELS or a in "ɹrlhj" else 0.8


def alike(first: str, second: str) -> float:
    """How much two texts sound the same, from 0 to 1."""
    a, b = sound(first), sound(second)
    if min(len(a), len(b)) < 0.7 * max(len(a), len(b), 1):
        return 0  # "music" is not "YouTube Music"
    row = [0.0]
    for y in b:
        row.append(row[-1] + _drop(y))
    for x in a:
        above, row = row, [row[0] + _drop(x)]
        for j, y in enumerate(b):
            row.append(min(above[j] + _far(x, y), above[j + 1] + _drop(x), row[j] + _drop(y)))
    return max(0.0, 1 - row[-1] / max(len(a), len(b)))


def closest(heard: str, names: list[str]) -> list[tuple[float, str]]:
    """The names that sound most like what was heard, best first."""

    def score(name: str) -> float:
        parts = re.sub(r"[-_]+", " ", name).split()
        maker, _, rest = heard.partition(" ")
        if rest and len(parts) > 1 and maker.lower() == parts[0].lower() and MAKERS.fullmatch(maker):
            return alike(rest, " ".join(parts[1:]))  # "Google answers" is not "Google Calendar"
        part = alike(heard, parts[0]) - 0.03 if len(parts) > 1 and len(parts[0]) > 3 and not MAKERS.fullmatch(parts[0]) else 0
        return max(alike(heard, name), part)  # "Riot" is enough for "Riot Client"

    return sorted(((score(name), name) for name in names), reverse=True)
