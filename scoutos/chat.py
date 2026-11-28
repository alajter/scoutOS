"""AI Sporting Director chat — Claude reasoning over the deterministic data layer.

Claude plays Vasco's sporting director; an `evaluate_player` tool pulls any
player's real Sofascore data + role score so the model reasons over facts, not
vibes. Handles the scenarios the user raises (loans, comebacks, fan-players).
Uses ANTHROPIC_API_KEY (the user's Claude API access).
"""
from __future__ import annotations
import os, json, re, subprocess, shutil
from urllib.parse import quote
from scoutos.ingest import sofascore as sofa
from scoutos import scoring

MODEL = os.environ.get("SCOUTOS_MODEL", "claude-sonnet-4-6")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ROLE_FROM_POS = {"G": "GK", "D": "CB", "M": "CM", "F": "ST"}

SYSTEM = """You are the AI Sporting Director of Vasco da Gama (Brazilian Série A), June 2026.

Squad needs, by priority: (1) Striker — physical + skilled focal scorer; (2) Centre-back — high bar, ideally LEFT-FOOTED; (3) Central creator; (4) Backup defensive-mid for the injury-prone Thiago Mendes; (5) Left-back upgrade (Paulinho already signed as the floor).

Your philosophy:
- Vasco must get PHYSICALLY stronger AND technically better to survive a tough league. The model is Rayan (physically dominant + skilled) and Vegetti (undervalued scorer from a smaller league who translates up).
- Budget is tight: strongly favour free agents, loans, and undervalued players over expensive buys.
- DISCOUNT smaller leagues — stats inflate there. Cautionary tale: Spinelli was a top scorer at Independiente del Valle (Ecuador) but is weak at Vasco. Always temper a smaller-league line.
- There is NO public salary data — flag wage as an unknown/risk; you only have transfer value as a proxy.
- A player who isn't getting minutes at his current club is a realistic LOAN target. Fan affinity (a player who supports Vasco) genuinely helps persuade a move/loan — weight it as a real plus.

When the user names a player, ALWAYS call evaluate_player first to get real data before judging. Then give a sporting-director verdict: fit to which need, the physical+skill read, the realistic deal (buy/loan/free), wage risk, and a clear recommendation. Be concise, direct, and honest — say when data is missing or a player doesn't fit. Talk like a real director, not a chatbot."""

TOOLS = [{
    "name": "evaluate_player",
    "description": "Fetch a player's real recent stats, physical/skill score, age, value, contract and current minutes from Sofascore. Call this before assessing any named player.",
    "input_schema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Player full name, e.g. 'Richarlison', 'Douglas Luiz'"},
            "role": {"type": "string", "enum": ["GK", "CB", "FB", "DM", "CM", "AM", "W", "ST"],
                     "description": "Role to score against (the Vasco need being discussed). Optional."},
        },
        "required": ["name"],
    },
}]


