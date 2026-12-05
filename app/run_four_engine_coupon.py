"""Four-engine FootyStats coupon runner. Analysis only; never places bets."""
from __future__ import annotations
import argparse,json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import app.auto_match_selector as selector
from app.football_data_client import fixture_odds_record
from app.footystats_parser import parse_snapshot
from app.four_engine_fusion import fuse_market
from app.coupon_engine_v5 import build_candidates,build_coupon,build_model_candidates,build_model_coupon,MARKETS
from app.open_source_intel import analyze_match as analyze_open_source_match
from app.external_prediction_sources import analyze_match as analyze_external_sources
from app.coupon_success_memory import market_stats as winning_coupon_memory_stats

LOCAL_TZ=ZoneInfo("Europe/Istanbul")

def norm(s):
    import re
    return re.sub(r"[^a-z0-9]+","",str(s).lower())

def load_footystats_snapshot(path):
    try:return parse_snapshot(path)
    except Exception:return []

def footystats_snapshot_freshness(rows, now, max_age_hours=6):
    if not rows:
        return {"status":"MISSING","collected_at_utc":None,"age_minutes":None}
    stamp=rows[0].get("snapshot_collected_at_utc")
    if not stamp:
        return {"status":"TIMESTAMP_MISSING","collected_at_utc":None,"age_minutes":None}
    try:
        collected=datetime.fromisoformat(str(stamp).replace("Z","+00:00"))
        if collected.tzinfo is None:
            collected=collected.replace(tzinfo=timezone.utc)
        age_seconds=(now.astimezone(timezone.utc)-collected.astimezone(timezone.utc)).total_seconds()
    except (TypeError,ValueError):
        return {"status":"INVALID_TIMESTAMP","collected_at_utc":str(stamp),"age_minutes":None}
    if age_seconds < -300 or age_seconds > max_age_hours*3600:
        return {"status":"STALE","collected_at_utc":str(stamp),"age_minutes":round(age_seconds/60,1)}
    return {"status":"FRESH","collected_at_utc":str(stamp),"age_minutes":round(max(0,age_seconds)/60,1)}

def find_fs_row(rows,home,away):
    h,a=norm(home),norm(away)
    for row in rows:
        rh,ra=norm(row.get("home","")),norm(row.get("away",""))
        if (h in rh or rh in h) and (a in ra or ra in a):return row
    return {}

def merge_odds(base,fs):
    odds=dict(base or {})
    for key,val in (fs.get("odds") or {}).items():
        if val is not None and float(val)>1: odds[key]=float(val)
    return odds

