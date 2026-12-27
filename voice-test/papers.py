"""What ARCON makes on the PC: Word files, PDFs and pictures.

Pictures are drawn by Pollinations, a free service without a key. Only the description of the picture goes there.
"""

import asyncio
import html
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from loguru import logger

import files
import skills
from lookup import web
from skills import Skill, Turns, on_com, shape

AGENT = {"User-Agent": "voice-assistant/1.0"}
BROWSERS = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
STYLE = "body{font:11.5pt/1.5 Calibri,'Segoe UI',sans-serif;margin:0;color:#111}h1{font-size:19pt}h2{font-size:14.5pt}h3{font-size:12.5pt}@page{margin:2.2cm}"


def blocks(text: str) -> list[tuple[str, str]]:
    """The parts of a text: ("h1".."h3" | "li" | "p", words with **bold**)."""
    found = []
    for part in re.split(r"\n", text.strip()):
        line = part.strip()
        if not line:
            continue
        if match := re.match(r"(#{1,3})\s+(.+)", line):
            found.append((f"h{len(match[1])}", match[2]))
        elif match := re.match(r"(?:[-*•])\s+(.+)", line):
            found.append(("li", match[1]))
        else:
            found.append(("p", line))
    return found


def word(text: str) -> dict[str, str]:
    """The parts of a Word file."""

    def runs(words: str, extra: str = "") -> str:
        out = ""
        for i, piece in enumerate(re.split(r"\*\*", words)):
            if piece:
                look = ("<w:b/>" if i % 2 or extra else "") + extra
                out += f'<w:r>{f"<w:rPr>{look}</w:rPr>" if look else ""}<w:t xml:space="preserve">{html.escape(re.sub(r"[*_`]", "", piece), quote=False)}</w:t></w:r>'
        return out

    body = ""
    for kind, words in blocks(text):
        if kind == "li":
            body += f'<w:p><w:pPr><w:spacing w:after="60"/><w:ind w:left="500" w:hanging="250"/></w:pPr>{runs("•  " + words)}</w:p>'
        else:
            size = {"h1": 34, "h2": 28, "h3": 25}.get(kind)
            body += f'<w:p><w:pPr><w:spacing w:after="160"/></w:pPr>{runs(words, f"<w:sz w:val=\"{size}\"/>" if size else "")}</w:p>'
    space = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    return {
        "[Content_Types].xml": f'{head}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>',
        "_rels/.rels": f'{head}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        "word/_rels/document.xml.rels": f'{head}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        "word/styles.xml": f'{head}<w:styles {space}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Nirmala UI"/><w:sz w:val="23"/></w:rPr></w:rPrDefault></w:docDefaults></w:styles>',
        "word/document.xml": f'{head}<w:document {space}><w:body>{body}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1300" w:right="1300" w:bottom="1300" w:left="1300"/></w:sectPr></w:body></w:document>',
    }


def save_word(text: str, to: Path):
    with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in word(text).items():
            z.writestr(name, content)


def save_pdf(text: str, to: Path):
    """Edge prints a page into a file, without showing a window."""
    browser = next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        raise OSError("no browser to make a PDF with")
    body = ""
    for kind, words in blocks(text):
        inside = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(words))
        body += f"<{kind}>{inside}</{kind}>"
    room = Path(tempfile.mkdtemp(prefix="arcon-pdf-"))
    try:
        (room / "page.html").write_text(f"<!doctype html><meta charset=utf-8><style>{STYLE}</style>{body}", encoding="utf-8")
        subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={room / 'profile'}", "--no-pdf-header-footer", f"--print-to-pdf={room / 'page.pdf'}", (room / "page.html").as_uri()],
            timeout=40, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )  # fmt: skip
        shutil.move(room / "page.pdf", to)
    finally:
        shutil.rmtree(room, ignore_errors=True)


