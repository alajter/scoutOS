"""Build a club's full analyzed squad: Sofascore stats/physical + TM value/injury.

Usage: python -m scoutos.build_squad
Produces data/<club>_squad.csv and prints the table.
"""
from __future__ import annotations
import os
import sys
import time
import unicodedata
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scoutos.ingest import sofascore as sofa
from scoutos.ingest import transfermarkt as tm


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()


def build(club="vasco") -> pd.DataFrame:
    sofa_team = sofa.TEAMS[club]
    tm_club = tm.CLUBS[club]

    print(f"[1/3] Sofascore squad + physical profiles (team {sofa_team})...")
    sofa_rows = sofa.squad_physical(sofa_team)
    print(f"      {len(sofa_rows)} players, {sum(1 for r in sofa_rows if r.get('minutes'))} with Série A stats")

    print(f"[2/3] Transfermarkt value + bio (club {tm_club})...")
    tm_rows = {(_norm(p["name"])): p for p in tm.squad(tm_club)}
    print(f"      {len(tm_rows)} TM players")

    print("[3/3] Injury history per player (TM)...")
    merged = []
    for s in sofa_rows:
        key = _norm(s["name"])
        t = tm_rows.get(key) or next((v for k, v in tm_rows.items() if key in k or k in key), {})
        inj = {}
        if t.get("slug"):
            inj = tm.injury_history(t["slug"], t["tm_id"])
            time.sleep(0.3)
        merged.append({
            "name": s["name"],
            "position": s.get("position"),
            "height_cm": s.get("height_cm"),
            "market_value_eur": t.get("market_value_eur") or s.get("market_value"),
            "minutes": s.get("minutes"),
            "rating": s.get("rating"),
            "duel_win_pct": s.get("duel_win_pct"),
            "aerial_win_pct": s.get("aerial_win_pct"),
            "duels_won_p90": s.get("duels_won_p90"),
            "tackles_int_p90": s.get("tackles_int_p90"),
            "goals": s.get("goals"),
            "assists": s.get("assists"),
            "injury_days_out": inj.get("days_out"),
            "games_missed": inj.get("games_missed"),
        })
    df = pd.DataFrame(merged)
    os.makedirs("data", exist_ok=True)
    out = f"data/{club}_squad.csv"
    df.to_csv(out, index=False)
    print(f"\nSaved {out}")
    return df


if __name__ == "__main__":
    club = sys.argv[1] if len(sys.argv) > 1 else "vasco"
    df = build(club)
    pd.set_option("display.width", 220, "display.max_columns", 30, "display.max_rows", 60)
    cols = ["name", "position", "height_cm", "market_value_eur", "minutes", "rating",
            "duel_win_pct", "aerial_win_pct", "duels_won_p90", "tackles_int_p90",
            "goals", "assists", "injury_days_out"]
    print("\n" + df[cols].to_string(index=False))
