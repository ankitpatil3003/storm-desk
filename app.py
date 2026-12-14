# /// script
# requires-python = ">=3.10"
# dependencies = ["fastapi", "uvicorn"]
# ///
"""Storm Desk API + page.  Start:  uv run app.py   (or: pip install fastapi uvicorn && python app.py)

How a question is answered:
  1. The LLM (Groq) turns the question into a JSON plan: intent + filters. It never sees numbers to add up.
  2. Python filters records.jsonl and does every count / total / max itself.
  3. Every answer carries the report ids and the exact quotes it used; no match -> "not in the data".
Without a key (or if Groq fails) the app falls back to plain keyword search over the report texts.
"""
import csv, datetime, json, re, webbrowser
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel

from extract import CSV, DAMAGED, EVENT_TYPES, OUT, groq

HERE = Path(__file__).parent
NUMERIC = {"deaths": "deaths", "injuries": "injuries", "property_damage_usd": "property damage ($)",
           "hail_size_in": "hail size (inches)", "wind_speed_mph": "wind speed (mph)"}


def load():
    meta = {r["id"]: r for r in csv.DictReader(open(CSV, encoding="utf-8"))}
    rows = []
    for line in open(OUT, encoding="utf-8"):
        rec = json.loads(line)
        m = meta[rec["id"]]
        rec.update(state=m["state"], county=m["county"], date=m["date"], time=m["time"], text=m["text"],
                   lat=float(m["lat"]) if m["lat"] else None, lon=float(m["lon"]) if m["lon"] else None)
        rows.append(rec)
    return rows


RECORDS = load()
STATES = sorted({r["state"] for r in RECORDS})

PLAN_PROMPT = f"""You turn an insurance underwriter's question about a set of 300 US storm reports (all from 2025) into a JSON query plan. Do not answer the question yourself.
Each report has: id, state, county, date (YYYY-MM-DD), event_type, deaths, injuries, property_damage_usd, hail_size_in, wind_speed_mph, tornado_rating (EF0-EF5/EFU), damaged (list), and free text.
Return JSON:
{{"intent": "count" | "sum" | "max" | "min" | "list" | "unanswerable",
  "field": one of {list(NUMERIC)} or null (needed for sum/max/min),
  "event_types": subset of {EVENT_TYPES} (all types that fit, e.g. "flooding" -> Flood and Flash Flood) or [],
  "states": subset of {STATES} or [],
  "county": string or null,
  "date_from": "YYYY-MM-DD" or null, "date_to": "YYYY-MM-DD" or null,
  "tornado_ratings": like ["EF3","EF4"] or [],
  "damaged": subset of {DAMAGED} or [],
  "conditions": [{{"field": numeric field, "op": ">"|">="|"<"|"<="|"=", "value": number}}],
  "keywords": words to search in the report text, ONLY for topics no field above covers (e.g. "power outage", "school"), else [],
  "group_by": "state" | "county" | "event_type" | "month" | null,
  "reason": short reason if unanswerable}}
Rules: "how many reports/storms/events" -> count. "how many people died/were injured", "total" -> sum. "biggest/largest/highest/worst/most" -> max with the matching field. "show me/list/which/where" -> list.
"Which state/county/type/month had the most X" or "X per state" -> group_by that, with intent count (number of reports) or sum (people/dollars, with field).
Use "unanswerable" when the question needs information these reports cannot hold (other years, forecasts, insurance claims, population, opinions, anything not about storm reports)."""

SYNONYMS = {"died": "deaths", "killed": "deaths", "fatalities": "deaths", "injured": "injuries",
            "hail": "hail_size_in", "wind": "wind_speed_mph", "damage": "property_damage_usd"}


def fallback_plan(q):
    words = [w for w in re.findall(r"[a-z]{4,}", q.lower()) if w not in
             {"show", "reports", "report", "storms", "storm", "which", "where", "what", "were", "with", "that",
              "there", "about", "from", "many", "list", "have", "they", "this", "were", "when", "find", "tell"}]
    return {"intent": "list", "keywords": words, "fallback": True}


