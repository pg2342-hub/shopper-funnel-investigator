# shopper-funnel-investigator

An agent that answers an ecommerce team's weekly question from their own session data. Claude explores with SQL, finds the segments of shoppers that fall off a funnel step more than the rest of the store, says what might be causing it, and writes the experiment to run next. Code checks every finding before it reaches the readout.

Runs on Google's public GA4 ecommerce sample (Google Merchandise Store, Nov 2020 to Jan 2021, obfuscated by Google).

## How it works

- `scripts/extract.py` pulls the GA4 sample from BigQuery into two small Parquet tables (sessions, items).
- `funnel/agent.py` runs the loop: Claude calls `run_sql` (read-only DuckDB), then `file_finding` and `finish`.
- `funnel/db.py` keeps every query by id. A finding is accepted only if every number it cites appears in a query Claude ran (code re-runs it), the gap is clear of noise (p < 0.01), and the leak is worth at least $50 a week. Code, not the model, sizes each leak: extra shoppers who would have reached the next step at the rest of the store's rate, times what shoppers at that step went on to spend.
- `funnel/seed.py` is the trust check: it breaks the funnel on purpose for three known segments in a copy of the data and checks whether the agent finds them.
- `funnel/baseline.py` is what a funnel dashboard shows with no agent: one-column splits ranked by the same dollar sizing.

## Results (18 recorded runs: five questions and the seeded check, three runs each)

- **Real data.** In all three runs of the weekly readout, the top leak was first-time visitors stalling between shipping and payment: about 43% of them go on to add payment, against about 81% of returning visitors. Code sizes it at about $9.2K to $9.8K a week if they caught up to the rest of the store. That is an upper bound; a test decides what a fix is worth.
- **Broken tracking.** The agent flagged a Dino Game Tee landing page that records views but almost no add-to-carts (17 of 18 runs), add-to-cart barely firing before late November, and purchases recorded at $0 revenue from Jan 26. These are filed as data issues and are not sized as leaks.
- **Seeded check.** Three leaks planted in a copy of the data. The agent found two (iPhone Safari at payment in December, Canada at shipping) in 3 of 3 runs and missed the third (apparel landing pages at add to cart) in 3 of 3; that segment overlaps the broken Dino page. The one-column dashboard baseline ranked none of the three in its top 3 and one (Canada) in its top 10. An earlier seeded run that asked only for the top three leaks is kept in `dev/` for reference.
- **Checks.** 362 cited numbers in accepted findings and issues, each re-run and matched. 18 runs cost $5.79 on claude-opus-5-5 (median $0.20 and 70 seconds per question).

## Known limits

- Code sent 12 drafts back across the 18 runs. Seven were the checker being strict about query ids (the agent wrote `Q6` for `q6`); the agent re-filed each one. Three were findings where the agent limited the segment to a date range but the checker compared it with the whole rest of the store, including weeks when add-to-cart was not tracked. The comparison group should get the same date filter; that is the next fix. Recorded runs are kept as they ran.
- The data is Google's obfuscated sample, so some fields (campaign, revenue after Jan 26) are unreliable, which the agent reports.

## Run it

```
pip install -r requirements.txt
pytest -q                                   # tests use a small made-up store, no keys
python scripts/record.py --replay           # rebuild results from recorded runs, no API calls
python scripts/record.py --only Q2 --runs 1 # live run (needs ANTHROPIC_API_KEY)
```
