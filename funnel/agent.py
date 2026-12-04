"""The investigator: Claude works a question in a loop, running SQL over the session tables, then
files findings. Code checks every finding before it reaches the readout.

Claude decides what to look at and why shoppers might be dropping. Code decides what counts:
  - every number in a finding must appear in the result of a query Claude ran (re-run to confirm),
  - the leak's size is computed in code (funnel.db.size_leak), never taken from the model,
  - a leak only ships if the gap is real (p < 0.01) and worth at least $50 a week.
"""

from __future__ import annotations

import json
from dataclasses import asdict

from . import db

SYSTEM = """You are a forward deployed engineer for an ecommerce brand. Each week the brand's ecommerce team asks a question about their store, and you answer it from their session data before the call.

Work like an analyst who has to defend every number:
- Explore with run_sql. Start broad (the funnel, then splits by device, traffic source, landing page, new vs returning, week, country, item category), then drill into what looks off. Keep result sets small; aggregate in SQL.
- A leak is a segment of sessions that moves from one funnel step to the next at a clearly lower rate than the rest of the store. Look for where the gap is large AND the segment is big enough to matter.
- Say why shoppers might be dropping only as a hypothesis the data supports or as something to check, never as fact.
- When you have a finding, call file_finding. The segment is a SQL WHERE condition on sessions columns. Every number you cite must come from a query you ran; cite its query id. The tool computes the leak size itself and tells you whether the finding passes; if it is rejected, fix it or drop it.
- Each finding carries one experiment the brand could run in a week or two: the change, the primary metric, a guardrail metric, and the segment it targets.
- Some gaps are measurement problems, not shopper behavior: an event that stops firing, a step recorded without the one before it, a page where shoppers view items but almost nobody can add one. When the pattern looks like broken tracking or a broken page, call flag_data_issue instead of file_finding, with the numbers that show it and what to check. Leaks measured on top of broken tracking are not real leaks.
- Seasonality is real (holiday peak, post-holiday dip). Do not call a seasonal shift a leak unless one segment moves differently from the rest.
- When done, call finish with a short answer to the question in plain words for the brand's ecommerce lead.

""" + db.SCHEMA

TOOLS = [
    {"name": "run_sql", "strict": True,
     "description": "Run one read-only DuckDB SELECT over the sessions and items tables. Returns at most 60 rows and a query id.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["sql", "purpose"],
                      "properties": {"sql": {"type": "string"}, "purpose": {"type": "string", "description": "one line: what this query checks"}}}},
    {"name": "file_finding", "strict": True,
     "description": "File one leak for the readout. Code re-runs your cited queries, checks your numbers, and sizes the leak.",
     "input_schema": {"type": "object", "additionalProperties": False,
                      "required": ["title", "segment", "segment_label", "step_from", "step_to", "evidence", "why", "fix", "experiment"],
                      "properties": {
                          "title": {"type": "string", "description": "one plain line, e.g. 'Mobile shoppers stall at payment'"},
                          "segment": {"type": "string", "description": "SQL WHERE condition on sessions columns, e.g. device = 'mobile'"},
                          "segment_label": {"type": "string"},
                          "step_from": {"type": "string", "enum": db.STEPS},
                          "step_to": {"type": "string", "enum": db.STEPS},
                          "evidence": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                       "required": ["claim", "value", "query_id"],
                                       "properties": {"claim": {"type": "string"}, "value": {"type": "number"}, "query_id": {"type": "string"}}}},
                          "why": {"type": "string", "description": "likely cause, stated as a hypothesis, and what would confirm it"},
                          "fix": {"type": "string"},
                          "experiment": {"type": "object", "additionalProperties": False,
                                         "required": ["change", "primary_metric", "guardrail", "audience"],
                                         "properties": {"change": {"type": "string"}, "primary_metric": {"type": "string"},
                                                        "guardrail": {"type": "string"}, "audience": {"type": "string"}}}}}},
    {"name": "flag_data_issue", "strict": True,
     "description": "Flag something that looks like broken tracking or a broken page rather than shopper behavior. Code checks your numbers.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["title", "evidence", "what_to_check", "affects"],
                      "properties": {
                          "title": {"type": "string"},
                          "evidence": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                       "required": ["claim", "value", "query_id"],
                                       "properties": {"claim": {"type": "string"}, "value": {"type": "number"}, "query_id": {"type": "string"}}}},
                          "what_to_check": {"type": "string"},
                          "affects": {"type": "string", "description": "which numbers or findings this could distort"}}}},
    {"name": "finish", "strict": True,
     "description": "End the investigation with the answer for the brand's ecommerce lead.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["answer"],
                      "properties": {"answer": {"type": "string", "description": "3 to 6 plain sentences"}}}},
]

