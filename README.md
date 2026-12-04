# shopper-funnel-investigator

An agent that answers an ecommerce team's weekly question from their own session data. Claude explores with SQL, finds the segments of shoppers that fall off a funnel step more than the rest of the store, says what might be causing it, and writes the experiment to run next. Code checks every finding before it reaches the readout.

Runs on Google's public GA4 ecommerce sample (Google Merchandise Store, Nov 2020 to Jan 2021, obfuscated by Google).

## How it works

- `scripts/extract.py` pulls the GA4 sample from BigQuery into two small Parquet tables (sessions, items).
- `funnel/agent.py` runs the loop: Claude calls `run_sql` (read-only DuckDB), then `file_finding` and `finish`.
- `funnel/db.py` keeps every query by id. A finding is accepted only if every number it cites appears in a query Claude ran (code re-runs it), the gap is clear of noise (p < 0.01), and the leak is worth at least $50 a week. Code, not the model, sizes each leak: extra shoppers who would have reached the next step at the rest of the store's rate, times what shoppers at that step went on to spend.
- `funnel/seed.py` is the trust check: it breaks the funnel on purpose for three known segments in a copy of the data and checks whether the agent finds them.
- `funnel/baseline.py` is what a funnel dashboard shows with no agent: one-column splits ranked by the same dollar sizing.

## Run it

```
pip install -r requirements.txt
pytest -q                                   # tests use a small made-up store, no keys
python scripts/record.py --replay           # rebuild results from recorded runs, no API calls
python scripts/record.py --only Q2 --runs 1 # live run (needs ANTHROPIC_API_KEY)
```
