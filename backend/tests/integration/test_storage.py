"""Integration tests for S3-protocol storage against a real MinIO container.

Spins MinIO with testcontainers, then exercises the full direct-upload path:
presign a PUT, upload bytes straight to the store, HEAD-verify, presign a GET,
download, and delete. Also proves the actual-size guard rejects an oversize
object. Requires Docker; skipped otherwise.
"""

from __future__ import annotations

import shutil
import subprocess
import time

import boto3
import httpx
import pytest
import pytest_asyncio
from botocore.config import Config

from app.core.config import Settings
from app.core.errors import NotFoundError, ValidationError
from app.services.upload_service import UploadService
from app.storage.s3_storage import S3Storage


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return (
            subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode
            == 0
        )
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _docker_available(), reason="Docker daemon not available"
)


@pytest.fixture(scope="session")
def minio_endpoint():
    from testcontainers.core.container import DockerContainer

    container = (
        DockerContainer("minio/minio:latest")
        .with_env("MINIO_ROOT_USER", "minioadmin")
        .with_env("MINIO_ROOT_PASSWORD", "minioadmin")
        .with_command("server /data")
        .with_exposed_ports(9000)
    )
    container.start()
    host = container.get_container_host_ip()
    port = container.get_exposed_port(9000)
    endpoint = f"http://{host}:{port}"

    ready = False
    for _ in range(60):
        try:
            if httpx.get(f"{endpoint}/minio/health/live", timeout=1).status_code == 200:
                ready = True
                break
        except Exception:
            pass
        time.sleep(0.5)
    if not ready:
        container.stop()
        raise RuntimeError("MinIO did not become ready in time")

    yield endpoint
    container.stop()


def _admin_client(endpoint: str):
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id="minioadmin",
        aws_secret_access_key="minioadmin",
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def _settings(endpoint: str, max_bytes: int = 10_485_760) -> Settings:
    return Settings(
        s3_endpoint=endpoint,
        s3_bucket="receipts",
        s3_access_key="minioadmin",
        s3_secret_key="minioadmin",
        s3_region="us-east-1",
        s3_max_upload_bytes=max_bytes,
    )


@pytest_asyncio.fixture
async def service(minio_endpoint):
    admin = _admin_client(minio_endpoint)
    try:
        admin.create_bucket(Bucket="receipts")
    except Exception:
        pass  # already exists across tests in the session
    settings = _settings(minio_endpoint)
    yield UploadService(S3Storage(settings), settings)


async def test_full_upload_download_delete_round_trip(service):
    payload = b"\xff\xd8\xff\xe0fake-jpeg-bytes-for-the-round-trip"
    ticket = await service.create_upload_ticket("user-rt", "image/jpeg", len(payload))

    async with httpx.AsyncClient() as hc:
        put = await hc.put(
            ticket.upload_url, content=payload, headers={"Content-Type": "image/jpeg"}
        )
        assert put.status_code == 200, (put.status_code, put.text)

        info = await service.verify_object(ticket.key)
        assert info.size == len(payload)
        assert info.content_type == "image/jpeg"

        download_url = await service.download_url(ticket.key)
        got = await hc.get(download_url)
        assert got.status_code == 200
        assert got.content == payload

    await service.delete(ticket.key)
    with pytest.raises(NotFoundError):
        await service.verify_object(ticket.key)


async def test_actual_size_guard_rejects_oversize_object(minio_endpoint):
    admin = _admin_client(minio_endpoint)
    try:
        admin.create_bucket(Bucket="receipts")
    except Exception:
        pass
    # Tiny ceiling so a normal upload trips the actual-size guard on verify.
    settings = _settings(minio_endpoint, max_bytes=10)
    svc = UploadService(S3Storage(settings), settings)

    payload = b"this-body-is-definitely-more-than-ten-bytes"
    ticket = await svc.create_upload_ticket("user-big", "image/png", size=5)
    async with httpx.AsyncClient() as hc:
        put = await hc.put(
            ticket.upload_url, content=payload, headers={"Content-Type": "image/png"}
        )
        assert put.status_code == 200

    # Presigned PUT does not bind size, so the upload succeeded — but the
    # HEAD-based guard catches the real (oversize) object.
    with pytest.raises(ValidationError):
        await svc.verify_object(ticket.key)

    await svc.delete(ticket.key)
