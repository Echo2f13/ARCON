"""Which song is playing in the room, heard through the microphone of the call.

"What song is this?" is answered by Windows when the PC plays it. Otherwise ARCON listens for a few seconds and asks Shazam.
Only a fingerprint of the sound goes there, worked out here: nobody can hear a voice in it. The sound itself is not kept.
Shazam's own service is used the way its app does, without a key, so it may stop working one day.
"""

import asyncio
import io
import re
import time
import wave

from loguru import logger

FIRST, MORE = 5.0, 5.0  # seconds of sound for the first try, and for a second one
WHICH_SONG = re.compile(
    r"\b(?:what|which)(?:'s| is)? (?:song|track|tune|music)(?: is| was)? (?:this|that|playing|on)\b|\bwhat(?:'s| is) (?:this|that) (?:song|track|tune)\b|\b(?:name|recogni[sz]e|identify|shazam) (?:this|that|the)(?: (?:song|track|tune|music))?\b"
    r"|\bwho(?:'s| is)? (?:sings?|singing) (?:this|that)\b|\bwhat(?:'s| is) (?:playing|the name of (?:this|that|the) (?:song|track))\b|\bwhat am i (?:listening to|hearing)\b", re.I)  # fmt: skip
IN_THE_ROOM = re.compile(r"\b(?:in (?:the|this) (?:room|cafe|café|shop|bar|car|background|kitchen)|on (?:the |my )?(?:radio|tv|telly|television|phone|speaker)|outside|next door|around me|i(?:'m| am) hearing|shazam|listen to (?:this|it|that)|you (?:hear|can hear))\b", re.I)
ABOUT_IT = re.compile(r"\b(?:who(?:'s| is| was| has| had)? (?:wrote|written|composed|produced|made|covered|the (?:writer|composer|producer))|wrote (?:it|this|that)|when (?:was|did|is)|how old|(?:what|which) (?:album|year|genre|film|movie|language|key)|(?:is|was) (?:it|this|that) about|mean(?:s|ing)?|lyrics|how (?:long|many (?:plays|streams))|(?:from|in) (?:what|which|a) (?:film|movie|album))\b", re.I)
SILENT = ("Nothing is playing.", "Nothing is playing on your phone.", "I can't see what's playing.", "Windows isn't telling me what's playing right now, so I can't do that.")
here = None  # the call that is being answered: server.py puts itself here


def as_wave(sound: bytes, rate: int) -> bytes:
    with wave.open(file := io.BytesIO(), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(sound)
    return file.getvalue()


async def name_of(sound: bytes, rate: int) -> tuple[str, str] | None:
    """(title, artist) of the song in it."""
    from aiohttp_retry import ExponentialRetry
    from shazamio import Shazam
    from shazamio.client import HTTPClient

    client = HTTPClient(retry_options=ExponentialRetry(attempts=2, max_timeout=3))
    try:
        found = await asyncio.wait_for(Shazam(http_client=client).recognize(as_wave(sound, rate)), 9)
    finally:
        await client.close()
    track = found.get("track") or {}
    return (track["title"], track.get("subtitle", "")) if track.get("title") else None


def named(say: str) -> tuple[str, str] | None:
    """(title, artist) of the song an answer names: "That's Fix You, by Coldplay."."""
    found = re.findall(r"(?:^|[.!?] |\n)(?:That's|That is|This is|It's|Playing|Now playing|You're listening to|Next(?: is|:)|Skipped to) ([^.!?]+?), by ([^!?]+?)(?=\.(?: |$)|[!?]|$)", say)
    return found[-1] if found else None


def wanted(heard: str, say: str) -> bool:
    """Whether to listen, after what the PC said about the song it plays."""
    return bool(IN_THE_ROOM.search(heard) or say in SILENT or say.startswith("Paused right now") or not say)


async def listen() -> str:
    """Listen to the room and say which song it is."""
    if here is None:
        return "Nothing is playing."
    try:
        await here.start_to_overhear()
        for seconds in (FIRST, FIRST + MORE):
            began = time.monotonic()
            while here.overheard() < seconds:
                await asyncio.sleep(0.1)
                if here.overheard() < 0.3 and time.monotonic() - began > 3:
                    return "Nothing is playing, and I get no sound from the microphone."
            sound, rate = here.overhearing()
            try:
                if song := await name_of(sound, rate):
                    title, artist = song
                    return f"That's {title}{f', by {artist}' if artist else ''}."
            except Exception as e:
                logger.info(f"The song could not be looked up: {type(e).__name__}")
                return "I listened, but I can't reach the service that knows songs right now."
        return "I listened, but I don't know that one. Louder music, or closer to the microphone, helps."
    finally:
        here.stop_overhearing()
