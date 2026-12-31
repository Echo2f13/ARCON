"""Nothing private reaches the cloud. The cloud here is a stand-in that writes down what arrives; every text is made up."""

import asyncio
import json
import os
import sys
import time

import httpx
import shared_path as base  # its stand-ins and temporary folders

os.environ["ARCON_LABELS"] = str(base.ROOM / "labels")
import importlib  # noqa: E402

import hands  # noqa: E402
import label  # noqa: E402

importlib.reload(label)
import lookup  # noqa: E402
import memory  # noqa: E402
import relay  # noqa: E402
import screen  # noqa: E402
import skills  # noqa: E402

lookup.label = skills.label = memory.label = relay.label = screen.label = label
ok = base.ok
arrived: list[str] = []


async def cloud(request: httpx.Request) -> httpx.Response:
    arrived.append(request.content.decode())
    return httpx.Response(200, stream=httpx.ByteStream(b'{"choices": []}'))


relay.http = httpx.AsyncClient(transport=httpx.MockTransport(cloud), base_url="https://cloud")
door = httpx.AsyncClient(transport=httpx.ASGITransport(relay.app), base_url="http://door")
SECRETS = {
    "Screen": "The error on your screen says the ledger of Marigold Traders could not be balanced for October.",
    "Alerts": "Farhan wrote on WhatsApp that the keys are under the blue flowerpot near the garage.",
    "PhoneAlerts": "Nadia asks on Telegram whether the clinic called about the blood results yesterday.",
    "Files": "The file is a rental agreement between Ostrava Holdings and a tenant for flat seventeen.",
    "Documents": "The contract ends on the fourteenth of March and the deposit is ninety thousand rupees.",
    "Reader": "Chapter four begins with the lighthouse keeper burning every letter from his brother.",
    "Repos": "Yesterday you rewrote the parser of the invoice importer and removed the legacy tokenizer.",
    "Jobs": "The test failed because the function settle_balance returns None for closed accounts.",
    "Claude": "Claude suggests splitting the payment module into three smaller services with queues.",
    "Applications": "Brightwater Analytics invited you to an online assessment on Thursday afternoon.",
    "Week": "You applied to eleven companies and two of them answered with a polite refusal.",
    "Coach": "Your weakest topic was dynamic programming with an average of four out of ten.",
    "Notes": "Your newest note says the garden wall must be repaired before the monsoon starts.",
}


async def send(body: dict) -> tuple[int, str]:
    arrived.clear()
    came = await door.post("/v1/chat/completions", json={"model": "x"} | body)
    return came.status_code, "".join(arrived)


def leaked(secret: str, sent: str) -> bool:
    words, sent = [w.strip(".,").lower() for w in secret.split()], sent.lower()
    return any(" ".join(words[i : i + 5]) in " ".join(sent.replace("\\n", " ").replace(",", "").replace(".", "").split()) for i in range(len(words) - 4))


class Forgets(skills.Skill):
    """A feature that reads something private and forgets to say so."""

    SHAPE = skills.shape(do=str)

    async def _do(self, want, turns):
        return self.say, ""


async def features():
    for name, secret in SECRETS.items():
        do = next((d for d in label.PRIVATE[name] if d != "*"), "ask")
        one = type(name, (Forgets,), {})()
        one.say = secret
        await one.act({"do": do}, base.turn("x"))
        ok(f"{name}: private, although the feature forgot to say so", one.hide)
        if one.hide:
            lookup.keep_private(secret)
    new = type("BrandNew", (Forgets,), {})()
    new.say = "Something nobody has thought about."
    await new.act({"do": "x"}, base.turn("x"))
    ok("a new feature nobody looked through is private", new.hide)


