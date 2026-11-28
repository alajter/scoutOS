"""ScoutOS webapp backend (FastAPI).

Serves the pre-generated JSONs per position (squad / U20 / external / free agents),
proxies player heatmaps from Sofascore (cached as PNG), and can trigger a data
refresh. Run:  python -m scoutos.app   ->  http://localhost:8008
"""
from __future__ import annotations
import os, sys, json, subprocess
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DATA, DATA, HEAT = f"{ROOT}/data/app", f"{ROOT}/data", f"{ROOT}/data/heatmaps"
os.makedirs(HEAT, exist_ok=True)

ROLE_COARSE = {"GK": "G", "CB": "D", "FB": "D", "DM": "M", "CM": "M", "AM": "M", "W": "M", "ST": "F"}
SEASON = {"squad": (325, 87678), "u20": (9233, 89720)}

app = FastAPI(title="ScoutOS")


def load(path, default):
    try:
        return json.load(open(path, encoding="utf8"))
    except Exception:
        return default


@app.get("/api/overview")
def overview():
    needs = load(f"{APP_DATA}/needs.json", {"needs": []})
    sq = load(f"{APP_DATA}/squad.json", {})
    return {"needs": needs.get("needs", []), "generated": sq.get("generated"),
            "club": sq.get("club", "Vasco da Gama"), "role_labels": sq.get("role_labels", {})}


@app.get("/api/squad")
def full_squad():
    sq = load(f"{APP_DATA}/squad.json", {})
    order = ["GK", "CB", "FB", "DM", "CM", "AM", "W", "ST"]
    squad = sq.get("squad", {})
    return {"role_labels": sq.get("role_labels", {}), "generated": sq.get("generated"),
            "built_at": sq.get("built_at"),
            "order": [r for r in order if squad.get(r)], "squad": squad}


@app.get("/api/analysis")
def analysis():
    sq = load(f"{APP_DATA}/squad.json", {})
    squad = sq.get("squad", {})
    labels = sq.get("role_labels", {})
    needs = load(f"{APP_DATA}/needs.json", {"needs": []}).get("needs", [])
    order = ["GK", "CB", "FB", "DM", "CM", "AM", "W", "ST"]
    summary = []
    for r in order:
        ps = squad.get(r, [])
        if not ps:
            continue
        scores = [p["overall"] for p in ps if p.get("overall") is not None]
        summary.append({
            "role": r, "label": labels.get(r, r), "depth": len(ps),
            "best": max(scores) if scores else None,
            "avg": round(sum(scores) / len(scores), 1) if scores else None,
            "top": ps[0]["name"] if ps else None,
            "injured": [p["name"] for p in ps if any("injur" in f.lower() for f in p.get("flags", []))],
        })
    allscores = [p["overall"] for v in squad.values() for p in v if p.get("overall") is not None]
    health = round(sum(allscores) / len(allscores), 1) if allscores else None
    return {"health": health, "summary": summary, "needs": needs, "generated": sq.get("generated")}


# slot = (label, position-group, pitch x%, y%). Groups pool eligible roles (the XI fix).
FORMATIONS = {
    "4-3-3": [("GK", "GK", 50, 90), ("RB", "FB", 84, 70), ("CB", "CB", 62, 76), ("CB", "CB", 38, 76),
              ("LB", "FB", 16, 70), ("CM", "MC", 50, 54), ("CM", "MC", 72, 44), ("CM", "MC", 28, 44),
              ("RW", "W", 82, 22), ("ST", "ST", 50, 13), ("LW", "W", 18, 22)],
    "4-4-2": [("GK", "GK", 50, 90), ("RB", "FB", 84, 70), ("CB", "CB", 62, 76), ("CB", "CB", 38, 76),
              ("LB", "FB", 16, 70), ("RM", "MC", 82, 48), ("CM", "MC", 60, 50), ("CM", "MC", 40, 50),
              ("LM", "MC", 18, 48), ("ST", "ST", 62, 16), ("ST", "ST", 38, 16)],
    "3-5-2": [("GK", "GK", 50, 90), ("CB", "CB", 70, 78), ("CB", "CB", 50, 80), ("CB", "CB", 30, 78),
              ("RWB", "FB", 88, 56), ("CM", "MC", 66, 48), ("CM", "MC", 50, 54), ("CM", "MC", 34, 48),
              ("LWB", "FB", 12, 56), ("ST", "ST", 62, 16), ("ST", "ST", 38, 16)],
}
GROUP_ROLES = {"GK": ["GK"], "CB": ["CB"], "FB": ["FB"], "MC": ["DM", "CM", "AM"], "W": ["W"], "ST": ["ST", "W"]}