MIN_P = 0.01
MIN_WEEKLY = 50.0
MAX_TURNS = 30


def check_evidence(ledger: db.Ledger, f: dict) -> list:
    problems = []
    for ev in f.get("evidence", []):
        qid = ev.get("query_id")
        if qid not in ledger.queries:
            problems.append(f"'{ev.get('claim')}' cites {qid}, which you did not run")
            continue
        if not db.number_in(float(ev["value"]), ledger.rerun(qid)):
            problems.append(f"'{ev.get('claim')}' = {ev['value']} is not in the result of {qid}")
    if not f.get("evidence"):
        problems.append("no evidence cited")
    return problems


def check_finding(ledger: db.Ledger, f: dict) -> dict:
    """Returns {'ok': bool, 'problems': [...], 'leak': {...}}."""
    problems = check_evidence(ledger, f)
    leak = None
    try:
        lk = db.size_leak(ledger.con, f["segment"], f["step_from"], f["step_to"])
        leak = asdict(lk) | {"dollars_per_week": lk.dollars_per_week}
        if lk.seg_rate >= lk.rest_rate:
            problems.append(f"segment rate {lk.seg_rate:.1%} is not below the rest of the store ({lk.rest_rate:.1%}) at this step")
        elif lk.p_value >= MIN_P:
            problems.append(f"gap is not clear of noise (p = {lk.p_value:.3f}, needs < {MIN_P})")
        elif lk.dollars_per_week < MIN_WEEKLY:
            problems.append(f"worth only ${lk.dollars_per_week:,.0f} a week (bar is ${MIN_WEEKLY:,.0f})")
    except db.SQLError as e:
        problems.append(f"segment or steps rejected: {e}")
    return {"ok": not problems, "problems": problems, "leak": leak}


class Investigation:
    def __init__(self, llm, con, question: str):
        self.llm = llm
        self.ledger = db.Ledger(con)
        self.question = question
        self.findings: list = []
        self.issues: list = []
        self.rejected: list = []
        self.answer = None
        self.transcript: list = []

    def tool(self, name: str, args: dict) -> tuple[str, bool]:
        if name == "run_sql":
            try:
                q = self.ledger.run(args["sql"], args.get("purpose", ""))
            except db.SQLError as e:
                return f"error: {e}", True
            return db.render(q), False
        if name == "file_finding":
            res = check_finding(self.ledger, args)
            rec = {"finding": args, **res}
            if res["ok"]:
                self.findings.append(rec)
                lk = res["leak"]
                return (f"accepted. Code sizing: segment {lk['seg_rate']:.1%} vs rest {lk['rest_rate']:.1%} "
                        f"on {lk['seg_sessions']:,} sessions, about ${lk['dollars']:,.0f} over the period "
                        f"(${lk['dollars_per_week']:,.0f} a week)."), False
            self.rejected.append(rec)
            return "rejected: " + "; ".join(res["problems"]), True
        if name == "flag_data_issue":
            problems = check_evidence(self.ledger, args)
            if problems:
                self.rejected.append({"issue": args, "ok": False, "problems": problems})
                return "rejected: " + "; ".join(problems), True
            self.issues.append({"issue": args, "ok": True})
            return "accepted", False
        if name == "finish":
            self.answer = args["answer"]
            return "done", False
        return f"unknown tool {name}", True

    def run(self) -> dict:
        messages = [{"role": "user", "content": f"This week's question: {self.question}"}]
        for _ in range(MAX_TURNS):
            resp = self.llm.turn(SYSTEM, TOOLS, messages)
            messages.append({"role": "assistant", "content": resp["content"]})
            uses = [b for b in resp["content"] if b["type"] == "tool_use"]
            if not uses:
                break
            results = []
            for u in uses:
                out, err = self.tool(u["name"], u["input"])
                self.transcript.append({"tool": u["name"], "input": u["input"], "output": out, "error": err})
                results.append({"type": "tool_result", "tool_use_id": u["id"], "content": out, "is_error": err})
            messages.append({"role": "user", "content": results})
            if self.answer is not None:
                break
        self.findings.sort(key=lambda r: -r["leak"]["dollars"])
        return {"question": self.question, "answer": self.answer, "findings": self.findings, "issues": self.issues,
                "rejected": self.rejected, "queries": len(self.ledger.queries), "transcript": self.transcript}
