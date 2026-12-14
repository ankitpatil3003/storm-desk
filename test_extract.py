"""Run: python test_extract.py  (checks the code side of extraction, no LLM needed)."""
from extract import build_record, find_quote, parse_hail, parse_money, parse_rating, parse_wind

ZOO = ("Significant wind damage at the Phoenix Zoo in Tempe in the form of approximately a dozen downed trees "
       "and a couple of large zoo light displays blown over. The damage caused the closure of the zoo for "
       "approximately four days with an estimated $300,000 worth of damage. Wind gusts were estimated upwards "
       "of 70 mph. Timing estimated from radar. No injuries reported.")

raw = {  # what a model might send back, including sloppy bits
    "event_type": {"value": "Thunderstorm Wind", "quote": "Significant wind damage at the Phoenix Zoo"},
    "deaths": {"value": 0, "quote": "No injuries reported."},           # wrong: must be dropped
    "injuries": {"value": 0, "quote": "no injuries reported"},          # case differs: fixed to exact span
    "property_damage_usd": {"value": 300000, "quote": "an estimated $300,000 worth of damage"},
    "hail_size_in": {"value": 1.0, "quote": "quarter size hail"},       # not in text: dropped
    "wind_speed_mph": {"value": 70, "quote": "Wind gusts were estimated upwards of 70 mph."},
    "tornado_rating": {"value": None, "quote": None},
    "damaged": [{"value": "trees", "quote": "approximately a dozen downed trees"},
                {"value": "other", "quote": "a couple of large zoo light displays blown over"},
                {"value": "cars", "quote": "Phoenix Zoo"}],              # bad category: dropped
    "summary": "Winds of 70 mph downed trees at the Phoenix Zoo.",
}
r = build_record("EXAMPLE-1", ZOO, raw)
assert r["deaths"] == {"value": None, "quote": None}, r["deaths"]
assert r["injuries"] == {"value": 0, "quote": "No injuries reported"}, r["injuries"]
assert r["property_damage_usd"]["value"] == 300000
assert r["hail_size_in"]["value"] is None
assert r["wind_speed_mph"]["value"] == 70
assert [d["value"] for d in r["damaged"]] == ["trees", "other"]

assert parse_wind("Outflow winds of up to 39 to 48 knots") == 55
assert parse_wind("Wind gusts were estimated at 55-60 mph") == 60
assert parse_wind("gusts up to 65 miles per hour") == 65
assert parse_hail("hail ranging from half dollar size to golfball size") == 1.75
assert parse_hail("from two inches in diameter to as large as six inches in diameter") == 6
assert parse_hail("golf ball to DVD-size") == 4.75
assert parse_hail("3/4 inch hail") == 0.75
assert parse_money("it had cost $ 5.0M") == 5_000_000
assert parse_money("$25K") == 25_000
assert parse_rating("rated EF-U (Unknown)") == "EFU"
assert parse_rating("An EF-2 tornado") == "EF2"
assert find_quote("made up words", ZOO) is None

assert parse_money("Damage estimates may have exceeded 5 million") == 5_000_000
assert parse_money("5 million people") is None
print("ok")
