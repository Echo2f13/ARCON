"""Keeps the encrypted connection to the ARCON on the home server open.

The PC opens it, so nothing on the PC has to be reachable from outside. Through it
- the server reaches this ARCON (share.py) and the local model,
- this PC reaches the server's ARCON at http://localhost:17870.
Where the server is, link.json says: {"server": "arcon@address", "key": "~/.ssh/name"}. Without that file there is no connection.
"also" in there is a second address for the way through Tailscale, for when the PC is not at home. "leads": "server" makes the
server the main ARCON: see standin.py.
"""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

WHERE = Path(__file__).resolve().parent / "link.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def settings() -> dict:
    try:
        return json.loads(WHERE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _answers(address: str) -> bool:
    try:
        socket.create_connection((address, 22), 1.5).close()
        return True
    except OSError:
        return False


def reach(*options: str, far: bool = False) -> list[str]:
    """The start of an ssh command that leads to the server, the short way at home and through Tailscale elsewhere."""
    where = settings()
    user, home = where["server"].split("@")
    address = where["also"] if where.get("also") and (far or not _answers(home)) else home
    # The server's key has to be known already: a stranger in its place gets no connection. It is the same on both ways.
    rules = ["BatchMode=yes", "StrictHostKeyChecking=yes", f"HostKeyAlias={home}", "ConnectTimeout=5", "ServerAliveInterval=5", "ServerAliveCountMax=3"]
    return ["ssh", "-i", os.path.expanduser(where["key"]), *(x for rule in rules for x in ("-o", rule)), *options, f"{user}@{address}"]


def command(far: bool = False) -> list[str]:
    ways = ["-R", "127.0.0.1:17870:127.0.0.1:7870", "-R", "127.0.0.1:11500:127.0.0.1:11500", "-L", "127.0.0.1:17870:127.0.0.1:7870"]
    return reach("-N", "-o", "ExitOnForwardFailure=yes", *ways, far=far)


def main():
    wait, far = 3, False
    while True:
        began = time.monotonic()
        way = command(far)
        print(f"Connecting to {way[-1]}", flush=True)
        ended = subprocess.run(way, stdin=subprocess.DEVNULL, capture_output=True, text=True, creationflags=NO_WINDOW)
        print(f"Ended after {time.monotonic() - began:.0f} s: {ended.stderr.strip()[-300:]}", flush=True)
        if time.monotonic() - began > 30:
            wait, far = 3, False
        else:  # in another network, a stranger may have the server's address, so the next try goes the other way
            wait, far = min(wait * 1.5, 30), not far  # the server may be off for days
        time.sleep(wait)


if __name__ == "__main__":
    sys.exit(main())
