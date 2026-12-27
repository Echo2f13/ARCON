"""What money and shares are worth right now: exchange rates, coins, shares and indexes. Free, and without an account.

It tells numbers. It gives no advice on what to buy or sell.
"""

import asyncio
import re
import time

import httpx
from loguru import logger

import calc
import lookup
from skills import Skill, Turns, shape

AGENT = {"User-Agent": "Mozilla/5.0"}  # Yahoo turns programs without one away
NAMES = {
    "INR": "rupees", "USD": "US dollars", "EUR": "euros", "GBP": "pounds", "JPY": "yen", "AED": "dirhams", "SGD": "Singapore dollars", "AUD": "Australian dollars", "CAD": "Canadian dollars", "CHF": "Swiss francs",
    "CNY": "yuan", "KRW": "won", "THB": "baht", "MYR": "ringgit", "IDR": "rupiah", "LKR": "Sri Lankan rupees", "NPR": "Nepalese rupees", "PKR": "Pakistani rupees", "BDT": "taka", "SAR": "riyals", "QAR": "Qatari riyals", "KWD": "Kuwaiti dinars",
    "NZD": "New Zealand dollars", "ZAR": "rand", "RUB": "roubles", "TRY": "lira", "BRL": "reais", "MXN": "pesos", "SEK": "Swedish kronor", "NOK": "Norwegian kroner", "DKK": "Danish kroner", "PLN": "zloty", "VND": "dong", "PHP": "Philippine pesos",
}  # fmt: skip
_rates: tuple[float, dict[str, float]] = (0.0, {})


async def rates() -> dict[str, float]:
    """What one US dollar is in every currency. New ones come once a day."""
    global _rates
    if time.monotonic() - _rates[0] > 3 * 3600 or not _rates[1]:
        reply = await lookup.web().get("https://open.er-api.com/v6/latest/USD", timeout=8)
        reply.raise_for_status()
        _rates = time.monotonic(), reply.json()["rates"]
    return _rates[1]


def said(amount: float, code: str) -> str:
    """ "1.2 lakh rupees" """
    name = NAMES.get(code, code)
    if code == "INR" and amount >= 1e5:
        size, word = (1e7, "crore") if amount >= 1e7 else (1e5, "lakh")
        return f"{amount / size:.2f}".rstrip("0").rstrip(".") + f" {word} {name}"
    if amount >= 1e9:
        return f"{amount / 1e9:.2f}".rstrip("0").rstrip(".") + f" billion {name}"
    digits = 0 if amount >= 1000 else 2 if amount >= 0.1 else 5
    text = f"{amount:,.{digits}f}"
    return f"{text.rstrip('0').rstrip('.') if '.' in text else text} {name}"


async def coin(name: str) -> tuple[str, dict] | None:
    reply = await lookup.web().get("https://api.coingecko.com/api/v3/search", params={"query": name}, timeout=8)
    reply.raise_for_status()
    fits = [c for c in reply.json()["coins"] if name.lower() in (c["name"].lower(), c["symbol"].lower(), c["id"])]
    if not fits:
        return None
    best = min(fits, key=lambda c: c["market_cap_rank"] or 1e9)
    reply = await lookup.web().get("https://api.coingecko.com/api/v3/simple/price", params={"ids": best["id"], "vs_currencies": "usd,inr", "include_24hr_change": "true"}, timeout=8)
    reply.raise_for_status()
    return best["name"], reply.json()[best["id"]]


async def quote(symbol: str) -> dict | None:
    """A share or an index by its symbol at Yahoo, like TCS.NS or ^NSEI."""
    reply = await lookup.web().get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}", params={"range": "5d", "interval": "1d"}, headers=AGENT, timeout=8)
    if reply.status_code == 404:
        return None
    reply.raise_for_status()
    result = reply.json()["chart"]["result"]
    return result[0]["meta"] | {"closes": [c for c in result[0]["indicators"]["quote"][0].get("close", []) if c]} if result else None


async def symbols(name: str) -> list[str]:
    reply = await lookup.web().get("https://query1.finance.yahoo.com/v1/finance/search", params={"q": name, "quotesCount": 5, "newsCount": 0}, headers=AGENT, timeout=8)
    reply.raise_for_status()
    found = [q for q in reply.json()["quotes"] if q.get("quoteType") in ("EQUITY", "INDEX", "ETF", "FUTURE", "CURRENCY")]
    return [q["symbol"] for q in sorted(found, key=lambda q: not q["symbol"].endswith((".NS", ".BO")) and not q["symbol"].startswith("^"))]


class Money(Skill):
    SHAPE = shape(do=str, amount=float, **{"from": str}, to=str, name=str, symbol=str)

    async def _do(self, want: dict, turns: Turns) -> tuple[str, str]:
        logger.info(f"Money: {want['do']} {want['name']}")
        try:
            if want["do"] == "convert":
                return await self._convert(want), ""
            return await self._worth_of(want), ""
        except (httpx.HTTPError, KeyError, IndexError) as e:
            logger.warning(f"Money: {type(e).__name__}")
            return "", f"The price service gives no answer for {want['name'] or 'this'}. Say that you could not look it up just now."

    async def _convert(self, want: dict) -> str:
        table = await rates()
        codes = [re.sub(r"[^A-Z]", "", want[side].upper()) or default for side, default in (("from", "USD"), ("to", "INR"))]
        if codes[0] == codes[1]:
            codes[1] = "USD" if codes[0] == "INR" else "INR"
        for code in codes:
            if code not in table:
                return f"I don't know the currency {code}."
        amount = want["amount"] or 1.0
        value = amount * table[codes[1]] / table[codes[0]]
        return f"{said(amount, codes[0])[:1].upper()}{said(amount, codes[0])[1:]} {'is' if amount == 1 else 'are'} about {said(value, codes[1])}."

    async def _worth_of(self, want: dict) -> str:
        name, symbol = want["name"].strip(" ."), want["symbol"].strip().upper()
        if want["do"] == "coin":
            if not (found := await coin(name)):
                return f"I find no coin called {name}."
            called, now = found
            change = now.get("usd_24h_change") or 0
            return f"{called} is at {said(now['usd'], 'USD')}, or {said(now['inr'], 'INR')}. That's {abs(change):.1f} percent {'up' if change >= 0 else 'down'} in the last 24 hours."
        found = await quote(symbol) if symbol else None
        if not found:
            for other in (await symbols(name or symbol))[:2]:
                if found := await quote(other):
                    break
        if not found:
            return f"I find no share called {name or symbol}."
        price, change = found["regularMarketPrice"], found.get("regularMarketChangePercent")
        if change is None and len(found["closes"]) > 1:
            change = (price / found["closes"][-2] - 1) * 100
        when = time.strftime("%A", time.localtime(found.get("regularMarketTime", time.time())))
        today = when == time.strftime("%A")
        index = found.get("instrumentType") == "INDEX"
        worth = f"{price:,.0f} points" if index else said(price, found.get("currency", "USD"))
        called = re.sub(r",? (Limited|Ltd\.?|Inc\.?|Corporation|Corp\.?|plc|N\.V\.|S\.A\.)$", "", found.get("longName") or found.get("shortName") or name or symbol, flags=re.I)
        return f"{called.title() if called.isupper() and len(called) > 5 else called} {'is' if today else 'closed on ' + when} at {worth}" + (f", {abs(change):.1f} percent {'up' if change >= 0 else 'down'}{' today' if today else ' that day'}" if change is not None else "") + "."
