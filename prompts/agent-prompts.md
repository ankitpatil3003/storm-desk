# Prompts I gave my AI agent (Claude Code)

Verbatim, in order. The LLM prompts used by the app itself live in `extract.py` and `app.py`.

1. > okay i have this assignment from united risk company for next round of my interview i need to complete it in around 4 hours so starting, understand the task and build a plan, before that should i upload the task information to the git repo or not, if specifically mentioned not to include details on assignment then please add them in gitignore, but if the details of assignment make seen for tha task to be explained then commit them

   Agent read the PDF + CSV, proposed a plan, recommended committing the CSV and gitignoring the brief PDF.

2. > Start the plan

   Chose Groq free tier (asked by agent) for event type / damaged / summary; numbers parsed by code.

3. > key added in .env, run the extraction

   Default model was gone from Groq (404); agent listed the key's models and switched to `openai/gpt-oss-120b` (reasoning effort low).
