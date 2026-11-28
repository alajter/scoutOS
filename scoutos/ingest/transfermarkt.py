"""Transfermarkt ingestion — bio, market value, contract, injury history.

Plain requests + browser UA (works reliably, personal use). The ONLY source for
the affordability anchor (market value) and durability (injury history) — and it
covers the full universe incl. small leagues, youth, players abroad.
"""
from __future__ import annotations
import re
import time
import unicodedata
from bs4 import BeautifulSoup
from scoutos import net

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
      "Accept-Language": "en"}
BASE = "https://www.transfermarkt.com"

CLUBS = {"vasco": 978}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def _get(url: str) -> str | None:
    """Resilient HTML fetch via net (curl_cffi impersonation + cache + backoff)."""
    return net.get_html(url, ttl=3 * 86400)


def _money_to_eur(s: str) -> int | None:
    s = s.strip().lower().replace("€", "")
    m = re.match(r"([\d.]+)\s*([mk]?)", s)
    if not m or not m.group(1):
        return None
    val = float(m.group(1))
    return int(val * {"m": 1_000_000, "k": 1_000, "": 1}[m.group(2)])


def squad(club_id: int) -> list[dict]:
    """Roster with TM id, slug, market value. (Age/height parsed from kader page if needed.)"""
    html = _get(f"{BASE}/-/startseite/verein/{club_id}")
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    out = []
    for r in soup.select("table.items > tbody > tr"):
        a = r.select_one("td.hauptlink a")
        if not a or not a.get("href"):
            continue
        m = re.search(r"/spieler/(\d+)", a["href"])
        if not m:
            continue
        mv = r.select_one("td.rechts")
        inner = r.select("td table.inline-table tr")
        position = inner[1].get_text(strip=True) if len(inner) > 1 else None
        out.append({
            "name": a.get_text(strip=True),
            "tm_id": m.group(1),
            "slug": a["href"].strip("/").split("/")[0],
            "position": position,
            "market_value_eur": _money_to_eur(mv.get_text(strip=True)) if mv else None,
        })
    return out


# Transfermarkt detailed position -> role group used by the scorer
ROLE_MAP = {
    "Goalkeeper": "GK",
    "Centre-Back": "CB", "Sweeper": "CB",
    "Left-Back": "FB", "Right-Back": "FB",
    "Defensive Midfield": "DM",
    "Central Midfield": "CM",
    "Attacking Midfield": "AM",
    "Left Midfield": "W", "Right Midfield": "W",
    "Left Winger": "W", "Right Winger": "W",
    "Second Striker": "ST", "Centre-Forward": "ST",
}


def role_of(position: str | None) -> str | None:
    return ROLE_MAP.get(position or "")


def injury_history(slug: str, tm_id: str) -> dict:
    """Durability: career injury episodes, days out, games missed. (Validated on Cuiabano.)"""
    html = _get(f"{BASE}/{slug}/verletzungen/spieler/{tm_id}")
    out = {"injury_episodes": 0, "days_out": 0, "games_missed": 0}
    if not html:
        return out
    soup = BeautifulSoup(html, "lxml")
    for r in soup.select("table.items > tbody > tr"):
        tds = [td.get_text(strip=True) for td in r.select("td")]
        if len(tds) < 5 or not re.search(r"\d{4}", " ".join(tds)):
            continue
        out["injury_episodes"] += 1
        for c in tds:
            if "day" in c.lower():
                out["days_out"] += int(re.sub(r"[^\d]", "", c) or 0)
        if tds[-1].isdigit():
            out["games_missed"] += int(tds[-1])
    return out
