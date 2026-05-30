import time
import functools
from nova.logger import log


def timed(fn):
    """Log elapsed time for any function call."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        result = fn(*args, **kwargs)
        elapsed = round(time.perf_counter() - start, 3)
        log.debug("timed", fn=fn.__name__, elapsed_s=elapsed)
        return result
    return wrapper