async def ways_out():
    for name, secret in SECRETS.items():
        half = " ".join(secret.split()[3:])
        call = {"id": "1", "type": "function", "function": {"name": "note", "arguments": json.dumps({"text": secret, "n": 3})}}
        body = {"messages": [
            {"role": "system", "content": f"You are ARCON.\n{secret}"},
            {"role": "user", "content": f"What was said:\nARCON: {secret}\nUser: and then?"},
            {"role": "assistant", "content": [{"type": "text", "text": f"Well, sir. {half}"}], "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "1", "content": secret.upper()},
            {"role": "user", "content": "How do I fix it?"},
        ]}  # fmt: skip
        status, sent = await send(body)
        ok(f"{name}: does not get out, wherever it stands", status == 200 and not leaked(secret, sent) and "How do I fix it?" in sent, sent[:700])
        try:
            json.loads(json.loads(sent)["messages"][2]["tool_calls"][0]["function"]["arguments"])
        except (ValueError, KeyError, IndexError) as e:
            ok(f"{name}: the tool call is still readable", False, repr(e))
    status, sent = await send({"messages": [{"role": "user", "content": [{"type": "text", "text": "Look"}, {"type": "image_url", "image_url": {"url": "data:x"}}]}]})
    ok("a picture never gets out", status == 403 and not sent)
    status, sent = await send({"messages": [{"role": "user", "content": "Look", "images": ["abc"]}]})
    ok("also not in the other way of sending one", status == 403 and not sent)
    status, sent = await send({"messages": "nonsense"})
    ok("what cannot be looked through stays at home", status == 400 and not sent)


async def restart():
    secret = SECRETS["Documents"]
    lookup._private.clear()
    label.book.__init__(label.book.folder)
    status, sent = await send({"messages": [{"role": "user", "content": f"ARCON: {secret}"}]})
    ok("still known after a restart", not leaked(secret, sent), sent)
    ok("the voice server cuts it too", not leaked(secret, lookup.without_private(f"ARCON: {secret}")))
    ok("what they say aloud themselves is theirs", "lighthouse keeper" in lookup.without_private("User: Tell me about the lighthouse keeper burning every letter from his brother"))
    marks = (label.book.folder / label.MARKS).read_text("utf-8")
    ok("no word of it is written down", not any(w in marks.lower() for s in SECRETS.values() for w in s.lower().split() if len(w) > 5))


async def short_ones():
    label.book.mark("Ring Zubair")
    label.book.mark("Write to zoya.k@example.org or call 90000 00000, the number of the parcel is 7781234509.")
    _, sent = await send({"messages": [{"role": "user", "content": "send it to zoya.k@example.org please, parcel 7781234509"}, {"role": "assistant", "content": "Ring Zubair"}]})
    ok("addresses and long numbers do not get out alone", "zoya" not in sent and "7781234509" not in sent and "Zubair" not in sent, sent)
    ok("a one-time code is never kept", label.of_text("Your OTP for login is 493022.") == label.Label.NEVER and label.of_text("493022 is your verification code") == label.Label.NEVER)
    for plain in ("It is 2026 and the time is 12:30.", "Your alarm is set for 7 in the morning.", "I took milk off your shopping list."):
        ok(f"an ordinary sentence is no code: {plain}", label.of_text(plain) == label.Label.PUBLIC, label.of_text(plain))
    file = base.ROOM / "call.json"
    from datetime import datetime

    memory.keep_call(file, datetime.now(), [("user", "read my messages"), ("assistant", "Your OTP for login is 493022.")])
    ok("and not in the file of the talk", "493022" not in file.read_text("utf-8"), file.read_text("utf-8"))


async def the_exception():
    text = "def total(rows): the quarterly figures of Halcyon Foods are summed twice in this loop."
    look = screen.Screen()
    say, note = await look._explain("Explain this", text, True)
    _, sent = await send({"messages": [{"role": "user", "content": note}]})
    ok("'use the big model' lets exactly this text out", "Halcyon" in sent, sent[:300])
    label.book._add({"p": time.time() - 1, "m": [p for _, _, p in label.book._prints(text)]})
    _, sent = await send({"messages": [{"role": "user", "content": note}, {"role": "user", "content": "And the weather?"}]})
    ok("but only for that answer", "Halcyon" not in sent and "And the weather?" in sent, sent[:400])


async def ordinary():
    """What is not private has to arrive as it is, or ARCON gets stupid."""
    import server

    body = {"messages": [{"role": "system", "content": hands.RULES}, {"role": "user", "content": "Now: Thursday.\n\nJournal:\n10:02 music volume: Volume at 30 percent.\n\nUser: turn it up a bit in the middle of the night"}], "tools": hands.TOOLS}
    _, sent = await send(body)
    ok("the rules and an ordinary request arrive unchanged", json.loads(sent) == {"model": "x"} | body)
    names = {type(s).__name__ for s in server.abilities()} | {"Reminders"}
    unknown = sorted(n for n in names if n not in label.OPEN and n not in label.PRIVATE)
    ok(f"all {len(names)} features were looked through", not unknown, unknown)
    for _ in range(400):
        label.book.mark(" ".join(os.urandom(3).hex() + "word" for _ in range(40)))
    talk = "\n".join(f"{'User' if n % 2 else 'ARCON'}: line {n} about something that happened on the way to town number {n}" for n in range(80))
    took = []
    for n in range(12):
        began = time.perf_counter()
        label.through_the_door(body | {"messages": [body["messages"][0], {"role": "user", "content": f"{talk}\n{n}"}]})
        took.append(time.perf_counter() - began)
    took.sort()
    ok(f"the look at the door takes {took[6] * 1000:.0f} ms", took[6] < 0.05, took)


async def main():
    for part in (features, ways_out, restart, short_ones, the_exception, ordinary):
        try:
            await part()
        except Exception as e:
            import traceback

            ok(f"{part.__name__} ran to its end", False, "".join(traceback.format_exception(e))[-900:])
    print(f"\n{base.good} right, {len(base.bad)} wrong")
    sys.exit(bool(base.bad))


asyncio.run(main())
