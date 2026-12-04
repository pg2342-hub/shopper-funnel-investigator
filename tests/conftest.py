"""A tiny made-up store for tests: 4,000 sessions with one planted leak (mobile shoppers lose half their
payments). Real data never enters the tests, so CI runs without BigQuery."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pyarrow as pa
import pyarrow.parquet as pq
import pytest


def make(dirpath):
    rnd = random.Random(7)
    rows, items = [], []
    for i in range(4000):
        dev = rnd.choice(["desktop", "desktop", "mobile", "tablet"])
        med = rnd.choice(["organic", "cpc", "(none)", "referral"])
        d = date(2020, 11, 1) + timedelta(days=rnd.randrange(92))
        steps = [True]
        for p in (0.5, 0.3, 0.6, 0.8, 0.85, 0.9):
            if dev == "mobile" and len(steps) == 6:
                p = 0.45
            steps.append(steps[-1] and rnd.random() < p)
        sid = f"s{i}"
        rev = round(rnd.uniform(20, 120), 2) if steps[6] else 0.0
        rows.append({"session_id": sid, "user_id": f"u{i % 3000}", "session_date": d, "session_number": 1 + (i % 3),
                     "source": "google", "medium": med, "campaign": None, "device": dev, "os": "iOS" if dev == "mobile" else "Windows",
                     "browser": "Safari" if dev == "mobile" else "Chrome", "country": "United States",
                     "landing_page": rnd.choice(["/", "/Google+Redesign/Apparel/", "/Google+Redesign/Lifestyle/"]),
                     "page_views": rnd.randint(1, 9), "engaged": steps[1], "viewed_item": steps[1], "added_to_cart": steps[2],
                     "began_checkout": steps[3], "added_shipping": steps[4], "added_payment": steps[5], "purchased": steps[6],
                     "orders": int(steps[6]), "revenue": rev})
        if steps[1]:
            items.append({"session_id": sid, "event_name": "view_item", "item_id": "i1", "item_name": "Tee",
                          "item_category": "Apparel", "price": 20.0, "quantity": 1})
    pq.write_table(pa.Table.from_pylist(rows), dirpath / "sessions.parquet")
    pq.write_table(pa.Table.from_pylist(items), dirpath / "items.parquet")


@pytest.fixture(scope="session")
def data(tmp_path_factory):
    d = tmp_path_factory.mktemp("store")
    make(d)
    return d
