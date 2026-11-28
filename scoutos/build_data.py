"""Orchestrator — runs the analyses and writes clean JSONs for the webapp.

Outputs in data/app/:
  squad.json   — Vasco squad scored by role (with sofa_id for heatmaps)
  u20.json     — Sub-20 prospects (physical "Rayan" radar)
  needs.json   — ranked need map
External/free-agent shortlists are produced by external_search.py
(data/external_shortlists.json, data/free_agents.json) and read directly.
"""
from __future__ import annotations
import os, sys, json, time, unicodedata
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scoutos.ingest import sofascore as sofa
from scoutos.ingest import transfermarkt as tm
from scoutos import scoring, net

NOW = datetime(2026, 6, 4, tzinfo=timezone.utc)
OUT = "data/app"
ROLE_LABEL = {"GK": "Goalkeepers", "CB": "Centre-Backs", "FB": "Full-Backs", "DM": "Defensive Mids",
              "CM": "Central Mids", "AM": "Attacking Mids", "W": "Wingers", "ST": "Strikers"}


def _norm(s): return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def _role_fallback(sofa_pos, height, prof):
    """Role from Sofascore coarse position when Transfermarkt is unavailable."""
    if sofa_pos == "G":
        return "GK"
    if sofa_pos == "D":
        # full-backs get forward (dribble/assist) or are short; otherwise centre-back
        if (prof.get("succ_dribbles_p90") or 0) >= 0.6 or (prof.get("assists") or 0) >= 2 or (height or 180) <= 177:
            return "FB"
        return "CB"
    if sofa_pos == "F":
        # wide forwards with lots of dribbling read as wingers
        return "W" if (prof.get("succ_dribbles_p90") or 0) >= 1.5 else "ST"
    if sofa_pos == "M":
        drib = prof.get("succ_dribbles_p90") or 0
        if drib >= 1.8 and (prof.get("tackles_int_p90") or 0) < 1.5:
            return "W"
        if (prof.get("tackles_int_p90") or 0) >= 1.8 and drib < 1.2:
            return "DM"
        if (prof.get("key_passes_p90") or 0) >= 1.0 or drib >= 1.2:
            return "AM"
        return "CM"
    return None
def _get(u):
    data = net.get(u, ttl=3 * 86400)
    return data if data is not None else net.browser_get(u)
def _detail(pid):
    return (_get(f"https://api.sofascore.com/api/v1/player/{pid}") or {}).get("player", {})


def build_squad():
    # the roster call is the gate — retry it a few times before giving up
    players = []
    for _ in range(4):
        players = sofa.team_players(sofa.TEAMS["vasco"])
        if players:
            break
        net._state["blocked_until"] = 0  # clear breaker and retry the gate
        time.sleep(3)
    if not players:
        return {}, 1   # source genuinely down — caller preserves existing data
    rows = sofa.squad_physical(sofa.TEAMS["vasco"])
    if not rows:
        return {}, 1
    # Transfermarkt is enrichment only (precise role, value, injury) — optional.
    try:
        tm_rows = {_norm(p["name"]): p for p in tm.squad(tm.CLUBS["vasco"])}
    except Exception:
        tm_rows = {}
    if not tm_rows:
        print("  (Transfermarkt unavailable — using Sofascore positions/values)", flush=True)
    team_max = max((r.get("minutes") or 0) for r in rows) or 1
    squad = {}
    for r in rows:
        t = tm_rows.get(_norm(r["name"])) or next((v for k, v in tm_rows.items()
                                                   if _norm(r["name"]) in k or k in _norm(r["name"])), {})
        role = tm.role_of(t.get("position")) or _role_fallback(r.get("position"), r.get("height_cm"), r)
        if not role:
            continue
        mins = r.get("minutes") or 0
        scored = mins >= 90                       # below this, per-90 stats are too noisy to score
        det = _detail(r["sofa_id"]); time.sleep(0.12)
        dob = det.get("dateOfBirthTimestamp"); cu = det.get("contractUntilTimestamp")
        inj = tm.injury_history(t["slug"], t["tm_id"]) if t.get("slug") else {}
        time.sleep(0.15)
        sc = scoring.score_player(r, role, team_max) if scored else {"overall": None, "dims": {}}
        flags = []
        if mins < 90: flags.append("few Série A minutes")
        elif mins < 360: flags.append("limited minutes")
        if (inj.get("games_missed") or 0) >= 25: flags.append(f"injuries ({inj['games_missed']} games)")
        if (r.get("error_to_goal") or 0) + (r.get("own_goals") or 0) > 0: flags.append("error→goal")
        squad.setdefault(role, []).append({
            "name": r["name"], "sofa_id": r["sofa_id"], "role": role,
            "tm_position": t.get("position"),
            "age": round((NOW - datetime.fromtimestamp(dob, tz=timezone.utc)).days / 365.25, 1) if dob else None,
            "height": r.get("height_cm"), "foot": det.get("preferredFoot"),
            "value_eur": t.get("market_value_eur") or r.get("market_value"), "minutes": r.get("minutes"),
            "contract_until": datetime.fromtimestamp(cu, tz=timezone.utc).date().isoformat() if cu else None,
            "overall": sc["overall"], "dims": sc["dims"], "flags": flags,
            "goals": r.get("goals"), "assists": r.get("assists"),
            "season_id": r.get("season_id"),
        })
    for role in squad:
        squad[role].sort(key=lambda x: -(x["overall"] if x["overall"] is not None else -1))
    return squad, team_max


