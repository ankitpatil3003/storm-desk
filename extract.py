"""Turn storm_reports.csv into records.jsonl.

The LLM (Groq free tier) only proposes {value, quote} pairs. Code then:
  - keeps a quote only if it is word-for-word in the report (else value and quote -> null),
  - derives every number from the quote itself (knots x 1.15, $K/$M, named hail sizes, EF rating),
so a model never invents or computes a value. Raw LLM output is cached in llm_cache.json,
so re-running needs no key once the cache is full.

    python extract.py            # call Groq for uncached reports, then write records.jsonl
"""
import csv, json, os, re, sys, time, urllib.request, urllib.error
from pathlib import Path

HERE = Path(__file__).parent
CSV, CACHE, OUT = HERE / "storm_reports.csv", HERE / "llm_cache.json", HERE / "records.jsonl"

EVENT_TYPES = ["Avalanche", "Blizzard", "Coastal Flood", "Debris Flow", "Drought", "Dust Storm",
               "Excessive Heat", "Extreme Cold/Wind Chill", "Flash Flood", "Flood", "Hail", "Heat",
               "Heavy Rain", "Heavy Snow", "High Wind", "Ice Storm", "Lightning", "Rip Current",
               "Strong Wind", "Thunderstorm Wind", "Tornado", "Wildfire", "Winter Storm"]
DAMAGED = ["homes", "mobile homes", "businesses", "schools", "churches", "farm buildings", "vehicles",
           "trees", "power lines", "roads", "bridges", "crops", "boats", "other"]
FIELDS = ["event_type", "deaths", "injuries", "property_damage_usd", "hail_size_in",
          "wind_speed_mph", "tornado_rating"]

# NOAA hail size names -> inches
HAIL_NAMES = {"pea": .25, "halfinch": .5, "marble": .5, "mothball": .5, "penny": .75, "nickel": .88,
              "quarter": 1.0, "halfdollar": 1.25, "walnut": 1.5, "pingpong": 1.5, "golfball": 1.75,
              "golf": 1.75, "hen egg": 2.0, "henegg": 2.0, "egg": 2.0, "tennisball": 2.5,
              "baseball": 2.75, "teacup": 3.0, "grapefruit": 4.0, "softball": 4.5, "dvd": 4.75, "cd": 4.75}
WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "half": .5, "a half": .5}
NUM = r"\b(\d+/\d+|\d+(?:,\d{3})*(?:\.\d+)?|" + "|".join(WORD_NUM) + r")"

PROMPT = """You extract facts from NOAA storm reports. Reply with JSON: {"records": [ ... ]}, one object per report, each starting with "id" (copied from the input).
Each field is {"value": ..., "quote": ...}. "quote" = the shortest span copied EXACTLY, character for character, from that report that states the value. A quote is ONE contiguous span: never use "..." or join separate pieces. If the report does not state it, value and quote are both null. Never guess or infer from typical events.
Fields:
- event_type: exactly one of %s (never any other label), and never null: every report is one of these types. Quote the words that show what happened (e.g. "A broken power pole was reported" for wind damage). Pick the event the report is mainly about, using NOAA meanings:
  Thunderstorm Wind = damaging/severe winds from thunderstorms (downburst, outflow, squall line, "severe wind event" in warm season, gusts with storms);
  Wind damage or gusts from late spring to early autumn (or at night, or with any storm mention) is almost always Thunderstorm Wind; use High/Strong Wind only when the wind clearly is not from thunderstorms;
  High Wind = non-thunderstorm (pressure-gradient, winter, mountain) winds of 58 mph or more; Strong Wind = non-thunderstorm wind below 58 mph that caused damage;
  Hail = report is about hail (even if it also caused injuries or damage); Tornado = tornado/landspout/waterspout on land;
  Flash Flood = rapid flooding within hours of heavy rain (water rescues, washed-out roads, street/creek flooding); Flood = slower river/stream above flood stage or prolonged flooding;
  Heavy Rain = rainfall amounts without flood impacts; Coastal Flood = tidal/surge flooding at the coast; Debris Flow = mudslide/landslide/rockslide;
  Heavy Snow = snow totals; Winter Storm = mixed snow/sleet/ice event with impacts; Blizzard = blowing snow with very low visibility and strong winds; Ice Storm = freezing rain/ice accretion;
  Excessive Heat = heat that killed or hurt people or extreme heat warnings; Heat = above-normal heat otherwise; Extreme Cold/Wind Chill = dangerous cold or wind chill;
  Wildfire = wildfire/brush fire; Lightning = lightning strike damage or injury; Rip Current = rip current drownings/rescues.
- deaths: integer, people killed (drowned, fatalities, pronounced dead...). 0 only if the report explicitly says no deaths/fatalities. "No injuries" says nothing about deaths.
- injuries: integer, people injured. 0 only if the report explicitly says no injuries.
- property_damage_usd: number, only if a dollar amount of damage/cost is written. Quote must contain the amount.
- hail_size_in: largest hail; quote must contain the size words (e.g. "golf ball size", "3.50 inches in diameter").
- wind_speed_mph: highest wind speed stated (any gust/sustained/estimated); quote must contain the number and its unit.
- tornado_rating: overall rating as written, like "EF2"; quote must contain it.
- damaged: list of {"value", "quote"}, value one of %s; one entry per kind of thing damaged, destroyed, downed, flooded or blocked. [] if none.
- summary: one plain sentence, max 30 words, only facts from the report.
""" % (EVENT_TYPES, DAMAGED)


