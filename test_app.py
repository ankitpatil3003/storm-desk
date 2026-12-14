"""Run: python test_app.py  (no LLM needed). Checks the text-mention rule used for damage questions."""
from app import mention_hits

r = {"text": "Numerous schools were closed. Gust measured at Texas Tech University. Damage on Spring Hill School Road. "
             "School buses were damaged."}
got = mention_hits(r, ["school", "university"])
assert got == ["Numerous schools were closed.", "School buses were damaged."], got
print("ok")