def matches(r, p):
    if p.get("event_types") and r["event_type"]["value"] not in p["event_types"]:
        return False
    if p.get("states") and r["state"] not in p["states"]:
        return False
    if p.get("county") and p["county"].lower() not in r["county"].lower():
        return False
    if p.get("date_from") and r["date"] < p["date_from"]:
        return False
    if p.get("date_to") and r["date"] > p["date_to"]:
        return False
    if p.get("tornado_ratings") and r["tornado_rating"]["value"] not in p["tornado_ratings"]:
        return False
    if p.get("damaged") and not {d["value"] for d in r["damaged"]} & set(p["damaged"]):
        return False
    for c in p.get("conditions") or []:
        v = (r.get(c.get("field")) or {}).get("value") if c.get("field") in NUMERIC else None
        if v is None:
            return False
        ops = {">": v > c["value"], ">=": v >= c["value"], "<": v < c["value"], "<=": v <= c["value"], "=": v == c["value"]}
        if not ops.get(c.get("op"), False):
            return False
    return True


# words that point to each damage category in the report text (for "show me" questions)
DAMAGE_WORDS = {"schools": ["school", "university", "college", "campus"], "churches": ["church"],
                "homes": ["home", "house", "residence"], "mobile homes": ["mobile home", "manufactured home", "trailer"],
                "businesses": ["business", "store", "restaurant", "motel", "hotel"],
                "farm buildings": ["barn", "outbuilding", "grain bin", "silo"], "vehicles": ["vehicle", "car", "truck"],
                "trees": ["tree"], "power lines": ["power line", "powerline", "power pole", "utility pole", "power outage"],
                "roads": ["road", "highway", "interstate"], "bridges": ["bridge"], "crops": ["crop", "corn", "wheat", "cotton"],
                "boats": ["boat"]}
STREET = r"(?!\w*\s+(?:Road|Rd|Street|St|Lane|Ln|Drive|Dr|Avenue|Ave)\b)"  # "School Road" is a name, not a school


def mention_hits(r, words):
    """Sentences that mention any of `words` as a common noun: lowercase ("schools were closed"), or capitalised only
    at the start of a sentence. "Texas Tech University" or "High School Hill" are names, not damage."""
    sents = re.split(r"(?<=[.!?])\s+", r["text"])
    pats = [re.compile(r"(?:\b" + re.escape(w) + r"|^" + re.escape(w.capitalize()) + r")" + STREET) for w in words]
    return [s for s in sents if any(pt.search(s) for pt in pats)]


def keyword_hits(r, kws):
    """Sentences of the report text containing any keyword (word-start match, so 'flood' finds 'flooding')."""
    sents = re.split(r"(?<=[.!?])\s+", r["text"])
    return [s for s in sents if any(re.search(r"\b" + re.escape(k), s, re.I) for k in kws)]


def source(r, p, field=None, kw_sents=None):
    """The exact words from report r that made it match plan p."""
    qs = [r[field]["quote"]] if field else []
    if p.get("event_types"):
        qs.append(r["event_type"]["quote"])
    if p.get("tornado_ratings"):
        qs.append(r["tornado_rating"]["quote"])
    qs += [d["quote"] for d in r["damaged"] if d["value"] in (p.get("damaged") or [])]
    qs += [r[c["field"]]["quote"] for c in p.get("conditions") or [] if c.get("field") in NUMERIC]
    qs += kw_sents or []
    qs = [q for q in qs if q] or [r["event_type"]["quote"]]  # nothing filtered on: show what kind of event it was
    return {"id": r["id"], "quotes": list(dict.fromkeys(q for q in qs if q))}


def row(r):
    return {"id": r["id"], "date": r["date"], "state": r["state"], "county": r["county"], "lat": r["lat"],
            "lon": r["lon"], "event_type": r["event_type"]["value"], "summary": r["summary"], "text": r["text"],
            **{k: r[k]["value"] for k in [*NUMERIC, "tornado_rating"]},
            "damaged": sorted({d["value"] for d in r["damaged"]})}