def load_reports():
    with open(CSV, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def find_quote(q, text):
    """Return the exact span of `text` that `q` refers to, or None. Tolerates case/whitespace/edge punctuation."""
    if not q or not isinstance(q, str):
        return None
    q = q.strip().strip('"“”')
    if q in text:
        return q
    words = re.findall(r"\w+|[^\w\s]", q)
    while words and not re.match(r"\w", words[-1]):  # drop trailing punctuation the model may add
        words.pop()
    if not words:
        return None
    m = re.search(r"\s*".join(map(re.escape, words)), text, re.I)
    return m.group(0) if m else None


def to_num(s):
    s = s.lower().replace(",", "")
    if s in WORD_NUM:
        return WORD_NUM[s]
    if "/" in s:
        a, b = s.split("/")
        return int(a) / int(b)
    return float(s)


def parse_money(q):
    m = re.search(r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(million|thousand|billion|[KMB]\b)?", q, re.I)
    if not m and re.search(r"damage|cost|loss", q, re.I):  # "damage estimates exceeded 5 million"
        m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(million|billion|thousand)\b", q, re.I)
    if not m:
        return None
    mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}
    return int(round(to_num(m.group(1)) * mult.get((m.group(2) or "").lower(), 1)))


def parse_wind(q):
    """Highest speed in the quote, in mph. Ranges like '55-60 mph' count the top end."""
    best = None
    for m in re.finditer(NUM + r"(?:\s*(?:-|to|and)\s*" + NUM + r")?\s*(mph|miles per hour|knots?|kts?)\b", q, re.I):
        v = max(to_num(x) for x in m.groups()[:2] if x)
        if m.group(3).lower().startswith("k"):
            v *= 1.15
        best = v if best is None else max(best, v)
    return None if best is None else int(round(best))


def parse_hail(q):
    sizes = [max(to_num(x) for x in m.groups() if x)
             for m in re.finditer(NUM + r"(?:\s*(?:-|to)\s*" + NUM + r")?\s*(?:inch|inches|in\.|\")", q, re.I)]
    flat = re.sub(r"[\s\-]", "", q.lower())
    sizes += [v for k, v in HAIL_NAMES.items() if k.replace(" ", "") in flat]
    return max(sizes) if sizes else None


def parse_rating(q):
    m = re.search(r"\bEF\s*-?\s*([0-5U])\b", q, re.I)
    return "EF" + m.group(1).upper() if m else None


ZERO_TOPIC = {"deaths": r"death|fatal|kill|died|dead", "injuries": r"injur|hurt"}


def parse_count(field, v, q):
    """Deaths/injuries: trust the model's integer, but 0 needs an explicit 'no ...' about that same topic."""
    try:
        v = int(v)
    except (TypeError, ValueError):
        return None
    if v < 0 or (v == 0 and not (re.search(r"\b(no|none|zero|not|without|nor|0)\b", q, re.I)
                                 and re.search(ZERO_TOPIC[field], q, re.I))):
        return None
    return v


NULL = {"value": None, "quote": None}
ALIASES = {"extreme heat": "Excessive Heat", "thunderstorm winds": "Thunderstorm Wind", "wind chill": "Extreme Cold/Wind Chill"}


def build_record(rid, text, raw):
    rec = {"id": rid}
    for f in FIELDS:
        pair = raw.get(f) or {}
        q = find_quote(pair.get("quote"), text) if isinstance(pair, dict) else None
        v = None
        if q:
            if f == "event_type":
                name = ALIASES.get(str(pair.get("value")).lower(), str(pair.get("value")))
                v = next((t for t in EVENT_TYPES if t.lower() == name.lower()), None)
            elif f in ("deaths", "injuries"):
                v = parse_count(f, pair.get("value"), q)
            elif f == "property_damage_usd":
                v = parse_money(q)
            elif f == "hail_size_in":
                v = parse_hail(q)
            elif f == "wind_speed_mph":
                v = parse_wind(q)
            elif f == "tornado_rating":
                v = parse_rating(q)
        rec[f] = {"value": v, "quote": q} if v is not None else dict(NULL)
    seen, dmg = set(), []
    for d in raw.get("damaged") or []:
        q = find_quote(d.get("quote"), text) if isinstance(d, dict) else None
        if q and d.get("value") in DAMAGED and (d["value"], q) not in seen:
            seen.add((d["value"], q))
            dmg.append({"value": d["value"], "quote": q})
    rec["damaged"] = dmg
    summ = raw.get("summary")
    summ = summ.get("value") if isinstance(summ, dict) else summ  # model sometimes wraps it like the other fields
    rec["summary"] = summ.strip() if isinstance(summ, str) and summ.strip() else None
    return rec


def load_env():
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


USAGE = [0]  # tokens used this run, to compare against the free daily limit


def groq(messages, json_mode=True):
    """Call Groq; when a model's free daily quota is used up, fall back to the next model."""
    load_env()
    models = [os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"), "qwen/qwen3.8-27b"]
    for i, model in enumerate(dict.fromkeys(models)):
        try:
            return _groq(model, messages, json_mode)
        except RuntimeError as e:
            if "per day" not in str(e) or i == len(set(models)) - 1:
                raise


def _groq(model, messages, json_mode):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError("GROQ_API_KEY missing: put it in .env (see README)")
    body = {"model": model, "messages": messages, "temperature": 0,
            "max_completion_tokens": 8000}
    if body["model"].startswith("openai/gpt-oss"):
        body["reasoning_effort"] = os.environ.get("GROQ_REASONING", "medium")
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    req = urllib.request.Request("https://api.groq.com/openai/v1/chat/completions", json.dumps(body).encode(),
                                 {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                                  "User-Agent": "storm-desk"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                d = json.loads(r.read())
                USAGE[0] += d.get("usage", {}).get("total_tokens", 0)
                return d["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")
            if e.code == 429 and "per day" not in msg:
                wait = float(e.headers.get("retry-after") or 20)
                print(f"  rate limited, waiting {wait:.0f}s")
                time.sleep(wait + 1)
                continue
            raise RuntimeError(f"Groq error {e.code}: {msg[:300]}")
    raise RuntimeError("Groq kept rate-limiting; re-run later (progress is cached)")


def ask_llm(chunk):
    """Raw model output per id. A batch the model botches (bad JSON) is retried in halves, down to one report."""
    user = "\n\n".join(f"id: {r['id']}\nstate: {r['state']}, date: {r['date']}\nreport: {r['text']}" for r in chunk)
    try:
        out = json.loads(groq([{"role": "system", "content": PROMPT}, {"role": "user", "content": user}]))
    except (RuntimeError, json.JSONDecodeError) as e:
        if "json_validate_failed" not in str(e) and not isinstance(e, json.JSONDecodeError):
            raise
        if len(chunk) == 1:
            print(f"  model could not produce JSON for {chunk[0]['id']}; skipped")
            return {}
        half = len(chunk) // 2
        return {**ask_llm(chunk[:half]), **ask_llm(chunk[half:])}
    # a record cut off mid-way (no summary) is not kept, so a re-run asks again
    got = {}
    for r in out.get("records", []):
        rid = r.get("id") if isinstance(r, dict) else None
        rid = rid.get("value") if isinstance(rid, dict) else rid  # model sometimes wraps the id too
        if isinstance(rid, str) and "summary" in r:
            got[rid] = r
    if len(chunk) == 1 and not got and out.get("records"):  # single report: id may be left out
        got = {chunk[0]["id"]: out["records"][0]}
    return {r["id"]: got[r["id"]] for r in chunk if r["id"] in got}


def main(batch=4, limit=None):
    reports = load_reports()
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    todo = [r for r in reports[:limit] if r["id"] not in cache]
    for i in range(0, len(todo), batch):
        cache.update(ask_llm(todo[i:i + batch]))
        CACHE.write_text(json.dumps(cache, indent=1), encoding="utf-8")
        print(f"LLM {min(i + batch, len(todo))}/{len(todo)}")
    # repair pass: model chose an event type but gave no usable quote -> ask only for the quote
    for r in reports:
        et = cache.get(r["id"], {}).get("event_type")
        name = et.get("value") if isinstance(et, dict) else et
        if isinstance(name, str) and name and not (isinstance(et, dict) and find_quote(et.get("quote"), r["text"])):
            q = json.loads(groq([{"role": "user", "content":
                f'Report:\n{r["text"]}\n\nThis report is classified as "{name}". Copy the shortest contiguous span, '
                f'EXACTLY as written in the report, that shows this (what happened). Reply JSON {{"quote": "..."}}.'}]))
            cache[r["id"]]["event_type"] = {"value": name, "quote": q.get("quote")}
            CACHE.write_text(json.dumps(cache, indent=1), encoding="utf-8")
            print(f"  event type quote for {r['id']}: {q.get('quote')!r}"[:150])
    missing = [r["id"] for r in reports if r["id"] not in cache]
    if missing:
        print("not extracted yet (re-run):", missing)
    dropped = 0
    with open(OUT, "w", encoding="utf-8") as f:
        for r in reports:
            if r["id"] in cache:
                raw = cache[r["id"]]
                rec = build_record(r["id"], r["text"], raw)
                dropped += sum(1 for k in FIELDS if isinstance(raw.get(k), dict) and raw[k].get("value") is not None
                               and rec[k]["value"] is None)
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"tokens used this run: {USAGE[0]}")
    print(f"wrote {OUT.name}; {dropped} model values dropped (quote not verbatim or value not in quote)")


if __name__ == "__main__":
    try:
        main(limit=int(sys.argv[1]) if len(sys.argv) > 1 else None)  # e.g. `python extract.py 32` to try a prompt
    except RuntimeError as e:
        sys.exit(str(e))
