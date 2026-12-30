import json
import os
import time
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3

from shared.config.settings import Settings
from shared.schemas.documents import QueueMessage, SNSEnvelope


class EventBusAdapter(ABC):
    @abstractmethod
    def publish_event(
        self,
        topic_name: str,
        payload: dict[str, Any],
        subject: str = "ObjectCreated",
        attributes: dict[str, str] | None = None,
    ) -> str:
        """Publish an event to SNS (fan-out to subscribed SQS queues). Returns message_id."""

    @abstractmethod
    def receive_messages(
        self,
        queue_name: str,
        max_messages: int = 5,
        wait_time_seconds: int = 1,
    ) -> list[QueueMessage]:
        """Receive messages from SQS queue honoring visibility timeout."""

    @abstractmethod
    def delete_message(self, queue_name: str, receipt_handle: str) -> None:
        """Acknowledge and remove processed message from queue."""

    @abstractmethod
    def send_to_dlq(self, dlq_name: str, body: str, reason: str = "") -> str:
        """Move message explicitly to DLQ with failure metadata."""

    @abstractmethod
    def queue_depth(self, queue_name: str) -> int:
        """Return approximate message count in queue."""

    @abstractmethod
    def list_dlq_messages(self, dlq_name: str, limit: int = 50) -> list[dict[str, Any]]:
        """Peek DLQ messages for observability."""


