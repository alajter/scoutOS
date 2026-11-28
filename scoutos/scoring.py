"""Position-aware player scoring — CALIBRATION KNOBS LIVE HERE.

Two transparent dials:
  ANCHORS  — (low, high) maps a raw metric to 0..100. Put the GOOD end as `high`,
             so "lower is better" metrics (errors, beaten, bad passes) just flip
             the pair. These encode football judgement — tune them.
  WEIGHTS  — per position group, how much each DIMENSION counts toward the overall.
             André's rule baked in: aerial/height heavy for DEF, ~0 for FWD.

Overall score is 0..100, position-relative. Every dimension is shown so a score
is never a black box — you see WHY.
"""
from __future__ import annotations

# ---- DIAL 1: metric anchors (low -> 0, high -> 100). Good end = high. ----
ANCHORS = {
    "aerial_win_pct":       (30, 72),
    "duel_win_pct":         (38, 64),
    "duels_won_p90":        (2.0, 9.0),
    "tackles_int_p90":      (1.0, 6.0),
    "clearances_p90":       (0.5, 5.0),
    "blocks_p90":           (0.1, 1.2),
    "dribbled_past_p90":    (1.3, 0.2),   # fewer = better -> flipped
    "pass_acc_pct":         (72, 92),
    "long_ball_acc_pct":    (40, 75),
    "bad_passes_p90":       (9.0, 2.5),   # fewer = better
    "possession_lost_p90":  (16, 4.5),    # fewer = better
    "error_index":          (2.0, 0.0),   # error cost /1000min, fewer = better (harsher)
    "goals_conceded_p90":   (2.0, 1.0),   # fewer = better
    "ga_p90":               (0.0, 0.8),
    "xgxa_p90":             (0.0, 0.7),
    "shots_p90":            (0.3, 3.0),
    "key_passes_p90":       (0.3, 2.5),
    "succ_dribbles_p90":    (0.3, 3.0),
    "availability":         (0.4, 1.0),   # minutes / (team max minutes)
    # goalkeeping
    "save_pct":             (58, 80),
    "clean_sheet_rate":     (0.10, 0.45),  # clean sheets per appearance
    "gk_pass_acc":          (45, 80),
}

# ---- DIAL 2: per-ROLE weight profiles over DIMENSIONS (each ~sums to 1.0) ----
# André's rules baked in: defend-first for CB (duels/aerials DO count as defending);
# aerial ~0 for forwards/wingers; FBs balance defending with overlap/output.
WEIGHTS = {
    "CB":  {"aerial": .14, "duels": .12, "anti_dribble": .15, "def_volume": .16,
            "ball_security": .05, "passing": .07, "error_avoid": .17,
            "output": .02, "availability": .12},
    "FB":  {"aerial": .05, "duels": .10, "anti_dribble": .14, "def_volume": .12,
            "ball_security": .08, "passing": .07, "error_avoid": .11,
            "output": .09, "creation": .12, "availability": .12},
    "DM":  {"duels": .13, "def_volume": .16, "anti_dribble": .08, "aerial": .07,
            "ball_security": .12, "passing": .14, "error_avoid": .11,
            "creation": .05, "output": .04, "availability": .10},
    "CM":  {"duels": .09, "def_volume": .10, "ball_security": .12, "passing": .14,
            "creation": .15, "output": .10, "error_avoid": .08, "anti_dribble": .05,
            "aerial": .04, "availability": .13},
    "AM":  {"creation": .24, "output": .20, "passing": .12, "ball_security": .10,
            "duels": .05, "def_volume": .05, "anti_dribble": .05, "error_avoid": .03,
            "availability": .16},
    "W":   {"output": .24, "creation": .22, "duels": .07, "ball_security": .08,
            "passing": .05, "def_volume": .05, "anti_dribble": .03, "error_avoid": .02,
            "availability": .24 - .04, "aerial": .00 + .04},
    "ST":  {"output": .42, "creation": .12, "aerial": .08, "duels": .08,
            "ball_security": .05, "passing": .04, "def_volume": .02, "error_avoid": .02,
            "availability": .17},
}

# GK scored on its own dimensions (shot-stopping, distribution, command, errors).
GK_WEIGHTS = {"shot_stopping": .45, "clean_sheets": .12, "distribution": .14,
              "error_avoid": .14, "availability": .15}


