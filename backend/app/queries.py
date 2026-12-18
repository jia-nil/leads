import itertools
from .vocab import vocab

def generate_queries(universities: list[dict], countries: list[str], degrees=None, fields=None, years=None):
    """Lazy, data-driven query stream. Order: university x degree/year, then country x field, then country-only."""
    v = {**vocab(), **{k: x for k, x in (('degrees', degrees), ('fields', fields), ('years', years)) if x}}
    base = 'site:linkedin.com/in/'
    for u in universities:
        yield f'{base} "Indian" "student" "{u["name"]}"'
        for d, y in itertools.product(v["degrees"], v["years"]):
            yield f'{base} "India" "{d}" "{u["name"]}" "{y}"'
        for f in v["fields"]:
            yield f'{base} "{f}" "{u["name"]}" "Indian"'
    for c in countries:
        yield f'{base} "Indian" "student" "{c}"'
        for d in v["degrees"]:
            yield f'{base} "India" "{d} student" "{c}"'