def build_u20():
    UT, SE = 9233, 89720  # U20 Campeonato Brasileiro 2026
    RAY = dict(duel=57, aer=53, dw90=6.8, fld=2.1, ht=185)
    def nrm(x, lo, hi): return max(0, min(100, (x - lo) / (hi - lo) * 100))
    roster = _get(f"https://api.sofascore.com/api/v1/team/{sofa.TEAMS['vasco_u20']}/players")["players"]
    out = []
    for p in roster:
        pl = p["player"]; pid = pl["id"]
        st = (_get(f"https://api.sofascore.com/api/v1/player/{pid}/unique-tournament/{UT}/season/{SE}/statistics/overall") or {}).get("statistics", {})
        time.sleep(0.1)
        m = st.get("minutesPlayed", 0) or 0
        if m < 250:
            continue
        n90 = m / 90
        ht = pl.get("height")
        duel = st.get("totalDuelsWonPercentage", 0); aer = st.get("aerialDuelsWonPercentage", 0)
        dw90 = st.get("totalDuelsWon", 0) / n90; fld = st.get("wasFouled", 0) / n90
        rayan = round((nrm(aer, 30, 58) + nrm(duel, 38, 60) + nrm(dw90, 2, 7.5)
                       + nrm(fld, 0.4, 2.5) + nrm(ht or 175, 170, 188)) / 5)
        out.append({"name": pl["name"], "sofa_id": pid, "pos": pl.get("position"), "height": ht,
                    "minutes": m, "rating": round(st.get("rating", 0) or 0, 2),
                    "duel": round(duel), "aerial": round(aer), "duels_won_p90": round(dw90, 1),
                    "fouled_p90": round(fld, 1), "rayan_score": rayan,
                    "goals": st.get("goals", 0), "assists": st.get("assists", 0)})
    out.sort(key=lambda x: -x["rayan_score"])
    return {"prospects": out, "rayan_template": RAY}


def build_needs(squad):
    # André-confirmed ranking + verdicts
    NEEDS = [
        ("ST", 1, "No physical + skilled focal striker", "Buy external (Vegetti model)"),
        ("CB", 2, "Weak trio; missing a left-footer", "Buy external — high bar"),
        ("CM", 3, "Midfield is volante-heavy; no quality box-to-box CM", "Buy external — real upgrade only"),
        ("AM", 4, "Severe lack of central creation", "Zuccarello (academy) + external"),
        ("DM", 5, "No reliable backup for Thiago Mendes", "Find a backup"),
        ("FB", 6, "Covered on the basics (Paulinho)", "Can wait / upgrade"),
    ]
    out = []
    for role, pri, gap, verdict in NEEDS:
        players = squad.get(role, [])
        out.append({"role": role, "label": ROLE_LABEL[role], "priority": pri, "gap": gap,
                    "verdict": verdict, "depth": len(players),
                    "best": players[0]["overall"] if players else None})
    return out


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    print(f"Cache: {net.cache_stats()}", flush=True)
    print("Building squad...", flush=True)
    squad, _ = build_squad()
    if squad:
        json.dump({"generated": NOW.date().isoformat(), "built_at": time.time(), "club": "Vasco da Gama",
                   "role_labels": ROLE_LABEL, "squad": squad},
                  open(f"{OUT}/squad.json", "w", encoding="utf8"), ensure_ascii=False, indent=2)
        json.dump({"needs": build_needs(squad)}, open(f"{OUT}/needs.json", "w", encoding="utf8"),
                  ensure_ascii=False, indent=2)
        print(f"  squad OK ({sum(len(v) for v in squad.values())} players)", flush=True)
    else:
        print("  squad SKIPPED (source blocked) — kept existing data", flush=True)
    print("Building U20...", flush=True)
    u20 = build_u20()
    if u20.get("prospects"):
        json.dump(u20, open(f"{OUT}/u20.json", "w", encoding="utf8"), ensure_ascii=False, indent=2)
        print(f"  U20 OK ({len(u20['prospects'])} prospects)", flush=True)
    else:
        print("  U20 SKIPPED (source blocked) — kept existing data", flush=True)

    # Pre-generate heatmaps (best-effort; cached PNGs so the app never fetches live)
    print("Pre-generating heatmaps (best-effort)...", flush=True)
    gen = 0
    try:
        from scoutos.heatmap import render
        jobs = [(p["sofa_id"], p["name"], 325, p.get("season_id") or 87678, "squad") for v in squad.values() for p in v]
        jobs += [(p["sofa_id"], p["name"], 9233, 89720, "u20") for p in u20.get("prospects", [])]
        for pid, name, ut, se, src in jobs:
            path = f"data/heatmaps/{src}_{pid}.png"
            if os.path.exists(path):
                continue
            r = render(pid, name, ut=ut, se=se, out="data/heatmaps")
            if r and os.path.abspath(r) != os.path.abspath(path):
                os.replace(r, path)
                gen += 1
            time.sleep(0.25)
    except Exception as e:
        print(f"  heatmap pre-gen partial: {e}", flush=True)
    print(f"  heatmaps generated: {gen}")
    print("Done.")
