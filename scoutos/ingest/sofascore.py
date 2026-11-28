"""Sofascore ingestion — primary stats/physical source.

Uses curl_cffi (TLS impersonation) to reach api.sofascore.com past Cloudflare.
Validated June 2026: ground/aerial/total duels won + %, tackles, interceptions,
rating, minutes, fouls. Covers Brazilian leagues + the search universe.
"""
from __future__ import annotations
import time
import unicodedata
from scoutos import net

API = "https://api.sofascore.com/api/v1"
BRA_SERIE_A_UT = 325  # Brasileirão Série A unique-tournament id

# Known ids (extend as needed)
TEAMS = {"vasco": 1974, "vasco_u20": 203050}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def _get(path: str, ttl: int = 3 * 86400):
    """Cache-first, resilient fetch (politeness + backoff + stale fallback).
    Falls back to a cleared browser session if the API is hard-blocking."""
    url = path if path.startswith("http") else f"{API}/{path.lstrip('/')}"
    data = net.get(url, ttl=ttl)
    if data is None:
        data = net.browser_get(url)   # last resort
    return data


def search_team(name: str):
    js = _get(f"search/all?q={name.replace(' ', '%20')}") or {}
    out = []
    for x in js.get("results", []):
        if x.get("type") == "team":
            e = x.get("entity", {})
            out.append({"id": e.get("id"), "name": e.get("name"),
                        "country": e.get("country", {}).get("name")})
    return out


def team_players(team_id: int):
    js = _get(f"team/{team_id}/players") or {}
    out = []
    for p in js.get("players", []):
        pl = p["player"]
        out.append({"sofa_id": pl["id"], "name": pl["name"],
                    "position": pl.get("position"),
                    "height_cm": pl.get("height"),
                    "market_value": pl.get("proposedMarketValue")})
    return out


def serie_a_season_id(player_id: int, ut: int = BRA_SERIE_A_UT):
    js = _get(f"player/{player_id}/statistics/seasons") or {}
    for blk in js.get("uniqueTournamentSeasons", []):
        if blk["uniqueTournament"]["id"] == ut and blk["seasons"]:
            return blk["seasons"][0]["id"]
    return None


def physical_profile(player_id: int, ut: int = BRA_SERIE_A_UT) -> dict | None:
    """Position-agnostic physical + output profile for a player's latest Série A season.

    Per-90 normalised where volume matters; percentages used for win-rate signals.
    Physical read (duel%, aerial%, duelsWon/90) is the validated 'strong vs weak' signal.
    """
    sid = serie_a_season_id(player_id, ut)
    if not sid:
        return None
    js = _get(f"player/{player_id}/unique-tournament/{ut}/season/{sid}/statistics/overall") or {}
    s = js.get("statistics", {})
    if not s:
        return None
    mins = s.get("minutesPlayed", 0) or 0
    n90 = (mins / 90) or 1
    return {
        "minutes": mins,
        "appearances": s.get("appearances"),
        "rating": round(s.get("rating", 0) or 0, 2),
        # --- physical / duels (the validated signal) ---
        "duel_win_pct": round(s.get("totalDuelsWonPercentage", 0) or 0),
        "aerial_win_pct": round(s.get("aerialDuelsWonPercentage", 0) or 0),
        "ground_win_pct": round(s.get("groundDuelsWonPercentage", 0) or 0),
        "duels_won_p90": round((s.get("totalDuelsWon", 0) or 0) / n90, 2),
        "tackles_int_p90": round(((s.get("tackles", 0) or 0) + (s.get("interceptions", 0) or 0)) / n90, 2),
        "tackles_won_pct": round(s.get("tacklesWonPercentage", 0) or 0),
        "was_fouled_p90": round((s.get("wasFouled", 0) or 0) / n90, 2),
        "fouls_p90": round((s.get("fouls", 0) or 0) / n90, 2),
        # --- anti-dribble / defensive volume ---
        "dribbled_past_p90": round((s.get("dribbledPast", 0) or 0) / n90, 2),
        "clearances_p90": round((s.get("clearances", 0) or 0) / n90, 2),
        "blocks_p90": round(((s.get("blockedShots", 0) or 0) + (s.get("outfielderBlocks", 0) or 0)) / n90, 2),
        # --- ball security / passing ---
        "pass_acc_pct": round(s.get("accuratePassesPercentage", 0) or 0),
        "long_ball_acc_pct": round(s.get("accurateLongBallsPercentage", 0) or 0),
        "bad_passes_p90": round((s.get("inaccuratePasses", 0) or 0) / n90, 2),
        "possession_lost_p90": round((s.get("possessionLost", 0) or 0) / n90, 2),
        # --- errors / cost (low is good) ---
        "error_to_goal": s.get("errorLeadToGoal", 0) or 0,
        "error_to_shot": s.get("errorLeadToShot", 0) or 0,
        "own_goals": s.get("ownGoals", 0) or 0,
        "penalty_conceded": s.get("penaltyConceded", 0) or 0,
        "goals_conceded_p90": round((s.get("goalsConceded", 0) or 0) / n90, 2),
        # --- attacking output / creation ---
        "goals": s.get("goals", 0),
        "assists": s.get("assists", 0),
        "xg": round(s.get("expectedGoals", 0) or 0, 2),
        "xa": round(s.get("expectedAssists", 0) or 0, 2),
        "shots_p90": round((s.get("totalShots", 0) or 0) / n90, 2),
        "key_passes_p90": round((s.get("keyPasses", 0) or 0) / n90, 2),
        "succ_dribbles_p90": round((s.get("successfulDribbles", 0) or 0) / n90, 2),
        # --- goalkeeping ---
        "gk_saves": s.get("saves", 0) or 0,
        "gk_save_pct": round(100 * (s.get("saves", 0) or 0) /
                             ((s.get("saves", 0) or 0) + (s.get("goalsConceded", 0) or 0))
                             if (s.get("saves") or s.get("goalsConceded")) else 0),
        "gk_clean_sheets": s.get("cleanSheet", 0) or 0,
        "appearances_n": s.get("appearances", 0) or 0,
        "season_id": sid,
    }


def squad_physical(team_id: int) -> list[dict]:
    rows = []
    for pl in team_players(team_id):
        prof = physical_profile(pl["sofa_id"]) or {}
        rows.append({**pl, **prof})
        time.sleep(0.3)
    return rows