def evaluate_player(name: str, role: str | None = None) -> dict:
    js = sofa._get(f"search/all?q={quote(name)}")
    if not js:
        return {"error": "data source temporarily unavailable (Sofascore rate-limited); try again shortly"}
    cands = [x["entity"] for x in js.get("results", []) if x.get("type") == "player"]
    if not cands:
        return {"error": f"player '{name}' not found"}
    pl = cands[0]; pid = pl["id"]
    det = sofa._get(f"player/{pid}") or {}
    det = det.get("player", det)
    seasons = sofa._get(f"player/{pid}/statistics/seasons") or {}
    best = None
    for b in seasons.get("uniqueTournamentSeasons", []):
        nm = b["uniqueTournament"]["name"]; utid = b["uniqueTournament"]["id"]
        for se in b["seasons"][:1]:
            st = (sofa._get(f"player/{pid}/unique-tournament/{utid}/season/{se['id']}/statistics/overall") or {}).get("statistics", {})
            m = st.get("minutesPlayed", 0) or 0
            if best is None or m > best[0]:
                best = (m, nm, se.get("year"), st)
    if not best or best[0] < 200:
        return {"name": pl.get("name"), "current_team": pl.get("team", {}).get("name"),
                "note": "very few recent minutes — likely injured, retired, or benched (possible loan/free target)",
                "minutes": best[0] if best else 0}
    m, lg, yr, s = best
    n90 = m / 90 or 1
    p = lambda k: round((s.get(k, 0) or 0) / n90, 2)
    role = role or ROLE_FROM_POS.get(pl.get("position"), "CM")
    prof = {"minutes": m, "goals": s.get("goals", 0), "assists": s.get("assists", 0),
            "xg": s.get("expectedGoals", 0), "xa": s.get("expectedAssists", 0),
            "aerial_win_pct": s.get("aerialDuelsWonPercentage", 0), "duel_win_pct": s.get("totalDuelsWonPercentage", 0),
            "duels_won_p90": p("totalDuelsWon"), "tackles_int_p90": (s.get("tackles", 0) + s.get("interceptions", 0)) / n90,
            "clearances_p90": p("clearances"), "blocks_p90": 0, "dribbled_past_p90": p("dribbledPast"),
            "pass_acc_pct": s.get("accuratePassesPercentage", 0), "long_ball_acc_pct": s.get("accurateLongBallsPercentage", 0),
            "bad_passes_p90": p("inaccuratePasses"), "possession_lost_p90": p("possessionLost"),
            "error_to_goal": s.get("errorLeadToGoal", 0), "error_to_shot": 0, "own_goals": 0,
            "penalty_conceded": 0, "goals_conceded_p90": 0, "shots_p90": p("totalShots"),
            "key_passes_p90": p("keyPasses"), "succ_dribbles_p90": p("successfulDribbles")}
    sc = scoring.score_player(prof, role, team_max_min=2600)
    d = sc["dims"]
    cu = det.get("contractUntilTimestamp")
    from datetime import datetime, timezone
    return {
        "name": pl.get("name"), "sofa_id": pid, "current_team": pl.get("team", {}).get("name"),
        "position": pl.get("position"), "scored_as": role,
        "age": round((datetime(2026, 6, 4, tzinfo=timezone.utc) - datetime.fromtimestamp(det["dateOfBirthTimestamp"], tz=timezone.utc)).days / 365.25, 1) if det.get("dateOfBirthTimestamp") else None,
        "height": det.get("height"), "foot": det.get("preferredFoot"),
        "market_value_eur": det.get("proposedMarketValue"),
        "contract_until": datetime.fromtimestamp(cu, tz=timezone.utc).date().isoformat() if cu else None,
        "league_played": lg, "season": yr, "minutes": m, "matches_est": round(m / 90, 1),
        "rating": round(s.get("rating", 0) or 0, 2),
        "role_score": sc["overall"], "dims": d,
        "physical": round(((d.get("aerial") or 0) + (d.get("duels") or 0)) / 2),
        "skill": round(((d.get("output") or 0) + (d.get("creation") or 0) + (d.get("passing") or 0)) / 3),
        "goals": s.get("goals", 0), "assists": s.get("assists", 0),
        "duel_win_pct": round(s.get("totalDuelsWonPercentage", 0)), "aerial_win_pct": round(s.get("aerialDuelsWonPercentage", 0)),
    }


def _claude_cli(prompt: str, system: str, timeout: int = 150) -> str:
    """Run the local `claude` CLI headless — uses the user's Claude subscription
    (no API key). Pure text generation (no tools)."""
    r = subprocess.run(
        ["claude", "-p", prompt, "--append-system-prompt", system,
         "--allowedTools", "", "--output-format", "text"],
        cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "claude CLI failed").strip()[:300])
    return r.stdout.strip()


ROLE_HINT = {1: "ST", 2: "CB", 3: "AM", 4: "DM", 5: "FB"}


def chat(messages: list[dict], role: str | None = None) -> dict:
    """Two-pass: (A) extract player names -> fetch real data; (B) director verdict.
    Returns {reply, players:[evaluated]} so the UI can add the players to the board.
    Runs on the Claude subscription via the CLI."""
    convo = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in messages[-8:])
    # Pass A — which players?
    try:
        raw = _claude_cli(
            "List the football players the user wants scouted/evaluated as a JSON array of "
            "full names. Empty array if none.\n\n" + convo,
            "You output ONLY a JSON array of player names, nothing else.", timeout=60)
        mm = re.search(r"\[.*\]", raw, re.S)
        names = json.loads(mm.group(0)) if mm else []
    except Exception:
        names = []
    evaluated = [evaluate_player(n, role) for n in names[:4] if isinstance(n, str) and n.strip()]
    players = [p for p in evaluated if p and not p.get("error")]
    ctx = json.dumps(evaluated, ensure_ascii=False, indent=2) if evaluated else "(no specific player data fetched)"
    reply = _claude_cli(
        convo + "\n\n--- Scouting data (our DB) ---\n" + ctx +
        "\n\nRespond now as Vasco's sporting director.", SYSTEM, timeout=150)
    return {"reply": reply, "players": players}
