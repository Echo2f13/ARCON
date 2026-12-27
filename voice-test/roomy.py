"""Keeps ARCON from filling the memory of the machine it runs on.

On 27 December 2026 the home server stood still in the middle of a call. The voice model keeps as much memory as its longest text
ever needed, and one long answer took the last free part. Now long texts are spoken in pieces, the model gives its memory
back after each larger one, and if the server still gets short of memory, ARCON starts itself afresh while nobody is talking.
"""

import asyncio
import ctypes
import os
import signal
import sys
import time
from collections.abc import Callable

import kokoro_onnx
import onnxruntime
from loguru import logger

import swift

PIECE = 200  # sounds in one go: a sentence or two. The first words of a long text come after a third of the time, too.
LONG = 120
SHORT_OF = 400  # MB still free: tidy up
TOO_LITTLE = 250  # start afresh
NOT_BEFORE = 3600  # seconds: if it is not ARCON that takes the memory, starting it again and again would not help

_split, _open = kokoro_onnx.split_phonemes, kokoro_onnx.create_session


class Lean:
    """The voice model, which gives back what a longer text needed."""

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name: str):
        return getattr(self._session, name)

    def run(self, names, inputs, *_):
        how = onnxruntime.RunOptions()
        if max((len(v[0]) for v in inputs.values() if getattr(v, "ndim", 0) == 2), default=0) > LONG:
            how.add_run_config_entry("memory.enable_memory_arena_shrinkage", "cpu:0")
        return self._session.run(names, inputs, how)


def lean_voice(on_card: bool):
    """Before the voice is loaded."""
    kokoro_onnx.split_phonemes = lambda sounds, most=PIECE: _split(sounds, min(most, PIECE)) if on_card else swift.opened(_split(sounds, min(most, PIECE)))
    if not on_card:
        kokoro_onnx.create_session = lambda path: Lean(_open(path))


def free() -> int:
    """How much memory is left on this machine, in MB."""
    with open("/proc/meminfo") as file:
        return next(int(line.split()[1]) for line in file if line.startswith("MemAvailable")) // 1024


async def watch(talking: Callable[[], bool], every: float = 30):
    """On the server only."""
    if sys.platform == "win32":
        return
    began = time.monotonic()
    while True:
        await asyncio.sleep(every)
        try:
            if free() > SHORT_OF:
                continue
            before = free()
            await asyncio.to_thread(ctypes.CDLL("libc.so.6").malloc_trim, 0)
            logger.warning(f"Short of memory: {before} MB were free, {free()} MB after tidying up")
            if free() < TOO_LITTLE and not talking() and time.monotonic() - began > NOT_BEFORE:
                logger.warning("Too little memory is left, so ARCON starts itself afresh")
                os.kill(os.getpid(), signal.SIGTERM)  # start.py ends with it, and the system starts both again
                return
        except Exception as e:
            logger.warning(f"Could not look at the memory: {e!r}")
