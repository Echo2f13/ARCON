"""The user's mailbox, only for reading: ARCON looks what came in, and changes nothing there. No mail is marked as read, moved,
answered or deleted, and no word of one ever goes to the cloud.

The user signs in once themself with mail_login.py. The login is kept in one file that only ARCON's own account can open.
"""

import email
import email.policy
import html
import imaplib
import json
import re
import ssl
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import NamedTuple

LOGIN = Path(__file__).resolve().parent / "brain" / "state" / "mail.json"
HOSTS = {"gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com", "yahoo.com": "imap.mail.yahoo.com", "yahoo.in": "imap.mail.yahoo.com", "icloud.com": "imap.mail.me.com", "zoho.com": "imap.zoho.com", "zohomail.in": "imap.zoho.in"}
FIRST_LOOK = 60  # days that are read when ARCON sees the mailbox for the first time
MOST = 400  # mails in one go


class Mail(NamedTuple):
    key: str  # its own number, to know it again
    sender: str
    address: str
    subject: str
    at: datetime
    text: str
    links: tuple[str, ...] = ()
    spam: bool = False


def login() -> dict | None:
    try:
        return json.loads(LOGIN.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def host_of(address: str) -> str:
    return HOSTS.get(address.rpartition("@")[2].lower(), "")


def connect(who: dict) -> imaplib.IMAP4_SSL:
    box = imaplib.IMAP4_SSL(who["host"], 993, ssl_context=ssl.create_default_context(), timeout=25)
    try:
        box.login(who["address"], who["password"])
    except imaplib.IMAP4.error:
        box.shutdown()
        raise PermissionError("the mailbox did not accept the login") from None  # without the server's words, they can hold the address
    return box


def _plain(page: str) -> str:
    page = re.sub(r"(?is)<(style|script|head|title)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</(?:p|div|tr|li|h\d|table)>", "\n", page)
    return html.unescape(re.sub(r"(?s)<[^>]+>", " ", page))


def read(raw: bytes, key: str = "", spam: bool = False) -> Mail:
    mail: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)
    texts = {"plain": "", "html": ""}
    for part in mail.walk():
        kind = part.get_content_subtype()
        if part.get_content_maintype() == "text" and kind in texts and not texts[kind] and part.get_content_disposition() != "attachment":
            try:
                texts[kind] = part.get_content()
            except (LookupError, ValueError):
                texts[kind] = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    text = texts["plain"] if len(texts["plain"].strip()) > 80 or not texts["html"] else _plain(texts["html"])
    links = tuple(dict.fromkeys(re.findall(r"https?://[^\s\"'<>)\]]+", texts["html"] + " " + texts["plain"])))[:40]
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[\u200b-\u200f\u2060\ufeff\u00ad\u034f]", "", text)
    text = "\n".join(line for line in (" ".join(x.split()) for x in text.splitlines()) if line)
    try:
        at = parsedate_to_datetime(str(mail["Date"])).astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        at = datetime.now()
    name, address = parseaddr(str(mail["From"] or ""))
    return Mail(key, name.strip(' "') or address, address.lower(), " ".join(str(mail["Subject"] or "").split()), at, text[:7000], links, spam)


def _folders(box: imaplib.IMAP4_SSL) -> list[tuple[str, bool]]:
    """The inbox and the spam folder: what recruiters send often lands there."""
    found = [("INBOX", False)]
    for line in box.list()[1] or []:
        said = line.decode("utf-8", "replace") if isinstance(line, bytes) else ""
        if m := re.search(r"\\Junk\b.*?\) \"[^\"]*\" (.+)$", said):
            found.append((m[1].strip(), True))
    return found


def new(marks: dict[str, list[int]], wanted) -> tuple[list[Mail], dict[str, list[int]]]:
    """What came in since last time, oldest first, and the marks for next time. wanted(sender, address, subject) says from the
    top lines alone whether a mail is worth opening; the others are not even fetched."""
    who = login()
    if not who:
        return [], marks
    mails, marks = [], dict(marks)
    box = connect(who)
    try:
        for folder, spam in _folders(box):
            ok, _ = box.select(folder, readonly=True)
            if ok != "OK":
                continue
            valid = int((box.response("UIDVALIDITY")[1] or [b"0"])[0] or 0)
            old = marks.get(folder)
            if old and old[0] == valid:
                numbers = box.uid("search", None, f"UID {old[1] + 1}:*")[1]
                last = old[1]
            else:
                numbers, last = box.uid("search", None, "SINCE", f"{datetime.now() - timedelta(days=FIRST_LOOK):%d-%b-%Y}")[1], 0
            uids = [n for n in map(int, (numbers[0] or b"").split()) if n > last][-MOST * 5 :]
            for start in range(0, len(uids), 100):
                some = ",".join(map(str, uids[start : start + 100]))
                picked = []
                for piece in box.uid("fetch", some, "(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")[1] or []:
                    if isinstance(piece, tuple) and (m := re.search(rb"UID (\d+)", piece[0])):
                        top = read(piece[1])
                        if wanted(top.sender, top.address, top.subject):
                            picked.append(int(m[1]))
                for uid in picked[-MOST:]:
                    got = next((p for p in box.uid("fetch", str(uid), "(BODY.PEEK[]<0.400000>)")[1] or [] if isinstance(p, tuple)), None)
                    if got:
                        mails.append(read(got[1], f"{folder}/{valid}/{uid}", spam))
            marks[folder] = [valid, max([last, *uids])]
    finally:
        try:
            box.logout()
        except (OSError, imaplib.IMAP4.error):
            pass
    return sorted(mails, key=lambda m: m.at), marks
