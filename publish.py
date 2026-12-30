#!/usr/bin/env python3
"""Collect today's Indian fuel prices from public web pages.

Each known page is read for the one sentence where it states today's price, so
price histories, other cities and other fuels on the page cannot be picked up.
The sources behind each price are recorded so the app can show provenance.
"""
from __future__ import annotations

import html
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "Chrome/131 Safari/537.36 CommuteIQFuelBot/1.0"
)
IST = ZoneInfo("Asia/Kolkata")
TODAY = datetime.now(IST).date().isoformat()

CITY_NAMES = {
    "delhi": ["Delhi"],
    "gurugram": ["Gurgaon", "Gurugram"],
    "noida": ["Noida"],
}


def _goodreturns(fuel: str, city: str) -> str:
    return f"https://www.goodreturns.in/{fuel}-price-in-{city}.html"


def _aajtak(fuel: str, city: str) -> str:
    return f"https://www.aajtak.in/fuel-price/{fuel}-price-in-{city}-today"


def _cardekho(fuel: str, city: str) -> str:
    return f"https://www.cardekho.com/{fuel}-price-in-{city}-city"


# In order of preference: when sources disagree evenly, the first one wins.
# Goodreturns leads because it tracked IGL's December 2026 CNG rise; Aaj Tak did not.
# BankBazaar and Mint show Delhi's price for Gurugram and Noida, so they are not
# used for those cities.
KNOWN_PAGES = {
    "delhi": {
        "petrol": [
            _goodreturns("petrol", "delhi"),
            _aajtak("petrol", "delhi"),
            "https://www.bankbazaar.com/fuel/petrol-price-delhi.html",
        ],
        "diesel": [
            _goodreturns("diesel", "delhi"),
            _aajtak("diesel", "delhi"),
            "https://www.bankbazaar.com/fuel/diesel-price-delhi.html",
        ],
        "cng": [_goodreturns("cng", "delhi"), _aajtak("cng", "delhi")],
    },
    "gurugram": {
        "petrol": [_goodreturns("petrol", "gurgaon"), _aajtak("petrol", "gurgaon"), _cardekho("petrol", "gurgaon")],
        "diesel": [
            _goodreturns("diesel", "gurgaon"),
            _aajtak("diesel", "gurgaon"),
            _cardekho("diesel", "gurgaon"),
            "https://www.mypetrolprice.com/haryana/gurgaon/Fuel-prices-in-gurgaon/63812",
        ],
        "cng": [_goodreturns("cng", "gurgaon"), _aajtak("cng", "gurgaon"), _cardekho("cng", "gurgaon")],
    },
    "noida": {
        fuel: [_goodreturns(fuel, "noida"), _aajtak(fuel, "noida"), _cardekho(fuel, "noida")]
        for fuel in ("petrol", "diesel", "cng")
    },
}

HINDI_FUEL = {"petrol": "पेट्रोल", "diesel": "डीज़ल", "cng": "सीएनजी"}
AMOUNT = r"([0-9]{2,3}(?:\.[0-9]{1,2})?)(?![0-9.]*[0-9])"

# How each site words today's price. {fuel}, {hindi} and {city} are filled in.
TODAY_PRICE = {
    "www.goodreturns.in": [
        r"{fuel} price in {city} (?:stands|is) at ₹\s*" + AMOUNT,
        # The Delhi address serves a table of metro cities instead.
        r"{fuel} Price in Indian Metro Cities & State Capitals City Price Price Change {city} ₹\s*" + AMOUNT,
    ],
    "www.aajtak.in": [r"में आज {hindi} की कीमत " + AMOUNT + r" रुपये"],
    "www.cardekho.com": [r"average {fuel} price in {city} stands at ₹\s*" + AMOUNT],
    "www.bankbazaar.com": [r"{fuel} Price, {city} ₹\s*" + AMOUNT],
    "www.mypetrolprice.com": [r"{fuel} \(Currently\) [0-9]{{1,2}} \w+ [0-9]{{4}} (?:[^\w\s₹] )?₹\s*" + AMOUNT],
}


@dataclass
class Candidate:
    fuel: str
    value: float
    source: str
    url: str


def fetch(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9"},
    )
    with urllib.request.urlopen(req, timeout=25) as response:
        return response.read().decode("utf-8", errors="ignore")


