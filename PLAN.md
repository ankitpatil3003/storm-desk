# Plan — Storm Desk (budget 4h, hard stop 6h)

Agent = Claude Code. My prompts are logged in `prompts/agent-prompts.md`.

1. Read brief + profile the 300 reports (patterns, 103 without coords) — 15 min — agent profiles, I decide.
2. Write this plan, repo hygiene (brief PDF gitignored, `.env` for the key) — 10 min — me.
3. `extract.py`: Groq LLM (free tier) proposes value + quote per field; code verifies every quote is
   verbatim in the text (else value+quote = null) and does all parsing/arithmetic itself
   (knots x 1.15, $K/$M, named hail sizes, EF normalisation) — 60 min — agent writes, I review.
4. Spot-check ~20 records against the text, tighten prompt/rules, re-run — 30 min — me (35 pts here).
5. `app.py` (FastAPI): LLM only turns the question into a JSON filter; Python filters records and
   does count/total/biggest; "show me" = keyword search over texts; every answer carries ids + quotes;
   nothing matches / field not in schema → "not in the data" — 45 min — agent.
6. `static/index.html`: question box, example questions, answer + sources, table, Leaflet map
   (no pin without coords) — 40 min — agent.
7. README with one-command start (`uv run app.py`) — 10 min — agent, I check.
8. Test 10 questions incl. 2 unanswerable, fix, record 3-min video — 30 min — me.

Kept simple on purpose: no DB (300 records fit in memory), plain HTML + Leaflet instead of a React build.
