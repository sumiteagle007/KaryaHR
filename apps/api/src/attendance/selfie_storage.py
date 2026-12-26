"""Signed selfie upload grants and object storage for attendance punches."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from src.core.config import settings
from src.core.exceptions import ConflictError, ForbiddenError, ValidationError
from src.core.redis import AuthVersionStore

SELFIE_MAX_BYTES = 2 * 1024 * 1024
SELFIE_CONTENT_TYPE = "image/webp"
SELFIE_TTL_SECONDS = 300
_DEV_ENVS = frozenset({"development", "dev", "test", "local"})


def selfie_object_key(tenant_id: uuid.UUID, object_id: uuid.UUID) -> str:
    return f"tenants/{tenant_id}/attendance-selfies/{object_id}.webp"


def assert_selfie_key_shape(tenant_id: uuid.UUID, s3_key: str) -> None:
    prefix = f"tenants/{tenant_id}/attendance-selfies/"
    if not s3_key.startswith(prefix) or not s3_key.endswith(".webp"):
        raise ValidationError("Selfie object key is invalid.", code="SELFIE_KEY_INVALID")
    object_part = s3_key[len(prefix) : -5]
    try:
        uuid.UUID(object_part)
    except ValueError as exc:
        raise ValidationError("Selfie object key is invalid.", code="SELFIE_KEY_INVALID") from exc


def _is_dev_env() -> bool:
    return settings.app_env.strip().lower() in _DEV_ENVS


def _local_path(s3_key: str) -> Path:
    root = Path(settings.selfie_storage_dir).resolve()
    path = (root / s3_key).resolve()
    if root not in path.parents and path != root:
        raise ValidationError("Selfie object key is invalid.", code="SELFIE_KEY_INVALID")
    return path


def _s3_client():  # type: ignore[no-untyped-def]
    import boto3

    region = settings.s3_region.strip() or settings.ses_region
    return boto3.client("s3", region_name=region)


async def issue_selfie_upload(
    *,
    auth_store: AuthVersionStore,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
) -> tuple[str, str, int]:
    object_id = uuid.uuid4()
    s3_key = selfie_object_key(tenant_id, object_id)
    grant = json.dumps(
        {
            "tenant_id": str(tenant_id),
            "employee_id": str(employee_id),
            "s3_key": s3_key,
            "content_type": SELFIE_CONTENT_TYPE,
            "max_bytes": SELFIE_MAX_BYTES,
        }
    )
    await auth_store.store_selfie_grant(
        tenant_id, s3_key, grant, ttl_seconds=SELFIE_TTL_SECONDS
    )

    if settings.s3_upload_bucket.strip():
        upload_url = _s3_client().generate_presigned_url(
            "put_object",
            Params={
                "Bucket": settings.s3_upload_bucket.strip(),
                "Key": s3_key,
                "ContentType": SELFIE_CONTENT_TYPE,
                "ContentLength": SELFIE_MAX_BYTES,
            },
            ExpiresIn=SELFIE_TTL_SECONDS,
            HttpMethod="PUT",
        )
        return s3_key, str(upload_url), SELFIE_TTL_SECONDS

    if not _is_dev_env():
        await auth_store.clear_selfie_grant(tenant_id, s3_key)
        raise ConflictError(
            "Selfie storage is not configured for this environment.",
            code="SELFIE_STORAGE_UNAVAILABLE",
        )

    upload_url = (
        f"{settings.api_v1_prefix}/attendance/selfies/upload"
        f"?key={s3_key}"
    )
    return s3_key, upload_url, SELFIE_TTL_SECONDS


async def store_local_selfie_bytes(
    *,
    auth_store: AuthVersionStore,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    s3_key: str,
    content_type: str | None,
    body: bytes,
) -> None:
    if settings.s3_upload_bucket.strip() or not _is_dev_env():
        raise ConflictError(
            "Local selfie upload is available only when object storage is unset in development.",
            code="SELFIE_STORAGE_UNAVAILABLE",
        )
    await _assert_grant(auth_store, tenant_id, employee_id, s3_key)
    if (content_type or "").split(";")[0].strip().lower() != SELFIE_CONTENT_TYPE:
        raise ValidationError("Selfie uploads must be image/webp.", code="SELFIE_CONTENT_TYPE")
    if not body or len(body) > SELFIE_MAX_BYTES:
        raise ValidationError("Selfie exceeds the 2 MB upload limit.", code="SELFIE_TOO_LARGE")
    if len(body) < 12 or body[0:4] != b"RIFF" or body[8:12] != b"WEBP":
        raise ValidationError("Selfie file is not a valid WebP image.", code="SELFIE_INVALID_WEBP")
    path = _local_path(s3_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


async def assert_punch_selfie(
    *,
    auth_store: AuthVersionStore,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    s3_key: str,
) -> None:
    await _assert_grant(auth_store, tenant_id, employee_id, s3_key)
    if settings.s3_upload_bucket.strip():
        client = _s3_client()
        try:
            head = client.head_object(Bucket=settings.s3_upload_bucket.strip(), Key=s3_key)
        except Exception as exc:
            raise ForbiddenError(
                "Selfie object was not found for this upload grant.",
                code="SELFIE_OBJECT_MISSING",
            ) from exc
        size = int(head.get("ContentLength") or 0)
        content_type = str(head.get("ContentType") or "")
        if size <= 0 or size > SELFIE_MAX_BYTES:
            raise ValidationError("Selfie exceeds the 2 MB upload limit.", code="SELFIE_TOO_LARGE")
        if content_type.split(";")[0].strip().lower() != SELFIE_CONTENT_TYPE:
            raise ValidationError("Selfie uploads must be image/webp.", code="SELFIE_CONTENT_TYPE")
        try:
            obj = client.get_object(
                Bucket=settings.s3_upload_bucket.strip(),
                Key=s3_key,
                Range="bytes=0-15",
            )
            header = obj["Body"].read(16)
        except Exception as exc:
            raise ForbiddenError(
                "Selfie object was not found for this upload grant.",
                code="SELFIE_OBJECT_MISSING",
            ) from exc
        if len(header) < 12 or header[0:4] != b"RIFF" or header[8:12] != b"WEBP":
            raise ValidationError("Selfie file is not a valid WebP image.", code="SELFIE_INVALID_WEBP")
    elif _is_dev_env():
        path = _local_path(s3_key)
        if not path.is_file():
            raise ForbiddenError(
                "Selfie object was not found for this upload grant.",
                code="SELFIE_OBJECT_MISSING",
            )
        size = path.stat().st_size
        if size <= 0 or size > SELFIE_MAX_BYTES:
            raise ValidationError("Selfie exceeds the 2 MB upload limit.", code="SELFIE_TOO_LARGE")
    else:
        raise ConflictError(
            "Selfie storage is not configured for this environment.",
            code="SELFIE_STORAGE_UNAVAILABLE",
        )
    await auth_store.clear_selfie_grant(tenant_id, s3_key)


async def _assert_grant(
    auth_store: AuthVersionStore,
    tenant_id: uuid.UUID,
    employee_id: uuid.UUID,
    s3_key: str,
) -> None:
    assert_selfie_key_shape(tenant_id, s3_key)
    raw = await auth_store.get_selfie_grant(tenant_id, s3_key)
    if raw is None:
        raise ForbiddenError(
            "Selfie upload grant is missing or expired.",
            code="SELFIE_GRANT_INVALID",
        )
    payload = json.loads(raw)
    if (
        payload.get("tenant_id") != str(tenant_id)
        or payload.get("employee_id") != str(employee_id)
        or payload.get("s3_key") != s3_key
    ):
        raise ForbiddenError(
            "Selfie upload grant does not belong to this employee.",
            code="SELFIE_GRANT_INVALID",
        )
