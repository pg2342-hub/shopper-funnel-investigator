"""Seeded leaks: a trust check for the investigator.

Copy the real session tables, break the funnel on purpose for a few known segments (some shoppers in the
segment stop at a step they actually passed), and ask the agent the same open question. A finding counts as
catching a seeded leak when it names the step the leak breaks and its segment covers most of the seeded
sessions without being much broader. The seeds are fixed in code so every run faces the same breaks.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from . import db

EVENT_FOR = {"viewed_item": "view_item", "added_to_cart": "add_to_cart", "began_checkout": "begin_checkout",
             "purchased": "purchase"}

# Each seed: a segment (WHERE on sessions), the step it breaks, and the share of the segment's shoppers who
# reached that step who are made to stop just before it.
SEEDS = [
    {"id": "S1", "label": "iPhone Safari shoppers stall at payment in December",
     "segment": "os = 'iOS' AND browser = 'Safari' AND session_date BETWEEN DATE '2020-12-01' AND DATE '2020-12-31'",
     "step_from": "added_shipping", "step_to": "added_payment", "share": 0.6},
    {"id": "S2", "label": "Paid search shoppers abandon carts in January",
     "segment": "medium = 'cpc' AND session_date >= DATE '2021-01-01'",
     "step_from": "added_to_cart", "step_to": "began_checkout", "share": 0.5},
    {"id": "S3", "label": "Shoppers landing on the Apparel pages stop adding to cart",
     "segment": "landing_page ILIKE '%apparel%'",
     "step_from": "viewed_item", "step_to": "added_to_cart", "share": 0.45},
]


def build(src: Path = db.DATA, out: Path = db.DATA / "seeded") -> dict:
    out.mkdir(parents=True, exist_ok=True)
    con = db.connect(src, locked=False)
    con.execute("CREATE TABLE s AS SELECT * FROM sessions")
    con.execute("CREATE TABLE i AS SELECT * FROM items")
    report = {}
    for sd in SEEDS:
        k = db.STEPS.index(sd["step_to"])
        later = db.STEPS[k:]
        frm = sd["step_from"]
        # deterministic pick: hash of session id and seed id
        pick = (f"({sd['segment']}) AND {frm} AND {sd['step_to']} "
                f"AND (hash(session_id || '{sd['id']}') % 1000) < {int(sd['share'] * 1000)}")
        con.execute(f"CREATE TEMP TABLE hit_{sd['id']} AS SELECT session_id FROM s WHERE {pick}")
        n = con.execute(f"SELECT COUNT(*) FROM hit_{sd['id']}").fetchone()[0]
        sets = ", ".join(f"{c} = FALSE" for c in later) + (", orders = 0, revenue = 0" if "purchased" in later else "")
        con.execute(f"UPDATE s SET {sets} WHERE session_id IN (SELECT session_id FROM hit_{sd['id']})")
        evs = [EVENT_FOR[c] for c in later if c in EVENT_FOR]
        if evs:
            ev = ", ".join(f"'{e}'" for e in evs)
            con.execute(f"DELETE FROM i WHERE event_name IN ({ev}) AND session_id IN (SELECT session_id FROM hit_{sd['id']})")
        report[sd["id"]] = {"sessions_broken": int(n)}
    con.execute(f"COPY s TO '{(out / 'sessions.parquet').as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY i TO '{(out / 'items.parquet').as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    return report


def matches(con: duckdb.DuckDBPyConnection, finding: dict, seed: dict) -> dict:
    """Does a filed finding catch this seed? Same broken step (step_to), and the finding's segment covers
    at least half of the seed's sessions while at least a quarter of the finding's sessions are seeded ones."""
    f = finding["finding"]
    if f["step_to"] != seed["step_to"]:
        return {"hit": False, "why": "different step"}
    try:
        seg = db.check_where(f["segment"])
        a, b, both = con.execute(f"""
            SELECT COUNT(*) FILTER (WHERE ({seg})), COUNT(*) FILTER (WHERE ({seed['segment']})),
                   COUNT(*) FILTER (WHERE ({seg}) AND ({seed['segment']}))
            FROM sessions""").fetchone()
    except (duckdb.Error, db.SQLError) as e:
        return {"hit": False, "why": str(e)[:120]}
    recall = both / b if b else 0.0
    precision = both / a if a else 0.0
    return {"hit": recall >= 0.5 and precision >= 0.25, "recall": round(recall, 3), "precision": round(precision, 3)}
