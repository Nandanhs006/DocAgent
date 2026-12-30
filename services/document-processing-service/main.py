import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pipeline import SERVICE_NAME, DocumentPipeline
from textract_adapter import build_textract_adapter
from worker import QueueWorker

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.utilities import StateStore, build_event_bus, build_storage_adapter

settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)

storage = build_storage_adapter(settings)
event_bus = build_event_bus(settings)
state_store = StateStore(settings.state_database_url)
textract = build_textract_adapter(settings)
pipeline = DocumentPipeline(
    settings=settings,
    storage=storage,
    event_bus=event_bus,
    state_store=state_store,
    textract=textract,
)
worker = QueueWorker(settings, event_bus, pipeline)
_worker_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _worker_task
    if settings.worker_enabled:
        _worker_task = asyncio.create_task(worker.run_forever())
    log_event(
        logger,
        SERVICE_NAME,
        "Document processing service started",
        extra={"textract_mode": settings.textract_mode, "worker_enabled": settings.worker_enabled},
    )
    yield
    if _worker_task is not None:
        worker.stop()
        await _worker_task


app = FastAPI(
    title="DocAgent Document Processing Service",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "cloud_mode": settings.cloud_mode,
        "textract_mode": settings.textract_mode,
        "worker_enabled": settings.worker_enabled,
        "queue_depth": event_bus.queue_depth(settings.sqs_queue_name),
        "dlq_depth": event_bus.queue_depth(settings.sqs_dlq_name),
    }


@app.get("/queues")
def queues() -> dict:
    return {
        "queue_name": settings.sqs_queue_name,
        "queue_depth": event_bus.queue_depth(settings.sqs_queue_name),
        "dlq_name": settings.sqs_dlq_name,
        "dlq_depth": event_bus.queue_depth(settings.sqs_dlq_name),
    }


@app.get("/dlq")
def dlq(limit: int = Query(default=50, ge=1, le=200)) -> dict:
    messages = event_bus.list_dlq_messages(settings.sqs_dlq_name, limit=limit)
    return {"dlq_name": settings.sqs_dlq_name, "count": len(messages), "messages": messages}


@app.post("/process-once")
async def process_once(max_messages: int = Query(default=5, ge=1, le=20)) -> dict:
    messages = event_bus.receive_messages(
        settings.sqs_queue_name,
        max_messages=max_messages,
        wait_time_seconds=0,
    )
    results = []
    for msg in messages:
        results.append(await pipeline.process_message(msg))
    return {"processed": len(results), "results": results}
