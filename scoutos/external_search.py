"""External player search — multi-position Vegetti hunt.

For each need (ST, CB, LB, DM, AM): enumerate top performers per league ->
deep-pull stats + value + age + foot -> role filter -> physical+skill score ->
league discount -> affordability filter -> resale(U23) / proven-now split.
Saves data/external_shortlists.json for the scout report.
"""
from __future__ import annotations
import os, sys, time, json
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scoutos import scoring, net

NOW = datetime(2026, 6, 4, tzinfo=timezone.utc)
LEAGUES = [
    ("Brasileirão Série A", 325, 1.00),
    ("Argentina Liga Profesional", 155, 0.90),
    ("Colombia Primera A", 11539, 0.82),
    ("Brasileirão Série B", 390, 0.80),
    ("Uruguay Primera", 278, 0.78),
    ("Paraguay Primera", 11540, 0.74),
]

# role -> (coarse Sofascore position filter, physical dims, skill dims)
ROLE_DIMS = {
    "ST": ("F", ["aerial", "duels"], ["output", "creation", "ball_security"]),
    "CB": ("D", ["aerial", "duels", "anti_dribble", "def_volume"], ["passing", "ball_security"]),
    "FB": ("D", ["duels", "anti_dribble", "def_volume"], ["creation", "output", "passing", "ball_security"]),
    "DM": ("M", ["duels", "def_volume", "anti_dribble"], ["passing", "ball_security", "creation"]),
    "CM": ("M", ["duels", "def_volume"], ["passing", "creation", "ball_security", "output"]),
    "AM": ("M", ["duels"], ["creation", "output", "passing", "ball_security"]),
}


def get(u):
    data = net.get(u, ttl=3 * 86400)
    if data is None:
        data = net.browser_get(u)
    return data


def current_season(ut):
    js = get(f"https://api.sofascore.com/api/v1/unique-tournament/{ut}/seasons") or {}
    s = js.get("seasons", [])
    return s[0]["id"] if s else None


def enumerate_pos(ut, se, coarse, limit=10):
    js = get(f"https://api.sofascore.com/api/v1/unique-tournament/{ut}/season/{se}/statistics"
             f"?limit={limit}&offset=0&order=-rating&accumulation=total&group=summary"
             f"&fields=rating&filters=position.in.{coarse}") or {}
    return [(r["player"]["id"], r["player"]["name"], r.get("team", {}).get("name"))
            for r in js.get("results", [])]


def profile(pid, ut, se):
    s = (get(f"https://api.sofascore.com/api/v1/player/{pid}/unique-tournament/{ut}/season/{se}"
             f"/statistics/overall") or {}).get("statistics", {})
    m = s.get("minutesPlayed", 0) or 0
    if m < 600:
        return None
    n90 = m / 90
    p = lambda k: (s.get(k, 0) or 0) / n90
    det = (get(f"https://api.sofascore.com/api/v1/player/{pid}") or {}).get("player", {})
    dob = det.get("dateOfBirthTimestamp")
    age = round((NOW - datetime.fromtimestamp(dob, tz=timezone.utc)).days / 365.25, 1) if dob else None
    cu = det.get("contractUntilTimestamp")
    contract = datetime.fromtimestamp(cu, tz=timezone.utc).date().isoformat() if cu else None
    return {
        "minutes": m, "rating": round(s.get("rating", 0) or 0, 2), "age": age,
        "height": det.get("height"), "foot": det.get("preferredFoot"),
        "value_eur": det.get("proposedMarketValue"), "contract_until": contract,
        "aerial_win_pct": s.get("aerialDuelsWonPercentage", 0), "duel_win_pct": s.get("totalDuelsWonPercentage", 0),
        "duels_won_p90": p("totalDuelsWon"), "tackles_int_p90": (s.get("tackles", 0) + s.get("interceptions", 0)) / n90,
        "clearances_p90": p("clearances"), "blocks_p90": (s.get("blockedShots", 0) + s.get("outfielderBlocks", 0)) / n90,
        "dribbled_past_p90": p("dribbledPast"), "pass_acc_pct": s.get("accuratePassesPercentage", 0),
        "long_ball_acc_pct": s.get("accurateLongBallsPercentage", 0), "bad_passes_p90": p("inaccuratePasses"),
        "possession_lost_p90": p("possessionLost"), "error_to_goal": s.get("errorLeadToGoal", 0),
        "error_to_shot": s.get("errorLeadToShot", 0), "own_goals": s.get("ownGoals", 0),
        "penalty_conceded": s.get("penaltyConceded", 0), "goals_conceded_p90": 0,
        "goals": s.get("goals", 0), "assists": s.get("assists", 0),
        "xg": round(s.get("expectedGoals", 0) or 0, 2), "xa": round(s.get("expectedAssists", 0) or 0, 2),
        "shots_p90": p("totalShots"), "key_passes_p90": p("keyPasses"),
        "succ_dribbles_p90": p("successfulDribbles"), "fouled_p90": round(p("wasFouled"), 1),
        "tackles_int_raw": (s.get("tackles", 0) + s.get("interceptions", 0)),
    }


