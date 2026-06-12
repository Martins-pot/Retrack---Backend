"""Job-queue abstraction.

Defining the queue as an interface keeps the Mongo-backed implementation behind
a seam, so a Redis/SQS-backed queue can replace it later without touching
producers or workers. Delivery is at-least-once: ``claim`` leases a job, the
worker must ``complete`` it, and a crash simply lets the lease lapse so another
worker re-claims it.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.models.job import Job


class JobQueue(ABC):
    @abstractmethod
    async def enqueue(
        self, job_type: str, payload: dict, *, available_in: int = 0
    ) -> Job:
        """Add a job, optionally delayed by ``available_in`` seconds."""

    @abstractmethod
    async def claim(self, job_types: list[str], *, lease_seconds: int) -> Job | None:
        """Atomically lease the next due job (or a job with a lapsed lease)."""

    @abstractmethod
    async def complete(self, job_id: str) -> None:
        """Mark a job done."""

    @abstractmethod
    async def requeue(self, job_id: str, error: str, *, available_in: int) -> None:
        """Return a job to the queue for a later retry."""

    @abstractmethod
    async def mark_failed(self, job_id: str, error: str) -> None:
        """Dead-letter a job that has exhausted its attempts."""