class LocalFileEventBusAdapter(EventBusAdapter):
    """
    File-backed SNS -> SQS + DLQ broker for local multi-process dev.
    Supports topic fan-out subscriptions, visibility timeouts, receive counts,
    and automatic dead-letter redrive once max_receive_count is exceeded.
    """

    def __init__(
        self,
        base_dir: str,
        *,
        visibility_timeout: int = 60,
        max_receive_count: int = 3,
        subscriptions: dict[str, list[str]] | None = None,
        dlq_name: str = "document-processing-dlq",
    ) -> None:
        self.root = Path(base_dir)
        self.topics_dir = self.root / "sns"
        self.queues_dir = self.root / "sqs"
        self.visibility_timeout = visibility_timeout
        self.max_receive_count = max_receive_count
        self.dlq_name = dlq_name
        self.subscriptions = subscriptions or {
            "document-upload-topic": ["document-processing-queue"]
        }
        self.topics_dir.mkdir(parents=True, exist_ok=True)
        self.queues_dir.mkdir(parents=True, exist_ok=True)
        for queues in self.subscriptions.values():
            for q in queues:
                self._queue_dir(q).mkdir(parents=True, exist_ok=True)
        self._queue_dir(self.dlq_name).mkdir(parents=True, exist_ok=True)

    def _queue_dir(self, queue_name: str) -> Path:
        d = self.queues_dir / queue_name
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _atomic_write(self, target: Path, data: dict[str, Any]) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
        os.replace(tmp, target)

    def subscribe(self, topic_name: str, queue_name: str) -> None:
        targets = self.subscriptions.setdefault(topic_name, [])
        if queue_name not in targets:
            targets.append(queue_name)
        self._queue_dir(queue_name)

    def publish_event(
        self,
        topic_name: str,
        payload: dict[str, Any],
        subject: str = "ObjectCreated",
        attributes: dict[str, str] | None = None,
    ) -> str:
        message_id = str(uuid.uuid4())
        envelope = SNSEnvelope(
            message_id=message_id,
            topic_arn=f"arn:aws:sns:local:000000000000:{topic_name}",
            subject=subject,
            message=json.dumps(payload, default=str),
            attributes=attributes or {},
        )
        envelope_json = envelope.model_dump_json()

        # Persist topic log for audit/replay visibility
        topic_log = self.topics_dir / topic_name / f"{int(time.time() * 1000)}_{message_id}.json"
        topic_log.parent.mkdir(parents=True, exist_ok=True)
        topic_log.write_text(envelope_json, encoding="utf-8")

        # Fan-out to every subscribed queue
        for queue_name in self.subscriptions.get(topic_name, []):
            msg_record = {
                "message_id": message_id,
                "body": envelope_json,
                "receive_count": 0,
                "visible_after": 0.0,
                "receipt_handle": "",
                "created_at": datetime.now(UTC).isoformat(),
                "attributes": attributes or {},
            }
            fname = f"{int(time.time() * 1000000)}_{message_id}.json"
            self._atomic_write(self._queue_dir(queue_name) / fname, msg_record)
        return message_id

    def receive_messages(
        self,
        queue_name: str,
        max_messages: int = 5,
        wait_time_seconds: int = 1,
    ) -> list[QueueMessage]:
        qdir = self._queue_dir(queue_name)
        deadline = time.monotonic() + max(0, wait_time_seconds)
        while True:
            now = time.time()
            received: list[QueueMessage] = []
            files = sorted(f for f in qdir.iterdir() if f.suffix == ".json" and not f.name.startswith("."))
            for path in files:
                if len(received) >= max_messages:
                    break
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                except (FileNotFoundError, PermissionError, json.JSONDecodeError):
                    continue

                if raw.get("visible_after", 0.0) > now:
                    continue

                receive_count = int(raw.get("receive_count", 0)) + 1
                if queue_name != self.dlq_name and receive_count > self.max_receive_count:
                    self.send_to_dlq(
                        self.dlq_name,
                        raw["body"],
                        reason=f"Exceeded maxReceiveCount ({self.max_receive_count})",
                    )
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    continue

                receipt = f"{path.name}|{uuid.uuid4().hex}"
                raw["receive_count"] = receive_count
                raw["receipt_handle"] = receipt
                raw["visible_after"] = now + self.visibility_timeout
                try:
                    self._atomic_write(path, raw)
                except OSError:
                    continue

                received.append(
                    QueueMessage(
                        message_id=raw["message_id"],
                        receipt_handle=receipt,
                        body=raw["body"],
                        receive_count=receive_count,
                        attributes=raw.get("attributes", {}),
                    )
                )

            if received or time.monotonic() >= deadline:
                return received
            time.sleep(0.1)

    def delete_message(self, queue_name: str, receipt_handle: str) -> None:
        fname = receipt_handle.split("|", 1)[0]
        target = self._queue_dir(queue_name) / fname
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass

    def release_message(self, queue_name: str, receipt_handle: str, delay_seconds: float = 0.0) -> None:
        """Make a message visible again immediately or after backoff delay."""
        fname = receipt_handle.split("|", 1)[0]
        target = self._queue_dir(queue_name) / fname
        if not target.exists():
            return
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            raw["visible_after"] = time.time() + max(0.0, delay_seconds)
            self._atomic_write(target, raw)
        except (OSError, json.JSONDecodeError):
            pass

    def send_to_dlq(self, dlq_name: str, body: str, reason: str = "") -> str:
        message_id = str(uuid.uuid4())
        record = {
            "message_id": message_id,
            "body": body,
            "reason": reason,
            "failed_at": datetime.now(UTC).isoformat(),
            "receive_count": 1,
            "visible_after": 0.0,
        }
        fname = f"{int(time.time() * 1000000)}_{message_id}.json"
        self._atomic_write(self._queue_dir(dlq_name) / fname, record)
        return message_id

    def queue_depth(self, queue_name: str) -> int:
        qdir = self._queue_dir(queue_name)
        return sum(1 for f in qdir.iterdir() if f.suffix == ".json" and not f.name.startswith("."))

    def list_dlq_messages(self, dlq_name: str, limit: int = 50) -> list[dict[str, Any]]:
        qdir = self._queue_dir(dlq_name)
        files = sorted(
            (f for f in qdir.iterdir() if f.suffix == ".json" and not f.name.startswith(".")),
            reverse=True,
        )[:limit]
        items: list[dict[str, Any]] = []
        for f in files:
            try:
                items.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return items


