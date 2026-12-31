"""Letters, essays, poems, plans: ARCON writes them, changes them as often as wanted, and keeps them.

Every text is a page in the folder "Writing" of the user's vault, so it can be read and changed by hand. On request it also
becomes a Word file or a PDF on the PC. The version before each change stays, for "the first one was better".
"""

import re
from datetime import datetime
from pathlib import Path

import httpx
from loguru import logger

import pagefile
import research
import skills
import vault
from elsewhere import NotHere
from lookup import ask_cloud
from papers import Papers
from skills import Skill, Turns, on_com, shape

FOLDER = "Writing"
ASK = """\
You write for the user: letters, essays, stories, poems, plans, posts, whatever they ask for. Write it the way a thoughtful person would, plain and concrete, without filler and without stock phrases.
- First line: "# " and a short title. Then the text itself, nothing about it and no remarks to the user.
- Use markdown only where the kind of text needs it: a letter, a story or a poem has no bullet points.
- Keep to the length they ask for. Without one: a letter under 300 words, a poem under 20 lines, an essay about 500 words.
- Never leave blanks or placeholders in brackets. Use what is known about the user, and leave out what is not known. Never make up facts about their life, jobs, degrees or numbers, and no reasons, dates or promises either: if the rent comes two days late and they don't say why, the letter gives no reason.
- Today is {today}."""
CHANGE = "Change the text below as the user asks, and leave the rest as it is. Answer with the whole new text, with its title line first, and nothing else."
PROGRAM = """\
You write a small program or script for the user, or change one. Answer with exactly this and nothing else:
# A title of two to five words
> One or two plain spoken sentences for the user: what it does and how to use it, without symbols.
```language
the complete program
```
- It has to work as it is, on Windows 11 unless they say otherwise. Python: only the standard library unless they ask for more.
- It shows what it is about to do and asks before it moves, changes or deletes files. Never write anything that harms a computer or somebody's data.
- Short comments where they help. No placeholders."""
ENDINGS = {
    "python": ".py", "py": ".py", "javascript": ".js", "js": ".js", "typescript": ".ts", "ts": ".ts", "bash": ".sh", "sh": ".sh", "shell": ".sh", "powershell": ".ps1", "ps1": ".ps1", "batch": ".bat", "bat": ".bat", "cmd": ".bat",
    "html": ".html", "css": ".css", "sql": ".sql", "java": ".java", "c": ".c", "cpp": ".cpp", "c++": ".cpp", "csharp": ".cs", "cs": ".cs", "go": ".go", "rust": ".rs", "ruby": ".rb", "php": ".php", "json": ".json", "yaml": ".yaml",
    "toml": ".toml", "autohotkey": ".ahk", "ahk": ".ahk", "vbscript": ".vbs", "arduino": ".ino", "r": ".r", "lua": ".lua", "kotlin": ".kt",
}  # fmt: skip
A_PROGRAM = re.compile(r"\b(?:script|program|code|function|macro|web ?page|html|css|sql|regex|batch file|snippet)\b", re.I)
THE_CODE = re.compile(r"```([\w+]*)[^\n]*\n(.*?)\n?```", re.S)
TOLD = "It is told aloud to them now, so it has short sentences that are good to hear, and no headings after the title."
NEXT = "Below is a text as far as it goes. Write what comes next, in the same voice, {length} words, and end at a good point. Answer with the new part only: no title, no remarks."
EXPLAIN = "You are ARCON, a calm voice assistant. You wrote the text or program below for the user, and they ask something about it. Answer in one to four short spoken sentences, in plain words without symbols, code or markdown. Only what is really in it."
known: list[str] = []  # what is remembered about the user; server.py puts it here


def clean(text: str, sources: str) -> str:
    """Without blanks like "[Company Name]", and without addresses and numbers that nobody gave."""
    lines = []
    for line in text.split("\n"):
        invented = [m for m in re.findall(r"[\w.+-]+@[\w-]+\.\w+|\+?\d[\d ()-]{8,}\d", line) if re.sub(r"\W", "", m) not in re.sub(r"[^\w]", "", sources)]
        for made_up in invented:
            line = line.replace(made_up, "")
        bare = re.sub(r"\[[^\]\n]{2,60}\](?!\()", "", line)
        if (invented or bare != line) and len(re.findall(r"\w+", bare)) < 3:
            continue  # nothing is left of it
        lines.append(re.sub(r"\s+([.,;])", r"\1", bare) if bare != line else line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))


NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "half a": 0.5, "a half": 0.5}


def count(text: str) -> int:
    """Its words, without the title."""
    return len(re.sub(r"^#.*\n", "", text).split())


def wanted(what: str, now: int = 0) -> tuple[int, int]:
    """(fewest, most) words for what they ask for; (0, 0) if they say nothing about the length. now: the words it has already."""
    if m := re.search(r"\b(\d{2,4})(?: |-)words?\b", what, re.I):
        n = int(m[1])
        if re.search(rf"\b(under|below|at most|less than|max(imum)?|up to|within)\b[^.]{{0,12}}{n}", what, re.I):
            return round(n * 0.6), n
        return round(n * 0.85), round(n * 1.15)
    if m := re.search(r"\b(half a|a half|\d|an?|one|two|three|four|five)(?: |-)(?:full )?pages?\b", what, re.I):
        n = NUMBERS.get(m[1].lower()) or int(m[1])
        return round(n * 240), round(n * 380)
    if not now:
        return 0, 0
    bit = bool(re.search(r"\b(a (little )?bit|a little|slightly|somewhat)\b", what, re.I))
    if re.search(r"\b(half (as long|the length|of it)|(cut|make) it in half|by half)\b", what, re.I):
        return round(now * 0.4), round(now * 0.55)
    if re.search(r"\b(shorter|shorten|too long|cut it down|trim|briefer|more concise)\b", what, re.I):
        return round(now * (0.65 if bit else 0.4)), round(now * (0.85 if bit else 0.68))
    if re.search(r"\b(longer|lengthen|too short|expand|more detail(ed|s)?)\b", what, re.I):
        return round(now * (1.15 if bit else 1.4)), round(now * (1.45 if bit else 2.0))
    if re.search(r"\b(\w+er|(more|less|too) \w+|formal\w*|casual\w*|polite\w*|funny|serious|friendly|simple)\b", what, re.I) and not re.search(r"\b(add|include|mention|put in|also|paragraph|sentence|line)\b", what, re.I):
        return round(now * 0.6), max(round(now * 1.4), now + 8)  # another tone is not another length
    return 0, 0


pagefile.card("Writing", ("new", "change", "continue", "save"), "writes letters, texts and small programs", "asks nobody whether the facts in it are right", within=200, undo=False)


