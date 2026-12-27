"""Searches inside a website: "search YouTube for lofi", "open Google and search for GTA 6".

It opens the page with the results in the user's browser. Nothing is typed or clicked, so it cannot go wrong halfway.
"""

import re
from urllib.parse import quote, quote_plus

from loguru import logger

import apps
import lookup
import music
from skills import NEXT, REQUEST, Skill, Turns, bare, shape

# What people call the site: its name, and where its results are.
SITES = {
    "google": ("Google", "https://www.google.com/search?q={}"),
    "google images": ("Google Images", "https://www.google.com/search?udm=2&q={}"),
    "google maps": ("Google Maps", "https://www.google.com/maps/search/?api=1&query={}"),
    "youtube": ("YouTube", "https://www.youtube.com/results?search_query={}"),
    "amazon": ("Amazon", "https://www.amazon.in/s?k={}"),
    "flipkart": ("Flipkart", "https://www.flipkart.com/search?q={}"),
    "wikipedia": ("Wikipedia", "https://en.wikipedia.org/w/index.php?search={}"),
    "github": ("GitHub", "https://github.com/search?type=repositories&q={}"),
    "stack overflow": ("Stack Overflow", "https://stackoverflow.com/search?q={}"),
    "reddit": ("Reddit", "https://www.reddit.com/search/?q={}"),
    "linkedin": ("LinkedIn", "https://www.linkedin.com/search/results/all/?keywords={}"),
    "netflix": ("Netflix", "https://www.netflix.com/search?q={}"),
    "gmail": ("Gmail", "https://mail.google.com/mail/u/0/#search/{}"),
    "bing": ("Bing", "https://www.bing.com/search?q={}"),
    "npm": ("npm", "https://www.npmjs.com/search?q={}"),
    "pypi": ("PyPI", "https://pypi.org/search/?q={}"),
}
ALSO = {"maps": "google maps", "stackoverflow": "stack overflow", "you tube": "youtube", "linked in": "linkedin", "my gmail": "gmail", "git hub": "github", "google image": "google images", "wiki": "wikipedia"}
NAMES = "|".join(sorted((re.escape(n) for n in [*SITES, *ALSO]), key=len, reverse=True))
SITE = rf"(?:the )?(?P<site>{NAMES})(?:\.com|\.in|\.org)?(?: search)?(?: (?:website|site|page|app))?"
VERB = r"(?:search|look|find|type|enter|write|put)(?: (?:it|that))?(?: in| up)?(?: for)?"
BAR = r"(?: (?:in|on|into) (?:it|that|there|the search(?: bar| box| field)?|the bar)| there)*"
PATTERNS = [
    # "Search YouTube for lofi."
    re.compile(rf"(?:do a |run a )?(?:search|look|check|browse)(?: up)?(?: on| in| through)? {SITE} (?:for|about) (?P<words>.+)", re.I),
    # "Open Edge, then open google.com in that, and then search for GTA 6."
    re.compile(rf"(?:open|go to|go on|launch|start|bring up|pull up)\b(?:.*?\b)?{SITE}\b.*?(?:[,.]|\band\b|\bthen\b)\s*(?:and |then |also )*(?:can you |please )?{VERB} (?P<words>.+?){BAR}", re.I),
    # "Search for lofi on YouTube."
    re.compile(rf"(?:search|look|find|type)(?: me| up)?(?: for)? (?P<words>.+?) (?:on|in|with|using|at|from) {SITE}", re.I),
]
SHOW = re.compile(rf"(?:show|get) me (?P<words>.+?) (?:on|from) (?:the )?(?P<site>youtube|google maps|maps|google images|amazon|flipkart|google)", re.I)
GOOGLE = re.compile(r"google (?!(?:maps|images|chrome|drive|docs|sheets|slides|meet|calendar|photos|play|home|earth|translate|is|was|has|says|pay|keep)\b)(?:for )?(?P<words>.+)", re.I)
# "Search for lofi", right after ARCON opened a site.
AFTER = re.compile(rf"(?:now |then |and )*{VERB} (?P<words>.+?){BAR}", re.I)
OPENED = re.compile(rf"\b(?:opening|switching to|searching)\b[^.]*\b(?P<site>{NAMES}|microsoft edge|google chrome|firefox|brave)\b", re.I)
VAGUE = re.compile(r"(?:it|this|that|them|him|her|these|those|something|anything|stuff|there|one|(?:this|that|the|those|these) (?:things?|stuff|one|video|song))", re.I)


