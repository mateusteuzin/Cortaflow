from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Lock
from time import sleep
from unittest.mock import MagicMock, Mock

from app import database


def test_concurrent_first_use_creates_one_pool(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/test")
    monkeypatch.setattr(database, "_pool", None)
    workers = 8
    ready = Barrier(workers)
    counter_lock = Lock()
    pools_created = []

    def create_pool(*args, **kwargs):
        with counter_lock:
            pool = object()
            pools_created.append(pool)
        sleep(0.05)
        return pool

    monkeypatch.setattr(database, "ThreadedConnectionPool", create_pool)

    def get_pool():
        ready.wait(timeout=5)
        return database.pool()

    with ThreadPoolExecutor(max_workers=workers) as executor:
        pools = list(executor.map(lambda _: get_pool(), range(workers)))

    assert len(pools_created) == 1
    assert all(pool is pools_created[0] for pool in pools)


def test_db_returns_connection_to_the_pool_it_borrowed_from(monkeypatch):
    conn = MagicMock()
    source_pool = Mock()
    source_pool.getconn.return_value = conn
    replacement_pool = Mock()
    pools = Mock(side_effect=[source_pool, replacement_pool])
    monkeypatch.setattr(database, "pool", pools)

    with database.db():
        pass

    conn.commit.assert_called_once()
    source_pool.putconn.assert_called_once_with(conn)
    replacement_pool.putconn.assert_not_called()
