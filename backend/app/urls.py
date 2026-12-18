from urllib.parse import urlparse, unquote

def normalize_linkedin_url(raw: str) -> str | None:
    """Canonical https://www.linkedin.com/in/<slug>; None if not a profile URL."""
    try:
        p = urlparse(raw.strip())
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return None
    parts = [x for x in unquote(p.path).split("/") if x]
    if len(parts) < 2 or parts[0].lower() != "in":
        return None
    return f"https://www.linkedin.com/in/{parts[1].lower()}"