def fmt(field, v):
    if field == "property_damage_usd":
        return f"${v:,.0f}"
    if field == "hail_size_in":
        return f"{v:g} inches"
    if field == "wind_speed_mph":
        return f"{v:g} mph"
    return f"{v:g}"


def describe(p):
    bits = []
    if p.get("event_types"):
        bits.append(" / ".join(p["event_types"]))
    bits.append("reports")
    if p.get("states"):
        bits.append("in " + ", ".join(p["states"]))
    if p.get("county"):
        bits.append(f"in {p['county']} County")
    if p.get("tornado_ratings"):
        bits.append("rated " + "/".join(p["tornado_ratings"]))
    if p.get("damaged"):
        bits.append("that damaged " + " or ".join(p["damaged"]))
    if p.get("date_from") or p.get("date_to"):
        bits.append(f"dated {p.get('date_from') or 'start'} to {p.get('date_to') or 'end'}")
    for c in p.get("conditions") or []:
        bits.append(f"with {NUMERIC.get(c.get('field'), c.get('field'))} {c.get('op')} {c.get('value')}")
    if p.get("keywords"):
        bits.append("mentioning " + " / ".join(f'"{k}"' for k in p["keywords"]))
    return "all reports" if bits == ["reports"] else " ".join(bits)


GROUPS = {"state": lambda r: r["state"], "county": lambda r: f"{r['county']}, {r['state']}",
          "event_type": lambda r: r["event_type"]["value"] or "Unknown", "month": lambda r: datetime.date.fromisoformat(r["date"]).strftime("%B %Y")}


def grouped(p, sel, field, what, out):
    """Rank groups by number of reports, or by the total of `field`. Ties at the top are all named."""
    key, totals, members = GROUPS[p["group_by"]], {}, {}
    for r in sel:
        v = 1 if field is None else r[field]["value"]
        if v is None:
            continue
        g = key(r)
        totals[g] = totals.get(g, 0) + v
        members.setdefault(g, []).append(r)
    if not totals:
        out["answer"] = f"Not in the data: none of the {what} state {NUMERIC[field]}."
        return out
    ranked = sorted(totals.items(), key=lambda kv: -kv[1])
    top = [g for g, v in ranked if v == ranked[0][1]]
    unit = (lambda v: f"{v} report{'s' if v != 1 else ''}") if field is None else (lambda v: f"{fmt(field, v)} {NUMERIC[field].split(' (')[0]}" if field != "property_damage_usd" else fmt(field, v))
    label = {"state": "State", "county": "County", "event_type": "Event type", "month": "Month"}[p["group_by"]]
    scope = "" if what == "all reports" else f" in {what}"
    measure = (what.replace("all ", "") if field is None else NUMERIC[field].split(" (")[0] + scope)
    out["answer"] = (f"{label} with the most {measure}: {' and '.join(top)} ({unit(ranked[0][1])}). "
                     f"Next: " + ", ".join(f"{g} ({unit(v)})" for g, v in ranked[len(top):len(top) + 4]) + ".").replace(" Next: .", "")
    used = [r for g in top for r in members[g]]
    out["sources"] = [source(r, p, field) for r in used]
    out["rows"] = [row(r) for r in used]
    out["groups"] = [{"group": g, "value": v} for g, v in ranked]
    return out


