"""Resilient HTTP layer for scraping — the anti-blocking core.

Strategy (you don't beat a rate-limit cooldown, you avoid and survive it):
  1. DISK CACHE first  — every URL fetched once is stored forever; repeat runs
     never re-hit the source. This alone removes ~all blocking risk after warm-up.
  2. POLITENESS        — min interval + jitter between live calls (no bursts).
  3. BACKOFF           — exponential retry on 403/429/errors within a call.
  4. CIRCUIT BREAKER   — after N consecutive blocks, long cooldown (stop hammering,
     which is what *extends* a ban).
  5. STALE FALLBACK    — if blocked and a (stale) cache exists, serve it.
  6. BROWSER FALLBACK  — optional last resort (lazy uc browser) for hard pages.
"""
from __future__ import annotations
import os, json, time, hashlib, random

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

MIN_INTERVAL = 1.1          # seconds between live calls (gentle — avoids burst bans)
BREAKER_TRIP = 10           # consecutive blocks before tripping the breaker
BREAKER_COOLDOWN = 60       # seconds to stay "down" before trying live again
_state = {"last": 0.0, "consec_block": 0, "blocked_until": 0.0}


def _key(url):
    return hashlib.sha1(url.encode()).hexdigest()


def _path(url):
    return os.path.join(CACHE_DIR, _key(url) + ".json")


def _read_cache(url, ttl):
    p = _path(url)
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) < ttl:
        try:
            return json.load(open(p, encoding="utf8"))
        except Exception:
            return None
    return None


def _write_cache(url, data):
    try:
        json.dump(data, open(_path(url), "w", encoding="utf8"))
    except Exception:
        pass


def get(url, ttl=3 * 86400, impersonate="chrome", allow_stale=True, max_retries=5):
    """Cache-first resilient GET. Returns parsed JSON or None."""
    cached = _read_cache(url, ttl)
    if cached is not None:
        return cached

    # circuit breaker OPEN: source is down — don't waste time, serve cache or None
    if time.time() < _state["blocked_until"]:
        return _read_cache(url, ttl=10 ** 9) if allow_stale else None

    from curl_cffi import requests as creq
    # politeness gap
    gap = time.time() - _state["last"]
    if gap < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - gap + random.uniform(0, 0.25))

    for i in range(max_retries):
        try:
            r = creq.get(url, impersonate=impersonate, timeout=20,
                         headers={"Referer": "https://www.sofascore.com/",
                                  "Accept": "application/json"})
            _state["last"] = time.time()
            if r.status_code == 200:
                _state["consec_block"] = 0
                data = r.json()
                _write_cache(url, data)
                return data
            if r.status_code == 404:
                return None
            if r.status_code in (403, 429):
                _state["consec_block"] += 1
                if _state["consec_block"] >= BREAKER_TRIP:   # trip breaker, bail fast
                    _state["blocked_until"] = time.time() + BREAKER_COOLDOWN
                    break
                time.sleep(min(20, 2 ** i + random.uniform(0, 1)))
                continue
        except Exception:
            time.sleep(min(8, 2 ** i))
    # blocked: serve stale cache if we have any
    if allow_stale:
        stale = _read_cache(url, ttl=10 ** 9)
        if stale is not None:
            return stale
    return None


def get_html(url, ttl=3 * 86400, impersonate="chrome", allow_stale=True, max_retries=4):
    """Resilient GET returning HTML text (for Transfermarkt). Cache-first."""
    p = _path(url) + ".html"
    if os.path.exists(p) and (time.time() - os.path.getmtime(p)) < ttl:
        try:
            return open(p, encoding="utf8").read()
        except Exception:
            pass
    if time.time() < _state["blocked_until"]:
        return open(p, encoding="utf8").read() if (allow_stale and os.path.exists(p)) else None
    from curl_cffi import requests as creq
    gap = time.time() - _state["last"]
    if gap < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - gap + random.uniform(0, 0.25))
    for i in range(max_retries):
        try:
            r = creq.get(url, impersonate=impersonate, timeout=20,
                         headers={"Accept-Language": "en", "Referer": "https://www.transfermarkt.com/"})
            _state["last"] = time.time()
            if r.status_code == 200 and len(r.text) > 500:
                _state["consec_block"] = 0
                try:
                    open(p, "w", encoding="utf8").write(r.text)
                except Exception:
                    pass
                return r.text
            if r.status_code in (403, 429):
                _state["consec_block"] += 1
                if _state["consec_block"] >= BREAKER_TRIP:
                    _state["blocked_until"] = time.time() + BREAKER_COOLDOWN
                    break
                time.sleep(min(20, 2 ** i + random.uniform(0, 1)))
                continue
        except Exception:
            time.sleep(min(8, 2 ** i))
    if allow_stale and os.path.exists(p):
        return open(p, encoding="utf8").read()
    return None


# -------- optional browser fallback (lazy, shared) --------
_driver = None
_primed = False
_browser_dead = False   # once it fails, stop wasting ~30s/call on it


def browser_get(url):
    """Last-resort fetch via a cleared uc browser session (slow). No-op once dead."""
    global _driver, _primed, _browser_dead
    if _browser_dead:
        return None
    try:
        from seleniumbase import Driver
        if _driver is None:
            _driver = Driver(uc=True, headless=True)
        if not _primed:
            _driver.uc_open_with_reconnect("https://www.sofascore.com/", reconnect_time=8)
            time.sleep(3)
            _primed = True
        js = ("var cb=arguments[arguments.length-1];"
              "fetch(arguments[0]).then(r=>r.json()).then(d=>cb(JSON.stringify(d)))"
              ".catch(e=>cb('ERR:'+e))")
        res = _driver.execute_async_script(js, url)
        if isinstance(res, str) and not res.startswith("ERR"):
            data = json.loads(res)
            if not (isinstance(data, dict) and data.get("error")):
                _write_cache(url, data)
                return data
        _browser_dead = True   # primed but still blocked -> browser won't help this run
    except Exception:
        _browser_dead = True
    return None


def cache_stats():
    files = [f for f in os.listdir(CACHE_DIR) if f.endswith(".json")]
    return {"cached_responses": len(files), "dir": CACHE_DIR}
