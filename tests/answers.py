"""Is a yes a yes? What ARCON takes for an answer to "Clear all 5 things from your shopping list?". Needs no model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "voice-test"))
from verdict import verdict  # noqa: E402

EXPECTED = {
    "yes": ["Yes.", "Yes, thank you.", "Yes please.", "Okay, thanks.", "Sure, go ahead.", "Yeah do it.", "Thank you, yes.", "Okay."],
    "no": ["No.", "No, thank you.", "No thanks.", "No, not now please.", "Nope."],
    "": ["Thank you.", "Thanks.", "Thank you. Thank you.", "Thank you very much.", "Thank you, ARCON.", "Oh.", "Hmm.", "Thank you for watching."],
}


def wrong() -> list[str]:
    ask = "Clear all 5 things from your shopping list?", "delete my shopping list"
    return [f"{said!r} is {got!r}, not {want!r}" for want, all_ in EXPECTED.items() for said in all_ if (got := verdict(said, *ask)[0]) != want]


if __name__ == "__main__":
    bad = wrong()
    print("\n".join(bad) or f"All {sum(map(len, EXPECTED.values()))} answers are read correctly.")
    sys.exit(bool(bad))