def visible_text(page: str) -> str:
    page = re.sub(r"(?is)<script.*?</script>", " ", page)
    page = re.sub(r"(?is)<style.*?</style>", " ", page)
    page = re.sub(r"<[^>]+>", " ", page)
    return unicodedata.normalize("NFC", re.sub(r"\s+", " ", html.unescape(page)))


def today_price(text: str, source: str, city_names: list[str], fuel: str) -> float | None:
    """The price a page states for today, or None if its wording is not found."""
    fields = {
        "fuel": fuel,
        "hindi": unicodedata.normalize("NFC", HINDI_FUEL[fuel]),
        "city": "(?:New )?(?:" + "|".join(re.escape(name) for name in city_names) + ")",
    }
    for template in TODAY_PRICE[source]:
        pattern = template.replace(AMOUNT, "@@").format(**fields).replace("@@", AMOUNT)
        match = re.search(pattern, text, re.IGNORECASE)
        if match and 50 <= float(match.group(1)) <= 160:
            return float(match.group(1))
    return None


def collect(city_key: str, fuel: str) -> list[Candidate]:
    candidates: list[Candidate] = []
    for url in KNOWN_PAGES[city_key][fuel]:
        source = urllib.parse.urlparse(url).netloc
        try:
            value = today_price(visible_text(fetch(url)), source, CITY_NAMES[city_key], fuel)
        except Exception as exc:
            print(f"  {fuel}: {url} failed: {exc}", file=sys.stderr)
            continue
        if value is None:
            print(f"  {fuel}: {url} no longer states today's price as expected", file=sys.stderr)
            continue
        candidates.append(Candidate(fuel=fuel, value=value, source=source, url=url))
        time.sleep(0.4)
    return candidates


def choose(candidates: list[Candidate]) -> tuple[float, str, list[str]]:
    """Pick a price some source actually published; never an average."""
    if not candidates:
        raise RuntimeError("no public price candidates")
    backing: dict[float, set[str]] = {}
    for c in candidates:
        backing.setdefault(c.value, set()).add(c.source)
    # max() keeps the first of equals: the earliest candidate wins a tie.
    best_value = max(backing, key=lambda value: len(backing[value]))
    if len(backing[best_value]) >= 2:
        confidence = "high"
    elif len(candidates) == 1:
        confidence = "medium"
    else:
        confidence = "low"
    return best_value, confidence, sorted({c.source for c in candidates})


def publish_city(city_key: str) -> None:
    print(f"{city_key}: {TODAY}")
    prices: dict[str, float | None] = {}
    evidence: dict[str, list[dict]] = {}
    confidences: dict[str, str] = {}
    all_sources: set[str] = set()
    for fuel in ("petrol", "diesel", "cng"):
        candidates = collect(city_key, fuel)
        if not candidates:
            prices[fuel] = None
            evidence[fuel] = []
            confidences[fuel] = "unavailable"
            print(f"  {fuel}: unavailable", file=sys.stderr)
            continue
        value, confidence, sources = choose(candidates)
        prices[fuel] = value
        confidences[fuel] = confidence
        all_sources.update(sources)
        evidence[fuel] = [asdict(candidate) for candidate in candidates]
        seen = ", ".join(f"{c.source} {c.value:.2f}" for c in candidates)
        print(f"  {fuel}: ₹{value:.2f} ({confidence}; {seen})")

    if prices["petrol"] is None or prices["diesel"] is None:
        raise RuntimeError(f"{city_key}: missing petrol or diesel; refusing to publish")

    payload = {
        "city": city_key.title(),
        "petrol": prices["petrol"],
        "diesel": prices["diesel"],
        "cng": prices["cng"],
        "electricPerKwh": None,
        "date": TODAY,
        "source": "public-price-pages",
        "sources": sorted(all_sources),
        "confidence": confidences,
        "evidence": evidence,
        "publishedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path = Path("fuel") / f"{city_key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  wrote {path}")


def main(cities: list[str]) -> None:
    for city_key in cities:
        if city_key not in CITY_NAMES:
            raise SystemExit(f"Unsupported city: {city_key}")
    failed: list[str] = []
    for city_key in cities:
        try:
            publish_city(city_key)
        except Exception as exc:  # keep yesterday's file; still publish the other cities
            print(f"  {exc}", file=sys.stderr)
            failed.append(city_key)
    if failed:
        raise SystemExit(f"Not updated: {', '.join(failed)}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["delhi", "gurugram", "noida"])
