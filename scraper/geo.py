"""Map free-text job locations ("IN KA BANGALORE", "Hinjewadi, Pune") to known
Indian cities from docs/cities.json (shared with the web UI for distances)."""
import json
import re
from pathlib import Path

CITIES = json.loads((Path(__file__).resolve().parent.parent / "docs" / "cities.json").read_text())
# Longest aliases first so "navi mumbai" wins over "mumbai", "greater noida" over "noida".
_ALIASES = sorted(((a, name) for name, c in CITIES.items() for a in c["aka"]), key=lambda x: -len(x[0]))
_RX = [(re.compile(r"(?<![a-z])" + re.escape(a) + r"(?![a-z])"), name) for a, name in _ALIASES]


def cities_in(text):
    """Distinct city names mentioned in text, in order of appearance."""
    t = (text or "").lower()
    hits = []
    for rx, name in _RX:
        m = rx.search(t)
        if m:
            hits.append((m.start(), name))
            t = t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():]  # don't re-match inside
    seen, out = set(), []
    for _, name in sorted(hits):
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out
