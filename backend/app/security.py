import hashlib, hmac, os, secrets, time
import jwt

def _secret() -> str:
    return os.environ.get("JWT_SECRET", "dev-only-change-me")

def assert_production_ready():
    """Refuses to boot a production deployment with a guessable signing secret."""
    if os.environ.get("ENVIRONMENT") != "production": return
    secret = os.environ.get("JWT_SECRET", "")
    if len(secret) < 32 or secret in ("dev-only-change-me", "change-me-to-a-long-random-string"):
        raise RuntimeError("Refusing to start: set JWT_SECRET to a random value of at least 32 characters")

def hash_password(p: str) -> str:
    salt = secrets.token_hex(16)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', p.encode(), salt.encode(), 200_000).hex()}"

def verify_password(p: str, stored: str) -> bool:
    salt, h = stored.split("$")
    return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", p.encode(), salt.encode(), 200_000).hex(), h)

def make_token(uid: int, role: str, minutes: int = 480, ver: int = 0, purpose: str | None = None) -> str:
    claims = {"sub": str(uid), "role": role, "ver": ver, "exp": time.time() + minutes * 60, **({"purpose": purpose} if purpose else {})}
    return jwt.encode(claims, _secret(), "HS256")

def decode_token(t: str) -> dict:
    return jwt.decode(t, _secret(), algorithms=["HS256"])