# role filters (keep only true-to-role candidates)
def keep(role, pr):
    h = pr.get("height") or 0
    if role == "CB":
        return h >= 184 and pr["succ_dribbles_p90"] < 1.2
    if role == "FB":
        return h <= 184 and pr["foot"] == "Left"          # lateral-esquerdo
    if role == "DM":
        return pr["tackles_int_p90"] >= 2.5
    if role == "CM":  # central mid: a midfielder who isn't a pure winger; CM scoring ranks them
        return (pr["succ_dribbles_p90"] or 0) < 2.5 and (pr["pass_acc_pct"] or 0) >= 74
    if role == "AM":
        return (pr["key_passes_p90"] + pr["succ_dribbles_p90"]) >= 1.5 and pr["succ_dribbles_p90"] >= 0.5
    return True


def search_role(role, value_cap=5_000_000, limit=10, free_before=None):
    coarse, pdims, sdims = ROLE_DIMS[role]
    out = []
    for name, ut, disc in LEAGUES:
        se = current_season(ut)
        if not se:
            continue
        for pid, pname, team in enumerate_pos(ut, se, coarse, limit):
            pr = profile(pid, ut, se)
            time.sleep(0.08)
            if not pr or not keep(role, pr):
                continue
            if free_before:  # free-agent mode: keep only contracts expiring by this date
                c = pr.get("contract_until")
                if not c or c > free_before:
                    continue
            sc = scoring.score_player(pr, role, team_max_min=2600)
            d = sc["dims"]
            phys = round(sum(d.get(k) or 0 for k in pdims) / len(pdims))
            skill = round(sum(d.get(k) or 0 for k in sdims) / len(sdims))
            adj = round((sc["overall"] or 0) * disc, 1)
            out.append({"name": pname, "team": team, "league": name, "role": role,
                        "age": pr["age"], "height": pr["height"], "foot": pr["foot"],
                        "value_eur": pr["value_eur"], "contract_until": pr.get("contract_until"),
                        "goals": pr["goals"], "assists": pr["assists"],
                        "fouled_p90": pr["fouled_p90"], "phys": phys, "skill": skill,
                        "raw": sc["overall"], "adj": adj})
    afford = [c for c in out if c.get("value_eur") and c["value_eur"] <= value_cap]
    afford.sort(key=lambda x: -x["adj"])
    return afford


NEEDS = [("ST", "Striker"), ("CB", "Centre-back"), ("CM", "Central midfielder"),
         ("AM", "Attacking mid"), ("DM", "Defensive mid"), ("FB", "Left-back")]

if __name__ == "__main__":
    free = len(sys.argv) > 1 and sys.argv[1] == "free"
    # free agents: contracts expiring by end-Jan 2027 (captures Jun/Dez-2026 expiries),
    # wider net (limit 22) since most regulars are filtered out, value cap relaxed (no fee)
    fb = "2027-01-31" if free else None
    cap = 8_000_000 if free else 5_000_000
    lim = 22 if free else 10
    results = {}
    for role, label in NEEDS:
        print(f"Searching {label} ({role}){' [FREE AGENTS]' if free else ''}...", flush=True)
        rows = search_role(role, value_cap=cap, limit=lim, free_before=fb)
        results[role] = {"label": label, "shortlist": rows[:10],
                         "resale": sorted([c for c in rows if c.get("age") and c["age"] <= 23],
                                          key=lambda x: -x["adj"])[:6]}
        print(f"  -> {len(rows)} candidates", flush=True)
    os.makedirs("data", exist_ok=True)
    out = "data/free_agents.json" if free else "data/external_shortlists.json"
    with open(out, "w", encoding="utf8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"Saved {out}")
