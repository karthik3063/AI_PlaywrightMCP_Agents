"""Retry decorator for flaky browser operations."""

import asyncio
import functools
from typing import Callable


def with_retry(max_attempts: int = 3, base_delay: float = 1.0):
    """
    Retry an async function with exponential backoff.

    Browser operations are inherently flaky — network hiccups, animations,
    race conditions. A small amount of retry logic eliminates most noise.
    """
    def decorator(func: Callable):
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            last_exc = None
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                except (TimeoutError, ConnectionError) as e:
                    last_exc = e
                    if attempt < max_attempts - 1:
                        delay = base_delay * (2 ** attempt)
                        await asyncio.sleep(delay)
                        continue
                    raise
                except Exception:
                    # Don't retry on errors that won't resolve with waiting
                    # (invalid selectors, syntax errors, etc.)
                    raise
            if last_exc:
                raise last_exc
        return wrapper
    return decorator
