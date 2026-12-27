"""Notifications on the user's phone, for what ARCON has to say while no call is open.

The phone's browser gives ARCON an address at the notification service it uses (Chrome: Google's). What ARCON sends there
is encrypted for that one browser: the service sees when something is sent and how long it is, not what it says.
The page signs the phone up (web/src/notify.ts), and web/sw.js shows what arrives.
"""

import asyncio
import base64
import binascii
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import APIRouter, Body, HTTPException
from loguru import logger
from pydantic import BaseModel
from pywebpush import WebPushException, webpush
from requests import RequestException

STATE = Path(__file__).resolve().parent / "brain" / "state"
KEY = STATE / "push-key.pem"  # shows the service that all messages come from the same sender
PHONES = STATE / "push.json"
# The page tells ARCON where to send. Nothing but the browsers' own services is accepted.
SERVICES = re.compile(r"fcm\.googleapis\.com|web\.push\.apple\.com|[\w.-]+\.push\.services\.mozilla\.com|[\w.-]+\.notify\.windows\.com")
SENDER = "mailto:arcon@example.com"  # the services want a contact. This one is made up: they need not know the user's.
KEEP = 24 * 3600  # a phone that is off gets it when it is back within a day
MOST = 10


class Phone(BaseModel):
    endpoint: str
    keys: dict[str, str]

    @property
    def fine(self) -> bool:
        where = urlsplit(self.endpoint)
        try:
            sizes = [len(base64.urlsafe_b64decode(self.keys[k] + "==")) for k in ("p256dh", "auth")]
        except (KeyError, binascii.Error, ValueError):
            return False
        return where.scheme == "https" and bool(SERVICES.fullmatch(where.netloc)) and len(self.endpoint) < 2000 and sizes == [65, 16]


def _write(file: Path, data: bytes):
    """Only ARCON may read it, and a power cut leaves the old one or the new one."""
    new = file.with_suffix(".new")
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(new, file)


def phones() -> list[dict]:
    try:
        return json.loads(PHONES.read_text("utf-8"))
    except (OSError, ValueError):
        return []


def _keep(those: list[dict]):
    _write(PHONES, json.dumps(those[-MOST:]).encode())


def public_key() -> str:
    """What the browser needs to accept messages from this ARCON only."""
    if not KEY.exists():
        new = ec.generate_private_key(ec.SECP256R1())
        _write(KEY, new.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    key = serialization.load_pem_private_key(KEY.read_bytes(), None).public_key()
    raw = key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _send(phone: dict, text: str) -> bool:
    short = text.encode()[:2500].decode(errors="ignore")  # the services take about 4 KB
    data = json.dumps({"text": short, "at": int(time.time() * 1000)}, ensure_ascii=False).encode()
    for wait in (2, 6, 0):
        try:
            webpush(phone, data, str(KEY), {"sub": SENDER}, ttl=KEEP, timeout=10, headers={"Urgency": "high"})
            return True
        except WebPushException as e:
            status = e.response.status_code if e.response is not None else 0
            if status in (404, 410):  # notifications were switched off there, or the app was removed
                _keep([p for p in phones() if p["endpoint"] != phone["endpoint"]])
                logger.info("A phone no longer takes notifications")
                return False
            logger.warning(f"The notification service answered {status}")
            if status and status != 429 and status < 500:
                return False
        except RequestException as e:
            logger.warning(f"Could not reach the notification service: {type(e).__name__}")
        time.sleep(wait)
    return False


async def send(text: str) -> int:
    """Show this on the user's phones. Returns how many it was sent to."""
    return sum(await asyncio.gather(*(asyncio.to_thread(_send, phone, text) for phone in phones())))


router = APIRouter(prefix="/api/push")


@router.get("")
def key() -> dict:
    return {"key": public_key()}


@router.post("")
async def sign_up(phone: Phone, hello: bool = False) -> dict:
    """hello: the user just switched it on, and sees at once that it works."""
    if not phone.fine:
        raise HTTPException(400)
    public_key()
    _keep([p for p in phones() if p["endpoint"] != phone.endpoint] + [phone.model_dump()])
    sent = await asyncio.to_thread(_send, phone.model_dump(), "Notifications are on. My reminders will look like this.") if hello else True
    return {"sent": sent}


@router.delete("")
def sign_off(endpoint: str = Body(embed=True)) -> dict:
    _keep([p for p in phones() if p["endpoint"] != endpoint])
    return {}