class Writing(Skill):
    SHAPE = shape(do=str, what=str, format=str, place=str, aloud=bool)
    _told = False  # the last one was told aloud, like a bedtime story
    _place = ""

    def __init__(self, papers: Papers):
        super().__init__()
        self._papers = papers
        self._file: Path | None = None
        self._before: list[str] = []
        self._path, self._format = "", ""  # the Word file or PDF of it
        self._what = ""

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        do, what = want["do"], want["what"].strip()
        logger.info(f"Writing: {do} {want['format']}")
        try:
            if do == "new":
                if not what:
                    return "What should I write?", ""
                self._told, self._place = want["aloud"], want["place"]
                return await self._new(what, want["format"], turns), ""
            if not (text := self._text()):
                return "I haven't written anything lately.", ""
            if do == "explain":
                say = [{"role": "system", "content": EXPLAIN}, {"role": "user", "content": f"Their question: {turns[-1][1]}\n\nWhat you wrote:\n{text[:12000]}"}]
                return self._aloud(await ask_cloud(say, 15, 300)), ""
            if do == "continue" and not THE_CODE.search(text):
                self._before.append(text)
                length = "150 to 300" if count(text) < 700 else "250 to 400"
                more = await ask_cloud([{"role": "system", "content": NEXT.format(length=length)}, {"role": "user", "content": f"{what or 'Go on.'}\n\nThe text so far:\n{text[-9000:]}"}], 45, 1200)
                more = re.sub(r"^#.*\n+", "", more.strip())
                self._keep_page(f"{text.rstrip()}\n\n{more}")
                await self._paper(self._format)
                return self._aloud(more), ""
            if do in ("change", "continue") and THE_CODE.search(text):
                self._before.append(text)
                new = await self._once(PROGRAM, f"What to change: {what or turns[-1][1]}\n\nThe program:\n{text}")
                return await self._keep_program(new, "Changed"), ""
            if do == "change":
                self._before.append(text)
                system = f"{ASK.format(today=f'{datetime.now():%A, %d %B %Y}')}\n\n{CHANGE}"
                asked = what or turns[-1][1]
                new = await self._write(system, f"What to change: {asked}\n\nThe text:\n{text}", wanted(f"{asked} {turns[-1][1]}", count(text)))
                return await self._keep(new, want["format"] or self._format, "Changed"), ""
            if do == "earlier":
                if not self._before:
                    return "There is no earlier version.", ""
                self._keep_page(self._before.pop())
                if THE_CODE.search(self._text()):
                    await self._keep_program(self._text(), "")
                    return "The version before that is back.", ""
                await self._paper(self._format)
                return "The version before that is back.", ""
            if do == "read":
                return self._aloud(text), ""
            if do == "copy":
                say, note = await self._papers.act({"do": "copy", "path": "", "title": "", "text": re.sub(r"^#.*\n+", "", text), "format": ""}, turns)
                return say, note
            if do == "save" and THE_CODE.search(text):
                self._place = want["place"] or self._place
                self._path = ""
                return await self._keep_program(text, "Saved"), ""
            if do == "save":
                self._place = want["place"] or self._place
                return await self._keep(text, want["format"] or "word", "Saved"), ""
            if do == "open":
                if self._path:
                    return await self._papers.act({"do": "open", "path": self._path, "title": "", "text": "", "format": ""}, turns)
                await on_com(research.open_report, self._file)
                return "Here it is.", ""
        except httpx.HTTPError as e:
            logger.warning(f"Could not write: {e!r}")
            return "I couldn't get it written, the writing service doesn't answer. Try again in a minute.", ""
        except NotHere:
            return "Your PC isn't connected, but the text is in your notes, under Writing.", ""
        return "", ""

    def _text(self) -> str:
        if not self._file or not self._file.exists():
            folder = vault.HOME / FOLDER
            pages = sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime) if folder.is_dir() else []
            self._file = pages[-1] if pages else None  # what was written before a restart
        return vault.read(self._file) if self._file else ""

    async def _write(self, system: str, words: str, length: tuple[int, int] = (0, 0)) -> str:
        """The text. A length they asked for is checked, and tried once more if it is missed."""
        least, most = length
        if not most:
            return await self._once(system, words)
        text = await self._once(system, f"{words}\n\nLength: {least} to {most} words, without the title.")
        if least * 0.9 <= (n := count(text)) <= most * 1.1:
            return text
        logger.info(f"Writing: {n} words, wanted {least} to {most}")
        more = "Say more about what is there already. Do not make up facts about the user." if n < least else "Leave out what matters least."
        try:
            again = await self._once(system, f"This text has {n} words. Rewrite it with {least} to {most} words, without the title. {more} Keep the kind of text and its tone.\n\n{text}")
        except httpx.HTTPError:
            return text
        middle = (least + most) / 2
        return min(text, again, key=lambda t: abs(count(t) - middle))

    async def _once(self, system: str, words: str) -> str:
        text = (await ask_cloud([{"role": "system", "content": system}, {"role": "user", "content": words}], 45, 2200)).strip()
        if system is PROGRAM:
            return text if text.startswith("#") else f"# Program\n\n{text}"
        text = clean(re.sub(r"^```\w*\n|\n```$", "", text), f"{words}\n{' '.join(known)}")
        return text if text.startswith("#") else f"# Text\n\n{text}"

    async def _new(self, what: str, format_: str, turns: Turns) -> str:
        facts = "\n".join(known)
        talk = "\n".join(f"{who}: {text[:500]}" for who, text in turns[-5:])
        program = format_ == "code" or format_ in ("", "text") and bool(A_PROGRAM.search(what)) and not re.search(r"\b(?:letter|essay|story|poem|speech|e-?mail|post|article)\b", what, re.I)
        asking = PROGRAM if program else ASK.format(today=f"{datetime.now():%A, %d %B %Y}") + (f"\n- {TOLD}" if self._told else "")
        text = await self._write(asking, "\n\n".join(filter(None, [facts and f"Known about the user:\n{facts}", f"The talk so far:\n{talk}", f"Write this: {what}"])), wanted(f"{what} {turns[-1][1]}"))
        self._before, self._path, self._format, self._what = [], "", "", what
        title = re.sub(r'[<>:"/\\|?*#\[\]^]', " ", text.split("\n")[0]).strip(" .")[:70] or "Text"
        folder, n = vault.HOME / FOLDER, 2
        self._file = folder / f"{title}.md"
        while self._file.exists():
            self._file, n = folder / f"{title} {n}.md", n + 1
        if program and THE_CODE.search(text):
            return await self._keep_program(text, "Done")
        return await self._keep(text, format_, "Done")

    def _keep_page(self, text: str):
        pagefile.write(self._file, text.rstrip() + "\n")

    async def _keep_program(self, text: str, how: str) -> str:
        """The page in the notes, and the program itself as a file that can be used."""
        self._keep_page(text)
        skills.before("write: earlier brings the version before back")
        language, code = THE_CODE.search(text).groups() if THE_CODE.search(text) else ("", "")
        about = re.search(r"^> (.+(?:\n> .+)*)", text, re.M)
        does = " ".join(about[1].replace("\n> ", " ").split()) if about else ""
        ending = ENDINGS.get(language.lower(), ".txt")
        try:
            self._path, _ = await self._papers.act({"do": "file", "title": self._file.stem, "text": code, "format": ending, "path": self._path, "place": self._place}, [("user", "")])
        except (NotHere, OSError) as e:
            logger.warning(f"No file on the PC: {e!r}")
            return f"{how}. {does} It's in your notes, under Writing, because your PC isn't there for the file."
        lines, name = len(code.strip().splitlines()), Path(self._path.replace(chr(92), "/"))
        kind = {".py": "a Python file", ".js": "a JavaScript file", ".html": "a web page", ".ps1": "a PowerShell file", ".bat": "a batch file", ".sh": "a shell script"}.get(ending, "a file")
        return f"{how}. {does if how == 'Done' else ''} It's {'on your desktop' if self._place == 'desktop' else 'in ' + (self._place or 'documents').capitalize()} as {kind} called {name.stem}, {lines} lines.".replace("  ", " ")

    async def _keep(self, text: str, format_: str, how: str) -> str:
        self._keep_page(text)
        if self._told and how != "Saved" and format_ not in ("word", "pdf", "text"):
            return self._aloud(re.sub(r"^#.*\n+", "", text))
        skills.before("write: earlier brings the version before back")
        words = count(text)
        where = await self._paper(format_)
        if words <= 50 and how != "Saved":  # short enough to hear at once
            whole = " ".join(self._aloud(re.sub(r"^#.*\n", "", text)).split())
            return f"{whole} That's {where}."
        first = next((m for m in re.finditer(r"[^\n]+", re.sub(r"^#.*\n", "", text)) if len(m[0].split()) > 6), None)
        begins = f' It begins: "{self._aloud(first[0])[:110].rsplit(" ", 1)[0]}..."' if first and how == "Done" else ""
        check = " Check what it says about you before you send it." if how == "Done" and re.search(r"\b(cover letter|application|resume|cv|bio|statement of purpose|about me)\b", self._what, re.I) else ""
        return f"{how}. It has {words} words, and it's {where}.{begins}{check}"

    async def _paper(self, format_: str) -> str:
        """Also as a Word file or a PDF, if they want that. Returns where it is."""
        place = "in your Obsidian, under Writing" if vault.VAULT else "in your notes, under Writing"
        if format_ not in ("word", "pdf", "text"):
            return place
        try:
            path, _ = await self._papers.act({"do": "file", "title": self._file.stem, "text": self._text(), "format": format_, "path": self._path, "place": self._place}, [("user", "")])
        except (NotHere, OSError) as e:
            logger.warning(f"No file on the PC: {e!r}")
            return f"{place}. Your PC isn't there for the {'PDF' if format_ == 'pdf' else 'Word file'}"
        self._path, self._format = path, format_
        return f"{'on your desktop' if self._place == 'desktop' else 'in ' + (self._place or 'documents').capitalize()} as {'a PDF' if format_ == 'pdf' else 'a Word file' if format_ == 'word' else 'a text file'} called {Path(path.replace(chr(92), '/')).stem}"

    @staticmethod
    def _aloud(text: str) -> str:
        return re.sub(r"\*\*|__|`|^#+ |^[-*] ", "", text, flags=re.M).strip()
