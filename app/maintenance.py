"""Periodische Wartung außerhalb der HTTP-Verarbeitung."""
import fcntl
from pathlib import Path

from .retention import maybe_retention
from .locking import storage_lock
from .yearly import maybe_yearly_reset


def run_maintenance(session_factory, settings):
    # Prozessübergreifend: mehrere Uvicorn-Worker dürfen nicht parallel löschen.
    lock_path = Path(settings.git_root) / ".maintenance.lock"
    with storage_lock(settings, exclusive=True), lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        with session_factory() as db:
            from datetime import timedelta

            from .audit import log_audit
            from .models import ApiKey, CodeAttempt, utcnow
            db.query(CodeAttempt).filter(CodeAttempt.expires_at < utcnow()).delete(synchronize_session=False)
            # Abgelaufene Schlüssel bleiben eine Weile sichtbar („abgelaufen“), danach weg.
            cutoff = utcnow() - timedelta(days=settings.api_key_retention_days)
            purged = db.query(ApiKey).filter(ApiKey.expires_at < cutoff).delete(synchronize_session=False)
            if purged:
                log_audit(db, "system", "system", "api_keys_purged", meta={"count": purged})
            db.commit()
            maybe_yearly_reset(db)
            maybe_retention(db, settings)
