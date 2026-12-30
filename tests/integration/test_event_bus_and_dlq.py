import json

from shared.utilities import LocalFileEventBusAdapter, LocalStorageAdapter


def test_s3_sns_sqs_fanout_and_dlq_redrive(tmp_path):
    storage = LocalStorageAdapter(str(tmp_path))
    uri = storage.put_object("document-intelligence", "incoming/test.pdf", b"%PDF-1.4", "application/pdf")
    assert uri == "s3://document-intelligence/incoming/test.pdf"
    assert storage.exists("document-intelligence", "incoming/test.pdf")
    assert storage.get_object("document-intelligence", "incoming/test.pdf") == b"%PDF-1.4"

    bus = LocalFileEventBusAdapter(
        str(tmp_path),
        visibility_timeout=0,  # immediate retry for fast unit test
        max_receive_count=2,
        subscriptions={
            "document-upload-topic": ["document-processing-queue", "audit-queue"],
        },
        dlq_name="document-processing-dlq",
    )

    bus.publish_event(
        "document-upload-topic",
        {"bucket": "document-intelligence", "key": "incoming/test.pdf", "event_type": "ObjectCreated"},
    )

    # Both subscribers receive the fanned-out message
    assert bus.queue_depth("document-processing-queue") == 1
    assert bus.queue_depth("audit-queue") == 1

    # Simulate 2 failed receives -> 3rd poll triggers DLQ redrive
    m1 = bus.receive_messages("document-processing-queue", max_messages=1, wait_time_seconds=0)
    assert len(m1) == 1 and m1[0].receive_count == 1
    m2 = bus.receive_messages("document-processing-queue", max_messages=1, wait_time_seconds=0)
    assert len(m2) == 1 and m2[0].receive_count == 2
    m3 = bus.receive_messages("document-processing-queue", max_messages=1, wait_time_seconds=0)
    assert m3 == []

    assert bus.queue_depth("document-processing-queue") == 0
    assert bus.queue_depth("document-processing-dlq") == 1
    dlq_msgs = bus.list_dlq_messages("document-processing-dlq")
    envelope = json.loads(dlq_msgs[0]["body"])
    inner = json.loads(envelope["message"])
    assert inner["key"] == "incoming/test.pdf"