def free(folder: Path, name: str, ending: str) -> Path:
    """A name in a folder that is not taken yet."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name).strip(" .")[:80] or "Text"
    path, n = folder / f"{name}{ending}", 2
    while path.exists():
        path, n = folder / f"{name} {n}{ending}", n + 1
    return path


SAVE = {"word": (".docx", save_word), "pdf": (".pdf", save_pdf), "text": (".txt", lambda text, to: to.write_text(re.sub(r"\*\*|^#+ ", "", text, flags=re.M), encoding="utf-8"))}


CODE = {".py", ".js", ".ts", ".sh", ".ps1", ".bat", ".css", ".sql", ".java", ".c", ".cpp", ".cs", ".go", ".rs", ".rb", ".php", ".json", ".yaml", ".toml", ".ahk", ".vbs", ".ino", ".r", ".lua", ".kt"}


class Papers(Skill):
    SHAPE = shape(do=str, title=str, text=str, format=str, path=str, place=str)
    _made: Path | None = None  # the picture or file made last

    def __init__(self):
        super().__init__()
        self._files: set[str] = set()  # the texts of this call, which a new version may replace

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Papers: {want['do']} {want['format']}")
        if want["do"] == "file":
            ending, save = SAVE.get(want["format"]) or (want["format"], lambda text, to: to.write_text(text.rstrip() + "\n", encoding="utf-8"))  # ".py": a program
            mine = want["path"] in self._files and want["path"].endswith(ending)  # a new version of the same text
            to = Path(want["path"]) if mine else free(files.known_folder(want["place"] or "documents") or files.HOME, want["title"], ending)
            try:
                await asyncio.to_thread(save, want["text"], to)
            except PermissionError:  # Word has it open
                to = free(to.parent, want["title"], ending)
                await asyncio.to_thread(save, want["text"], to)
            self._made = to
            self._files.add(str(to))
            return str(to), ""
        if want["do"] == "copy":
            import screen

            return ("Copied, you can paste it anywhere." if await on_com(screen.to_clipboard, want["text"]) else "I couldn't copy it."), ""
        if want["do"] == "qr":
            return await asyncio.to_thread(self._code, want["text"].strip(), want["title"]), ""
        if want["do"] == "open":
            path = Path(want["path"]) if want["path"] else self._made
            if not path or not path.exists():
                return "I can't find it any more.", ""
            if path.suffix.lower() in CODE:  # shown, never started
                await on_com(files.run, files.vscode() or "notepad.exe", f'"{path}"', str(path.parent))
            else:
                await on_com(files.show, str(path))
            return f"Opening {path.stem}.", ""
        return await self._draw(want), ""

    def _code(self, text: str, title: str) -> str:
        """A QR code, made on this PC."""
        import segno

        if not text:
            return "What should be in the QR code?"
        if re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", text):
            text = f"https://{text}"
        to = free((files.known_folder("pictures") or files.HOME) / "ARCON", title or "QR code", ".png")
        to.parent.mkdir(parents=True, exist_ok=True)
        try:
            segno.make(text, micro=False).save(str(to), scale=16, border=4)
        except ValueError:
            return "That is too much for a QR code."
        self._made = to
        files.show(str(to))
        return f"Here is the QR code for {re.sub(r'^https?://(www[.])?', '', text)[:80]}."

    async def _draw(self, want: dict) -> str:
        """A picture from a description."""
        what = want["text"].strip()
        if not what:
            return "What should I draw?"
        wide, tall = {"wide": (1344, 768), "tall": (768, 1344)}.get(want["format"], (1024, 1024))
        seed = int(datetime.now().timestamp()) % 100000
        address, params = f"https://image.pollinations.ai/prompt/{quote(what[:600], safe='')}", {"width": wide, "height": tall, "nologo": "true", "private": "true", "seed": seed}
        try:
            for wait in (6, 12, 0):  # it is free, so it takes one picture every few seconds
                reply = await web().get(address, params=params, headers=AGENT, timeout=60, follow_redirects=True)
                if reply.status_code not in (402, 429, 500, 502, 503) or not wait:
                    break
                await asyncio.sleep(wait)
            reply.raise_for_status()
            if not reply.headers.get("content-type", "").startswith("image/"):
                raise httpx.HTTPError("no picture came")
        except httpx.HTTPError as e:
            logger.warning(f"No picture: {type(e).__name__}")
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (402, 429):
                return "The drawing service is free and only does one picture now and then. Ask me again in a minute."
            return "The drawing service doesn't answer right now. Try again in a minute."
        folder = (files.known_folder("pictures") or files.HOME) / "ARCON"
        folder.mkdir(parents=True, exist_ok=True)
        self._made = free(folder, want["title"] or " ".join(what.split()[:7]), ".jpg")
        self._made.write_bytes(reply.content)
        skills.before("a picture was drawn into Pictures, ARCON")
        await on_com(files.show, str(self._made))
        return "Here it is. I saved it in Pictures, in the folder ARCON."
