"""Extraction layer. Knows nothing about search providers: text in, provenance-tagged fields out."""
import re
from dataclasses import dataclass
from typing import Any
from .parser import parse_hit

CONFIDENCE = {"search_snippet": 0.5, "licensed_vendor": 0.8, "consented_import": 0.9, "manual_verification": 1.0}

@dataclass
class Field:
    value: Any
    source_url: str
    source_type: str  # search_snippet | consented_import | manual_verification
    confidence: float

def extract_from_hit(title: str, snippet: str, source_url: str, universities: list[str], countries: list[str]) -> dict[str, Field]:
    parsed = parse_hit(title, snippet, universities, countries)
    m = re.search(r"Location:\s*([^·|\n]+)", snippet or "")
    if m: parsed["location"] = m.group(1).strip()
    return {k: Field(v, source_url, "search_snippet", CONFIDENCE["search_snippet"])
            for k, v in parsed.items() if v not in (None, "unknown")}  # absence is never recorded as a fact
