"""Mongo-backed job queue.

``claim`` is the crux: a single ``find_one_and_update`` atomically selects the
oldest due job — either ``queued`` and past its ``available_at``, or
``processing`` with a lapsed ``locked_until`` (a crashed worker's job) — flips it
to ``processing`` under a fresh lease, and bumps ``attempts``. Because it is one
atomic op, two workers can never claim the same job.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.indexes import JOBS
from app.models.job import Job
from app.queue.base import JobQueue


class MongoJobQueue(JobQueue):
    def __init__(self, db: AsyncIOMotorDatabase, *, default_max_attempts: int = 5) -> None:
        self._col = db[JOBS]
        self._default_max_attempts = default_max_attempts

    @staticmethod
    def _to_doc(job: Job) -> dict:
        doc = job.model_dump()
        doc["_id"] = doc.pop("id")
        return doc

    @staticmethod
    def _from_doc(doc: dict) -> Job:
        data = dict(doc)
        data["id"] = data.pop("_id")
        return Job(**data)

    async def enqueue(
        self, job_type: str, payload: dict, *, available_in: int = 0
    ) -> Job:
        job = Job(
            type=job_type,
            payload=payload,
            max_attempts=self._default_max_attempts,
            available_at=datetime.now(UTC) + timedelta(seconds=available_in),
        )
        await self._col.insert_one(self._to_doc(job))
        return job

    async def claim(self, job_types: list[str], *, lease_seconds: int) -> Job | None:
        now = datetime.now(UTC)
        doc = await self._col.find_one_and_update(
            {
                "type": {"$in": job_types},
                "$or": [
                    {"status": "queued", "available_at": {"$lte": now}},
                    {"status": "processing", "locked_until": {"$lt": now}},
                ],
            },
            {
                "$set": {
                    "status": "processing",
                    "locked_until": now + timedelta(seconds=lease_seconds),
                    "updated_at": now,
                },
                "$inc": {"attempts": 1},
            },
            sort=[("available_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        return self._from_doc(doc) if doc else None

    async def complete(self, job_id: str) -> None:
        await self._col.update_one(
            {"_id": job_id},
            {"$set": {"status": "done", "locked_until": None, "updated_at": datetime.now(UTC)}},
        )

    async def requeue(self, job_id: str, error: str, *, available_in: int) -> None:
        now = datetime.now(UTC)
        await self._col.update_one(
            {"_id": job_id},
            {
                "$set": {
                    "status": "queued",
                    "available_at": now + timedelta(seconds=available_in),
                    "locked_until": None,
                    "last_error": error,
                    "updated_at": now,
                }
            },
        )

    async def mark_failed(self, job_id: str, error: str) -> None:
        await self._col.update_one(
            {"_id": job_id},
            {
                "$set": {
                    "status": "failed",
                    "locked_until": None,
                    "last_error": error,
                    "updated_at": datetime.now(UTC),
                }
            },
        )
