"""Reusable retry decorator for resilient execution of transient operations."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import ParamSpec, TypeVar

from utils.logger import get_logger

P = ParamSpec("P")
R = TypeVar("R")


def with_retry(
    max_retries: int = 3,
    delay_seconds: float = 2.0,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Return a decorator that retries the wrapped callable on any raised exception."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            logger = get_logger(func.__module__)
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as exc:
                    if attempt < max_retries:
                        logger.warning(
                            "Retry %d/%d for %s after error: %s; sleeping %.1fs",
                            attempt,
                            max_retries,
                            func.__qualname__,
                            exc,
                            delay_seconds,
                        )
                        time.sleep(delay_seconds)
                    else:
                        logger.error(
                            "%s failed after %d attempts: %s",
                            func.__qualname__,
                            max_retries,
                            exc,
                        )
                        raise

        return wrapper

    return decorator
