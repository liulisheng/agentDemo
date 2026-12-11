"""MySQL 连接池的时区和生命周期配置契约。"""

from __future__ import annotations

import pytest

mysql_pooling = pytest.importorskip("mysql.connector.pooling")

from agent_platform.infrastructure.mysql_database import MySqlConfig, MySqlConnectionPool


def test_mysql_connection_pool_sets_utc_session_timezone(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class RecordingPool:
        def __init__(self, **kwargs) -> None:
            captured.update(kwargs)

        def _remove_connections(self) -> None:
            pass

    monkeypatch.setattr(mysql_pooling, "MySQLConnectionPool", RecordingPool)
    pool = MySqlConnectionPool(
        MySqlConfig("127.0.0.1", 3306, "agent_platform", "agent", "unused")
    )

    assert captured["time_zone"] == "+00:00"
    pool.close()


@pytest.mark.parametrize("errno", [2002, 2003])
def test_pool_retries_when_mysql_is_not_listening(monkeypatch, caplog, errno: int) -> None:
    from mysql.connector.errors import DatabaseError
    import time

    attempts = []
    waits = []

    class EventuallyReadyPool:
        def __init__(self, **kwargs) -> None:
            attempts.append(1)
            if len(attempts) < 3:
                raise DatabaseError(msg="connection refused", errno=errno)

    monkeypatch.setattr(mysql_pooling, "MySQLConnectionPool", EventuallyReadyPool)
    monkeypatch.setattr(time, "sleep", waits.append)
    MySqlConnectionPool(MySqlConfig("mysql", 3306, "agent_platform", "agent", "secret-test-password"))
    assert len(attempts) == 3
    assert waits == [1, 1]
    assert "secret-test-password" not in caplog.text


def test_pool_does_not_retry_access_denied(monkeypatch) -> None:
    from mysql.connector.errors import DatabaseError
    import time

    attempts = []
    waits = []

    class RejectedPool:
        def __init__(self, **kwargs) -> None:
            attempts.append(1)
            raise DatabaseError(msg="access denied", errno=1045)

    monkeypatch.setattr(mysql_pooling, "MySQLConnectionPool", RejectedPool)
    monkeypatch.setattr(time, "sleep", waits.append)
    with pytest.raises(DatabaseError) as caught:
        MySqlConnectionPool(MySqlConfig("mysql", 3306, "agent_platform", "agent", "unused"))
    assert caught.value.errno == 1045
    assert len(attempts) == 1
    assert waits == []


def test_pool_raises_after_connection_retry_limit(monkeypatch) -> None:
    from mysql.connector.errors import DatabaseError
    import time

    attempts = []
    waits = []

    class UnavailablePool:
        def __init__(self, **kwargs) -> None:
            attempts.append(1)
            raise DatabaseError(msg="connection refused", errno=2003)

    monkeypatch.setattr(mysql_pooling, "MySQLConnectionPool", UnavailablePool)
    monkeypatch.setattr(time, "sleep", waits.append)
    with pytest.raises(DatabaseError) as caught:
        MySqlConnectionPool(MySqlConfig("mysql", 3306, "agent_platform", "agent", "unused"))
    assert caught.value.errno == 2003
    assert len(attempts) == 12
    assert waits == [1] * 11
