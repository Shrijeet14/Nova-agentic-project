import time
import functools
from typing import Tuple, Type
from nova.logger import log


def with_retry(
    max_attempts: int = 2,
    backoff_seconds: float = 1.5,
    retry_on: Tuple[Type[Exception], ...] = (Exception,),
):
    """Exponential-backoff retry for transient failures only."""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except retry_on as exc:
                    if attempt == max_attempts:
                        raise
                    wait = backoff_seconds * (2 ** (attempt - 1))
                    log.warning("retry", fn=fn.__name__, attempt=attempt, wait=wait, error=str(exc))
                    time.sleep(wait)
        return wrapper
    return decorator
