"""Read-only SQL over the session tables, and the funnel math the agent is not allowed to do itself.

The agent writes SQL and proposes leaks. Code runs every query, keeps every result, and computes
each leak's size from the data: how many more shoppers would have reached the next step if the
segment moved through it at the rate the rest of the store did, and what those shoppers were worth.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import duckdb

DATA = Path(__file__).resolve().parents[1] / "data"

STEPS = ["session", "viewed_item", "added_to_cart", "began_checkout", "added_shipping", "added_payment", "purchased"]
STEP_LABEL = {"session": "Session", "viewed_item": "Viewed a product", "added_to_cart": "Added to cart",
              "began_checkout": "Began checkout", "added_shipping": "Added shipping", "added_payment": "Added payment",
              "purchased": "Purchased"}

SCHEMA = """Tables (DuckDB SQL):

sessions: one row per shopping session on an online store, Nov 1 2020 to Jan 31 2021.
  session_id VARCHAR, user_id VARCHAR, session_date DATE, session_number BIGINT (1 = first visit),
  source VARCHAR, medium VARCHAR (organic, cpc, referral, (none) = direct, <Other>, (data deleted)), campaign VARCHAR,
  device VARCHAR (desktop, mobile, tablet), os VARCHAR, browser VARCHAR, country VARCHAR,
  landing_page VARCHAR (path of the first page viewed), page_views BIGINT, engaged BOOLEAN,
  viewed_item, added_to_cart, began_checkout, added_shipping, added_payment, purchased BOOLEAN (funnel steps reached),
  orders BIGINT, revenue DOUBLE (USD)

items: one row per session, funnel event and item.
  session_id VARCHAR, event_name VARCHAR (view_item, add_to_cart, begin_checkout, purchase),
  item_id VARCHAR, item_name VARCHAR, item_category VARCHAR, price DOUBLE, quantity BIGINT

