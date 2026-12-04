"""Pull Google's public GA4 ecommerce sample (Google Merchandise Store, Nov 2020 to Jan 2021) out of BigQuery
into two small Parquet tables the agent can query offline with DuckDB.

  data/sessions.parquet  one row per session: when, traffic source, device, landing page, funnel steps reached, revenue
  data/items.parquet     one row per session, funnel event and item: item name, category, price, quantity

Runs in GitHub Actions (workflow extract.yml) with a read-only service account key in GCP_SA_KEY.
Reads only bigquery-public-data.ga4_obfuscated_sample_ecommerce; the sandbox project only pays for nothing.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
SRC = "`bigquery-public-data.ga4_obfuscated_sample_ecommerce.events_*`"

PARAM = "(SELECT value.{t} FROM UNNEST(event_params) WHERE key = '{k}')"


def p(k: str, t: str = "string_value") -> str:
    return PARAM.format(k=k, t=t)


EVENTS = f"""
SELECT
  CONCAT(user_pseudo_id, '-', CAST({p('ga_session_id', 'int_value')} AS STRING)) AS session_id,
  user_pseudo_id, event_name, event_timestamp, PARSE_DATE('%Y%m%d', event_date) AS d,
  {p('ga_session_number', 'int_value')} AS session_number,
  {p('page_location')} AS page_location,
  {p('source')} AS p_source, {p('medium')} AS p_medium, {p('campaign')} AS p_campaign,
  COALESCE({p('session_engaged')}, CAST({p('session_engaged', 'int_value')} AS STRING)) AS engaged,
  traffic_source.source AS ft_source, traffic_source.medium AS ft_medium,
  device.category AS device, device.operating_system AS os, device.web_info.browser AS browser,
  geo.country AS country,
  ecommerce.purchase_revenue AS revenue, ecommerce.transaction_id AS transaction_id,
  items
FROM {SRC}
WHERE _TABLE_SUFFIX BETWEEN '20201101' AND '20210131'
  AND {p('ga_session_id', 'int_value')} IS NOT NULL
"""

SESSIONS = f"""
WITH e AS ({EVENTS})
SELECT
  session_id,
  ANY_VALUE(user_pseudo_id) AS user_id,
  MIN(d) AS session_date,
  MIN(session_number) AS session_number,
  ARRAY_AGG(COALESCE(p_source, ft_source) IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS source,
  ARRAY_AGG(COALESCE(p_medium, ft_medium) IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS medium,
  ARRAY_AGG(p_campaign IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS campaign,
  ANY_VALUE(device) AS device, ANY_VALUE(os) AS os, ANY_VALUE(browser) AS browser, ANY_VALUE(country) AS country,
  ARRAY_AGG(IF(event_name = 'page_view', REGEXP_EXTRACT(page_location, r'^https?://[^/]+(/[^?#]*)'), NULL)
            IGNORE NULLS ORDER BY event_timestamp LIMIT 1)[SAFE_OFFSET(0)] AS landing_page,
  COUNTIF(event_name = 'page_view') AS page_views,
  LOGICAL_OR(engaged = '1') AS engaged,
  LOGICAL_OR(event_name = 'view_item') AS viewed_item,
  LOGICAL_OR(event_name = 'add_to_cart') AS added_to_cart,
  LOGICAL_OR(event_name = 'begin_checkout') AS began_checkout,
  LOGICAL_OR(event_name = 'add_shipping_info') AS added_shipping,
  LOGICAL_OR(event_name = 'add_payment_info') AS added_payment,
  LOGICAL_OR(event_name = 'purchase') AS purchased,
  COUNT(DISTINCT IF(event_name = 'purchase', transaction_id, NULL)) AS orders,
  IFNULL(SUM(IF(event_name = 'purchase', revenue, NULL)), 0) AS revenue
FROM e
GROUP BY session_id
"""

ITEMS = f"""
WITH e AS ({EVENTS})
SELECT session_id, event_name, it.item_id, it.item_name, it.item_category,
       ANY_VALUE(it.price) AS price, SUM(IFNULL(it.quantity, 1)) AS quantity
FROM e, UNNEST(items) AS it
WHERE event_name IN ('view_item', 'add_to_cart', 'begin_checkout', 'purchase')
GROUP BY session_id, event_name, item_id, item_name, item_category
"""


def main() -> None:
    from google.cloud import bigquery
    from google.oauth2 import service_account
    import pyarrow.parquet as pq

    info = json.loads(os.environ["GCP_SA_KEY"])
    creds = service_account.Credentials.from_service_account_info(info)
    client = bigquery.Client(project=info["project_id"], credentials=creds)
    DATA.mkdir(exist_ok=True)
    meta = {}
    for name, sql in (("sessions", SESSIONS), ("items", ITEMS)):
        job = client.query(sql)
        table = job.result().to_arrow(create_bqstorage_client=False)
        pq.write_table(table, DATA / f"{name}.parquet", compression="zstd")
        meta[name] = {"rows": table.num_rows, "bytes_billed": job.total_bytes_billed}
        print(name, meta[name], file=sys.stderr)
    meta["source"] = "bigquery-public-data.ga4_obfuscated_sample_ecommerce, events 20201101 to 20210131"
    (DATA / "extract.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
