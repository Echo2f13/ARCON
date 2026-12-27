"""Spoken Telugu and Hindi numbers as digits: "నాలుగు వందల యాభై" is 450, "ढाई सौ" is 250.

A language model translates a price in words wrongly now and then. Digits it keeps as they are.
"""

import re

TELUGU = {
    "ఒకటి": 1, "రెండు": 2, "మూడు": 3, "నాలుగు": 4, "ఐదు": 5, "అయిదు": 5, "ఆరు": 6, "ఏడు": 7, "ఎనిమిది": 8, "తొమ్మిది": 9, "పది": 10, "పదకొండు": 11, "పన్నెండు": 12, "పదమూడు": 13, "పద్నాలుగు": 14, "పధ్నాలుగు": 14, "పదిహేను": 15, "పదునైదు": 15,
    "పదహారు": 16, "పదిహేడు": 17, "పద్దెనిమిది": 18, "పద్ధెనిమిది": 18, "పంతొమ్మిది": 19, "పందొమ్మిది": 19, "ఇరవై": 20, "ఇరవయ్యి": 20, "ముప్పై": 30, "ముప్ఫై": 30, "నలభై": 40, "యాభై": 50, "అరవై": 60, "డెబ్బై": 70, "డెబ్భై": 70, "ఎనభై": 80, "తొంభై": 90,
}  # fmt: skip
HINDI = dict(zip(
    "एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस"
    " इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर"
    " छिहत्तर सतहत्तर अठहत्तर उन्यासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे".split(), range(1, 100), strict=True)) | {
    "पाँच": 5, "छः": 6, "छे": 6, "पन्द्रह": 15, "पंद्रा": 15, "अट्ठारह": 18, "चवालीस": 44, "सड़सठ": 67, "उनासी": 79}  # fmt: skip
TIMES = {
    "వంద": 100, "వందలు": 100, "వందల": 100, "నూరు": 100, "నూట": 100, "వెయ్యి": 1000, "వేయి": 1000, "వేలు": 1000, "వేల": 1000, "లక్ష": 100_000, "లక్షలు": 100_000, "లక్షల": 100_000, "కోటి": 10_000_000, "కోట్లు": 10_000_000, "కోట్ల": 10_000_000,
    "सौ": 100, "हजार": 1000, "हज़ार": 1000, "लाख": 100_000, "करोड़": 10_000_000,
}  # fmt: skip
MANY = {"వందలు", "వందల", "వేలు", "వేల", "లక్షలు", "లక్షల", "కోట్లు", "కోట్ల"}  # only after a number: "వేలు" alone is also a finger
HALVES = {"डेढ़": 1.5, "ढाई": 2.5}  # of what comes next
ADDED = {"साढ़े": 0.5, "सवा": 0.25, "पौने": -0.25}  # "साढ़े तीन सौ" is 350


def _plain(word: str) -> str:
    """One spelling for letters with a dot, which can be written in two ways."""
    return word.replace("\u095c", "\u0921\u093c").replace("\u095b", "\u091c\u093c").replace("\u095d", "\u0922\u093c")


UNITS = {_plain(k): v for k, v in (TELUGU | HINDI).items()}
TIMES = {_plain(k): v for k, v in TIMES.items()}
HALVES, ADDED = ({_plain(k): v for k, v in words.items()} for words in (HALVES, ADDED))
_glued = re.compile(f"({'|'.join(w for w, n in TELUGU.items() if n >= 20 and n % 10 == 0)})({'|'.join(w for w, n in TELUGU.items() if n < 10)})")


def _value(words: list[str]) -> float | None:
    """What the words are together, or None if they are no single number, like "six seven"."""
    if words[0] in MANY:
        return None
    total = part = 0.0
    extra, last, lowest = 0.0, "", float("inf")
    for word in words:
        if word in ADDED:
            if last not in ("", "times"):
                return None
            extra, last = ADDED[word], "added"
        elif word in HALVES or word in UNITS:
            number = HALVES.get(word) or UNITS[word]
            if last == "tens" and (number >= 10 or word not in TELUGU) or last in ("unit", "half"):
                return None  # Hindi has a word of its own for each number below a hundred
            part += number + extra
            extra, last = 0.0, "half" if word in HALVES else "tens" if number >= 20 and number % 10 == 0 else "unit"
        else:
            times = TIMES[word]
            if times == 100:  # "four hundred", and "two thousand hundred" is none
                if last == "times" and part:
                    return None
                part = ((part or 1) + extra) * 100
            else:
                if times >= lowest:
                    return None
                total, part, lowest = total + ((part or 1) + extra) * times, 0.0, times
            extra, last = 0.0, "times"
    return None if last in ("added", "half") else total + part


def as_digits(text: str) -> str:
    """The text with its bigger numbers as digits. Small ones stay, because "दो" is also "give"."""
    text = _glued.sub(r"\1 \2", _plain(text))
    known = UNITS.keys() | TIMES.keys() | HALVES.keys() | ADDED.keys()
    tokens = re.split(r"(\s+)", text)
    said, n = [], 0
    while n < len(tokens):
        run, end = [], n  # the longest run of number words from here on that is one number
        best = (0, None)
        while end < len(tokens) and (word := tokens[end].rstrip(".,!?।")) in known:
            run.append(word)
            if (value := _value(run)) is not None and not (word == "दो" and len(run) > 1):  # "पाँच सौ दो" is "give me 500"
                best = (end + 1, value)
            if word != tokens[end]:
                break
            end += 2
        if best[1] is not None and best[1] > 10 and best[1] == int(best[1]):
            tail = re.search(r"[.,!?।]*$", tokens[best[0] - 1])[0]
            said.append(f"{int(best[1])}{tail}")
            n = best[0]
        else:
            said.append(tokens[n])
            n += 1
    return "".join(said)