def answer(question):
    try:
        p = json.loads(groq([{"role": "system", "content": PLAN_PROMPT}, {"role": "user", "content": question}]))
    except Exception:  # no key, network or rate limit: still useful as a text search
        p = fallback_plan(question)
    intent, field, kws = p.get("intent"), p.get("field"), [k for k in p.get("keywords") or [] if k]
    out = {"plan": p, "sources": [], "rows": []}
    if intent == "unanswerable":
        out["answer"] = "Not in the data. " + (p.get("reason") or "These storm reports don't cover that.")
        return out

    hits = {}
    for r in RECORDS:
        if matches(r, p):
            if kws:
                s = keyword_hits(r, kws)
                if not s:
                    continue
                hits[r["id"]] = s
            else:
                hits[r["id"]] = None
    sel = [r for r in RECORDS if r["id"] in hits]
    what = describe(p)
    note = " (keyword search only: the question parser is offline)" if p.get("fallback") else ""

    # "show me" + damage type: also search the report texts, but report those matches separately
    mentions = []
    if intent == "list" and p.get("damaged"):
        words = [w for d in p["damaged"] for w in DAMAGE_WORDS.get(d, [])]
        loose = {**p, "damaged": []}
        for r in RECORDS:
            if r["id"] not in hits and matches(r, loose):
                ms = mention_hits(r, words) if words else []
                if ms and (not kws or keyword_hits(r, kws)):
                    mentions.append((r, ms))
    if mentions:
        topic = " or ".join(p["damaged"])
        found = f"{len(sel)} {what}" if sel else f"No reports record damage to {topic}"
        out["answer"] = (f"{found}. {len(mentions)} more mention {topic} in the text "
                         f"(listed after them; read the highlighted words to judge).{note}")
        out["sources"] = [source(r, p, kw_sents=hits[r["id"]]) for r in sel] + [{"id": r["id"], "quotes": ms, "mention": True} for r, ms in mentions]
        out["rows"] = [row(r) for r in sel] + [row(r) for r, _ in mentions]
        if len(sel) == 1:
            out["answer"] = out["answer"].replace(" reports", " report", 1)
        return out

    if not sel:
        out["answer"] = f"Not in the data: no {what} found.{note}"
        return out

    if p.get("group_by") in GROUPS and intent in ("count", "sum", "max", "list"):
        return grouped(p, sel, field if field in NUMERIC and intent != "count" else None, what, out)

    if intent in ("sum", "max", "min") and field in NUMERIC:
        known = [r for r in sel if r[field]["value"] is not None]
        silent = len(sel) - len(known)
        if not known:
            out["answer"] = f"Not in the data: none of the {len(sel)} {what} state {NUMERIC[field]}."
            out["rows"] = [row(r) for r in sel]
            return out
        tail = f" The other {silent} don't mention {NUMERIC[field].split(' (')[0]}." if silent else ""
        if intent == "sum":
            total = sum(r[field]["value"] for r in known)
            out["answer"] = f"Total {NUMERIC[field]}: {fmt(field, total)}, from {len(known)} {what.replace('all ', '')} that state it.{tail}"
            used = sorted(known, key=lambda r: -r[field]["value"])
        else:
            pick = (max if intent == "max" else min)(r[field]["value"] for r in known)
            used = [r for r in known if r[field]["value"] == pick]
            word = "Highest" if intent == "max" else "Lowest"
            out["answer"] = (f"{word} {NUMERIC[field]} among {what}: {fmt(field, pick)} "
                             f"({', '.join(r['id'] + ', ' + r['county'] + ', ' + r['state'] for r in used)}).{tail}")
        out["sources"] = [source(r, p, field) for r in used]
        out["rows"] = [row(r) for r in used]
        return out

    if intent == "count":
        out["answer"] = f"{len(sel)} {what}.{note}"
    else:
        out["answer"] = f"Found {len(sel)} {what}.{note}"
    if len(sel) == 1:
        out["answer"] = out["answer"].replace(" reports", " report", 1)
    out["sources"] = [source(r, p, kw_sents=hits[r["id"]]) for r in sel]
    out["rows"] = [row(r) for r in sel]
    return out


app = FastAPI(title="Storm Desk")


class Ask(BaseModel):
    question: str


@app.post("/api/ask")
def ask(body: Ask):
    q = body.question.strip()[:500]
    return answer(q) if q else {"answer": "Type a question first.", "sources": [], "rows": []}


@app.get("/api/reports")
def reports():
    return [row(r) for r in RECORDS]


@app.get("/")
def index():
    return FileResponse(HERE / "static" / "index.html")


if __name__ == "__main__":
    import uvicorn
    webbrowser.open("http://127.0.0.1:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000)
