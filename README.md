# Storm Desk

Ask plain-English questions about 300 NOAA storm reports (2025) and see exactly which reports and words each answer comes from.

## Start (one command)

```
uv run app.py
```

This opens http://127.0.0.1:8000. No uv? Run `pip install fastapi uvicorn` and then `python app.py`.

To let the app understand free-form questions, put a free Groq key in `.env` (copy `.env.example`; get a key at console.groq.com). Without a key the app still runs and falls back to keyword search.

## What's in here

| File | What it does |
|---|---|
| `storm_reports.csv` | The 300 input reports |
| `extract.py` | Builds `records.jsonl`. The LLM suggests a value and a quote; code keeps a quote only if it appears word for word in the report, and parses every number from the quote itself (knots × 1.15, $K/$M, named hail sizes). Raw model output is cached in `llm_cache.json`, so a rerun needs no key. |
| `records.jsonl` | One record per report: value + quote for each field, null when the report is silent |
| `app.py` | FastAPI app. The LLM only turns the question into a JSON filter; Python does every count, total and max, and attaches the source ids and quotes. If nothing matches, or the data can't answer, it says "Not in the data". |
| `static/index.html` | The page: question box, answer with sources, table, map (no pin for reports without coordinates) |
| `test_extract.py`, `test_app.py` | `python test_extract.py` checks quote verification and number parsing; `python test_app.py` the text-mention rule |
| `PLAN.md`, `prompts/` | The plan and the prompts I gave my AI agent |

Rebuild the records with `python extract.py` (needs the key only for reports that aren't cached yet). Models: `openai/gpt-oss-120b` first, falling back to `qwen/qwen3.8-27b` when its free daily quota runs out.

## Known gaps and what I'd do next

1. Facts outside the record fields can't be computed: "Which tornado had the longest path?" says "Not in the data", though many reports state path length. Next: add `path_length_mi` / `path_width_yd` to extraction, same value + quote rule.
2. Records came from two models because of the free daily quota (gpt-oss-120b: SD-0001 to SD-0161, qwen3.8-27b: the rest). Next: re-run the qwen half on gpt-oss-120b and diff the two.
3. Accuracy is spot-checked, not measured. Next: hand-label ~30 reports and score every field automatically.