Funnel steps in order: session, viewed_item, added_to_cart, began_checkout, added_shipping, added_payment, purchased.
Steps are flags, not a strict sequence: a session can have a later step without an earlier one being recorded.
Values were obfuscated by Google before release; some fields read <Other> or (data deleted)."""

FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|create|alter|attach|detach|copy|export|import|install|load|pragma|set|call|checkpoint|vacuum)\b|read_\w+\(|\bglob\(", re.I)
MAX_ROWS = 60


class SQLError(ValueError):
    pass


def connect(data_dir: Path = DATA, locked: bool = True) -> duckdb.DuckDBPyConnection:
    """Load both tables into memory, then (by default) turn off file access for the rest of the connection."""
    con = duckdb.connect(":memory:")
    for t in ("sessions", "items"):
        con.execute(f"CREATE TABLE {t} AS SELECT * FROM read_parquet('{(data_dir / f'{t}.parquet').as_posix()}')")
    if locked:
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
    return con


def check_sql(sql: str) -> str:
    s = sql.strip().rstrip(";")
    if ";" in s:
        raise SQLError("one statement only")
    if not re.match(r"^\s*(with|select)\b", s, re.I):
        raise SQLError("only SELECT or WITH queries")
    if FORBIDDEN.search(s):
        raise SQLError("read-only queries over sessions and items only")
    return s


def check_where(expr: str) -> str:
    e = expr.strip()
    if not e or ";" in e or FORBIDDEN.search(e) or re.search(r"\b(select|from|join)\b", e, re.I):
        raise SQLError("segment must be a plain WHERE condition on sessions columns")
    return e


@dataclass
class Query:
    qid: str
    sql: str
    purpose: str
    columns: list
    rows: list
    truncated: bool


@dataclass
class Ledger:
    """Every query the agent ran, by id, so any number it reports can be traced and re-run."""

    con: duckdb.DuckDBPyConnection
    queries: dict = field(default_factory=dict)

    def run(self, sql: str, purpose: str = "") -> Query:
        s = check_sql(sql)
        try:
            cur = self.con.execute(f"SELECT * FROM ({s}) LIMIT {MAX_ROWS + 1}")
        except duckdb.Error as e:
            raise SQLError(str(e).split("\n")[0][:300]) from None
        cols = [d[0] for d in cur.description]
        rows = [[_plain(v) for v in r] for r in cur.fetchall()]
        q = Query(f"q{len(self.queries) + 1}", s, purpose, cols, rows[:MAX_ROWS], len(rows) > MAX_ROWS)
        self.queries[q.qid] = q
        return q

    def rerun(self, qid: str) -> list:
        q = self.queries[qid]
        return [[_plain(v) for v in r] for r in self.con.execute(f"SELECT * FROM ({q.sql}) LIMIT {MAX_ROWS}").fetchall()]


def _plain(v):
    if isinstance(v, float):
        return round(v, 6)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if v is not None and not isinstance(v, (int, str, bool)):
        return float(v)
    return v


def render(q: Query) -> str:
    lines = [f"{q.qid}: {len(q.rows)} row(s){' (first 60 shown)' if q.truncated else ''}", " | ".join(q.columns)]
    lines += [" | ".join("" if v is None else str(v) for v in r) for r in q.rows]
    return "\n".join(lines)


def number_in(value: float, rows: list) -> bool:
    """A reported number counts as backed if it matches a cell of the query result, allowing the rounding
    a person would do in a readout (2 significant digits for small numbers, 1% otherwise) and percent vs share."""
    for r in rows:
        for c in r:
            if isinstance(c, bool) or not isinstance(c, (int, float)):
                continue
            for cand in (c, c * 100):
                if cand == value:
                    return True
                tol = max(abs(cand) * 0.01, 0.006 if abs(value) < 10 else 0.5)
                if abs(cand - value) <= tol:
                    return True
    return False


@dataclass
class Leak:
    segment: str
    step_from: str
    step_to: str
    seg_sessions: int
    seg_reached: int
    seg_rate: float
    rest_sessions: int
    rest_reached: int
    rest_rate: float
    p_value: float
    extra_reached: float
    value_per_reach: float
    dollars: float
    weeks: float

    @property
    def dollars_per_week(self) -> float:
        return self.dollars / self.weeks if self.weeks else 0.0


def size_leak(con: duckdb.DuckDBPyConnection, segment: str, step_from: str, step_to: str) -> Leak:
    """Dollars at stake if the segment moved from step_from to step_to at the rate everyone else did.
    Each extra shopper reaching step_to is valued at what the rest of the store's shoppers at step_to
    went on to spend per session (revenue / sessions reaching step_to)."""
    seg = check_where(segment)
    if step_from not in STEPS or step_to not in STEPS or STEPS.index(step_to) <= STEPS.index(step_from):
        raise SQLError("steps must be funnel steps in order")
    a = "TRUE" if step_from == "session" else step_from
    b = step_to
    try:
        row = con.execute(f"""
            WITH s AS (SELECT *, ({seg}) AS in_seg FROM sessions)
            SELECT
              COUNT(*) FILTER (WHERE in_seg AND {a}), COUNT(*) FILTER (WHERE in_seg AND {a} AND {b}),
              COUNT(*) FILTER (WHERE NOT in_seg AND {a}), COUNT(*) FILTER (WHERE NOT in_seg AND {a} AND {b}),
              SUM(revenue) FILTER (WHERE NOT in_seg AND {b}), COUNT(*) FILTER (WHERE NOT in_seg AND {b}),
              (MAX(session_date) - MIN(session_date) + 1) / 7.0
            FROM s""").fetchone()
    except duckdb.Error as e:
        raise SQLError(str(e).split("\n")[0][:300]) from None
    n1, k1, n2, k2, rev_b, n_b, weeks = row
    n1, k1, n2, k2 = int(n1 or 0), int(k1 or 0), int(n2 or 0), int(k2 or 0)
    r1 = k1 / n1 if n1 else 0.0
    r2 = k2 / n2 if n2 else 0.0
    pv = two_prop_p(k1, n1, k2, n2)
    extra = max(0.0, (r2 - r1) * n1)
    vpr = float(rev_b or 0) / n_b if n_b else 0.0
    return Leak(seg, step_from, step_to, n1, k1, r1, n2, k2, r2, pv, extra, vpr, extra * vpr, float(weeks or 0))


def two_prop_p(k1: int, n1: int, k2: int, n2: int) -> float:
    if not n1 or not n2:
        return 1.0
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 1.0
    z = (k1 / n1 - k2 / n2) / se
    return math.erfc(abs(z) / math.sqrt(2))


def funnel(con: duckdb.DuckDBPyConnection, segment: str = "TRUE") -> list:
    seg = check_where(segment) if segment != "TRUE" else "TRUE"
    cols = ", ".join(f"COUNT(*) FILTER (WHERE {'TRUE' if s == 'session' else s})" for s in STEPS)
    return list(con.execute(f"SELECT {cols} FROM sessions WHERE {seg}").fetchone())
