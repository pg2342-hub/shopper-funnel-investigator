"""After extraction: build the seeded copy and the dashboard baseline on both datasets (no API calls)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from funnel import baseline, db, seed  # noqa: E402

if __name__ == "__main__":
    rep = seed.build()
    out = {"seeds": rep}
    for name, d in (("real", db.DATA), ("seeded", db.DATA / "seeded")):
        con = db.connect(d)
        out[f"funnel_{name}"] = dict(zip(db.STEPS, db.funnel(con)))
        out[f"baseline_{name}"] = baseline.scan(con, top=10)
    con = db.connect(db.DATA / "seeded")
    out["baseline_seeded_hits"] = [
        {"seed": sd["id"], "hit_in_top3": any(seed.matches(con, {"finding": b}, sd)["hit"] for b in out["baseline_seeded"][:3]),
         "hit_in_top10": any(seed.matches(con, {"finding": b}, sd)["hit"] for b in out["baseline_seeded"])}
        for sd in seed.SEEDS]
    (ROOT / "runs").mkdir(exist_ok=True)
    (ROOT / "runs" / "baseline.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out["seeds"]), json.dumps(out["baseline_seeded_hits"]))