class AWSSNSSQSAdapter(EventBusAdapter):
    """Amazon SNS + SQS adapter (supports both AWS and LocalStack)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        kwargs: dict[str, Any] = {"region_name": settings.aws_region}
        if settings.cloud_mode == "localstack" and settings.aws_endpoint_url:
            kwargs["endpoint_url"] = settings.aws_endpoint_url
            kwargs["aws_access_key_id"] = settings.aws_access_key_id or "test"
            kwargs["aws_secret_access_key"] = settings.aws_secret_access_key or "test"
        self.sns = boto3.client("sns", **kwargs)
        self.sqs = boto3.client("sqs", **kwargs)

    def _queue_url(self, queue_name: str) -> str:
        if queue_name == self.settings.sqs_queue_name and self.settings.sqs_queue_url:
            return self.settings.sqs_queue_url
        if queue_name == self.settings.sqs_dlq_name and self.settings.sqs_dlq_url:
            return self.settings.sqs_dlq_url
        return self.sqs.get_queue_url(QueueName=queue_name)["QueueUrl"]

    def publish_event(
        self,
        topic_name: str,
        payload: dict[str, Any],
        subject: str = "ObjectCreated",
        attributes: dict[str, str] | None = None,
    ) -> str:
        msg_attrs = {
            k: {"DataType": "String", "StringValue": str(v)} for k, v in (attributes or {}).items()
        }
        resp = self.sns.publish(
            TopicArn=self.settings.sns_topic_arn,
            Subject=subject,
            Message=json.dumps(payload, default=str),
            MessageAttributes=msg_attrs,
        )
        return resp["MessageId"]

    def receive_messages(
        self,
        queue_name: str,
        max_messages: int = 5,
        wait_time_seconds: int = 1,
    ) -> list[QueueMessage]:
        resp = self.sqs.receive_message(
            QueueUrl=self._queue_url(queue_name),
            MaxNumberOfMessages=min(max_messages, 10),
            WaitTimeSeconds=wait_time_seconds,
            AttributeNames=["ApproximateReceiveCount"],
            MessageAttributeNames=["All"],
        )
        messages: list[QueueMessage] = []
        for m in resp.get("Messages", []):
            attrs = m.get("Attributes", {})
            messages.append(
                QueueMessage(
                    message_id=m["MessageId"],
                    receipt_handle=m["ReceiptHandle"],
                    body=m["Body"],
                    receive_count=int(attrs.get("ApproximateReceiveCount", 1)),
                    attributes=attrs,
                )
            )
        return messages

    def delete_message(self, queue_name: str, receipt_handle: str) -> None:
        self.sqs.delete_message(
            QueueUrl=self._queue_url(queue_name),
            ReceiptHandle=receipt_handle,
        )

    def send_to_dlq(self, dlq_name: str, body: str, reason: str = "") -> str:
        resp = self.sqs.send_message(
            QueueUrl=self._queue_url(dlq_name),
            MessageBody=json.dumps(
                {
                    "body": body,
                    "reason": reason,
                    "failed_at": datetime.now(UTC).isoformat(),
                }
            ),
        )
        return resp["MessageId"]

    def queue_depth(self, queue_name: str) -> int:
        resp = self.sqs.get_queue_attributes(
            QueueUrl=self._queue_url(queue_name),
            AttributeNames=["ApproximateNumberOfMessages"],
        )
        return int(resp.get("Attributes", {}).get("ApproximateNumberOfMessages", 0))

    def list_dlq_messages(self, dlq_name: str, limit: int = 50) -> list[dict[str, Any]]:
        resp = self.sqs.receive_message(
            QueueUrl=self._queue_url(dlq_name),
            MaxNumberOfMessages=min(limit, 10),
            VisibilityTimeout=0,
        )
        items: list[dict[str, Any]] = []
        for m in resp.get("Messages", []):
            try:
                items.append(json.loads(m["Body"]))
            except json.JSONDecodeError:
                items.append({"raw": m["Body"]})
        return items


def build_event_bus(settings: Settings) -> EventBusAdapter:
    if settings.cloud_mode == "local":
        return LocalFileEventBusAdapter(
            settings.local_cloud_dir,
            visibility_timeout=settings.sqs_visibility_timeout,
            max_receive_count=settings.sqs_max_receive_count,
            subscriptions={settings.sns_topic_name: [settings.sqs_queue_name]},
            dlq_name=settings.sqs_dlq_name,
        )
    return AWSSNSSQSAdapter(settings)
