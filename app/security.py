from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from cryptography.fernet import Fernet

# Argon2id: 19 MiB je Prüfung statt 64 MiB bei derselben Laufzeit (t=4 statt t=3).
# Entscheidend, weil eine Klasse gleichzeitig ihr Klassenzugangspasswort einlöst:
# 30 Prüfungen belegen so rund 0,6 GB statt 1,9 GB. Hashes mit den alten Parametern
# prüfen weiterhin (die Werte stehen im Hash) und werden beim nächsten Erfolg ersetzt.
PASSWORD_HASH_PARAMS = {"memory_cost": 19456, "time_cost": 4, "parallelism": 1}
_ph = PasswordHasher(**PASSWORD_HASH_PARAMS)

# Alphabet ohne verwechselbare Zeichen (0/O, 1/I/L)
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, pw_hash: str) -> bool:
    try:
        return _ph.verify(pw_hash, password)
    except Exception:
        return False


def password_needs_rehash(pw_hash: str) -> bool:
    """Ältere Hashes auf die aktuellen Parameter heben, sobald das Passwort stimmt."""
    try:
        return _ph.check_needs_rehash(pw_hash)
    except Exception:
        return False


def gen_code(length: int = 10) -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


def normalize_code(code: str) -> str:
    return code.strip().upper()


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode()).hexdigest()


def _fernet(secret: str) -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())
    return Fernet(key)


def encrypt_code(code: str, secret: str) -> str:
    return _fernet(secret).encrypt(code.encode()).decode()


def decrypt_code(enc: str, secret: str) -> str:
    return _fernet(secret).decrypt(enc.encode()).decode()


def decrypt_secret(enc: str, secret: str) -> str:
    """Nur noch zum Prüfen älterer Sicherungen mit Git-Remote-Tokens."""
    return _fernet(secret).decrypt(enc.encode()).decode()


def encryption_key_check(secret: str) -> str:
    return hmac.new(secret.encode(), b"miniworlds-encryption-key-v1", hashlib.sha256).hexdigest()


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(secret: str, session_token: str) -> str:
    return hmac.new(secret.encode(), (session_token + ":csrf").encode(), hashlib.sha256).hexdigest()


def make_student_token(secret: str, project_id: int, code_hash: str, hours: int) -> str:
    payload = {"pid": project_id, "ch": code_hash[:16], "exp": int(time.time()) + hours * 3600}
    b = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    sig = hmac.new(secret.encode(), b.encode(), hashlib.sha256).hexdigest()
    return f"{b}.{sig}"


def verify_student_token(secret: str, token: str) -> dict | None:
    try:
        b, sig = token.split(".")
        expected = hmac.new(secret.encode(), b.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(b + "=" * (-len(b) % 4)))
        if int(payload["exp"]) < time.time():
            return None
        return payload
    except Exception:
        return None


def external_key(binding: str) -> str:
    """Zweite Runde für Pseudonyme des LTI-Dienstes: auch hier steht nur ein Hash."""
    return hashlib.sha256(("lti-bind\x1f" + binding).encode()).hexdigest()


def verify_lti_assertion(secret: str, token: str) -> dict | None:
    """Prüft die Zusicherung des LTI-Dienstes. Alles steckt im Token selbst (HMAC über base64url-JSON)."""
    if not secret:
        return None
    try:
        body, sig = token.split(".")
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if int(claims["e"]) < time.time():
            return None
        return claims
    except Exception:
        return None


class RateLimiter:
    """Einfacher In-Memory-Limiter (ausreichend für einen einzelnen Prozess)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.time()
        with self._lock:
            dq = self._hits[key]
            while dq and now - dq[0] > window_seconds:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True

    def forgive(self, key: str) -> None:
        """Erfolgreiche Anmeldungen zählen nicht: den eben gebuchten Versuch zurücknehmen."""
        with self._lock:
            if self._hits.get(key):
                self._hits[key].pop()

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


rate_limiter = RateLimiter()
