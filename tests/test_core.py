import json
from pathlib import Path

import pytest

from funnel import agent, baseline, db, llm, seed


def test_sql_guard(data):
    led = db.Ledger(db.connect(data))
    for bad in ["DROP TABLE sessions", "SELECT 1; SELECT 2", "SELECT * FROM read_csv('x')", "COPY sessions TO 'x'"]:
        with pytest.raises(db.SQLError):
            led.run(bad)
    q = led.run("SELECT device, COUNT(*) n FROM sessions GROUP BY 1 ORDER BY 1")
    assert q.qid == "q1" and q.columns == ["device", "n"] and len(q.rows) == 3


def test_number_matching():
    rows = [["mobile", 1234, 0.4567]]
    assert db.number_in(1234, rows)
    assert db.number_in(45.7, rows)      # share given as a percent
    assert db.number_in(0.46, rows)      # rounded share
    assert not db.number_in(52.0, rows)


def test_planted_leak_is_sized(data):
    con = db.connect(data)
    lk = db.size_leak(con, "device = 'mobile'", "added_payment", "purchased")
    assert lk.seg_rate < lk.rest_rate and lk.p_value < 0.01 and lk.dollars > 0
    none = db.size_leak(con, "device = 'desktop'", "added_payment", "purchased")
    assert none.extra_reached == 0


def test_finding_checks(data):
    led = db.Ledger(db.connect(data))
    q = led.run("SELECT AVG(purchased::INT) FILTER (WHERE device='mobile' AND added_payment) r FROM sessions")
    good = {"segment": "device = 'mobile'", "step_from": "added_payment", "step_to": "purchased",
            "evidence": [{"claim": "mobile payment to purchase rate", "value": round(q.rows[0][0] * 100, 1), "query_id": q.qid}]}
    assert agent.check_finding(led, good)["ok"]
    made_up = good | {"evidence": [{"claim": "rate", "value": 12.0, "query_id": q.qid}]}
    assert not agent.check_finding(led, made_up)["ok"]
    unrun = good | {"evidence": [{"claim": "rate", "value": 1.0, "query_id": "q9"}]}
    assert not agent.check_finding(led, unrun)["ok"]
    wrong_way = good | {"segment": "device = 'desktop'"}
    assert not agent.check_finding(led, wrong_way)["ok"]
    sneaky = good | {"segment": "1=1) OR (SELECT 1"}
    assert not agent.check_finding(led, sneaky)["ok"]


class Scripted:
    """Plays a fixed conversation: one query, one finding citing it, finish."""

    def __init__(self):
        self.i = 0

    def turn(self, system, tools, messages):
        self.i += 1
        if self.i == 1:
            c = [{"type": "tool_use", "id": "t1", "name": "run_sql", "input": {
                "sql": "SELECT device, AVG(purchased::INT) FILTER (WHERE added_payment) r FROM sessions GROUP BY 1 ORDER BY 1",
                "purpose": "payment to purchase by device"}}]
        elif self.i == 2:
            rows = messages[-1]["content"][0]["content"].splitlines()
            mob = float([r for r in rows if r.startswith("mobile")][0].split(" | ")[1])
            c = [{"type": "tool_use", "id": "t2", "name": "file_finding", "input": {
                "title": "Mobile shoppers stall after payment", "segment": "device = 'mobile'", "segment_label": "Mobile",
                "step_from": "added_payment", "step_to": "purchased",
                "evidence": [{"claim": "mobile rate", "value": round(mob * 100, 1), "query_id": "q1"}],
                "why": "hypothesis", "fix": "fix", "experiment": {"change": "x", "primary_metric": "y", "guardrail": "z", "audience": "mobile"}}}]
        else:
            c = [{"type": "tool_use", "id": "t3", "name": "finish", "input": {"answer": "Mobile payments fail."}}]
        return {"content": c}


def test_agent_loop(data):
    res = agent.Investigation(Scripted(), db.connect(data), "q").run()
    assert res["answer"] and len(res["findings"]) == 1 and not res["rejected"]
    assert res["findings"][0]["leak"]["dollars"] > 0


def test_seed_matching(data):
    con = db.connect(data)
    sd = {"segment": "device = 'mobile'", "step_to": "purchased"}
    hit = {"finding": {"segment": "os = 'iOS'", "step_to": "purchased"}}
    broad = {"finding": {"segment": "TRUE", "step_to": "purchased"}}
    assert seed.matches(con, hit, sd)["hit"]
    assert not seed.matches(con, broad, sd)["hit"]


def test_baseline_finds_planted_leak(data):
    top = baseline.scan(db.connect(data), top=3)
    assert any(r["segment"] in ("device = 'mobile'", "os = 'iOS'", "browser = 'Safari'") and r["step_to"] == "purchased" for r in top)


def test_recorded_runs_replay():
    runs = sorted((Path(__file__).resolve().parents[1] / "runs").glob("*_r*.json"))
    if not runs or not (db.DATA / "sessions.parquet").exists():
        pytest.skip("no recorded runs or data yet")
    for p in runs:
        rec = json.loads(p.read_text())
        data = db.DATA / "seeded" if rec["id"] == "SEEDED" else db.DATA
        res = agent.Investigation(llm.ReplayLLM(rec["turns"]), db.connect(data), rec["result"]["question"]).run()
        assert [f["finding"]["title"] for f in res["findings"]] == [f["finding"]["title"] for f in rec["result"]["findings"]]