@app.get("/api/proposal")
def proposal():
    squad = load(f"{APP_DATA}/squad.json", {}).get("squad", {})
    ext = load(f"{DATA}/external_shortlists.json", {})
    free = load(f"{DATA}/free_agents.json", {})
    u20 = load(f"{APP_DATA}/u20.json", {"prospects": []}).get("prospects", [])
    needs = [n["role"] for n in load(f"{APP_DATA}/needs.json", {"needs": []}).get("needs", [])]

    players = [{"name": p["name"], "role": role, "score": p.get("overall"),
                "sofa_id": p.get("sofa_id"), "src": "squad"}
               for role, ps in squad.items() for p in ps]

    options = {}
    for role in needs:
        opts = []
        for c in free.get(role, {}).get("shortlist", []):
            if c.get("adj") is not None:
                opts.append({"name": c["name"], "team": c.get("team"), "score": c["adj"],
                             "value": c.get("value_eur"), "free": True, "role": role})
        for c in ext.get(role, {}).get("shortlist", []):
            if c.get("adj") is not None:
                opts.append({"name": c["name"], "team": c.get("team"), "score": c["adj"],
                             "value": c.get("value_eur"), "free": False, "role": role})
        opts.sort(key=lambda x: -x["score"])
        options[role] = opts[:6]

    def est(p):  # conservative senior-equivalent for a U20 prospect
        r = p.get("rating") or 6.5
        return max(38, min(52, round((r - 6.0) * 18 + 34)))
    U20ROLE = {"G": "GK", "D": "CB", "M": "CM", "F": "ST"}
    prospects = [{"name": p["name"], "pos": p["pos"], "role": U20ROLE.get(p["pos"], "CM"),
                  "rayan": p.get("rayan_score"), "rating": p.get("rating"), "score": est(p), "src": "u20"}
                 for p in sorted(u20, key=lambda x: -(x.get("rayan_score") or 0))[:8]]

    return {"players": players, "options": options, "u20": prospects,
            "formations": FORMATIONS, "groups": GROUP_ROLES, "need_roles": needs}


@app.get("/api/position/{role}")
def position(role: str):
    squad = load(f"{APP_DATA}/squad.json", {}).get("squad", {})
    u20 = load(f"{APP_DATA}/u20.json", {"prospects": []})
    ext = load(f"{DATA}/external_shortlists.json", {})
    free = load(f"{DATA}/free_agents.json", {})
    needs = {n["role"]: n for n in load(f"{APP_DATA}/needs.json", {"needs": []}).get("needs", [])}
    coarse = ROLE_COARSE.get(role)
    return {
        "role": role,
        "need": needs.get(role),
        "squad": squad.get(role, []),
        "u20": [p for p in u20.get("prospects", []) if p.get("pos") == coarse],
        "rayan": u20.get("rayan_template"),
        "external": ext.get(role, {"shortlist": [], "resale": []}),
        "free_agents": free.get(role, {"shortlist": []}),
    }


@app.get("/api/heatmap/{sofa_id}")
def heatmap(sofa_id: int, source: str = "squad", name: str = "player"):
    ut, se = SEASON.get(source, SEASON["squad"])
    path = f"{HEAT}/{source}_{sofa_id}.png"
    if not os.path.exists(path):
        try:
            sys.path.insert(0, ROOT)
            from scoutos.heatmap import render
            p = render(sofa_id, name, ut=ut, se=se, out=HEAT)
            if p and os.path.abspath(p) != os.path.abspath(path):
                os.replace(p, path)
        except Exception as e:
            return JSONResponse({"error": f"heatmap unavailable: {e}"}, status_code=503)
    if os.path.exists(path):
        return FileResponse(path, media_type="image/png")
    return JSONResponse({"error": "no heatmap"}, status_code=404)


@app.post("/api/chat")
async def api_chat(req: Request):
    body = await req.json()
    try:
        sys.path.insert(0, ROOT)
        from scoutos.chat import chat as run_chat
        return run_chat(body.get("messages", []), body.get("role"))
    except Exception as e:
        return JSONResponse({"reply": f"⚠️ {e}", "players": []}, status_code=200)


@app.post("/api/refresh")
def refresh():
    subprocess.Popen([sys.executable, "-m", "scoutos.build_data"], cwd=ROOT)
    return {"status": "refresh started (squad + U20). External/free-agent runs are separate."}


@app.get("/", response_class=HTMLResponse)
def index():
    return open(f"{ROOT}/scoutos/static/index.html", encoding="utf8").read()


if __name__ == "__main__":
    import uvicorn
    print("ScoutOS -> http://localhost:8008")
    uvicorn.run(app, host="0.0.0.0", port=8008, log_level="warning")