class Browse(Skill):
    WORDS = re.compile(rf"\b(search\w*|look\w*|find|type|google it)\b.*\b({NAMES})\b|\b({NAMES})\b.*\b(search|look (up|for)|find|type)\b", re.I | re.S)
    ASKS = """\
The user talks to a voice assistant on their PC that can open the search results of a website in the browser. Read whether they want that right now.

Reply as JSON: {"do": ..., "site": ..., "words": ..., "rest": ...}
- do: "search" if they want to search inside one of the sites for something; "none" for everything else: only opening a site, playing something, a question about a site, telling what they found.
- site: the site they name.
- words: what to search for, as they would type it, without "please" or the name of the site.
- rest: anything else they ask for in the same message, in their own words, else "".

Examples:
"I need a video about fixing a bike chain, look for one on YouTube." -> {"do": "search", "site": "youtube", "words": "fixing a bike chain", "rest": ""}
"Could you check on Amazon what a USB C hub costs and turn the music down?" -> {"do": "search", "site": "amazon", "words": "USB C hub", "rest": "turn the music down"}
"I found a nice video on YouTube." -> {"do": "none", "site": "google", "words": "", "rest": ""}
"How does Google search work?" -> {"do": "none", "site": "google", "words": "", "rest": ""}
"Open YouTube." -> {"do": "none", "site": "youtube", "words": "", "rest": ""}
"""
    SHAPE = shape(do=("search", "none"), site=[*SITES], words=str, rest=str)

    def __init__(self):
        super().__init__()
        self._turns: Turns = []

    async def handle(self, turns: Turns, sure: bool = False) -> tuple[str, str, str]:
        self._turns = turns
        return await super().handle(turns, sure)

    def _open_now(self) -> str:
        """The site ARCON opened with its last answer."""
        last = self._turns[-2][1] if len(self._turns) > 1 and self._turns[-2][0] == "assistant" else ""
        found = OPENED.search(last)
        if not found:
            return ""
        name = found["site"].lower()
        return ALSO.get(name, name) if name in SITES or name in ALSO else "google"  # a browser

    def plain(self, text: str) -> dict | None:
        said = bare(text)
        for pattern in (*PATTERNS, SHOW):
            if match := pattern.fullmatch(said):
                site = match["site"].lower()
                return self._wanted(ALSO.get(site, site), match["words"])
        if match := GOOGLE.fullmatch(said):
            return self._wanted("google", match["words"])
        if (match := AFTER.fullmatch(said)) and (site := self._open_now()):
            return self._wanted(site, match["words"])
        return None

    def _wanted(self, site: str, words: str) -> dict | None:
        words = re.sub(r"\s*[.,;]\s*(?:but )?not (?:on|in|at|from) [\w ,]+$", "", words, flags=re.I)  # "shoes. Not on Amazon"
        rest = ""
        for cut in NEXT.finditer(words):
            if REQUEST.match(words[cut.end() :]):
                words, rest = words[: cut.start()], words[cut.end() :]
                break
        words = words.strip(" .,!?\"'")
        if not words or VAGUE.fullmatch(words):
            return None  # what "it" is, only the talk before tells: see followup.py
        return {"do": "search", "site": site, "words": words, "rest": rest}

    def check(self, want: dict, heard: str) -> dict:
        if not want.get("words", "").strip() or VAGUE.fullmatch(want["words"].strip()) or want["site"] not in SITES:
            want["do"] = "none"
        return want

    async def _first(self, site: str, words: str) -> apps.Site | None:
        """The first result itself."""
        try:
            if site == "youtube":
                return await music.youtube(words)
            within = {"google": "", "bing": ""}.get(site, f" site:{re.sub(r'^https?://(www[.])?', '', SITES[site][1]).split('/')[0]}")
            for hit in await lookup.find(words + within, 5):
                if str(hit.get("url", "")).startswith("https://"):
                    return apps.Site(lookup.plain(re.sub(r"</?\w+>", "", hit.get("title") or ""))[:80] or hit["url"], hit["url"])
        except Exception as e:
            logger.warning(f"Could not find the first result: {type(e).__name__}")
        return None

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        name, address = SITES[want["site"]]
        words = " ".join(want["words"].split())[:200]
        logger.info(f"Searching {name}")  # what for stays out of the log
        if want.get("first") and (page := await self._first(want["site"], words)):
            apps.launch(page)
            return f"Opening {page.name}.", ""
        url = address.format(quote(words, safe="") if "#" in address else quote_plus(words))
        apps.launch(apps.Site(name, url))
        return f"Searching {name} for {words}.", ""
