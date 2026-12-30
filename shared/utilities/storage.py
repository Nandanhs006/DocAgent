import json
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import boto3

from shared.config.settings import Settings


class StorageAdapter(ABC):
    @abstractmethod
    def put_object(
        self,
        bucket: str,
        key: str,
        body: bytes,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> str:
        """Store bytes and return s3:// URI."""

    @abstractmethod
    def get_object(self, bucket: str, key: str) -> bytes:
        """Fetch raw object bytes."""

    @abstractmethod
    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        """Return metadata for an object."""

    @abstractmethod
    def exists(self, bucket: str, key: str) -> bool:
        """Check whether an object exists."""


class LocalStorageAdapter(StorageAdapter):
    """Filesystem-backed S3 emulation for local multi-process development."""

    def __init__(self, base_dir: str) -> None:
        self.root = Path(base_dir) / "s3"
        self.root.mkdir(parents=True, exist_ok=True)

    def _object_path(self, bucket: str, key: str) -> Path:
        safe_key = key.lstrip("/").replace("\\", "/")
        return self.root / bucket / safe_key

    def _meta_path(self, bucket: str, key: str) -> Path:
        obj = self._object_path(bucket, key)
        return obj.parent / f".{obj.name}.meta.json"

    def put_object(
        self,
        bucket: str,
        key: str,
        body: bytes,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> str:
        path = self._object_path(bucket, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(body)
        os.replace(tmp, path)

        meta = {
            "bucket": bucket,
            "key": key,
            "content_type": content_type,
            "size_bytes": len(body),
            "metadata": metadata or {},
        }
        meta_path = self._meta_path(bucket, key)
        meta_tmp = meta_path.with_suffix(".tmp")
        meta_tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(meta_tmp, meta_path)
        return f"s3://{bucket}/{key}"

    def get_object(self, bucket: str, key: str) -> bytes:
        path = self._object_path(bucket, key)
        if not path.exists():
            raise FileNotFoundError(f"Object not found: s3://{bucket}/{key}")
        return path.read_bytes()

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        meta_path = self._meta_path(bucket, key)
        if meta_path.exists():
            return json.loads(meta_path.read_text(encoding="utf-8"))
        path = self._object_path(bucket, key)
        if not path.exists():
            raise FileNotFoundError(f"Object not found: s3://{bucket}/{key}")
        return {
            "bucket": bucket,
            "key": key,
            "content_type": "application/octet-stream",
            "size_bytes": path.stat().st_size,
            "metadata": {},
        }

    def exists(self, bucket: str, key: str) -> bool:
        return self._object_path(bucket, key).exists()


class S3StorageAdapter(StorageAdapter):
    """Amazon S3 adapter (also works against LocalStack via endpoint_url)."""

    def __init__(self, settings: Settings) -> None:
        kwargs: dict[str, Any] = {"region_name": settings.aws_region}
        if settings.cloud_mode == "localstack" and settings.aws_endpoint_url:
            kwargs["endpoint_url"] = settings.aws_endpoint_url
            kwargs["aws_access_key_id"] = settings.aws_access_key_id or "test"
            kwargs["aws_secret_access_key"] = settings.aws_secret_access_key or "test"
        self.client = boto3.client("s3", **kwargs)

    def put_object(
        self,
        bucket: str,
        key: str,
        body: bytes,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> str:
        self.client.put_object(
            Bucket=bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
            Metadata=metadata or {},
        )
        return f"s3://{bucket}/{key}"

    def get_object(self, bucket: str, key: str) -> bytes:
        resp = self.client.get_object(Bucket=bucket, Key=key)
        return resp["Body"].read()

    def head_object(self, bucket: str, key: str) -> dict[str, Any]:
        resp = self.client.head_object(Bucket=bucket, Key=key)
        return {
            "bucket": bucket,
            "key": key,
            "content_type": resp.get("ContentType", "application/octet-stream"),
            "size_bytes": resp.get("ContentLength", 0),
            "metadata": resp.get("Metadata", {}),
        }

    def exists(self, bucket: str, key: str) -> bool:
        try:
            self.head_object(bucket, key)
            return True
        except Exception:
            return False


def build_storage_adapter(settings: Settings) -> StorageAdapter:
    if settings.cloud_mode == "local":
        return LocalStorageAdapter(settings.local_cloud_dir)
    return S3StorageAdapter(settings)
