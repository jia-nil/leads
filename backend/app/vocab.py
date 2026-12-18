import csv, json
from functools import lru_cache
from pathlib import Path
import pycountry

DATA = Path(__file__).resolve().parent.parent / "data"
ALIASES = {"USA": "United States", "U.S.": "United States", "UK": "United Kingdom", "UAE": "United Arab Emirates", "England": "United Kingdom", "Scotland": "United Kingdom"}

@lru_cache
def vocab() -> dict:
    return json.loads((DATA / "vocab.json").read_text(encoding="utf-8"))

def country_names() -> list[str]:
    return sorted({getattr(c, "common_name", None) or c.name for c in pycountry.countries})

def university_rows() -> list[dict]:
    with open(DATA / "universities.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
