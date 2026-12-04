"""Live runs. Each investigation's turns are saved to runs/<id>_r<n>.json so CI and the demo replay them.

  python scripts/record.py                 all questions on the real data + the seeded check, 3 runs each
  python scripts/record.py --only Q2 --runs 1   one question, one run (while fixing)
  python scripts/record.py --replay        rebuild every saved run's result from its recorded turns (no API calls)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from funnel import agent, db, llm, questions, seed  # noqa: E402

RUNS = ROOT / "runs"


def jobs():
    for q in questions.QUESTIONS:
        yield q["id"], q["text"], db.DATA
    yield "SEEDED", questions.SEEDED_QUESTION, db.DATA / "seeded"


def score_seeded(con, res: dict) -> list:
    out = []
    for sd in seed.SEEDS:
        best = {"hit": False}
        for f in res["findings"]:
            m = seed.matches(con, f, sd)
            if m["hit"]:
                best = m | {"title": f["finding"]["title"]}
                break
        out.append({"seed": sd["id"], "label": sd["label"], **best})
    return out


def run_one(jid: str, text: str, data: Path, n: int, replay: bool) -> dict:
    path = RUNS / f"{jid}_r{n}.json"
    con = db.connect(data)
    if replay:
        rec = json.loads(path.read_text())
        model = llm.ReplayLLM(rec["turns"])
    else:
        model = llm.ClaudeLLM()
    res = agent.Investigation(model, con, text).run()
    turns = rec["turns"] if replay else model.turns
    out = {"id": jid, "run": n, "result": res, "usage": llm.usage(turns), "turns": turns}
    if jid == "SEEDED":
        out["seeded"] = score_seeded(con, res)
    RUNS.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, indent=1, default=str))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--start", type=int, default=1, help="first run number")
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    if a.replay:
        for p in sorted(RUNS.glob("*_r*.json")):
            jid, n = p.stem.rsplit("_r", 1)
            data = db.DATA / "seeded" if jid == "SEEDED" else db.DATA
            text = questions.SEEDED_QUESTION if jid == "SEEDED" else next(q["text"] for q in questions.QUESTIONS if q["id"] == jid)
            o = run_one(jid, text, data, int(n), True)
            print(jid, n, len(o["result"]["findings"]), "findings")
        return
    total = 0.0
    for jid, text, data in jobs():
        if a.only and jid not in a.only:
            continue
        for n in range(a.start, a.start + a.runs):
            o = run_one(jid, text, data, n, False)
            total += o["usage"]["cost_usd"]
            print(jid, n, json.dumps(o["usage"]), len(o["result"]["findings"]), "accepted,",
                  len(o["result"]["rejected"]), "rejected", o.get("seeded", ""), flush=True)
    print(f"total cost ${total:.2f}")


if __name__ == "__main__":
    main()
