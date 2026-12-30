import asyncio
import random
from collections.abc import Awaitable, Callable


class TransientError(Exception):
    """Error that should trigger retry with exponential backoff."""


async def retry_async[T](
    func: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.25,
    max_delay: float = 4.0,
    retryable_exceptions: tuple[type[BaseException], ...] = (TransientError, TimeoutError, OSError),
) -> T:
    last_error: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await func()
        except retryable_exceptions as exc:
            last_error = exc
            if attempt >= max_attempts:
                break
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            jitter = random.uniform(0, delay * 0.2)
            await asyncio.sleep(delay + jitter)
    assert last_error is not None
    raise last_error
