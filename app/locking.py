"""Gemeinsame Schreibsperre für konsistente Sicherungen von DB und Dateien."""
import asyncio
import fcntl
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

LOCK_POLL_SECONDS = 0.025


class LockTimeout(RuntimeError):
    """Sperre nicht rechtzeitig frei; die Anfrage darf wiederholt werden."""

    message = "Der Server sichert oder wartet gerade. Bitte kurz warten und erneut versuchen."


def _open_lock(settings):
    root = Path(settings.git_root)
    root.mkdir(parents=True, exist_ok=True)
    return (root / ".storage.lock").open("a")


def _timeout(settings) -> float:
    return float(getattr(settings, "lock_timeout_seconds", 30.0))


@contextmanager
def storage_lock(settings, *, exclusive=False):
    with _open_lock(settings) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield


async def _lock_with_deadline(lock, operation: int, timeout: float) -> None:
    """Sperre holen, aber nicht endlos: eine hängende Sicherung soll eine Anfrage
    nicht dauerhaft blockieren, sondern nach kurzer Wartezeit mit 503 enden."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(lock, operation | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise LockTimeout(LockTimeout.message) from None
            await asyncio.sleep(LOCK_POLL_SECONDS)


@asynccontextmanager
async def async_write_lock(settings, *, exclusive=False):
    with _open_lock(settings) as lock:
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        await _lock_with_deadline(lock, operation, _timeout(settings))
        yield


@asynccontextmanager
async def project_write_lock(settings, project_id):
    # Gilt für die ganze Anfrage, einschließlich DB-Commit und anschließendem
    # Git-Commit. Ein eigener Lock vermeidet Rekursion mit gitstore-Locks.
    root = Path(settings.git_root)
    with (root / f".request-project-{project_id}.lock").open("a") as lock:
        await _lock_with_deadline(lock, fcntl.LOCK_EX, _timeout(settings))
        yield
