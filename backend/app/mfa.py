"""Two-factor authentication helpers: encrypted TOTP secrets, replay-proof verification, single-use recovery codes."""
import base64, hashlib, hmac, os, secrets, time
import pyotp
from cryptography.fernet import Fernet

def _fernet() -> Fernet:
    key = os.environ.get("MFA_ENCRYPTION_KEY") or os.environ.get("JWT_SECRET", "dev-only-change-me")   # set MFA_ENCRYPTION_KEY so rotating JWT_SECRET does not lock users out
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("mfa:" + key).encode()).digest()))

def encrypt(s: str) -> str: return _fernet().encrypt(s.encode()).decode()
def decrypt(s: str) -> str: return _fernet().decrypt(s.encode()).decode()
def new_secret() -> str: return pyotp.random_base32()
def provisioning_uri(secret: str, email: str) -> str: return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Global Student Finder")

def verify_totp(secret: str, code: str, last_step: int | None) -> int | None:
    """Returns the accepted 30-second step, or None. Allows one step of clock drift either way; a step can be used only once."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    if len(code) != 6: return None
    t, cur = pyotp.TOTP(secret), int(time.time() // 30)
    for step in (cur - 1, cur, cur + 1):
        if hmac.compare_digest(t.at(step * 30), code) and (last_step is None or step > last_step): return step
    return None

def recovery_codes(n: int = 10) -> list[str]: return ["-".join(secrets.token_hex(2) for _ in range(3)) for _ in range(n)]
def hash_code(c: str) -> str: return hashlib.sha256(c.strip().lower().encode()).hexdigest()
