"""Exact sums for the rough book: a small calculator that understands spoken maths.

The model never does arithmetic. For "18% of 4,250" the formula is made here; for a story it writes the formula, and this
works it out. Only numbers, a few functions and dates are allowed in a formula, so it cannot run anything else.
"""

import ast
import math
import operator
import re
import statistics
from datetime import date, timedelta

UNITS = {  # everything in one base unit per kind
    "length": {"mm": 0.001, "cm": 0.01, "m": 1, "km": 1000, "inch": 0.0254, "foot": 0.3048, "yard": 0.9144, "mile": 1609.344},
    "mass": {"mg": 1e-6, "g": 0.001, "kg": 1, "ounce": 0.028349523125, "pound": 0.45359237, "tonne": 1000},
    "volume": {"ml": 0.001, "l": 1, "cup": 0.2365882365, "gallon": 3.785411784, "tablespoon": 0.01478676478, "teaspoon": 0.00492892159},
    "time": {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800, "year": 31557600},
    "data": {"byte": 1, "kb": 1000, "mb": 1e6, "gb": 1e9, "tb": 1e12},
    "area": {"sqm": 1, "sqft": 0.09290304, "acre": 4046.8564224, "hectare": 10000},
    "speed": {"kmh": 1 / 3.6, "mph": 0.44704, "ms": 1},
}  # fmt: skip
SPELLED = {"millimeter": "mm", "centimeter": "cm", "meter": "m", "metre": "m", "kilometer": "km", "kilometre": "km", "inches": "inch", "feet": "foot", "ft": "foot", "gram": "g", "kilogram": "kg", "kilo": "kg", "ounces": "ounce", "lb": "pound", "lbs": "pound", "liter": "l", "litre": "l", "milliliter": "ml", "millilitre": "ml", "kilobyte": "kb", "megabyte": "mb", "gigabyte": "gb", "terabyte": "tb", "ton": "tonne", "square meter": "sqm", "square feet": "sqft", "square foot": "sqft", "celsius": "c", "fahrenheit": "f"}  # fmt: skip


def unit(name: str) -> str:
    name = re.sub(r"\bdegrees? ", "", name.lower().strip())
    return SPELLED.get(name) or SPELLED.get(name.rstrip("s")) or (name if any(name in kind for kind in UNITS.values()) or name in ("c", "f") else name.rstrip("s"))


def convert(amount: float, old: str, new: str) -> float:
    old, new = unit(old), unit(new)
    if {old, new} == {"c", "f"}:
        return amount * 9 / 5 + 32 if old == "c" else (amount - 32) * 5 / 9
    for kind in UNITS.values():
        if old in kind and new in kind:
            return amount * kind[old] / kind[new]
    raise ValueError(f"cannot turn {old} into {new}")


def _power(a, b):
    if abs(b) > 1000 or abs(a) > 1e12 and abs(b) > 20:
        raise ValueError("too big")
    return a**b


def _factorial(n):
    if n != int(n) or not 0 <= n <= 170:
        raise ValueError("no factorial")
    return math.factorial(int(n))


OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: _power}
FUNCTIONS = {
    "sqrt": math.sqrt, "abs": abs, "round": round, "min": min, "max": max, "floor": math.floor, "ceil": math.ceil, "log": math.log, "log10": math.log10, "log2": math.log2, "exp": math.exp,
    "sin": lambda x: math.sin(math.radians(x)), "cos": lambda x: math.cos(math.radians(x)), "tan": lambda x: math.tan(math.radians(x)),
    "factorial": _factorial, "sum": lambda *x: math.fsum(x), "average": lambda *x: statistics.fmean(x), "median": lambda *x: statistics.median(x), "convert": convert, "date": date.fromisoformat,
}  # fmt: skip


