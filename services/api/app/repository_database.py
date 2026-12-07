from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from time import monotonic
from psycopg_pool import ConnectionPool, PoolTimeout, TooManyRequests
from .config import get_database_url
from .repository_support import _reset_pooled_connection

logger = logging.getLogger("uvicorn.error")

# psycopg_pool can wedge after a database outage: timed-out waiters stay in its
# queue, the queue hits max_waiting, every new request fails with TooManyRequests
# before the pool tries to grow again, and it never reconnects on its own. If no
# connection has been handed out for this long while requests keep failing, the
# pool is replaced with a fresh one.
POOL_STALL_SECONDS = 60.0


class DatabaseRepository:
    def __init__(self) -> None:
        self.database_url = get_database_url()
        self._pool: ConnectionPool | None = None
        self._pool_lock = threading.Lock()
        self._last_checkout = monotonic()

    def _create_pool(self) -> ConnectionPool:
        maximum = int(os.getenv("EZBET_DB_POOL_MAX", "12"))
        if not 8 <= maximum <= 64:
            raise ValueError("EZBET_DB_POOL_MAX must be between 8 and 64.")
        pool = ConnectionPool(
            self.database_url, min_size=0, max_size=maximum,
            open=False, timeout=10, max_waiting=64, max_idle=60,
            max_lifetime=1800, reconnect_timeout=30,
            kwargs={"connect_timeout": 10},
            check=ConnectionPool.check_connection,
            reset=_reset_pooled_connection,
        )
        pool.open()
        return pool

    def _get_pool(self) -> ConnectionPool:
        with self._pool_lock:
            if self._pool is None:
                self._pool = self._create_pool()
                self._last_checkout = monotonic()
            return self._pool

    def _replace_stalled_pool(self, failed_pool: ConnectionPool, error: Exception) -> None:
        with self._pool_lock:
            stalled_for = monotonic() - self._last_checkout
            # Another request may already have replaced it, or connections are
            # still being handed out and the pool is merely busy.
            if self._pool is not failed_pool or stalled_for < POOL_STALL_SECONDS:
                return
            logger.warning(
                "db_pool_replaced reason=%s stalled_seconds=%.0f stats=%s",
                type(error).__name__, stalled_for, failed_pool.get_stats(),
            )
            self._pool = self._create_pool()
            self._last_checkout = monotonic()
        # Closing waits for the old pool's workers, which may be stuck connecting.
        threading.Thread(
            target=failed_pool.close, kwargs={"timeout": 5.0},
            name="db-pool-close", daemon=True,
        ).start()

    @contextmanager
    def connect(self):
        pool = self._get_pool()
        try:
            connection = pool.getconn()
        except (PoolTimeout, TooManyRequests) as error:
            self._replace_stalled_pool(pool, error)
            raise
        self._last_checkout = monotonic()
        try:
            with connection:
                yield connection
        finally:
            pool.putconn(connection)

    def close_pool(self) -> None:
        with self._pool_lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None

    def pool_stats(self) -> dict[str, int]:
        return self._get_pool().get_stats()


    def ensure_schema(self) -> None:
        """Compatibility entry point for explicit setup and isolated tests."""
        from .migrations import migrate
        with self.connect() as connection:
            migrate(connection)
