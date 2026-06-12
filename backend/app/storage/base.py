"""Object storage abstraction.

The ``ObjectStorage`` contract is intentionally small and provider-neutral so
MinIO (local), Cloudflare R2, and AWS S3 stay interchangeable. Uploads and
downloads happen *directly* between the client and the store via presigned
URLs — bytes never flow through the API process.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class ObjectInfo:
    """Metadata for a stored object (from a HEAD request)."""

    key: str
    size: int
    content_type: str | None


class ObjectStorage(ABC):
    @abstractmethod
    async def ping(self) -> bool:
        """Return True iff the storage backend is reachable and credentialed."""

    @abstractmethod
    async def presign_upload(
        self, key: str, content_type: str, expires_in: int
    ) -> str:
        """A presigned PUT URL that pins ``Content-Type`` for a direct upload."""

    @abstractmethod
    async def presign_download(self, key: str, expires_in: int) -> str:
        """A presigned GET URL for a time-limited direct download."""

    @abstractmethod
    async def stat_object(self, key: str) -> ObjectInfo:
        """HEAD an object. Raises ``NotFoundError`` if it does not exist."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Delete an object. Idempotent: deleting a missing key is a no-op."""

    @abstractmethod
    async def get_bytes(self, key: str) -> bytes:
        """Download an object's bytes. Raises ``NotFoundError`` if missing."""