def run(snapshot_path="data/footystats_snapshot.json"):
    now=datetime.now(LOCAL_TZ); fixtures=selector.discover_fixtures(now)
    fs_rows_raw=load_footystats_snapshot(snapshot_path)
    fs_freshness=footystats_snapshot_freshness(fs_rows_raw,now)
    fs_rows=fs_rows_raw if fs_freshness["status"]=="FRESH" else []
    matches=selector._OPEN_MATCHES
    enriched=[]
    from app.dixon_coles_model import predict as dixon_coles_predict
    for fixture in fixtures:
        day=fixture["fixture_date"][:10]
        hf=selector._recent_form(fixture["home"],day); af=selector._recent_form(fixture["away"],day)
        if min(hf.get("matches",0),af.get("matches",0))<5: continue
        fs=find_fs_row(fs_rows,fixture["home"],fixture["away"])
        odds_record=fixture_odds_record(fixture["home"],fixture["away"],day)
        # Only the timestamped public Nesine bulletin is eligible for value math.
        # football-data CSV prices remain visible in the audit but are historical/reference data.
        odds=dict(odds_record.get("odds") or {}) if odds_record.get("source") == "Nesine public bulletin" else {}
        dc=dixon_coles_predict(matches,fixture["home"],fixture["away"],day)
        # IMPORTANT: odds are optional. The model must still analyze a fixture
        # when no bookmaker/FootyStats price is available.
        fusion={m:fuse_market(m,footystats=fs,home_form=hf,away_form=af,dixon_coles=dc)
                for m in MARKETS}
        enriched.append({**fixture,"odds":odds,"odds_record":odds_record,
                         "footystats":fs,"footystats_matched":bool(fs),"home_form":hf,
                         "away_form":af,"dixon_coles":dc,"fusion":fusion})

    for item in enriched:
        try:
            item["external_prediction_sources"] = analyze_external_sources(item["home"],item["away"])
        except Exception as exc:
            item["external_prediction_sources"]={"status":"ERROR","sources":[],"consensus":[],
                "error":f"{type(exc).__name__}: {exc}"}

    candidates=build_candidates(enriched)
    coupon=build_coupon(candidates)
    model_candidates=build_model_candidates(enriched)
    model_coupon=build_model_coupon(model_candidates)

    for item in enriched:
        try:
            item["open_source_intel"]=analyze_open_source_match(item["home"],item["away"])
        except Exception as exc:
            item["open_source_intel"]={"status":"ERROR","error":f"{type(exc).__name__}: {exc}","opportunities":[]}
    special=[]
    for item in enriched:
        for opp in item.get("open_source_intel",{}).get("opportunities",[]):
            special.append({"home":item["home"],"away":item["away"],
                "fixture_date":item["fixture_date"],**opp})
    special.sort(key=lambda x:x.get("model_probability",0),reverse=True)

    fs_path=Path(snapshot_path)
    full_engine_markets=sum(
        1 for item in enriched
        if any(v.get("all_engines_available") for v in item.get("fusion",{}).values())
    )
    report={"generated_at":now.isoformat(),"engine":"FOUR_ENGINE_COUPON_V4_STRICT",
            "run_status":"OK" if any(x.get("footystats_matched") for x in enriched) and full_engine_markets else "DEGRADED_DATA_SOURCE",
            "decision_status":"VALUE_CANDIDATES" if coupon.get("legs") else "NO_BET",
            "snapshot":snapshot_path,"fixtures_scanned":len(fixtures),
            "fixtures_enriched":len(enriched),
            "matches_with_odds":sum(1 for x in enriched if x.get("odds")),
            "footystats_source":{"status":"AVAILABLE" if any(x.get("footystats_matched") for x in enriched) else (("ROWS_WITHOUT_FIXTURE_MATCH" if fs_rows else fs_freshness["status"])),
                                 "snapshot_exists":fs_path.exists(),"rows":len(fs_rows_raw),
                                 "freshness":fs_freshness,
                                 "matched_fixtures":sum(1 for x in enriched if x.get("footystats_matched"))},
            "engine_audit":{"required":["FOOTYSTATS","ENSEMBLE_FORM","POISSON_ELO_DIXON_COLES","FOOTBALL_STATS"],
                            "matches_with_all_four_engines":full_engine_markets,
                            "market_votes_are_individually_recorded":True},
            "odds_audit":{"matches_with_odds":sum(1 for x in enriched if x.get("odds")),
                          "matches_with_historical_reference_odds":sum(1 for x in enriched if x.get("odds_record",{}).get("source") == "football-data.co.uk CSV"),
                          "sources":sorted({x["odds_record"].get("source") for x in enriched if x.get("odds_record",{}).get("source")}),
                          "records":[{"match":f"{x['home']} - {x['away']}",**x.get("odds_record",{})} for x in enriched]},
            "xg_xga_audit":{"footystats_xg_pairs":sum(1 for x in enriched if x.get("footystats",{}).get("home_xg") is not None and x.get("footystats",{}).get("away_xg") is not None)},
            "xga_status":"NOT_AVAILABLE_IN_CURRENT_FOOTYSTATS_SNAPSHOT",
            "h2h_status":"NOT_INDEPENDENTLY_FETCHED",
            "candidate_count":len(candidates),
            "model_only_candidate_count":len(model_candidates),
            "candidate_markets":sorted({x["market"] for x in candidates}),
            "winning_coupon_memory":winning_coupon_memory_stats(),
            "model_only_markets":sorted({x["market"] for x in model_candidates}),
            "matches":[{"home":x["home"],"away":x["away"],"league":x.get("league"),
                        "fixture_date":x.get("fixture_date"),"form":{"home":x.get("home_form"),"away":x.get("away_form")},
                        "footystats_matched":x.get("footystats_matched",False),
                        "footystats_xg":{"home":x.get("footystats",{}).get("home_xg"),"away":x.get("footystats",{}).get("away_xg")},
                        "odds_record":x.get("odds_record"),"markets":x.get("fusion",{})} for x in enriched],
            "coupon":coupon,"model_only_coupon":model_coupon,
            "open_source_special_opportunities":special[:20],
            "external_prediction_sources":{
                f"{item['home']} - {item['away']}":item.get("external_prediction_sources",{})
                for item in enriched},
            "notes":[
                "Odds are optional for analysis. Missing odds no longer remove a fixture.",
                "Odds, when present, are used only for separate value/EV qualification.",
                "Model-only candidates use probability, fair odds, data quality and multi-engine agreement.",
                "No bookmaker price is invented; fair odds are 1/model_probability.",
                "A FootyStats vote is unavailable unless a matching FootyStats snapshot row and market feature exist.",
                "Coupon candidates require all four named engine votes and at least 3/4 agreement.",
                "Odds provenance and retrieval time are stored per fixture; CSV quote timestamps are explicitly unknown.",
                "H2H is not claimed unless independently fetched and recorded.",
                "One selection per fixture with market-family diversification.",
                "No leg is forced when model gates fail.",
                "DataFC/Sofascore supplies a separate historical HT/FT opportunity layer; H2H is secondary evidence.",
                "StatsBet, PitchDeep, xGaura, Predictions Footy and Kings Odds are evidence sources only.",
                "Probabilities are estimates, not guarantees."]}

    out=Path("reports");out.mkdir(exist_ok=True)
    (out/"latest_four_engine_coupon.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    (out/"latest_four_engine_coupon.md").write_text(render_markdown(report),encoding="utf-8")
    return report

def render_markdown(report):
    c=report["coupon"]; mc=report["model_only_coupon"]
    lines=["# FOUR-ENGINE FOOTYSTATS COUPON V4 STRICT",f"- Generated: {report['generated_at']}",
           f"- Run status: {report.get('run_status')}",
           f"- FootyStats: {report.get('footystats_source',{}).get('status')} ({report.get('footystats_source',{}).get('rows',0)} rows)",
           f"- Markets with all four engine votes: {report.get('engine_audit',{}).get('matches_with_all_four_engines',0)}",
           f"- Fixtures scanned: {report['fixtures_scanned']}",
           f"- Enriched: {report['fixtures_enriched']}",
           f"- With odds: {report['matches_with_odds']}",
           f"- Value candidates: {report['candidate_count']}",
           f"- Model-only candidates: {report['model_only_candidate_count']}",
           f"- Value status: {c['status']}",f"- Model-only status: {mc['status']}",""]
    if mc["legs"]:
        lines += ["## Model-only shortlist","| # | Match | Market | Model | Fair odds | Quality | Consensus |",
                  "|---:|---|---|---:|---:|---:|---:|"]
        for i,x in enumerate(mc["legs"],1):
            lines.append(f"| {i} | {x['home']} - {x['away']} | {x['market']} | {x['model_probability_pct']:.2f}% | {x['fair_odds']:.2f} | {x['data_quality']:.3f} | {x['engine_consensus']} |")
    else: lines.append("**MODEL-ONLY NO BET:** model gates produced no qualifying leg.")
    lines += [""]
    if c["legs"]:
        lines += ["## Value shortlist","| # | Match | Market | Odds | Model | Edge | EV | Consensus |",
                  "|---:|---|---|---:|---:|---:|---:|---|"]
        for i,x in enumerate(c["legs"],1):
            lines.append(f"| {i} | {x['home']} - {x['away']} | {x['market']} | {x['odds']:.2f} | {x['model_probability_pct']:.2f}% | {x['value_edge_pct']:+.2f}% | {x['ev_pct']:+.2f}% | {x['engine_consensus']} |")
    else: lines.append("**VALUE NO BET:** no qualifying leg with an actual price.")
    return "\n".join(lines)+"\n"

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--snapshot",default="data/footystats_snapshot.json")
    args=p.parse_args();print(json.dumps(run(args.snapshot),ensure_ascii=False,indent=2))
