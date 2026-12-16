"""Short-lived server-side download tokens enforcing the 10-second ad gate."""

from __future__ import annotations

import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field


AD_WAIT_SECONDS = 10.0
TOKEN_TTL_SECONDS = 240.0
MAX_DOWNLOAD_USES = 2


@dataclass
class TokenEntry:
    token: str
    url: str
    mode: str
    format_id: str
    title: str
    created_at: float
    unlock_at: float
    expires_at: float
    uses: int = 0
    prepared_dir: str | None = None
    prepared_file: str | None = None
    prepared_filename: str | None = None
    prepared_mimetype: str | None = None
    job_id: str | None = None
    job_status: str = "idle"
    job_error: str | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)


class DownloadTokenStore:
    """In-memory thread-safe store for ad-gate download tokens."""

    def __init__(
        self,
        wait_seconds: float = AD_WAIT_SECONDS,
        ttl_seconds: float = TOKEN_TTL_SECONDS,
        max_uses: int = MAX_DOWNLOAD_USES,
    ) -> None:
        self.wait_seconds = wait_seconds
        self.ttl_seconds = ttl_seconds
        self.max_uses = max_uses
        self._tokens: dict[str, TokenEntry] = {}
        self._lock = threading.Lock()

    def issue(self, url: str, mode: str, format_id: str, title: str = "") -> dict:
        now = time.monotonic()
        self._prune_expired(now)
        token = secrets.token_urlsafe(32)
        entry = TokenEntry(
            token=token,
            url=url,
            mode=mode,
            format_id=format_id,
            title=title,
            created_at=now,
            unlock_at=now + self.wait_seconds,
            expires_at=now + self.ttl_seconds,
        )
        with self._lock:
            self._tokens[token] = entry
        return {
            "token": token,
            "wait_seconds": int(self.wait_seconds),
        }

    def get(self, token: str) -> TokenEntry | None:
        if not token:
            return None
        with self._lock:
            return self._tokens.get(token)

    def get_by_job_id(self, job_id: str) -> TokenEntry | None:
        if not job_id:
            return None
        now = time.monotonic()
        self._prune_expired(now)
        with self._lock:
            for entry in self._tokens.values():
                if entry.job_id == job_id:
                    return entry
        return None

    def check_unlocked(self, token: str) -> tuple[bool, TokenEntry | None, dict | None, int]:
        """Verify token validity and that the mandatory ad-gate wait has elapsed."""
        now = time.monotonic()
        self._prune_expired(now)
        entry = self.get(token)
        if entry is None:
            return False, None, {"error": "Invalid or expired download token."}, 403

        if now > entry.expires_at:
            self.revoke(token)
            return False, None, {"error": "Download token expired. Please try again."}, 403

        if now < entry.unlock_at:
            remaining = max(0.1, round(entry.unlock_at - now, 1))
            return (
                False,
                entry,
                {
                    "error": f"Please wait {remaining}s for the countdown to finish.",
                    "remaining_seconds": remaining,
                },
                403,
            )

        if entry.uses >= self.max_uses:
            return False, entry, {"error": "Download token has already been used."}, 403

        return True, entry, None, 200

    def revoke(self, token: str) -> None:
        with self._lock:
            entry = self._tokens.pop(token, None)
        if entry and entry.prepared_dir:
            shutil.rmtree(entry.prepared_dir, ignore_errors=True)

    def _prune_expired(self, now: float) -> None:
        expired_entries: list[TokenEntry] = []
        with self._lock:
            expired_keys = [k for k, v in self._tokens.items() if now > v.expires_at]
            for key in expired_keys:
                expired_entries.append(self._tokens.pop(key))
        for entry in expired_entries:
            if entry.prepared_dir:
                shutil.rmtree(entry.prepared_dir, ignore_errors=True)