def work_out(formula: str, names: dict | None = None):
    """The result of a formula: a number or a date. Raises ValueError for anything it does not allow."""
    names = {"pi": math.pi, "e": math.e, "today": date.today()} | (names or {})
    if len(formula) > 400:
        raise ValueError("too long")

    def of(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, str)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.Name) and node.id in names:
            return names[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return -of(node.operand) if isinstance(node.op, ast.USub) else of(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            a, b = of(node.left), of(node.right)
            if isinstance(a, str) or isinstance(b, str):
                raise ValueError("text in a sum")
            if isinstance(a, date) and not isinstance(b, date):
                b = timedelta(days=round(b))
            elif isinstance(b, date) and not isinstance(a, date):
                a = timedelta(days=round(a))
            result = OPERATORS[type(node.op)](a, b)
            return result.days if isinstance(result, timedelta) else result
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords:
            given = [of(a) for a in node.args]
            if any(isinstance(g, str) for g in given) and node.func.id not in ("convert", "date"):
                raise ValueError("text in a sum")
            return FUNCTIONS[node.func.id](*given)
        raise ValueError(f"not allowed: {type(node).__name__}")

    try:
        result = of(ast.parse(formula.strip(), mode="eval").body)
    except (SyntaxError, TypeError, OverflowError, ZeroDivisionError, RecursionError) as e:
        raise ValueError(str(e)) from None
    if isinstance(result, complex) or isinstance(result, float) and not math.isfinite(result):
        raise ValueError("no number")
    return result


TIMES = re.compile(r"\s*\d{1,3}:\d\d(?:\s*[-+]\s*\d{1,3}:\d\d)+\s*")


def times(formula: str, unit: str = "") -> str:
    """ "14:35 + 3:50" as a time of day or, if that is no unit, as a length. "" if it is no such sum."""
    if not TIMES.fullmatch(formula):
        return ""
    minutes = sum((-1 if m[1] == "-" else 1) * (int(m[2]) * 60 + int(m[3])) for m in re.finditer(r"([-+]?)\s*(\d+):(\d\d)", formula))
    if re.search(r"time|clock|\b[ap]\.?m\b", unit, re.I):
        day, left = divmod(minutes, 1440)
        hour, minute = divmod(left, 60)
        after = {0: "", 1: " the next day", -1: " the day before"}.get(day, f" {abs(day)} days {'later' if day > 0 else 'before'}")
        return ("noon" if left == 720 else "midnight" if left == 0 else f"{(hour - 1) % 12 + 1}{f':{minute:02}' if minute else ''} {'AM' if hour < 12 else 'PM'}") + after
    minutes += 1440 if minutes < 0 and formula.count(":") == 2 else 0  # from 22:00 to 6:30 is over midnight
    hour, minute = divmod(abs(minutes), 60)
    return " and ".join(filter(None, [f"{hour} hour{'s' if hour != 1 else ''}" if hour else "", f"{minute} minute{'s' if minute != 1 else ''}" if minute or not hour else ""]))


# -- spoken maths ----------------------------------------------------------------------------------

ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALES = {"hundred": 100, "thousand": 1000, "k": 1000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "crore": 10_000_000, "crores": 10_000_000, "million": 1_000_000, "billion": 1_000_000_000}  # fmt: skip
MONEY = {"rupee": "rupees", "rupees": "rupees", "rs": "rupees", "\u20b9": "rupees", "dollar": "dollars", "dollars": "dollars", "bucks": "dollars", "$": "dollars", "euro": "euros", "euros": "euros", "\u20ac": "euros", "pounds sterling": "pounds", "\u00a3": "pounds"}  # fmt: skip


def digits(text: str) -> str:
    """Numbers written out as digits: "twenty three" -> "23", "2.5 lakh" -> "250000"."""
    text = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", text.lower())
    text = re.sub(r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)-(?=[a-z])", r"\1 ", text)
    out, number, total, going = [], 0.0, 0.0, False

    def flush():
        nonlocal number, total, going
        if going:
            value = total + number
            out.append(str(int(value)) if value == int(value) else repr(value))
        number, total, going = 0.0, 0.0, False

    words = re.findall(r"\d+(?:\.\d+)?|[a-z']+|\S", text)
    last = ""  # what kind of word the number ended with
    for i, word in enumerate(words):
        if re.fullmatch(r"\d+(?:\.\d+)?", word):
            flush()
            number, going, last = float(word), True, "digits"
        elif word in ONES and (not going or last in ("tens", "scale") and ONES[word] < 10 or last == "scale"):
            number, going, last = number + ONES[word], True, "ones"
        elif word in TENS and (not going or last == "scale"):
            number, going, last = number + TENS[word], True, "tens"
        elif word in SCALES and (going or word not in ("k", "lac")):
            if word == "hundred":
                number = (number or 1) * 100
            else:
                total, number = total + (number or 1) * SCALES[word], 0.0
            going, last = True, "scale"
        elif word == "and" and going and last == "scale" and i + 1 < len(words) and (words[i + 1] in ONES or words[i + 1] in TENS):
            continue
        else:
            flush()
            out.append(word)
    flush()
    return " ".join(out)


ASK = re.compile(r"^(?:(?:what(?:'?s| is| are| would be| does)|how much (?:is|are|does|would be)|calculate|compute|work out|figure out|tell me|give me|do|solve)\s+)+", re.I)
N = r"\(?-?\d+(?:\.\d+)?\)?|last"
NUMBER = rf"(?:{N})"
MANY = rf"{NUMBER}(?: ?(?:,|and|, and) ?{NUMBER})+"


def _listed(match: re.Match, name: str) -> str:
    return f"{name}({', '.join(re.findall(NUMBER, match['many']))})"


def straight(text: str, last: bool = False) -> tuple[str, str] | None:
    """(formula, unit) if the words are nothing but a sum, else None. `last`: "that" is the last result."""
    said = text.replace("\u2019", "'").strip().rstrip("?!. ").lower()
    unit = next((MONEY[w] for w in MONEY if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", said)), "")
    said = re.sub(r"(?<![a-z])(?:" + "|".join(map(re.escape, sorted(MONEY, key=len, reverse=True))) + r")(?![a-z])", " ", said)
    said = " ".join(digits(said).split())
    # Conversions: "5 miles in km".
    if m := re.fullmatch(r"(?:.*?\b(?:what's|what is|convert|how much is|how many [a-z ]+? (?:is|are|in)) )?(-?\d+(?:\.\d+)?) ([a-z ]+?) (?:in|to|into) ([a-z ]+)", said):
        try:
            convert(1.0, m[2], m[3])
            return f'convert({m[1]}, "{m[2]}", "{m[3]}")', m[3].removeprefix("degrees ")
        except ValueError:
            return None
    if m := re.fullmatch(r"how many ([a-z ]+?) (?:is|are|are in|are there in|in) (-?\d+(?:\.\d+)?|an?) ([a-z ]+)", said):
        try:
            convert(1.0, m[3], m[1])
            return f'convert({1 if m[2] in ("a", "an") else m[2]}, "{m[3]}", "{m[1]}")', m[1]
        except ValueError:
            return None
    said = ASK.sub("", said)
    if last:
        said = re.sub(r"^(?:and |then |now |okay |ok )+", "", said)
        said = re.sub(r"\b(?:that|it|this|the (?:last )?(?:result|answer|number))\b", "last", said)
        said = re.sub(r"^(?=(?:plus|minus|times|divided by|multiplied by|[-+*/x]|to the power)\b|[-+*/] )", "last ", said)
        said = re.sub(r"^(add|subtract|multiply by|divide by) ", lambda m: {"add": "last + ", "subtract": "last - ", "multiply by": "last * ", "divide by": "last / "}[m[1]], said) if not re.search(r" (?:and|from|to|by) ", said) else said
    said = re.sub(r"\s*(?:equals?|is equal to|makes?|=)(?: what| to)?$", "", said)
    said = re.sub(r"\bper ?cent\b", "%", said)
    said = re.sub(r"(\d) %", r"\1%", said)
    percent = False
    for pattern, new in (
        (rf"(?:what % is ({NUMBER}) of ({NUMBER}))|(?:({NUMBER}) is what % of ({NUMBER}))|(?:(?:what )?(?:%|percentage) of ({NUMBER}) is ({NUMBER}))|(?:({NUMBER}) as an? (?:%|percentage) of ({NUMBER}))|(?:what percentage is ({NUMBER}) of ({NUMBER}))|(?:({NUMBER}) is what percentage of ({NUMBER}))", None),
    ):  # fmt: skip
        if m := re.fullmatch(pattern, said):
            a, b = [g for g in m.groups() if g]
            if m[5]:
                a, b = b, a
            return f"{a} / {b} * 100", "percent"
    if re.fullmatch(r"(?:and |then )?\d+(?:\.\d+)?%", said):
        return None  # "And 20 percent?": of what was said before
    said = re.sub(rf"({NUMBER})% off(?: of)? ({NUMBER})", r"(\2 * (1 - \1 / 100))", said)
    said = re.sub(rf"({NUMBER})% (?:of|on) ({NUMBER})", r"(\2 * \1 / 100)", said)
    said = re.sub(rf"(?:add )({NUMBER})% (?:to|on) ({NUMBER})", r"(\2 * (1 + \1 / 100))", said)
    said = re.sub(rf"({NUMBER}) (?:plus|\+) ({NUMBER})%", r"(\1 * (1 + \2 / 100))", said)
    said = re.sub(rf"({NUMBER}) (?:minus|-|less) ({NUMBER})%", r"(\1 * (1 - \2 / 100))", said)
    said = re.sub(rf"({NUMBER})%", r"(\1 / 100)", said)
    said = re.sub(rf"(?:the )?(?:sum|total) of (?P<many>{MANY})|add (?:up )?(?P<many2>{MANY})", lambda m: f"sum({', '.join(re.findall(NUMBER, m['many'] or m['many2']))})", said)
    said = re.sub(rf"(?:the )?(?:average|mean) of (?P<many>{MANY})", lambda m: _listed(m, "average"), said)
    said = re.sub(rf"(?:the )?difference between ({NUMBER}) and ({NUMBER})", r"abs(\1 - \2)", said)
    said = re.sub(rf"add ({NUMBER}) to ({NUMBER})", r"(\2 + \1)", said)
    said = re.sub(rf"subtract ({NUMBER}) from ({NUMBER})", r"(\2 - \1)", said)
    said = re.sub(rf"multiply ({NUMBER}) (?:by|with|and) ({NUMBER})", r"(\1 * \2)", said)
    said = re.sub(rf"(?:divide|split) ({NUMBER}) (?:equally )?(?:by|between|among|in|into) ({NUMBER})(?: (?:people|persons|friends|of us|ways|parts|equal parts))?", r"(\1 / \2)", said)
    said = re.sub(rf"(?:the )?(?:square )?root of ({NUMBER})", r"sqrt(\1)", said)
    said = re.sub(rf"({NUMBER}) (?:squared|square)\b", r"(\1 ** 2)", said)
    said = re.sub(rf"({NUMBER}) cubed\b", r"(\1 ** 3)", said)
    said = re.sub(rf"({NUMBER}) factorial\b|factorial of ({NUMBER})|({NUMBER}) ?!", lambda m: f"factorial({m[1] or m[2] or m[3]})", said)
    for words, sign in ((r"to the (?:power|power of)|to the power of|raised to(?: the power(?: of)?)?|\^", "**"), (r"times|multiplied by|x|\u00d7|into", "*"), (r"divided by|over|by|\u00f7", "/"), (r"plus|and", "+"), (r"minus|less", "-")):  # fmt: skip
        said = re.sub(rf"(?<=[\dt)]) ?(?:{words}) ?(?=[\d(sla])", f" {sign} ", said)
    if re.fullmatch(r"\W*(?:at )?half (?:\d{1,2}|ten|eleven|twelve|one|two|three|four|five|six|seven|eight|nine)\W*", said, re.I):
        return ""  # "half eleven" alone is a time of day
    said = re.sub(r"\b(?:half(?: of)?) (?=[\d(l])", "0.5 * ", said)
    said = re.sub(r"\b(?:a |one )?(?:third)(?: of) (?=[\d(l])", "1 / 3 * ", said)
    said = re.sub(r"\b(?:a |one )?(?:quarter|fourth)(?: of) (?=[\d(l])", "0.25 * ", said)
    said = re.sub(r"\b(?:three quarters)(?: of) (?=[\d(l])", "0.75 * ", said)
    said = re.sub(r"\b(?:double|twice) (?=[\d(l])", "2 * ", said)
    bare_of_words = re.sub(r"\b(sqrt|sum|average|abs|factorial|last)\b", "", said)
    if re.search(r"[^\d\s.+\-*/(),]", bare_of_words) or not re.search(r"[*/+(]|\d\s*-\s*\d|last -", said):
        return None
    try:
        work_out(said, {"last": 7.0})
    except ValueError as e:
        if "division" not in str(e):
            return None
    return said, "percent" if percent else unit


def spoken(value, unit: str = "") -> str:
    """The result the way one says it, and "about" if it was rounded."""
    if isinstance(value, date):
        return f"{value:%A}, {value.day} {value:%B %Y}"
    if isinstance(value, float) and abs(value - round(value)) < 1e-9 * max(1, abs(value)):
        value = round(value)
    if isinstance(value, int):
        if abs(value) < 10**15:
            text = f"{value:,}"
        else:
            text = f"about {value / 10 ** (len(str(abs(value))) - 1):.2f} times ten to the power of {len(str(abs(value))) - 1}"
    else:
        size = abs(value)
        short = round(value, 2 if size >= 1 else 2 - math.floor(math.log10(size)) if size else 2)
        text = f"{short:,.10f}".rstrip("0").rstrip(".") if size < 1e15 else f"{value:.3g}"
        if abs(short - value) > 1e-9 * max(1, size):
            text = f"about {text}"
    return f"{text} {unit}".strip()
