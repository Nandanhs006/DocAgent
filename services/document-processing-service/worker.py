import asyncio

from pipeline import SERVICE_NAME, DocumentPipeline

from shared.config.settings import Settings
from shared.logging import get_logger, log_event
from shared.utilities import EventBusAdapter


class QueueWorker:
    def __init__(self, settings: Settings, event_bus: EventBusAdapter, pipeline: DocumentPipeline) -> None:
        self.settings = settings
        self.event_bus = event_bus
        self.pipeline = pipeline
        self.logger = get_logger(SERVICE_NAME, settings.log_level)
        self._stop_event = asyncio.Event()
        self._semaphore = asyncio.Semaphore(max(1, settings.worker_concurrency))
        self._active_tasks: set[asyncio.Task] = set()

    def stop(self) -> None:
        self._stop_event.set()

    async def _handle_message(self, msg) -> None:
        async with self._semaphore:
            await self.pipeline.process_message(msg)

    async def run_forever(self) -> None:
        log_event(
            self.logger,
            SERVICE_NAME,
            "SQS consumer worker started",
            extra={
                "queue": self.settings.sqs_queue_name,
                "concurrency": self.settings.worker_concurrency,
                "cloud_mode": self.settings.cloud_mode,
            },
        )
        while not self._stop_event.is_set():
            try:
                messages = await asyncio.to_thread(
                    self.event_bus.receive_messages,
                    self.settings.sqs_queue_name,
                    self.settings.worker_concurrency,
                    1,
                )
                for msg in messages:
                    task = asyncio.create_task(self._handle_message(msg))
                    self._active_tasks.add(task)
                    task.add_done_callback(self._active_tasks.discard)
                if not messages:
                    await asyncio.sleep(self.settings.worker_poll_interval_seconds)
            except Exception as exc:
                log_event(
                    self.logger,
                    SERVICE_NAME,
                    "SQS poll loop error",
                    error=str(exc),
                )
                await asyncio.sleep(1.0)

        if self._active_tasks:
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
        log_event(self.logger, SERVICE_NAME, "SQS consumer worker stopped")
