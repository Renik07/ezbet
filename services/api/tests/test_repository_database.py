import threading
import unittest
from time import monotonic
from unittest.mock import MagicMock, patch

from psycopg_pool import PoolTimeout, TooManyRequests

from services.api.app.repository_database import DatabaseRepository, POOL_STALL_SECONDS


def _fake_pool(getconn_error=None):
    pool = MagicMock(name='pool')
    if getconn_error is not None:
        pool.getconn.side_effect = getconn_error
    else:
        pool.getconn.return_value = MagicMock(name='conn', __enter__=lambda s: s, __exit__=lambda *a: False)
    pool.get_stats.return_value = {'pool_size': 0, 'requests_waiting': 64}
    return pool


class StalledPoolRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.repo = DatabaseRepository()
        self.closed = threading.Event()

    def _use_pools(self, *pools):
        for pool in pools:
            pool.close.side_effect = lambda **kwargs: self.closed.set()
        return patch.object(DatabaseRepository, '_create_pool', side_effect=list(pools))

    def _connect(self):
        with self.repo.connect() as connection:
            return connection

    def test_wedged_pool_is_replaced_after_stall(self):
        wedged, fresh = _fake_pool(TooManyRequests('64 waiting')), _fake_pool()
        with self._use_pools(wedged, fresh):
            self.repo._get_pool()
            self.repo._last_checkout = monotonic() - POOL_STALL_SECONDS - 1
            with self.assertRaises(TooManyRequests):
                self._connect()
            self.assertIs(self.repo._pool, fresh)
            self.assertTrue(self.closed.wait(2))
            self.assertIsNotNone(self._connect())
        fresh.putconn.assert_called_once()

    def test_busy_pool_with_recent_checkouts_is_kept(self):
        busy = _fake_pool(PoolTimeout('timeout'))
        with self._use_pools(busy):
            self.repo._get_pool()
            with self.assertRaises(PoolTimeout):
                self._connect()
            self.assertIs(self.repo._pool, busy)
        busy.close.assert_not_called()

    def test_successful_checkout_refreshes_stall_timer(self):
        healthy = _fake_pool()
        with self._use_pools(healthy):
            self.repo._get_pool()
            self.repo._last_checkout = 0.0
            self._connect()
        self.assertGreater(self.repo._last_checkout, monotonic() - 5)
        healthy.putconn.assert_called_once()

    def test_errors_inside_block_do_not_replace_pool(self):
        healthy = _fake_pool()
        with self._use_pools(healthy):
            self.repo._get_pool()
            self.repo._last_checkout = 0.0
            with self.assertRaises(TooManyRequests):
                with self.repo.connect():
                    raise TooManyRequests('raised by caller code')
            self.assertIs(self.repo._pool, healthy)
        healthy.putconn.assert_called_once()


if __name__ == '__main__':
    unittest.main()
