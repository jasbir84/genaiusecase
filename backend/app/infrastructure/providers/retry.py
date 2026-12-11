from collections.abc import Callable
import time
from typing import TypeVar

from app.infrastructure.providers.base import ProviderRateLimitError, ProviderTimeoutError

T = TypeVar("T")

RETRYABLE = (ProviderRateLimitError, ProviderTimeoutError)


def call_with_retry(
    fn: Callable[[], T],
    *,
    max_attempts: int = 3,
    base_delay: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call ``fn`` up to ``max_attempts`` times, waiting base_delay * 2**n between attempts.

    Only rate-limit and timeout errors are retried. Other errors propagate at once. The last
    retryable error propagates when attempts run out.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    for attempt in range(max_attempts):
        try:
            return fn()
        except RETRYABLE:
            if attempt == max_attempts - 1:
                raise
            sleep(base_delay * (2**attempt))
    raise AssertionError("unreachable")
