"""Strict four-engine probability fusion for football coupon markets.

A model vote is available only when its own required source features exist.
No form-derived fallback is allowed to masquerade as a FootyStats vote.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


ENGINE_NAMES = (
    "FOOTYSTATS",
    "ENSEMBLE_FORM",
    "POISSON_ELO_DIXON_COLES",
    "FOOTBALL_STATS",
)


def _clamp(value: float, low: float = 0.01, high: float = 0.99) -> float:
    return max(low, min(high, float(value)))


def _mean(values, default=None):
    vals = [float(v) for v in values if v is not None]
    return sum(vals) / len(vals) if vals else default


def _poisson_probs(lam: float, max_goals: int = 10) -> list[float]:
    lam = max(0.01, float(lam))
    probs = [math.exp(-lam)]
    for k in range(1, max_goals + 1):
        probs.append(probs[-1] * lam / k)
    tail = max(0.0, 1.0 - sum(probs))
    probs[-1] += tail
    return probs


def _score_probabilities(home_lambda: float, away_lambda: float) -> dict[str, float]:
    hp, ap = _poisson_probs(home_lambda), _poisson_probs(away_lambda)
    home = draw = away = btts = over25 = 0.0
    for h, ph in enumerate(hp):
        for a, pa in enumerate(ap):
            p = ph * pa
            if h > a:
                home += p
            elif h == a:
                draw += p
            else:
                away += p
            if h > 0 and a > 0:
                btts += p
            if h + a >= 3:
                over25 += p
    return {
        "home_win": _clamp(home), "draw": _clamp(draw),
        "away_win": _clamp(away), "btts_yes": _clamp(btts),
        "btts_no": _clamp(1.0 - btts), "over_2_5": _clamp(over25),
        "under_2_5": _clamp(1.0 - over25),
    }


def _poisson_over(lam: float, line: float) -> float:
    threshold = math.floor(float(line)) + 1
    probs = _poisson_probs(lam, max(10, threshold + 8))
    return _clamp(sum(probs[threshold:]))


def _corner_line(market: str) -> float:
    return float(market.split("_")[1]) / 10.0


@dataclass(frozen=True)
class EngineVote:
    name: str
    probability: float
    weight: float
    available: bool
    reason: str


def _missing(name: str, reason: str) -> EngineVote:
    return EngineVote(name, 0.5, 0.0, False, reason)


def _footystats_probability(market, fs):
    fs = fs or {}
    rates = {
        "btts_yes": "btts_rate", "over_0_5": "over_05_rate",
        "over_1_5": "over_15_rate", "over_2_5": "over_25_rate",
        "over_3_5": "over_35_rate",
    }
    if market in rates and fs.get(rates[market]) is not None:
        return EngineVote("FOOTYSTATS", _clamp(fs[rates[market]]), 0.30, True,
                          "FootyStats match-filter rate")
    if market == "btts_no" and fs.get("btts_rate") is not None:
        return EngineVote("FOOTYSTATS", _clamp(1.0 - float(fs["btts_rate"])), 0.30, True,
                          "FootyStats BTTS complement")
    if market.startswith("under_"):
        over_key = "over_" + market.removeprefix("under_")
        over_field = rates.get(over_key)
        if over_field and fs.get(over_field) is not None:
            return EngineVote("FOOTYSTATS", _clamp(1.0 - float(fs[over_field])), 0.30, True,
                              "FootyStats goal-line complement")
    if market in ("home_win", "draw", "away_win", "btts_yes", "btts_no", "over_2_5", "under_2_5"):
        hxg, axg = fs.get("home_xg"), fs.get("away_xg")
        if hxg is not None and axg is not None:
            probs = _score_probabilities(float(hxg), float(axg))
            return EngineVote("FOOTYSTATS", probs[market], 0.30, True,
                              "FootyStats home/away xG Poisson matrix")
    if market.endswith("_corners") and fs.get("corners_avg") is not None:
        return EngineVote("FOOTYSTATS", _poisson_over(float(fs["corners_avg"]), _corner_line(market)),
                          0.25, True, "FootyStats average-corners Poisson")
    return _missing("FOOTYSTATS", "No matching FootyStats row/feature for this market")


def _ensemble_probability(market, hf, af):
    hf, af = hf or {}, af or {}
    if not hf.get("matches") or not af.get("matches"):
        return _missing("ENSEMBLE_FORM", "Both teams need recent form samples")
    if market in ("home_win", "draw", "away_win"):
        h = float(hf.get("points_per_game", 1.0))
        a = float(af.get("points_per_game", 1.0))
        h_score = math.exp(max(-2.0, min(2.0, (h - 1.0) * 0.8 + 0.18)))
        d_score = math.exp(max(-2.0, min(2.0, 0.35 - abs(h - a) * 0.35)))
        a_score = math.exp(max(-2.0, min(2.0, (a - 1.0) * 0.8 - 0.18)))
        total = h_score + d_score + a_score
        p = {"home_win": h_score, "draw": d_score, "away_win": a_score}[market] / total
    elif market in ("btts_yes", "btts_no"):
        p_yes = _mean([hf.get("btts_rate"), af.get("btts_rate")])
        if p_yes is None:
            return _missing("ENSEMBLE_FORM", "BTTS form feature missing")
        p = p_yes if market == "btts_yes" else 1.0 - p_yes
    elif market.startswith(("over_", "under_")) and not market.endswith("_corners"):
        line = market.removeprefix("over_").removeprefix("under_")
        over_key = "over" + line.replace("_", "") + "_rate"
        # Current rolling-form schema has a reliable O2.5 field only.
        if line == "2_5":
            vals = [hf.get("over25_rate"), af.get("over25_rate")]
            p_over = _mean(vals)
            p = p_over if market.startswith("over_") else 1.0 - p_over
        else:
            return _missing("ENSEMBLE_FORM", "This goal line is not present in the rolling-form schema")
    elif market.endswith("_corners"):
        corner_samples = int(hf.get("corner_samples", 0)) + int(af.get("corner_samples", 0))
        if corner_samples < 5:
            return _missing("ENSEMBLE_FORM", "At least five observed team corner samples are required")
        vals = [hf.get("corners_over8_5_rate"), af.get("corners_over8_5_rate")]
        p = _mean(vals)
        if p is None:
            return _missing("ENSEMBLE_FORM", "Corner form feature missing")
        if market == "under_85_corners":
            p = 1.0 - p
        elif market != "over_85_corners":
            return _missing("ENSEMBLE_FORM", "Rolling form only supports the 8.5 corner line")
    else:
        return _missing("ENSEMBLE_FORM", "Unsupported market")
    return EngineVote("ENSEMBLE_FORM", _clamp(p), 0.25, True, "venue-aware rolling form model")


def _dixon_coles_probability(market, dc):
    dc = dc or {}
    if market in dc and dc[market] is not None:
        return EngineVote("POISSON_ELO_DIXON_COLES", _clamp(dc[market]), 0.30, True,
                          "Poisson + Elo + Dixon-Coles score model")
    if market == "btts_no" and dc.get("btts_yes") is not None:
        return EngineVote("POISSON_ELO_DIXON_COLES", _clamp(1.0 - float(dc["btts_yes"])), 0.30,
                          True, "Dixon-Coles BTTS complement")
    if market == "under_2_5" and dc.get("over_2_5") is not None:
        return EngineVote("POISSON_ELO_DIXON_COLES", _clamp(1.0 - float(dc["over_2_5"])), 0.30,
                          True, "Dixon-Coles goal-line complement")
    return _missing("POISSON_ELO_DIXON_COLES", "Dixon-Coles output unavailable for this market")


def _football_stats_probability(market, hf, af):
    hf, af = hf or {}, af or {}
    if not hf.get("matches") or not af.get("matches"):
        return _missing("FOOTBALL_STATS", "Historical football-stat samples missing")
    if market in ("home_win", "draw", "away_win", "btts_yes", "btts_no", "over_2_5", "under_2_5"):
        h_for = float(hf.get("goals_for_per_game", 1.25))
        h_against = float(hf.get("goals_against_per_game", 1.25))
        a_for = float(af.get("goals_for_per_game", 1.25))
        a_against = float(af.get("goals_against_per_game", 1.25))
        probs = _score_probabilities(max(0.25, 0.55*h_for + 0.45*a_against),
                                     max(0.25, 0.55*a_for + 0.45*h_against))
        return EngineVote("FOOTBALL_STATS", probs[market], 0.15, True,
                          "football-data historical goals-for/against score matrix")
    if market.endswith("_corners"):
        corner_samples = int(hf.get("corner_samples", 0)) + int(af.get("corner_samples", 0))
        if corner_samples < 5:
            return _missing("FOOTBALL_STATS", "At least five observed historical corner samples are required")
        vals = [hf.get("corners_over8_5_rate"), af.get("corners_over8_5_rate")]
        p = _mean(vals)
        if p is None:
            return _missing("FOOTBALL_STATS", "Historical corner samples missing")
        if market == "under_85_corners":
            p = 1.0 - p
        elif market != "over_85_corners":
            return _missing("FOOTBALL_STATS", "Historical football-data only supports 8.5 corners")
        return EngineVote("FOOTBALL_STATS", _clamp(p), 0.15, True,
                          "football-data historical corner frequencies")
    return _missing("FOOTBALL_STATS", "Market not supported by football-data features")


def fuse_market(market, *, footystats, home_form, away_form, dixon_coles,
                web_probability=None, web_confidence=0):
    # Web intelligence is deliberately not counted as a fifth model vote.
    votes = [
        _footystats_probability(market, footystats),
        _ensemble_probability(market, home_form, away_form),
        _dixon_coles_probability(market, dixon_coles),
        _football_stats_probability(market, home_form, away_form),
    ]
    active = [v for v in votes if v.available and v.weight > 0]
    total = sum(v.weight for v in active)
    probability = sum(v.probability * v.weight for v in active) / total if total else 0.5
    dispersion = (sum((v.probability - probability) ** 2 for v in active) / len(active)) ** 0.5 if active else 1.0
    agreement = sum(abs(v.probability - probability) <= 0.08 for v in active)
    samples = min(int((home_form or {}).get("matches", 0)),
                  int((away_form or {}).get("matches", 0)), 8)
    quality = _clamp(0.35 + 0.10 * len(active) + 0.04 * samples - min(0.25, dispersion), 0.0, 1.0)
    return {
        "market": market,
        "probability": round(_clamp(probability), 6),
        "probability_pct": round(_clamp(probability) * 100, 2),
        "engine_count": len(active),
        "required_engine_count": 4,
        "all_engines_available": len(active) == 4,
        "engine_names": [v.name for v in active],
        "agreement": agreement,
        "dispersion": round(dispersion, 5),
        "data_quality": round(quality, 4),
        "votes": [
            {"engine": v.name, "available": v.available,
             "probability_pct": round(v.probability * 100, 2) if v.available else None,
             "weight": v.weight, "reason": v.reason}
            for v in votes
        ],
    }
