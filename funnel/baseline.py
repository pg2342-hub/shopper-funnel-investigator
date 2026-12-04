"""Baseline: what a funnel dashboard surfaces with no agent.

For every one-column split a dashboard offers (device, traffic medium, browser, operating system,
new vs returning, landing page, country, month) and every adjacent pair of funnel steps, compare the
segment's step rate with the rest of the store and rank by dollars at stake, sized with the same code
as the agent's findings. Keeps the top results that pass the same bars (p < 0.01, $50+ a week).
"""

from __future__ import annotations

from . import agent, db

DIMS = {
    "device": "device", "medium": "medium", "browser": "browser", "os": "os",
    "visitor": "CASE WHEN session_number = 1 THEN 'new' ELSE 'returning' END",
    "landing_page": "landing_page", "country": "country", "month": "strftime(session_date, '%Y-%m')",
}
TOP_VALUES = 8


def scan(con, top: int = 3) -> list:
    out = []
    for name, expr in DIMS.items():
        vals = [r[0] for r in con.execute(
            f"SELECT {expr} v FROM sessions WHERE {expr} IS NOT NULL GROUP BY v ORDER BY COUNT(*) DESC LIMIT {TOP_VALUES}").fetchall()]
        for v in vals:
            seg = f"{expr} = '{str(v).replace(chr(39), chr(39) * 2)}'"
            for a, b in zip(db.STEPS, db.STEPS[1:]):
                lk = db.size_leak(con, seg, a, b)
                if lk.seg_rate < lk.rest_rate and lk.p_value < agent.MIN_P and lk.dollars_per_week >= agent.MIN_WEEKLY:
                    out.append({"dimension": name, "value": v, "segment": seg, "step_from": a, "step_to": b,
                                "seg_rate": lk.seg_rate, "rest_rate": lk.rest_rate, "seg_sessions": lk.seg_sessions,
                                "dollars": lk.dollars, "dollars_per_week": lk.dollars_per_week})
    out.sort(key=lambda r: -r["dollars"])
    return out[:top]
