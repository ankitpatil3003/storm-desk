# Prompts I gave my AI agent (Claude Code)

Verbatim, in order. The LLM prompts used by the app itself live in `extract.py` and `app.py`.

1. > okay i have this assignment from united risk company for next round of my interview i need to complete it in around 4 hours so starting, understand the task and build a plan, before that should i upload the task information to the git repo or not, if specifically mentioned not to include details on assignment then please add them in gitignore, but if the details of assignment make seen for tha task to be explained then commit them

   Agent read the PDF + CSV, proposed a plan, recommended committing the CSV and gitignoring the brief PDF.

2. > Start the plan

   Chose Groq free tier (asked by agent) for event type / damaged / summary; numbers parsed by code.

3. > key added in .env, run the extraction

   Default model was gone from Groq (404); agent listed the key's models and switched to `openai/gpt-oss-120b` (reasoning effort low).

4. > how far along is the extraction  /  > ok let me know when it finishes  /  > how far is it now?

   Status checks while the run worked. What the agent did meanwhile, from the results:
   - First 32-report trial: hail labelled Thunderstorm Wind, truncated batches. Fixed with NOAA type definitions in the
     prompt, report date/state as context, batches of 4, only complete records cached, bad-JSON batches split and retried.
   - Hit gpt-oss-120b's free daily limit (200k tokens) at 161/300; finished on qwen/qwen3.8-27b. `groq()` now falls
     back to qwen automatically on a daily-limit error.
   - 15 records had no event type (qwen returned a bare string). Added a repair pass that asks only for the exact quote.
   - Code-side fixes from dropped values: "0 fatalities" counts as an explicit zero, "Extreme Heat" -> Excessive Heat,
     "damage ... 5 million" without "$" parses.
   - Spot-checked 20 random records against the text; tested 10 questions end to end (incl. "insurance claims" and
     "storms in 2019" -> "Not in the data").

5. > next step  /  > yes  (push to GitHub)

   Agent checked the README one-command start (`uv run app.py`), added "known gaps", pushed after asking.

6. > fix the school damage search before I record

   "Show me" damage questions now also search the report text; text-only hits are listed separately as "mentions"
   (lowercase words only, so "Texas Tech University" or "School Road" don't count). Count questions stay on records.

7. > fix all before i start recording also, give me a recording script and what to do on the app homepage

   Added group-by ranking ("Which state had the most tornadoes?" -> Texas and Illinois, 6 each) computed in Python.
   Did not re-run the qwen half on gpt-oss: only 33 of 100 daily requests left, needed for the demo.
   New honest gap for the video: path length is in the text but not an extracted field.
