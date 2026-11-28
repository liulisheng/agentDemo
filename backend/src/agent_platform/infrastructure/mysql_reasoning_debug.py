"""思考链策略和加密正文索引的 MySQL 租户仓储。"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import (
    ReasoningPayloadIndex,
    ReasoningPayloadStatus,
    ReasoningPolicy,
)


class MySqlReasoningDebugRepository:
    """所有查询都绑定 platform_id + tenant_id，避免裸 run_id 越权。"""

    def __init__(self, connection_factory: Callable[[], Any]) -> None:
        self._connection_factory = connection_factory

    @contextmanager
    def _transaction(self) -> Iterator[tuple[Any, Any]]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            connection.start_transaction()
            yield connection, cursor
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
            connection.close()

    @contextmanager
    def _reader(self) -> Iterator[tuple[Any, Any]]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            yield connection, cursor
        finally:
            cursor.close()
            connection.close()

    @staticmethod
    def _db_datetime(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value

    @staticmethod
    def _utc_datetime(value: datetime | None) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value

    @staticmethod
    def _policy(row: tuple[Any, ...]) -> ReasoningPolicy:
        return ReasoningPolicy(
            enabled=bool(row[0]),
            retention_days=int(row[1]),
            max_bytes=int(row[2]),
            redaction_version=str(row[3]),
        )

    @classmethod
    def _payload(cls, row: tuple[Any, ...]) -> ReasoningPayloadIndex:
        return ReasoningPayloadIndex(
            platform_id=str(row[0]),
            tenant_id=str(row[1]),
            payload_id=str(row[2]),
            run_id=str(row[3]),
            orchestration_id=str(row[4]) if row[4] is not None else None,
            task_id=str(row[5]) if row[5] is not None else None,
            object_ref=str(row[6]) if row[6] is not None else None,
            content_sha256=str(row[7]) if row[7] is not None else None,
            size_bytes=int(row[8]),
            encryption_key_version=str(row[9]) if row[9] is not None else None,
            redaction_version=str(row[10]),
            status=ReasoningPayloadStatus(str(row[11])),
            retention_expires_at=cls._utc_datetime(row[12]),
            created_at=cls._utc_datetime(row[13]),
            deleted_at=cls._utc_datetime(row[14]),
        )

    def get_policy(self, identity: IdentityContext) -> ReasoningPolicy:
        with self._reader() as (_, cursor):
            cursor.execute(
                "SELECT enabled, retention_days, max_bytes, redaction_version "
                "FROM debug_reasoning_policies WHERE platform_id=%s AND tenant_id=%s",
                (identity.platform_id, identity.tenant_id),
            )
            row = cursor.fetchone()
        return ReasoningPolicy.default() if row is None else self._policy(row)

    def update_policy(self, identity: IdentityContext, policy: ReasoningPolicy) -> ReasoningPolicy:
        with self._transaction() as (_, cursor):
            cursor.execute(
                "INSERT INTO debug_reasoning_policies "
                "(platform_id, tenant_id, enabled, retention_days, max_bytes, redaction_version, updated_by) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE enabled=%s, retention_days=%s, max_bytes=%s, "
                "redaction_version=%s, updated_by=%s",
                (
                    identity.platform_id,
                    identity.tenant_id,
                    policy.enabled,
                    policy.retention_days,
                    policy.max_bytes,
                    policy.redaction_version,
                    identity.user_id,
                    policy.enabled,
                    policy.retention_days,
                    policy.max_bytes,
                    policy.redaction_version,
                    identity.user_id,
                ),
            )
        return policy

    def insert_payload(self, payload: ReasoningPayloadIndex) -> ReasoningPayloadIndex:
        with self._transaction() as (_, cursor):
            cursor.execute(
                "INSERT INTO run_debug_reasoning_payloads "
                "(platform_id, tenant_id, payload_id, run_id, orchestration_id, task_id, payload_kind, "
                "object_ref, content_sha256, size_bytes, encryption_key_version, redaction_version, status, "
                "retention_expires_at, created_at, deleted_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,'REASONING',%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE "
                "content_sha256=IF(status='CAPTURING' OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NULL),VALUES(content_sha256),content_sha256), "
                "size_bytes=IF(status='CAPTURING' OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NULL),VALUES(size_bytes),size_bytes), "
                "encryption_key_version=IF(status='CAPTURING' OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NULL),VALUES(encryption_key_version),encryption_key_version), "
                "redaction_version=IF(status='CAPTURING' OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NULL),VALUES(redaction_version),redaction_version), "
                "retention_expires_at=IF(status='CAPTURING' OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NULL),VALUES(retention_expires_at),retention_expires_at), "
                "object_ref=IF(status='CAPTURING' OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NULL),VALUES(object_ref),object_ref), "
                "status=IF(status='CAPTURING',VALUES(status),status)",
                (
                    payload.platform_id,
                    payload.tenant_id,
                    payload.payload_id,
                    payload.run_id,
                    payload.orchestration_id,
                    payload.task_id,
                    payload.object_ref,
                    payload.content_sha256,
                    payload.size_bytes,
                    payload.encryption_key_version,
                    payload.redaction_version,
                    payload.status.value,
                    self._db_datetime(payload.retention_expires_at),
                    self._db_datetime(payload.created_at),
                    self._db_datetime(payload.deleted_at),
                ),
            )
            cursor.execute(
                "SELECT platform_id, tenant_id, payload_id, run_id, orchestration_id, task_id, object_ref, "
                "content_sha256, size_bytes, encryption_key_version, redaction_version, status, "
                "retention_expires_at, created_at, deleted_at "
                "FROM run_debug_reasoning_payloads "
                "WHERE platform_id=%s AND tenant_id=%s AND run_id=%s AND payload_kind='REASONING'",
                (payload.platform_id, payload.tenant_id, payload.run_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise DomainError("INVALID_STATE", "思考链索引写入后无法读取")
            persisted = self._payload(row)
        return persisted

    def get_payload(self, identity: IdentityContext, run_id: str) -> ReasoningPayloadIndex:
        with self._reader() as (_, cursor):
            cursor.execute(
                "SELECT platform_id, tenant_id, payload_id, run_id, orchestration_id, task_id, object_ref, "
                "content_sha256, size_bytes, encryption_key_version, redaction_version, status, "
                "retention_expires_at, created_at, deleted_at "
                "FROM run_debug_reasoning_payloads "
                "WHERE platform_id=%s AND tenant_id=%s AND run_id=%s AND payload_kind='REASONING'",
                (identity.platform_id, identity.tenant_id, run_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise DomainError("RESOURCE_NOT_FOUND", "思考链不存在")
        return self._payload(row)

    def update_status(
        self,
        identity: IdentityContext,
        run_id: str,
        status: ReasoningPayloadStatus,
        *,
        deleted_at: datetime | None = None,
        expected_status: ReasoningPayloadStatus | None = None,
    ) -> bool:
        with self._transaction() as (_, cursor):
            expected_clause = " AND status=%s" if expected_status is not None else ""
            cursor.execute(
                "UPDATE run_debug_reasoning_payloads SET status=%s, deleted_at=%s "
                "WHERE platform_id=%s AND tenant_id=%s AND run_id=%s AND payload_kind='REASONING'"
                + expected_clause,
                (
                    status.value,
                    self._db_datetime(deleted_at),
                    identity.platform_id,
                    identity.tenant_id,
                    run_id,
                    *((expected_status.value,) if expected_status is not None else ()),
                ),
            )
            return cursor.rowcount == 1

    def clear_object_ref(self, identity: IdentityContext, run_id: str) -> None:
        """对象删除已排队后清除引用，避免下轮重复进入过期清理。"""

        with self._transaction() as (_, cursor):
            cursor.execute(
                "UPDATE run_debug_reasoning_payloads SET object_ref=NULL "
                "WHERE platform_id=%s AND tenant_id=%s AND run_id=%s "
                "AND payload_kind='REASONING' AND status IN ('UNAVAILABLE','EXPIRED','DELETED')",
                (identity.platform_id, identity.tenant_id, run_id),
            )

    def list_expired(
        self, *, platform_id: str, now: datetime, limit: int = 100
    ) -> tuple[ReasoningPayloadIndex, ...]:
        if not 1 <= limit <= 500:
            raise ValueError("reasoning cleanup limit must be between 1 and 500")
        with self._reader() as (_, cursor):
            cursor.execute(
                "SELECT platform_id, tenant_id, payload_id, run_id, orchestration_id, task_id, object_ref, "
                "content_sha256, size_bytes, encryption_key_version, redaction_version, status, "
                "retention_expires_at, created_at, deleted_at "
                "FROM run_debug_reasoning_payloads "
                "WHERE platform_id=%s AND ((status IN ('AVAILABLE','TRUNCATED') "
                "AND retention_expires_at IS NOT NULL AND retention_expires_at <= %s) "
                "OR (status IN ('UNAVAILABLE','EXPIRED','DELETED') AND object_ref IS NOT NULL)) "
                "ORDER BY retention_expires_at, payload_id LIMIT %s",
                (platform_id, self._db_datetime(now), limit),
            )
            rows = cursor.fetchall()
        return tuple(self._payload(row) for row in rows)

    def list_stale_captures(
        self, *, platform_id: str, before: datetime, limit: int = 100
    ) -> tuple[ReasoningPayloadIndex, ...]:
        """只回收已终态 Run 的旧 CAPTURING 索引，避免干扰长时间活动 Run。"""

        if not 1 <= limit <= 500:
            raise ValueError("reasoning cleanup limit must be between 1 and 500")
        with self._reader() as (_, cursor):
            cursor.execute(
                "SELECT p.platform_id, p.tenant_id, p.payload_id, p.run_id, p.orchestration_id, p.task_id, "
                "p.object_ref, p.content_sha256, p.size_bytes, p.encryption_key_version, p.redaction_version, "
                "p.status, p.retention_expires_at, p.created_at, p.deleted_at "
                "FROM run_debug_reasoning_payloads p JOIN runs r "
                "ON r.platform_id=p.platform_id AND r.tenant_id=p.tenant_id AND r.run_id=p.run_id "
                "WHERE p.platform_id=%s AND p.status='CAPTURING' AND p.created_at<=%s "
                "AND r.state IN ('SUCCEEDED','FAILED','CANCELLED','UNKNOWN') "
                "ORDER BY p.created_at,p.payload_id LIMIT %s",
                (platform_id, self._db_datetime(before), limit),
            )
            rows = cursor.fetchall()
        return tuple(self._payload(row) for row in rows)
