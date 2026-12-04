"""Build docs/index.html from the recorded runs (replayed, no API calls) and the baseline.

  python scripts/build_demo.py           write docs/index.html and runs/summary.json
  python scripts/build_demo.py --check   fail if docs/index.html is out of date
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from funnel import agent, db, llm, questions, seed  # noqa: E402
from scripts.demo_chrome import chrome  # noqa: E402

RUNS = ROOT / "runs"


def replay(rec: dict):
    data = db.DATA / "seeded" if rec["id"] == "SEEDED" else db.DATA
    inv = agent.Investigation(llm.ReplayLLM(rec["turns"]), db.connect(data), rec["result"]["question"])
    res = inv.run()
    return res, inv.ledger


def ev_rows(ev, ledger):
    out = []
    for e in ev:
        q = ledger.queries.get(e["query_id"])
        out.append({"claim": e["claim"], "value": e["value"], "qid": e["query_id"],
                    "sql": q.sql if q else "", "purpose": q.purpose if q else ""})
    return out


def run_view(rec: dict) -> dict:
    res, ledger = replay(rec)
    fs = []
    for f in res["findings"]:
        F, L = f["finding"], f["leak"]
        fs.append({"title": F["title"], "segment_label": F["segment_label"], "segment": F["segment"],
                   "step_from": F["step_from"], "step_to": F["step_to"], "seg_rate": L["seg_rate"], "rest_rate": L["rest_rate"],
                   "seg_sessions": L["seg_sessions"], "p": float(f"{L['p_value']:.6g}"), "extra": L["extra_reached"],
                   "dollars": L["dollars"], "per_week": L["dollars_per_week"], "why": F["why"], "fix": F["fix"],
                   "experiment": F["experiment"], "evidence": ev_rows(F["evidence"], ledger)})
    iss = [{"title": i["issue"]["title"], "what_to_check": i["issue"]["what_to_check"], "affects": i["issue"]["affects"],
            "evidence": ev_rows(i["issue"]["evidence"], ledger)} for i in res["issues"]]
    rej = [{"title": (r.get("finding") or r.get("issue"))["title"], "problems": r["problems"]} for r in res["rejected"]]
    return {"run": rec["run"], "answer": res["answer"], "findings": fs, "issues": iss, "rejected": rej,
            "queries": len(ledger.queries), "usage": rec["usage"], "seeded": rec.get("seeded")}


def payload() -> dict:
    qs = [dict(q) for q in questions.QUESTIONS] + [{"id": "SEEDED", "kind": "seeded", "text": questions.SEEDED_QUESTION}]
    for q in qs:
        q["runs"] = [run_view(json.loads(p.read_text())) for p in sorted(RUNS.glob(f"{q['id']}_r*.json"))]
    qs = [q for q in qs if q["runs"]]
    base = json.loads((RUNS / "baseline.json").read_text())
    allruns = [r for q in qs for r in q["runs"]]
    costs = [r["usage"]["cost_usd"] for r in allruns]
    lat = [r["usage"]["latency_s"] for r in allruns]
    return {"questions": qs, "steps": db.STEPS, "step_labels": db.STEP_LABEL,
            "funnel": [base["funnel_real"][s] for s in db.STEPS],
            "seeds": [{"id": s["id"], "label": s["label"], "segment": s["segment"], "step_from": s["step_from"],
                       "step_to": s["step_to"], "share": s["share"], "broken": base["seeds"][s["id"]]["sessions_broken"]}
                      for s in seed.SEEDS],
            "baseline_seeded_hits": base["baseline_seeded_hits"],
            "baseline_real": base["baseline_real"][:3], "baseline_seeded": base["baseline_seeded"][:3],
            "bars": {"min_p": agent.MIN_P, "min_weekly": agent.MIN_WEEKLY},
            "totals": {"runs": len(allruns), "cost_usd": round(sum(costs), 2),
                       "median_cost": round(statistics.median(costs), 2) if costs else 0,
                       "median_latency_s": round(statistics.median(lat)) if lat else 0,
                       "model": allruns[0]["usage"]["model"] if allruns else None,
                       "sessions": base["funnel_real"]["session"]}}


def clean(x):
    """Visible text carries no en or em dashes (house style): Claude's text uses them for ranges and asides."""
    import re
    if isinstance(x, str):
        x = re.sub(r"(?<=\w)\s*[\u2013]\s*(?=\w)", " to ", x)
        return x.replace(" \u2014 ", ", ").replace("\u2014", ", ").replace("\u2013", ", ")
    if isinstance(x, list):
        return [clean(v) for v in x]
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    return x


def main() -> None:
    data = payload()
    tpl = (ROOT / "docs" / "template.html").read_text()
    html = tpl.replace("/*DATA*/null", json.dumps(clean(data), separators=(",", ":"), default=str))
    html = chrome(html, "shopper-funnel-investigator")
    out = ROOT / "docs" / "index.html"
    if "--check" in sys.argv:
        if not out.exists() or out.read_text() != html:
            sys.exit("docs/index.html is out of date: run python scripts/build_demo.py")
        return
    out.write_text(html)
    summ = {"totals": data["totals"], "questions": [{"id": q["id"], "runs": [
        {"run": r["run"], "findings": [(f["title"], round(f["per_week"])) for f in r["findings"]],
         "issues": [i["title"] for i in r["issues"]], "rejected": len(r["rejected"]), "cost": r["usage"]["cost_usd"],
         "seeded": r["seeded"]} for r in q["runs"]]} for q in data["questions"]]}
    (RUNS / "summary.json").write_text(json.dumps(summ, indent=1, default=str))
    print("wrote docs/index.html", len(html))


if __name__ == "__main__":
    main()
