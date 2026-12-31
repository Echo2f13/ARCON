"""Three further questions about each of ten documents, also a scanned one, answered by the model on this PC. Made-up papers only."""

import asyncio
import os
import re
import textwrap
import time

import shared_path as base

import documents
import files
import papers

base.logger.remove()
ROOM = base.ROOM / "papers"
ROOM.mkdir(exist_ok=True)
LEASE = "Rental agreement. Landlord: Mr. Kovac. Tenant: Lena Marsh. The rent is 840 euros a month, due on the third. The notice period is three months. Pets are allowed only with written consent. The deposit is 1,680 euros and is returned within 30 days."
DOCS = {  # name -> (text, [(question, what the answer must hold)])
    "lease.pdf": (LEASE, [("How much is the rent?", r"840|eight hundred"), ("What is the notice period?", r"three|3"), ("Can I have a dog?", r"consent|permission|written")]),
    "scan of the bill.pdf": ("Electricity bill. Customer number 55-2041. Amount due: 73.40 euros. Pay by 14 March. Used: 212 kilowatt hours.", [("How much do I have to pay?", r"73|seventy.three"), ("By when?", r"14|fourteen"), ("How much did I use?", r"212|two hundred")]),
    "trip plan.docx": ("# Trip to Porto\n\nWe fly on 4 June at 09:15 from gate B12. The hotel is Casa Azul, booked for five nights. Dinner on Saturday is at Taberna Velha at 20:00.", [("Which hotel is it?", r"casa azul"), ("How many nights?", r"five|5"), ("Where do we eat on Saturday?", r"taberna")]),
    "budget.csv": ("Item,Amount\nFood,320\nRent,840\nTransport,75\nFun,110", [("What did I spend on food?", r"320|three hundred"), ("What is the biggest item?", r"rent"), ("And transport?", r"75|seventy")]),
    "minutes.md": ("# Team meeting\n\nPresent: Ana, Joost, Mei. Decided: the launch moves to 9 May. Mei writes the help pages. Joost fixes the login bug by Friday. Open: who talks to the press.", [("When is the launch?", r"9|ninth|nine"), ("Who fixes the login bug?", r"joost"), ("What is still open?", r"press")]),
    "recipe.txt": ("Lentil soup for four. 250 grams of red lentils, two carrots, one onion, a teaspoon of cumin, one litre of broth. Fry the onion, add the rest, cook for 20 minutes.", [("How long does it cook?", r"20|twenty"), ("How many carrots?", r"two|2"), ("Which spice is in it?", r"cumin")]),
    "warranty.docx": ("Warranty for the Brewster 300 coffee machine. It lasts 24 months from the day of purchase. Damage by limescale is not covered. For repairs call the service line and give the serial number BX-7719.", [("How long is the warranty?", r"24|two years|twenty"), ("Is limescale damage covered?", r"\bno\b|not|isn't"), ("What is the serial number?", r"bx.?7719")]),
    "letter.txt": ("Dear Ms Osei, your library card ends on 30 September. You still have two books: Dune and The Hobbit. Please return them or renew online. There is a fee of 1.50 euros for each week they are late.", [("Which books do I still have?", r"dune.*hobbit|hobbit.*dune"), ("When does the card end?", r"30|thirtieth|thirty"), ("What does it cost if I'm late?", r"1[.]50|one.*fifty")]),
    "notes.pdf": ("Project Lantern. Goal: a lamp that dims with the daylight. The sensor costs 2.10 euros. Battery life must reach 90 days. First prototype: week 32. Risk: the sensor is slow in the cold.", [("What is the goal?", r"lamp|dim"), ("How long must the battery last?", r"90|ninety"), ("What is the risk?", r"cold|slow|sensor")]),
    "log.txt": ("08:01 start\n08:02 connected to the database\n08:40 warning: disk 91 percent full\n08:55 error: could not write the backup, no space left\n08:56 stop", [("What went wrong?", r"backup|space|disk"), ("How full was the disk?", r"91|ninety"), ("When did it stop?", r"8:56|08:56|eight fifty.?six")]),
}  # fmt: skip
UNKNOWN = "What is the phone number of the mayor?"


def pdf(text: str, to, scanned: bool):
    lines = textwrap.wrap(text, 62)
    if scanned:
        from PIL import Image, ImageDraw, ImageFont

        page = Image.new("RGB", (1240, 700), "white")
        font = ImageFont.truetype("arial.ttf", 34)
        for n, line in enumerate(lines):
            ImageDraw.Draw(page).text((80, 80 + n * 52), line, fill="black", font=font)
        page.rotate(0.6, fillcolor="white").save(to)
        return
    words = " ".join(f"({re.sub(r'([()])', r'\\1', line)}) Tj T*" for line in lines)
    body = f"BT /F1 12 Tf 14 TL 60 740 Td {words} ET".encode("latin-1")
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             b"<</Length %d>>\nstream\n%s\nendstream" % (len(body), body), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]  # fmt: skip
    out, at = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, part)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at) + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start
    to.write_bytes(out)


async def main():
    only = os.environ.get("ONLY", "").split(",") if os.environ.get("ONLY") else list(DOCS)
    files.find_files = lambda name, *_: [SimpleFile(p) for p in ROOM.iterdir() if p.stem == name]
    documents.files = files
    right = asked = 0
    slow = []
    for name in only:
        text, questions = DOCS[name]
        to = ROOM / name
        if name.endswith("pdf"):
            pdf(text, to, "scan" in name)
        elif name.endswith("docx"):
            papers.save_word(text, to)
        else:
            to.write_text(text, "utf-8")
        ability, talk = documents.Documents(), []
        for n, (question, must) in enumerate([*questions, (UNKNOWN, r"\bnot?\b|n't|nothing")]):
            talk.append(("user", question))
            began = time.monotonic()
            say, _ = await ability.act({"do": "ask", "question": question, "name": to.stem if n == 0 else ""}, talk)
            slow.append(time.monotonic() - began)
            talk.append(("assistant", say))
            asked, fine = asked + 1, bool(re.search(must, say.replace(",", ""), re.I))
            right += fine
            print(f"{'ok ' if fine else 'BAD'} {name}: {question} -> {say[:170]}   {slow[-1]:.1f} s")
    print(f"\n{right} of {asked} right, middle {sorted(slow)[len(slow) // 2]:.1f} s, longest {max(slow):.1f} s")


class SimpleFile:
    def __init__(self, path):
        self.path, self.end, self.name = str(path), path.suffix.lower(), path.name


if __name__ == "__main__":
    asyncio.run(main())