def _n(metric: str, raw) -> float | None:
    if raw is None:
        return None
    lo, hi = ANCHORS[metric]
    s = (raw - lo) / (hi - lo) * 100
    return max(0.0, min(100.0, s))


def _avg(*vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def dimensions(p: dict, team_max_min: int) -> dict:
    """Compute 0..100 dimension scores from a rich player profile dict."""
    mins = p.get("minutes") or 0
    n90 = (mins / 90) or 1
    ga_p90 = ((p.get("goals", 0) or 0) + (p.get("assists", 0) or 0)) / n90
    xgxa_p90 = ((p.get("xg", 0) or 0) + (p.get("xa", 0) or 0)) / n90
    err_index = ((p.get("error_to_goal", 0) * 3 + p.get("error_to_shot", 0) * 1
                  + p.get("own_goals", 0) * 3 + p.get("penalty_conceded", 0) * 2)
                 / (mins / 1000) if mins else 0)
    avail = mins / team_max_min if team_max_min else 0
    return {
        "aerial":        _n("aerial_win_pct", p.get("aerial_win_pct")),
        "duels":         _avg(_n("duel_win_pct", p.get("duel_win_pct")),
                              _n("duels_won_p90", p.get("duels_won_p90"))),
        "anti_dribble":  _n("dribbled_past_p90", p.get("dribbled_past_p90")),
        "def_volume":    _avg(_n("tackles_int_p90", p.get("tackles_int_p90")),
                              _n("clearances_p90", p.get("clearances_p90")),
                              _n("blocks_p90", p.get("blocks_p90"))),
        "ball_security": _avg(_n("possession_lost_p90", p.get("possession_lost_p90")),
                              _n("bad_passes_p90", p.get("bad_passes_p90"))),
        "passing":       _avg(_n("pass_acc_pct", p.get("pass_acc_pct")),
                              _n("long_ball_acc_pct", p.get("long_ball_acc_pct"))),
        "error_avoid":   _avg(_n("error_index", err_index),
                              _n("goals_conceded_p90", p.get("goals_conceded_p90"))),
        "output":        _avg(_n("ga_p90", ga_p90), _n("xgxa_p90", xgxa_p90),
                              _n("shots_p90", p.get("shots_p90"))),
        "creation":      _avg(_n("key_passes_p90", p.get("key_passes_p90")),
                              _n("succ_dribbles_p90", p.get("succ_dribbles_p90")),
                              _n("xgxa_p90", xgxa_p90)),
        "availability":  _n("availability", avail),
    }


def gk_dimensions(p: dict, team_max_min: int) -> dict:
    mins = p.get("minutes") or 0
    apps = p.get("appearances_n") or (mins / 90) or 1
    cs_rate = (p.get("gk_clean_sheets", 0) or 0) / apps
    err_index = ((p.get("error_to_goal", 0) * 3 + p.get("penalty_conceded", 0) * 2)
                 / (mins / 1000) if mins else 0)
    return {
        "shot_stopping": _avg(_n("save_pct", p.get("gk_save_pct")),
                              _n("goals_conceded_p90", p.get("goals_conceded_p90"))),
        "clean_sheets":  _n("clean_sheet_rate", cs_rate),
        "distribution":  _n("gk_pass_acc", p.get("pass_acc_pct")),
        "error_avoid":   _n("error_index", err_index),
        "availability":  _n("availability", mins / team_max_min if team_max_min else 0),
    }


def score_player(p: dict, group: str, team_max_min: int) -> dict:
    if group == "GK":
        dims = gk_dimensions(p, team_max_min)
        w = GK_WEIGHTS
        num = den = 0.0
        for dim, wt in w.items():
            v = dims.get(dim)
            if v is not None:
                num += v * wt; den += wt
        overall = round(num / den, 1) if den else None
        return {"overall": overall, "dims": {k: (round(v) if v is not None else None)
                                             for k, v in dims.items()}}
    dims = dimensions(p, team_max_min)
    w = WEIGHTS.get(group)
    if not w:
        return {"overall": None, "dims": dims}
    num = den = 0.0
    for dim, wt in w.items():
        v = dims.get(dim)
        if v is not None:
            num += v * wt
            den += wt
    overall = round(num / den, 1) if den else None
    return {"overall": overall, "dims": {k: (round(v, 0) if v is not None else None)
                                          for k, v in dims.items()}}


def group_of(sofa_position: str) -> str:
    return {"G": "GK", "D": "DEF", "M": "MID", "F": "FWD"}.get(sofa_position, "MID")
