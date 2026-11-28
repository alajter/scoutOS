"""Build Vasco's rich squad, score every player by ROLE, print the full report.

Usage: python -m scoutos.analyze_vasco
"""
from __future__ import annotations
import os, sys, time, unicodedata
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scoutos.ingest import sofascore as sofa
from scoutos.ingest import transfermarkt as tm
from scoutos import scoring

ROLE_LABELS = [("GK", "GOALKEEPERS"), ("CB", "CENTRE-BACKS"), ("FB", "FULL-BACKS"),
               ("DM", "DEF. MIDFIELDERS"), ("CM", "CENTRAL MIDFIELDERS"),
               ("AM", "ATT. MIDFIELDERS"), ("W", "WINGERS"), ("ST", "STRIKERS")]
KEY_DIMS = {
    "GK": ["shot_stopping", "clean_sheets", "distribution", "error_avoid", "availability"],
    "CB": ["aerial", "duels", "anti_dribble", "def_volume", "error_avoid", "passing", "availability"],
    "FB": ["anti_dribble", "def_volume", "duels", "creation", "output", "error_avoid", "availability"],
    "DM": ["def_volume", "duels", "passing", "ball_security", "error_avoid", "availability"],
    "CM": ["passing", "creation", "ball_security", "duels", "output", "availability"],
    "AM": ["creation", "output", "passing", "ball_security", "availability"],
    "W":  ["output", "creation", "duels", "anti_dribble", "availability"],
    "ST": ["output", "creation", "aerial", "duels", "availability"],
}


def _norm(s): return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()
def eur(v): return f"€{v/1e6:.1f}M" if v else "  ?  "


def main():
    print("Pulling Vasco squad (Sofascore stats + TM position/value/injury)...")
    rows = sofa.squad_physical(sofa.TEAMS["vasco"])
    tm_rows = {_norm(p["name"]): p for p in tm.squad(tm.CLUBS["vasco"])}
    for r in rows:
        t = tm_rows.get(_norm(r["name"])) or next((v for k, v in tm_rows.items()
                                                   if _norm(r["name"]) in k or k in _norm(r["name"])), {})
        r["role"] = tm.role_of(t.get("position"))
        r["tm_position"] = t.get("position")
        r["market_value_eur"] = t.get("market_value_eur") or r.get("market_value")
        if t.get("slug"):
            r.update({f"inj_{k}": v for k, v in tm.injury_history(t["slug"], t["tm_id"]).items()})
            time.sleep(0.2)

    team_max = max((r.get("minutes") or 0) for r in rows) or 1
    for r in rows:
        if r.get("role") and (r.get("minutes") or 0) >= 250:
            sc = scoring.score_player(r, r["role"], team_max)
            r["overall"], r["dims"] = sc["overall"], sc["dims"]

    print("\n" + "#" * 80 + "\n#  VASCO DA GAMA — ROLE-AWARE SQUAD REPORT  (score 0-100, role-relative)\n" + "#" * 80)
    for role, label in ROLE_LABELS:
        g = sorted([r for r in rows if r.get("role") == role and r.get("overall") is not None],
                   key=lambda x: -x["overall"])
        if not g:
            continue
        depth = len(g)
        need = "  ⟵ THIN/NEED" if depth <= 1 or g[0]["overall"] < 45 else ""
        print(f"\n=== {label}  ({depth} option{'s' if depth>1 else ''}){need} ===")
        for r in g:
            d = r["dims"]; flags = []
            if (r.get("inj_games_missed") or 0) >= 25: flags.append(f"⚠inj({r['inj_games_missed']})")
            if (r.get("error_to_goal") or 0) + (r.get("own_goals") or 0) > 0: flags.append("⚠err→goal")
            dims_str = " ".join(f"{k[:4]}{int(d[k])}" for k in KEY_DIMS[role] if d.get(k) is not None)
            print(f"  {r['overall']:>5}  {r['name']:20} {eur(r.get('market_value_eur')):7} "
                  f"{str(r.get('minutes')):>4}m  [{dims_str}] {' '.join(flags)}")


if __name__ == "__main__":
    main()
