"""显式 migration runner 的 MySQL 8.4 disposable database 集成测试。"""

from __future__ import annotations

import json
import os
import secrets
import shutil
from pathlib import Path

import pytest

mysql = pytest.importorskip("mysql.connector")


class _RedactedMySqlConfig(dict[str, object]):
    """让 pytest 失败回溯也不打印本地 MySQL 密码。"""

    def __repr__(self) -> str:
        return "MySQL test connection config(<redacted>)"


def _has_chinese(value: str | None) -> bool:
    """确认 information_schema 注释包含可见中文字符。"""

    return isinstance(value, str) and any("\u4e00" <= character <= "\u9fff" for character in value)


@pytest.fixture
def disposable_mysql_database():
    if os.environ.get("AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE") != "1":
        pytest.skip("set AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE=1 for disposable MySQL integration")
    database = f"agent_platform_runner_test_{secrets.token_hex(5)}"
    config = _RedactedMySqlConfig({
        "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "port": int(os.environ.get("MYSQL_PORT", "3306")),
        "user": os.environ.get("MYSQL_USER", "root"),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
    })
    root_connection = mysql.connect(**config)
    cursor = root_connection.cursor()
    try:
        cursor.execute(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        root_connection.commit()
    finally:
        cursor.close()
        root_connection.close()
    try:
        yield database, config
    finally:
        cleanup = mysql.connect(**config)
        cleanup_cursor = cleanup.cursor()
        try:
            cleanup_cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
            cleanup.commit()
        finally:
            cleanup_cursor.close()
            cleanup.close()


def test_runner_applies_chain_records_checksums_and_is_idempotent(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, PreflightAction

    database, config = disposable_mysql_database
    runner = MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    )

    first = runner.apply()
    second = runner.apply()

    assert first.action is PreflightAction.APPLY_MIGRATIONS
    assert first.applied_migrations == (
        "V001", "V002", "V003", "V004", "V005", "V006", "V007", "V008", "V009", "V010", "V011", "V012", "V013", "V014", "V015", "V016", "V017", "V018", "V019"
    )
    assert second.action is PreflightAction.UP_TO_DATE
    assert second.applied_migrations == ()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
        cursor.execute("SELECT version FROM schema_migration_history ORDER BY version")
        assert [row[0] for row in cursor.fetchall()] == list(range(1, 20))
        cursor.execute(
            "SELECT seq_in_index,column_name,index_comment FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='runs' "
            "AND index_name='idx_run_submitter_queue' ORDER BY seq_in_index"
        )
        index_rows = cursor.fetchall()
        assert [(row[0], row[1]) for row in index_rows] == [
            (1, "platform_id"),
            (2, "tenant_id"),
            (3, "state"),
            (4, "submitted_by_user_id"),
            (5, "created_at"),
            (6, "run_id"),
        ]
        assert all("排队" in row[2] for row in index_rows)
        cursor.execute(
            "SELECT table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name='runs'"
        )
        assert "Run" in cursor.fetchone()[0]
        cursor.execute(
            "SELECT column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='runs' "
            "AND column_name='submitted_by_user_id'"
        )
        assert "Run" in cursor.fetchone()[0]
        cursor.execute(
            "EXPLAIN SELECT r.run_id FROM runs AS r FORCE INDEX (idx_run_submitter_queue) "
            "WHERE r.platform_id=%s AND r.tenant_id=%s AND r.submitted_by_user_id=%s "
            "AND r.state='QUEUED' AND r.orchestration_id IS NULL AND r.task_id IS NULL "
            "AND r.parent_run_id IS NULL ORDER BY r.created_at,r.run_id LIMIT 20",
            ("p" * 26, "t" * 26, "u" * 26),
        )
        plan = dict(zip((column[0] for column in cursor.description), cursor.fetchone()))
        assert plan["key"] == "idx_run_submitter_queue"
        for table, required_columns in (
            ("sandbox_execution_slots", {
                "platform_id", "tenant_id", "slot_id", "sandbox_instance_id", "run_id",
                "session_id", "worker_id", "fencing_token", "state", "lease_expires_at",
                "provider_slot_ref", "authorized_workspace_ids_json", "created_at", "updated_at",
            }),
            ("user_sandbox_concurrency_preferences", {
                "platform_id", "tenant_id", "user_id", "max_concurrent_runs", "created_at", "updated_at",
            }),
        ):
            cursor.execute(
                "SELECT table_comment FROM information_schema.tables "
                "WHERE table_schema=DATABASE() AND table_name=%s", (table,),
            )
            assert _has_chinese(cursor.fetchone()[0])
            cursor.execute(
                "SELECT column_name,column_comment FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name=%s", (table,),
            )
            column_comments = dict(cursor.fetchall())
            assert required_columns <= column_comments.keys()
            assert all(_has_chinese(column_comments[name]) for name in required_columns)

        cursor.execute(
            "SELECT index_name,index_comment FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='sandbox_execution_slots' "
            "AND index_name IN ('uq_sandbox_slot_run','idx_sandbox_slot_instance_state_lease',"
            "'idx_sandbox_slot_session_state') GROUP BY index_name,index_comment"
        )
        slot_indexes = dict(cursor.fetchall())
        assert set(slot_indexes) == {
            "uq_sandbox_slot_run", "idx_sandbox_slot_instance_state_lease", "idx_sandbox_slot_session_state",
        }
        assert all(_has_chinese(comment) for comment in slot_indexes.values())
        cursor.execute(
            "EXPLAIN SELECT slot_id FROM sandbox_execution_slots FORCE INDEX (idx_sandbox_slot_instance_state_lease) "
            "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s "
            "AND state='RUNNING' AND lease_expires_at>CURRENT_TIMESTAMP(6)",
            ("p" * 26, "t" * 26, "s" * 26),
        )
        slot_plan = dict(zip((column[0] for column in cursor.description), cursor.fetchone()))
        assert slot_plan["key"] == "idx_sandbox_slot_instance_state_lease"
    finally:
        cursor.close()
        connection.close()


def test_v015_reasoning_tables_have_chinese_comments_and_tenant_indexes(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    runner = MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    )
    runner.apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT table_name, table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name IN "
            "('debug_reasoning_policies','run_debug_reasoning_payloads')"
        )
        tables = dict(cursor.fetchall())
        assert set(tables) == {"debug_reasoning_policies", "run_debug_reasoning_payloads"}
        assert all(_has_chinese(comment) for comment in tables.values())
        for table in tables:
            cursor.execute(
                "SELECT column_name, column_comment FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name=%s",
                (table,),
            )
            columns = dict(cursor.fetchall())
            assert all(_has_chinese(comment) for comment in columns.values())
            assert {"platform_id", "tenant_id"} <= set(columns)
        cursor.execute(
            "SELECT index_name FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='run_debug_reasoning_payloads' "
            "AND index_name='uk_reasoning_payload_run_kind'"
        )
        assert cursor.fetchall()
    finally:
        cursor.close()
        connection.close()


def test_mysql_reasoning_repository_is_idempotent_and_tenant_scoped(disposable_mysql_database) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from agent_platform.domain.catalog import AuditEventRecord
    from agent_platform.domain.common import DomainError
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.domain.reasoning_debug import (
        ReasoningPayloadIndex,
        ReasoningPayloadStatus,
        ReasoningPolicy,
    )
    from agent_platform.infrastructure.migrations import MigrationRunner
    from agent_platform.infrastructure.mysql_catalog import MySqlCatalogRepository
    from agent_platform.infrastructure.mysql_reasoning_debug import MySqlReasoningDebugRepository
    from agent_platform.infrastructure.mysql_storage import MySqlMediaAssetRepository

    database, config = disposable_mysql_database
    pool = lambda: mysql.connect(**config, database=database)
    runner = MigrationRunner(pool, Path(__file__).parents[3] / "docs" / "migrations")
    runner.apply()
    platform_id, tenant_id, user_id = "p" * 26, "t" * 26, "u" * 26
    session_id, run_id = "s" * 26, "r" * 26
    connection = pool()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO platforms (platform_id,code,name,status) VALUES (%s,%s,%s,'ACTIVE')",
            (platform_id, "reasoning-test", "思考链测试平台"),
        )
        cursor.execute(
            "INSERT INTO tenants (platform_id,tenant_id,code,name,status) VALUES (%s,%s,%s,%s,'ACTIVE')",
            (platform_id, tenant_id, "reasoning-tenant", "思考链租户"),
        )
        cursor.execute(
            "INSERT INTO users (platform_id,tenant_id,user_id,external_subject,username,display_name,status) "
            "VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE')",
            (platform_id, tenant_id, user_id, "reasoning-user", "reasoning-user", "思考链用户"),
        )
        cursor.execute(
            "INSERT INTO sessions (platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status) "
            "VALUES (%s,%s,%s,%s,'fake',%s,'ACTIVE')",
            (platform_id, tenant_id, session_id, user_id, "reasoning-engine-session"),
        )
        cursor.execute(
            "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state) "
            "VALUES (%s,%s,%s,%s,'reasoning-run','d', 'SUCCEEDED')",
            (platform_id, tenant_id, run_id, session_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    repository = MySqlReasoningDebugRepository(pool)
    identity = IdentityContext(platform_id, tenant_id, user_id, frozenset({"admin"}))
    other = IdentityContext(platform_id, "o" * 26, "v" * 26, frozenset({"admin"}))
    policy = ReasoningPolicy(enabled=True, retention_days=3, max_bytes=4096)
    assert repository.update_policy(identity, policy) == policy
    assert repository.get_policy(identity) == policy
    audit_event = AuditEventRecord(
        event_id="e" * 26,
        platform_id=platform_id,
        tenant_id=tenant_id,
        actor_type="USER",
        actor_user_id=user_id,
        event_type="REASONING_POLICY_UPDATED",
        resource_type="reasoning_policy",
        resource_id=tenant_id,
        payload={"enabled": True, "retention_days": 3, "max_bytes": 4096, "outcome": "SUCCESS"},
        created_at=datetime.now(UTC),
    )
    MySqlCatalogRepository(pool).record_audit_event(identity, audit_event)
    audit_connection = pool()
    audit_cursor = audit_connection.cursor()
    try:
        audit_cursor.execute(
            "SELECT payload_json FROM audit_events WHERE platform_id=%s AND tenant_id=%s AND event_id=%s",
            (platform_id, tenant_id, audit_event.event_id),
        )
        stored_audit = audit_cursor.fetchone()[0]
        assert "max_bytes" in str(stored_audit)
        assert "reasoning body" not in str(stored_audit)
    finally:
        audit_cursor.close()
        audit_connection.close()
    now = datetime.now(UTC)
    object_ref = "object:reasoning-test:tenant:aaaaaaaaaaaaaaaaaaaaaaaaaa"
    connection = pool()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO media_assets (platform_id,tenant_id,asset_id,object_ref,filename,mime_type,"
            "size_bytes,content_sha256,retention_policy,status,encryption_key_version) "
            "VALUES (%s,%s,%s,%s,'reasoning.bin','application/octet-stream',42,%s,'ephemeral','UPLOADED','v1')",
            (platform_id, tenant_id, "m" * 26, object_ref, "a" * 64),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    payload = ReasoningPayloadIndex(
        platform_id=platform_id,
        tenant_id=tenant_id,
        payload_id="x" * 26,
        run_id=run_id,
        object_ref=object_ref,
        content_sha256="a" * 64,
        size_bytes=42,
        encryption_key_version="v1",
        redaction_version="USER_SAFE_V1",
        status=ReasoningPayloadStatus.AVAILABLE,
        retention_expires_at=now + timedelta(days=3),
        created_at=now,
    )
    capturing = replace(
        payload,
        object_ref=None,
        content_sha256=None,
        size_bytes=0,
        encryption_key_version=None,
        status=ReasoningPayloadStatus.CAPTURING,
    )
    assert repository.insert_payload(capturing).status is ReasoningPayloadStatus.CAPTURING
    assert repository.insert_payload(payload).payload_id == payload.payload_id
    retry = replace(payload, payload_id="y" * 26)
    assert repository.insert_payload(retry).payload_id == payload.payload_id
    assert repository.get_payload(identity, run_id).encryption_key_version == "v1"
    media_repository = MySqlMediaAssetRepository(pool)
    assert media_repository.is_object_protected(platform_id, tenant_id, object_ref) is True
    assert len(repository.list_expired(platform_id=platform_id, now=now + timedelta(days=4))) == 1
    repository.update_status(identity, run_id, ReasoningPayloadStatus.EXPIRED, deleted_at=now)
    pending_cleanup = repository.list_expired(platform_id=platform_id, now=now + timedelta(days=4))
    assert len(pending_cleanup) == 1 and pending_cleanup[0].object_ref == object_ref
    repository.update_status(identity, run_id, ReasoningPayloadStatus.DELETED, deleted_at=now)
    pending_delete = repository.list_expired(platform_id=platform_id, now=now + timedelta(days=4))
    assert len(pending_delete) == 1 and pending_delete[0].status is ReasoningPayloadStatus.DELETED
    repository.clear_object_ref(identity, run_id)
    assert repository.list_expired(platform_id=platform_id, now=now + timedelta(days=4)) == ()
    assert media_repository.is_object_protected(platform_id, tenant_id, object_ref) is False
    with pytest.raises(DomainError) as cross_tenant:
        repository.get_payload(other, run_id)
    assert cross_tenant.value.code == "RESOURCE_NOT_FOUND"

    terminal_run, running_run = "z" * 26, "w" * 26
    connection = pool()
    cursor = connection.cursor()
    try:
        for candidate, status in ((terminal_run, "UNKNOWN"), (running_run, "RUNNING")):
            cursor.execute(
                "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (platform_id, tenant_id, candidate, session_id, f"stale-{candidate[0]}", "b" * 64, status),
            )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    for candidate, payload_id in ((terminal_run, "a" * 26), (running_run, "b" * 26)):
        repository.insert_payload(
            ReasoningPayloadIndex(
                platform_id=platform_id,
                tenant_id=tenant_id,
                payload_id=payload_id,
                run_id=candidate,
                object_ref=None,
                content_sha256=None,
                size_bytes=0,
                encryption_key_version=None,
                redaction_version="USER_SAFE_V1",
                status=ReasoningPayloadStatus.CAPTURING,
                retention_expires_at=now + timedelta(days=3),
                created_at=now - timedelta(minutes=10),
            )
        )
    stale = repository.list_stale_captures(platform_id=platform_id, before=now)
    assert [item.run_id for item in stale] == [terminal_run]
    assert repository.update_status(
        identity,
        terminal_run,
        ReasoningPayloadStatus.UNAVAILABLE,
        expected_status=ReasoningPayloadStatus.CAPTURING,
    ) is True
    assert repository.update_status(
        identity,
        terminal_run,
        ReasoningPayloadStatus.DELETED,
        expected_status=ReasoningPayloadStatus.CAPTURING,
    ) is False

    # 迟到的加密上传不能让已撤销索引恢复可读，但必须把对象留在删除队列。
    repository.update_status(identity, running_run, ReasoningPayloadStatus.UNAVAILABLE)
    late_ref = "object:reasoning-test:tenant:late-upload"
    connection = pool()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO media_assets (platform_id,tenant_id,asset_id,object_ref,filename,mime_type,"
            "size_bytes,content_sha256,retention_policy,status,encryption_key_version) "
            "VALUES (%s,%s,%s,%s,'late.bin','application/octet-stream',8,%s,'ephemeral','UPLOADED','v1')",
            (platform_id, tenant_id, "l" * 26, late_ref, "d" * 64),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    revoked = repository.get_payload(identity, running_run)
    late = replace(
        revoked,
        payload_id="n" * 26,
        object_ref=late_ref,
        content_sha256="d" * 64,
        size_bytes=8,
        encryption_key_version="v1",
        status=ReasoningPayloadStatus.AVAILABLE,
    )
    persisted_late = repository.insert_payload(late)
    assert persisted_late.status is ReasoningPayloadStatus.UNAVAILABLE
    assert persisted_late.object_ref == late_ref
    assert any(item.run_id == running_run for item in repository.list_expired(platform_id=platform_id, now=now))
    repository.clear_object_ref(identity, running_run)


def test_v015_down_restores_v014_without_deleting_media_assets(tmp_path: Path, disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    migration_directory = Path(__file__).parents[3] / "docs" / "migrations"
    v015_migrations = tmp_path / "migrations-v015"
    v015_migrations.mkdir()
    for version in range(1, 16):
        migration = next(path for path in migration_directory.glob(f"V{version:03d}__*.sql") if ".down." not in path.name)
        shutil.copyfile(migration, v015_migrations / migration.name)
    MigrationRunner(lambda: mysql.connect(**config, database=database), v015_migrations).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        rollback = migration_directory.joinpath("V015__controlled_reasoning_debug.down.sql").read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 14
        cursor.execute("SELECT MAX(version) FROM schema_migration_history")
        assert cursor.fetchone()[0] == 14
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('debug_reasoning_policies','run_debug_reasoning_payloads','media_assets')"
        )
        assert {row[0] for row in cursor.fetchall()} == {"media_assets"}
    finally:
        cursor.close()
        connection.close()


def test_v016_down_drops_workspace_tables_and_preserves_existing_artifacts(
    tmp_path: Path, disposable_mysql_database,
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    project_migrations = Path(__file__).parents[3] / "docs" / "migrations"
    migration_directory = tmp_path / "migrations-v016"
    migration_directory.mkdir()
    for version in range(1, 17):
        migration = next(
            path for path in project_migrations.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, migration_directory / migration.name)
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(connection_factory, migration_directory).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    platform_id, tenant_id = "p" * 26, "t" * 26
    conversation_id, asset_id, artifact_id = "conversation-rollback", "a" * 26, "x" * 26
    try:
        cursor.execute(
            "INSERT INTO platforms (platform_id,code,name,status) VALUES (%s,'rollback','回滚测试','ACTIVE')",
            (platform_id,),
        )
        cursor.execute(
            "INSERT INTO tenants (platform_id,tenant_id,code,name,status) VALUES (%s,%s,'rollback','回滚租户','ACTIVE')",
            (platform_id, tenant_id),
        )
        cursor.execute(
            "INSERT INTO users (platform_id,tenant_id,user_id,external_subject,username,display_name,status) "
            "VALUES (%s,%s,%s,'subject','rollback-user','回滚用户','ACTIVE')",
            (platform_id, tenant_id, "u" * 26),
        )
        cursor.execute(
            "INSERT INTO conversations (platform_id,tenant_id,conversation_id,title,is_group,status,created_by,conversation_mode) "
            "VALUES (%s,%s,%s,'回滚测试对话',FALSE,'ACTIVE',%s,'SINGLE_AGENT')",
            (platform_id, tenant_id, conversation_id, "u" * 26),
        )
        cursor.execute(
            "INSERT INTO media_assets (platform_id,tenant_id,asset_id,object_ref,filename,mime_type,size_bytes,"
            "content_sha256,retention_policy,status) VALUES (%s,%s,%s,'object:rollback:asset','report.md',"
            "'text/markdown',3,%s,'conversation','READY')",
            (platform_id, tenant_id, asset_id, "a" * 64),
        )
        cursor.execute(
            "INSERT INTO execution_artifacts (platform_id,tenant_id,artifact_id,conversation_id,media_asset_id,"
            "object_ref,filename,mime_type,size_bytes,content_sha256,visibility,status) "
            "VALUES (%s,%s,%s,%s,%s,'object:rollback:artifact','report.md','text/markdown',3,%s,'USER','READY')",
            (platform_id, tenant_id, artifact_id, conversation_id, asset_id, "a" * 64),
        )
        connection.commit()
        rollback = project_migrations.joinpath("V016__conversation_workspaces.down.sql").read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('conversation_workspaces','conversation_workspace_files')"
        )
        assert cursor.fetchall() == []
        cursor.execute("SELECT COUNT(*) FROM execution_artifacts WHERE artifact_id=%s", (artifact_id,))
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT COUNT(*) FROM media_assets WHERE asset_id=%s", (asset_id,))
        assert cursor.fetchone()[0] == 1
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 15
    finally:
        cursor.close()
        connection.close()


def test_runner_blocks_checksum_mismatch_before_any_write(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, PreflightAction

    database, config = disposable_mysql_database
    runner = MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    )
    applied = runner.apply()
    assert applied.action is PreflightAction.APPLY_MIGRATIONS
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute("UPDATE schema_migration_history SET checksum = %s WHERE version = 1", ("0" * 64,))
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    result = runner.apply()

    assert result.action is PreflightAction.BLOCK_CHECKSUM_MISMATCH
    assert result.database_changed is False
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()


def test_v011_team_schema_has_chinese_comments_and_tenant_columns(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    runner = MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    )
    runner.apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    tables = (
        "teams",
        "team_versions",
        "team_members",
        "conversation_team_bindings",
        "orchestration_runs",
        "orchestration_tasks",
        "orchestration_task_dependencies",
        "orchestration_task_attempts",
        "orchestration_task_events",
        "execution_artifacts",
        "artifact_links",
        "artifact_deliveries",
    )
    try:
        for table in tables:
            cursor.execute(
                "SELECT table_comment FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            )
            comment = cursor.fetchone()[0]
            assert _has_chinese(comment), table
            cursor.execute(
                "SELECT column_name, column_comment FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            )
            columns = cursor.fetchall()
            assert columns and all(_has_chinese(column_comment) for _, column_comment in columns), table
        cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = 'conversations' AND column_name = 'conversation_mode'"
        )
        assert cursor.fetchone() is not None
        cursor.execute(
            "SELECT column_name,column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='orchestration_task_attempts' AND column_name IN ('worker_id','fencing_token')"
        )
        lease_columns = cursor.fetchall()
        assert {column_name for column_name, _ in lease_columns} == {"worker_id", "fencing_token"}
        assert all(_has_chinese(comment) for _, comment in lease_columns)
    finally:
        cursor.close()
        connection.close()


def test_v013_agent_binding_cardinality_has_generated_column_and_indexes(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT column_comment,extra FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='agent_bindings' AND column_name='single_agent_employee_id'"
        )
        row = cursor.fetchone()
        assert row is not None and _has_chinese(row[0]) and "STORED GENERATED" in row[1]
        cursor.execute(
            "SELECT index_name FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='agent_bindings'"
        )
        indexes = {row[0] for row in cursor.fetchall()}
        assert "uk_conversation_single_agent_employee" in indexes
        assert "uk_conversation_team_member" in indexes
        assert "uk_conversation_employee" not in indexes
    finally:
        cursor.close()
        connection.close()


def test_v014_worker_heartbeat_schema_has_chinese_comments_and_engine_index(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name='runtime_worker_heartbeats'"
        )
        row = cursor.fetchone()
        assert row is not None and _has_chinese(row[0])
        cursor.execute(
            "SELECT column_name,column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='runtime_worker_heartbeats'"
        )
        columns = cursor.fetchall()
        assert {name for name, _ in columns} == {"platform_id", "worker_id", "engine_name", "status", "heartbeat_at"}
        assert all(_has_chinese(comment) for _, comment in columns)
        cursor.execute(
            "SELECT index_name FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='runtime_worker_heartbeats'"
        )
        assert "idx_worker_engine_heartbeat" in {item[0] for item in cursor.fetchall()}
    finally:
        cursor.close()
        connection.close()

def test_runner_failure_does_not_record_failed_migration(tmp_path: Path, disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import (
        MigrationPreflight,
        MigrationRunner,
        MySqlMigrationStateReader,
        PreflightAction,
        load_migration_checksums,
    )

    database, config = disposable_mysql_database
    project_root = Path(__file__).parents[3]
    (tmp_path / "V001__core_schema.sql").write_bytes((project_root / "docs/migrations/V001__core_schema.sql").read_bytes())
    (tmp_path / "V002__conversation_messages.sql").write_bytes((project_root / "docs/migrations/V002__conversation_messages.sql").read_bytes())
    (tmp_path / "V003__broken.sql").write_text(
        "CREATE TABLE digital_employees (platform_id CHAR(26) NOT NULL COMMENT '平台', "
        "tenant_id CHAR(26) NOT NULL COMMENT '租户', employee_id CHAR(26) NOT NULL COMMENT '员工', "
        "PRIMARY KEY (platform_id, tenant_id, employee_id)) COMMENT='员工'; "
        "INSERT INTO schema_version (version) VALUES (3); INVALID SQL;",
        encoding="utf-8",
    )
    runner = MigrationRunner(lambda: mysql.connect(**config, database=database), tmp_path)

    result = runner.apply()

    assert result.action is PreflightAction.MIGRATION_FAILED
    assert result.applied_migrations == ("V001", "V002")
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name = 'schema_migration_history'"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 2
    finally:
        cursor.close()
        connection.close()
    baseline = MySqlMigrationStateReader(lambda: mysql.connect(**config, database=database)).read_baseline()
    plan = MigrationPreflight(load_migration_checksums(tmp_path)).assess(baseline)
    assert plan.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert plan.errors[0].startswith("partial_v003_schema:")


def test_runner_refuses_to_apply_when_another_migration_holds_database_lock(disposable_mysql_database) -> None:
    import hashlib

    from agent_platform.infrastructure.migrations import MigrationRunner, PreflightAction

    database, config = disposable_mysql_database
    lock_name = "agent-platform-migrate:" + hashlib.sha256(database.encode("utf-8")).hexdigest()[:32]
    lock_connection = mysql.connect(**config, database=database)
    lock_cursor = lock_connection.cursor()
    try:
        lock_cursor.execute("SELECT GET_LOCK(%s, 0)", (lock_name,))
        assert lock_cursor.fetchone()[0] == 1
        runner = MigrationRunner(
            lambda: mysql.connect(**config, database=database),
            Path(__file__).parents[3] / "docs" / "migrations",
            lock_timeout_seconds=1,
        )

        result = runner.apply()

        assert result.action is PreflightAction.MIGRATION_LOCKED
        assert result.database_changed is False
    finally:
        lock_cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_name,))
        lock_cursor.fetchone()
        lock_cursor.close()
        lock_connection.close()


def test_v006_schema_has_tenant_keys_and_chinese_comments(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        expected_tables = {
            "mcp_server_profiles",
            "tool_approval_requests",
            "tool_versions",
            "runs",
        }
        table_placeholders = ",".join(["%s"] * len(expected_tables))
        cursor.execute(
            "SELECT table_name, table_comment FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_name IN (" + table_placeholders + ")",
            tuple(sorted(expected_tables)),
        )
        tables = {name: comment for name, comment in cursor.fetchall()}
        assert expected_tables == tables.keys()
        assert all(_has_chinese(comment) for comment in tables.values())

        expected_columns = {
            "mcp_server_profiles": {
                "profile_id", "version", "transport", "command", "args_json",
                "working_directory_ref", "environment_secret_refs_json",
                "enabled_tool_names_json", "tool_catalog_sha256", "status",
            },
            "tool_approval_requests": {
                "approval_id", "run_id", "requested_by", "approved_by", "rejected_by",
                "tool_invocation_id", "arguments_ref", "arguments_sha256",
                "preview_ref", "preview_sha256", "confirmation_idempotency_key",
                "active_run_id", "state", "worker_id",
                "fencing_token", "lease_expires_at",
            },
            "tool_versions": {
                "mcp_server_profile_id", "mcp_server_profile_version",
                "remote_tool_name", "input_schema_sha256", "preview_tool_name",
                "mcp_risk_level", "idempotency_support",
            },
            "runs": {"submitted_by_user_id"},
        }
        for table, required in expected_columns.items():
            cursor.execute(
                "SELECT column_name, column_comment FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            )
            columns = dict(cursor.fetchall())
            assert required <= columns.keys()
            comment_columns = columns if table in {
                "mcp_server_profiles", "tool_approval_requests"
            } else {column: columns[column] for column in required}
            assert all(_has_chinese(comment) for comment in comment_columns.values())

        assert "MCP 调用配置" in tables["tool_versions"]
        assert "编排父子关联" in tables["runs"]

        cursor.execute(
            "SELECT column_name FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND table_name = 'runs' "
            "AND index_name = 'idx_run_platform_claim' ORDER BY seq_in_index"
        )
        assert tuple(row[0] for row in cursor.fetchall()) == (
            "platform_id", "state", "created_at", "run_id",
        )

        cursor.execute(
            "SELECT CHECK_CLAUSE FROM information_schema.check_constraints "
            "WHERE constraint_schema = DATABASE() AND constraint_name = 'ck_run_state'"
        )
        assert "AWAITING_APPROVAL" in cursor.fetchone()[0]
    finally:
        cursor.close()
        connection.close()


def test_v006_down_restores_the_v005_schema_boundary(
    tmp_path: Path, disposable_mysql_database
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    migration_directory = Path(__file__).parents[3] / "docs" / "migrations"
    v006_migrations = tmp_path / "migrations-v006"
    v006_migrations.mkdir()
    for version in range(1, 7):
        migration = next(
            path
            for path in migration_directory.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, v006_migrations / migration.name)
    MigrationRunner(
        lambda: mysql.connect(**config, database=database), v006_migrations
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        rollback = migration_directory.joinpath(
            "V006__mcp_profiles_and_approvals.down.sql"
        ).read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()

        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 5
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('mcp_server_profiles','tool_approval_requests')"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() "
            "AND ((table_name='runs' AND column_name='submitted_by_user_id') OR "
            "(table_name='tool_versions' AND column_name='mcp_server_profile_id'))"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema=DATABASE() "
            "AND table_name='runs' AND index_name IN "
            "('idx_run_session_latest','idx_run_platform_claim')"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT CHECK_CLAUSE FROM information_schema.check_constraints "
            "WHERE constraint_schema=DATABASE() AND constraint_name='ck_run_state'"
        )
        assert "AWAITING_APPROVAL" not in cursor.fetchone()[0]
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name='skill_file_entries'"
        )
        assert cursor.fetchone()[0] == 1
    finally:
        cursor.close()
        connection.close()


def test_v007_schema_has_tenant_keys_and_chinese_comments(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name='session_runtime_leases'"
        )
        table_comment = cursor.fetchone()[0]
        assert _has_chinese(table_comment)
        cursor.execute(
            "SELECT column_name,column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='session_runtime_leases'"
        )
        columns = dict(cursor.fetchall())
        assert set(columns) == {
            "platform_id", "tenant_id", "session_id", "run_id", "worker_id",
            "fencing_token", "lease_expires_at", "state", "created_at", "updated_at",
        }
        assert all(_has_chinese(comment) for comment in columns.values())
        cursor.execute(
            "SELECT constraint_name,table_name,column_name,referenced_table_name "
            "FROM information_schema.key_column_usage WHERE table_schema=DATABASE() "
            "AND table_name='session_runtime_leases' AND referenced_table_name IS NOT NULL "
            "ORDER BY constraint_name,ordinal_position"
        )
        references = {(name, table, column, target) for name, table, column, target in cursor.fetchall()}
        assert {
            ("fk_session_runtime_lease_session", "session_runtime_leases", "session_id", "sessions"),
            ("fk_session_runtime_lease_run", "session_runtime_leases", "run_id", "runs"),
        } <= references
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()


def test_v007_down_restores_the_v006_schema_boundary(
    tmp_path: Path, disposable_mysql_database
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    migration_directory = Path(__file__).parents[3] / "docs" / "migrations"
    v007_migrations = tmp_path / "migrations-v007"
    v007_migrations.mkdir()
    for version in range(1, 8):
        migration = next(
            path
            for path in migration_directory.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, v007_migrations / migration.name)
    MigrationRunner(
        lambda: mysql.connect(**config, database=database), v007_migrations
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        rollback = migration_directory.joinpath(
            "V007__session_runtime_leases.down.sql"
        ).read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 6
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name='session_runtime_leases'"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('mcp_server_profiles','tool_approval_requests')"
        )
        assert cursor.fetchone()[0] == 2
    finally:
        cursor.close()
        connection.close()

def test_v007_backfills_an_inflight_session_home_before_worker_upgrade(
    tmp_path: Path, disposable_mysql_database
) -> None:
    from agent_platform.domain.common import generate_database_id
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    migration_directory = Path(__file__).parents[3] / "docs" / "migrations"
    v006_directory = tmp_path / "migrations-v006"
    v006_directory.mkdir()
    v007_directory = tmp_path / "migrations-v007"
    v007_directory.mkdir()
    for version in range(1, 8):
        migration = next(
            path
            for path in migration_directory.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, v007_directory / migration.name)
        if version < 7:
            shutil.copyfile(migration, v006_directory / migration.name)
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(connection_factory, v006_directory).apply()

    session_id = generate_database_id()
    run_id = generate_database_id()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO platforms (platform_id,code,name,status) VALUES "
            "('plt-local','local','本地平台','ACTIVE')"
        )
        cursor.execute(
            "INSERT INTO tenants (platform_id,tenant_id,code,name,status) VALUES "
            "('plt-local','tenant-a','tenant-a','租户 A','ACTIVE')"
        )
        cursor.execute(
            "INSERT INTO users "
            "(platform_id,tenant_id,user_id,external_subject,username,display_name,status) "
            "VALUES ('plt-local','tenant-a','admin-local','subject-local','admin-local','管理员','ACTIVE')"
        )
        cursor.execute(
            "INSERT INTO sessions "
            "(platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status,metadata_json) "
            "VALUES ('plt-local','tenant-a',%s,'admin-local','deepseek','legacy-engine-session','ACTIVE','{}')",
            (session_id,),
        )
        cursor.execute(
            "INSERT INTO runs "
            "(platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state,"
            "worker_id,fencing_token,lease_expires_at,submitted_by_user_id) "
            "VALUES ('plt-local','tenant-a',%s,%s,'legacy-inflight',%s,'RUNNING','legacy-worker',"
            "12,TIMESTAMPADD(SECOND,60,CURRENT_TIMESTAMP(6)),'admin-local')",
            (run_id, session_id, "a" * 64),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()


    MigrationRunner(connection_factory, v007_directory).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT session_id,run_id,worker_id,fencing_token,state "
            "FROM session_runtime_leases WHERE platform_id='plt-local' AND tenant_id='tenant-a'"
        )
        assert cursor.fetchone() == (
            session_id,
            run_id,
            "legacy-worker",
            12,
            "ACTIVE",
        )
    finally:
        cursor.close()
        connection.close()


def test_v008_model_management_schema_has_tenant_keys_and_chinese_comments(
    disposable_mysql_database,
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    MigrationRunner(
        lambda: mysql.connect(**config, database=database),
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        expected_tables = {
            "model_connections",
            "model_catalog_items",
            "model_test_records",
        }
        cursor.execute(
            "SELECT table_name,table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name IN "
            "('model_connections','model_catalog_items','model_test_records')"
        )
        table_comments = dict(cursor.fetchall())
        assert set(table_comments) == expected_tables
        assert all(_has_chinese(comment) for comment in table_comments.values())

        cursor.execute(
            "SELECT table_name,column_name,column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name IN "
            "('model_connections','model_catalog_items','model_test_records')"
        )
        comments_by_table: dict[str, dict[str, str]] = {}
        for table_name, column_name, comment in cursor.fetchall():
            comments_by_table.setdefault(table_name, {})[column_name] = comment
        assert set(comments_by_table) == expected_tables
        assert all(
            _has_chinese(comment)
            for columns in comments_by_table.values()
            for comment in columns.values()
        )
        cursor.execute(
            "SELECT column_name,column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='model_routes' "
            "AND column_name IN ('model_connection_id','catalog_model_id','route_version')"
        )
        route_comments = dict(cursor.fetchall())
        assert set(route_comments) == {"model_connection_id", "catalog_model_id", "route_version"}
        assert all(_has_chinese(comment) for comment in route_comments.values())

        cursor.execute(
            "SELECT table_name,column_name,referenced_table_name,referenced_column_name "
            "FROM information_schema.key_column_usage WHERE table_schema=DATABASE() "
            "AND referenced_table_name IS NOT NULL AND table_name IN "
            "('model_catalog_items','model_routes','model_test_records')"
        )
        foreign_keys = set(cursor.fetchall())
        assert ("model_catalog_items", "connection_id", "model_connections", "connection_id") in foreign_keys
        assert ("model_routes", "model_connection_id", "model_connections", "connection_id") in foreign_keys
        assert ("model_routes", "catalog_model_id", "model_catalog_items", "model_id") in foreign_keys
        assert ("model_test_records", "connection_id", "model_connections", "connection_id") in foreign_keys

        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()


def test_v008_backfills_multiple_legacy_routes_to_one_tenant_connection(
    tmp_path: Path, disposable_mysql_database
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    project_migrations = Path(__file__).parents[3] / "docs" / "migrations"
    v007_migrations = tmp_path / "migrations-v007"
    v007_migrations.mkdir()
    for version in range(1, 8):
        migration = next(
            path
            for path in project_migrations.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, v007_migrations / migration.name)
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(connection_factory, v007_migrations).apply()

    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO platforms (platform_id,code,name,status) VALUES "
            "('plt-local','local','本地平台','ACTIVE')"
        )
        cursor.execute(
            "INSERT INTO tenants (platform_id,tenant_id,code,name,status) VALUES "
            "('plt-local','tenant-a','tenant-a','租户 A','ACTIVE')"
        )
        cursor.executemany(
            "INSERT INTO model_routes (platform_id,tenant_id,route_id,alias,provider,model_name,"
            "endpoint,protocol,auth_secret_ref,auth_secret_scope,auth_secret_provider,parameters_json,status) "
            "VALUES ('plt-local','tenant-a',%s,%s,'openai-compatible',%s,'http://host.docker.internal:63072/v1',"
            "'openai-chat-completions','local-secret','tenant','environment',JSON_OBJECT(),'ACTIVE')",
            (
                ("route-chat", "chat", "chat-model"),
                ("route-reasoning", "reasoning", "reasoning-model"),
            ),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    MigrationRunner(connection_factory, project_migrations).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT COUNT(DISTINCT model_connection_id),COUNT(DISTINCT catalog_model_id) "
            "FROM model_routes WHERE platform_id='plt-local' AND tenant_id='tenant-a'"
        )
        assert cursor.fetchone() == (1, 2)
        cursor.execute(
            "SELECT c.endpoint,c.auth_secret_ref,c.version,r.route_version "
            "FROM model_routes r JOIN model_connections c ON c.platform_id=r.platform_id "
            "AND c.tenant_id=r.tenant_id AND c.connection_id=r.model_connection_id "
            "WHERE r.platform_id='plt-local' AND r.tenant_id='tenant-a' ORDER BY r.route_id"
        )
        rows = cursor.fetchall()
        assert rows == [
            ("http://host.docker.internal:63072/v1", "local-secret", 1, 1),
            ("http://host.docker.internal:63072/v1", "local-secret", 1, 1),
        ]
        cursor.execute(
            "SELECT model_id FROM model_catalog_items WHERE platform_id='plt-local' "
            "AND tenant_id='tenant-a' AND connection_id=(SELECT model_connection_id FROM model_routes "
            "WHERE route_id='route-chat') ORDER BY model_id"
        )
        assert [row[0] for row in cursor.fetchall()] == ["chat-model", "reasoning-model"]
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()


def test_v009_runtime_configuration_schema_has_tenant_keys_and_chinese_comments(
    disposable_mysql_database,
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(
        connection_factory,
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        expected_tables = {"model_route_bindings", "deployment_runtime_config_versions"}
        cursor.execute(
            "SELECT table_name,table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name IN "
            "('model_route_bindings','deployment_runtime_config_versions')"
        )
        table_comments = dict(cursor.fetchall())
        assert set(table_comments) == expected_tables
        assert all(_has_chinese(comment) for comment in table_comments.values())

        for table in expected_tables:
            cursor.execute(
                "SELECT column_name,column_comment FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name=%s",
                (table,),
            )
            column_comments = dict(cursor.fetchall())
            assert column_comments
            assert all(_has_chinese(comment) for comment in column_comments.values())

        cursor.execute(
            "SELECT is_nullable,column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='execution_profiles' "
            "AND column_name='model_alias'"
        )
        assert cursor.fetchone() == (
            "YES",
            "历史兼容模型别名；新 Session 模型由独立 ModelRoute 或运行时默认解析",
        )

        changed_columns = {
            "deployments": {"runtime_config_version"},
            "sessions": {
                "runtime_config_version",
                "runtime_profile_source",
                "runtime_model_route_source",
            },
            "digital_employee_versions": {
                "execution_profile_id",
                "execution_profile_version",
                "approval_policy_json",
            },
        }
        for table, required in changed_columns.items():
            cursor.execute(
                "SELECT column_name,column_comment,is_nullable FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name=%s",
                (table,),
            )
            columns = {name: (comment, nullable) for name, comment, nullable in cursor.fetchall()}
            assert required <= columns.keys()
            assert all(_has_chinese(columns[name][0]) for name in required)
        assert columns["execution_profile_id"][1] == "YES"
        assert columns["execution_profile_version"][1] == "YES"
        assert columns["approval_policy_json"][1] == "YES"

        cursor.execute(
            "SELECT table_name,column_name,referenced_table_name,referenced_column_name "
            "FROM information_schema.key_column_usage WHERE table_schema=DATABASE() "
            "AND referenced_table_name IS NOT NULL AND table_name IN "
            "('model_route_bindings','deployment_runtime_config_versions','deployments','sessions')"
        )
        foreign_keys = set(cursor.fetchall())
        assert (
            "model_route_bindings", "route_id", "model_routes", "route_id"
        ) in foreign_keys
        assert (
            "deployment_runtime_config_versions", "deployment_id", "deployments", "deployment_id"
        ) in foreign_keys
        assert (
            "deployment_runtime_config_versions", "execution_profile_id", "execution_profiles", "profile_id"
        ) in foreign_keys
        assert (
            "sessions", "runtime_config_version", "deployment_runtime_config_versions", "config_version"
        ) in foreign_keys

        cursor.execute(
            "SELECT constraint_name,check_clause FROM information_schema.check_constraints "
            "WHERE constraint_schema=DATABASE() AND constraint_name IN "
            "('ck_runtime_config_mode','ck_runtime_config_inherit_no_engine_route_override',"
            "'ck_runtime_config_override_has_value')"
        )
        checks = dict(cursor.fetchall())
        assert set(checks) == {
            "ck_runtime_config_mode",
            "ck_runtime_config_inherit_no_engine_route_override",
            "ck_runtime_config_override_has_value",
        }
        assert "INHERIT" in checks["ck_runtime_config_mode"]
        assert "OVERRIDE" in checks["ck_runtime_config_mode"]
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()


def test_v016_conversation_workspace_schema_has_chinese_comments_and_tenant_keys(
    disposable_mysql_database,
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(
        connection_factory,
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        expected = {"conversation_workspaces", "conversation_workspace_files"}
        cursor.execute(
            "SELECT table_name,table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name IN "
            "('conversation_workspaces','conversation_workspace_files')"
        )
        comments = dict(cursor.fetchall())
        assert set(comments) == expected
        assert all(_has_chinese(value) for value in comments.values())

        for table in expected:
            cursor.execute(
                "SELECT column_name,column_comment FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name=%s",
                (table,),
            )
            columns = dict(cursor.fetchall())
            assert columns
            assert all(_has_chinese(comment) for comment in columns.values())

        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
        cursor.execute(
            "SELECT index_name,non_unique FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='conversation_workspace_files' "
            "AND index_name='uk_workspace_active_path'"
        )
        index_rows = cursor.fetchall()
        assert index_rows
        assert all(name == "uk_workspace_active_path" and non_unique == 0 for name, non_unique in index_rows)
        cursor.execute(
            "SELECT table_name,column_name,referenced_table_name,referenced_column_name "
            "FROM information_schema.key_column_usage WHERE table_schema=DATABASE() "
            "AND referenced_table_name IS NOT NULL AND table_name IN "
            "('conversation_workspaces','conversation_workspace_files')"
        )
        foreign_keys = set(cursor.fetchall())
        assert (
            "conversation_workspaces", "conversation_id", "conversations", "conversation_id"
        ) in foreign_keys
        assert (
            "conversation_workspaces", "workspace_profile_id", "workspace_profiles", "workspace_profile_id"
        ) in foreign_keys
        assert (
            "conversation_workspace_files", "artifact_id", "execution_artifacts", "artifact_id"
        ) in foreign_keys
    finally:
        cursor.close()
        connection.close()


def test_v017_execution_isolation_schema_has_chinese_comments_and_tenant_keys(
    disposable_mysql_database,
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(
        connection_factory,
        Path(__file__).parents[3] / "docs" / "migrations",
    ).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        expected_tables = {
            "tenant_execution_isolation_defaults",
            "sandbox_instances",
        }
        cursor.execute(
            "SELECT table_name,table_comment FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name IN "
            "('tenant_execution_isolation_defaults','sandbox_instances')"
        )
        comments = dict(cursor.fetchall())
        assert set(comments) == expected_tables
        assert all(_has_chinese(comment) for comment in comments.values())
        for table in expected_tables:
            cursor.execute(
                "SELECT column_name,column_comment FROM information_schema.columns "
                "WHERE table_schema=DATABASE() AND table_name=%s",
                (table,),
            )
            columns = dict(cursor.fetchall())
            assert columns
            assert all(_has_chinese(comment) for comment in columns.values())
            assert {"platform_id", "tenant_id"} <= columns.keys()
        cursor.execute(
            "SELECT column_comment FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='deployment_runtime_config_versions' "
            "AND column_name='execution_isolation_policy_json'"
        )
        comment = cursor.fetchone()
        assert comment is not None and _has_chinese(comment[0])
        cursor.execute(
            "SELECT index_name,non_unique FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='sandbox_instances' "
            "AND index_name='uk_sandbox_instance_scope_policy' ORDER BY seq_in_index"
        )
        indexes = cursor.fetchall()
        assert len(indexes) == 5 and all(row[1] == 0 for row in indexes)
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()


def test_v009_backfills_independent_route_defaults_and_active_deployments(
    tmp_path: Path, disposable_mysql_database
) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    database, config = disposable_mysql_database
    project_migrations = Path(__file__).parents[3] / "docs" / "migrations"
    v008_migrations = tmp_path / "migrations-v008"
    v008_migrations.mkdir()
    for version in range(1, 9):
        migration = next(
            path
            for path in project_migrations.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, v008_migrations / migration.name)
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(connection_factory, v008_migrations).apply()

    platform_id = "p" + "0" * 25
    tenant_id = "t" + "0" * 25
    user_id = "u" + "0" * 25
    employee_id = "e" + "0" * 25
    profile_id = "f" + "0" * 25
    binding_id = "b" + "0" * 25
    workspace_id = "w" + "0" * 25
    sandbox_id = "s" + "0" * 25
    connection_id = "model-conn-a"
    route_id = "route-local"
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO platforms (platform_id,code,name,status) VALUES (%s,'local','本地平台','ACTIVE')",
            (platform_id,),
        )
        cursor.execute(
            "INSERT INTO tenants (platform_id,tenant_id,code,name,status) VALUES (%s,%s,'tenant-a','租户 A','ACTIVE')",
            (platform_id, tenant_id),
        )
        cursor.execute(
            "INSERT INTO users (platform_id,tenant_id,user_id,external_subject,username,display_name,status) "
            "VALUES (%s,%s,%s,'subject-a','admin-a','管理员 A','ACTIVE')",
            (platform_id, tenant_id, user_id),
        )
        cursor.execute(
            "INSERT INTO model_connections (platform_id,tenant_id,connection_id,name,provider_kind,protocol,"
            "endpoint,auth_secret_ref,auth_secret_scope,auth_secret_provider,catalog_mode,status,version) "
            "VALUES (%s,%s,%s,'本地连接','openai-compatible','openai-chat-completions',"
            "'http://model.local/v1','secret-ref-a','tenant','environment','MANUAL','ACTIVE',1)",
            (platform_id, tenant_id, connection_id),
        )
        cursor.execute(
            "INSERT INTO model_catalog_items (platform_id,tenant_id,connection_id,model_id,display_name,"
            "capabilities_json,catalog_source,status) VALUES (%s,%s,%s,'gpt-local','本地模型',JSON_OBJECT(),'MANUAL','ACTIVE')",
            (platform_id, tenant_id, connection_id),
        )
        cursor.execute(
            "INSERT INTO model_routes (platform_id,tenant_id,route_id,alias,provider,model_name,endpoint,protocol,"
            "auth_secret_ref,auth_secret_scope,auth_secret_provider,parameters_json,status,model_connection_id,"
            "catalog_model_id,route_version) VALUES (%s,%s,%s,'local-route','openai-compatible','gpt-local',"
            "'http://model.local/v1','openai-chat-completions','secret-ref-a','tenant','environment',JSON_OBJECT(),"
            "'ACTIVE',%s,'gpt-local',1)",
            (platform_id, tenant_id, route_id, connection_id),
        )
        cursor.execute(
            "INSERT INTO workspace_profiles (platform_id,tenant_id,workspace_profile_id,version,mode,"
            "policy_json,status) VALUES (%s,%s,%s,1,'no-files',JSON_OBJECT(),'PUBLISHED')",
            (platform_id, tenant_id, workspace_id),
        )
        cursor.execute(
            "INSERT INTO sandbox_profiles (platform_id,tenant_id,sandbox_profile_id,version,network_policy,"
            "resource_limits_json,security_policy_json,status) "
            "VALUES (%s,%s,%s,1,'deny-all',JSON_OBJECT('cpu_limit',1),JSON_OBJECT(),'PUBLISHED')",
            (platform_id, tenant_id, sandbox_id),
        )
        cursor.execute(
            "INSERT INTO execution_profiles (platform_id,tenant_id,profile_id,version,engine_name,model_alias,"
            "model_route_id,workspace_profile_id,workspace_profile_version,sandbox_profile_id,sandbox_profile_version,"
            "tool_policy_json,approval_policy_json,context_policy_json,status) "
            "VALUES (%s,%s,%s,1,'deepseek_harness','legacy-gpt-local',%s,NULL,NULL,NULL,NULL,JSON_ARRAY(),JSON_OBJECT('name','none'),"
            "JSON_OBJECT('name','default'),'PUBLISHED')",
            (platform_id, tenant_id, profile_id, route_id),
        )
        cursor.execute(
            "INSERT INTO execution_profile_bindings (platform_id,tenant_id,binding_id,scope_type,scope_id,"
            "profile_id,profile_version,status) VALUES (%s,%s,%s,'user',%s,%s,1,'ACTIVE')",
            (platform_id, tenant_id, binding_id, user_id, profile_id),
        )
        cursor.execute(
            "INSERT INTO digital_employees (platform_id,tenant_id,employee_id,owner_user_id,name,role_name,"
            "description,status,published_to_gallery) VALUES (%s,%s,%s,%s,'员工 A','分析员','迁移用员工','ACTIVE',FALSE)",
            (platform_id, tenant_id, employee_id, user_id),
        )
        cursor.execute(
            "INSERT INTO digital_employee_versions (platform_id,tenant_id,employee_id,version,system_prompt,"
            "execution_profile_id,execution_profile_version,model_route_id,approval_policy_json,status) "
            "VALUES (%s,%s,%s,1,'请处理任务',%s,1,NULL,JSON_OBJECT('name','none'),'PUBLISHED')",
            (platform_id, tenant_id, employee_id, profile_id),
        )
        cursor.execute(
            "INSERT INTO digital_employee_versions (platform_id,tenant_id,employee_id,version,system_prompt,"
            "execution_profile_id,execution_profile_version,model_route_id,workspace_profile_id,"
            "workspace_profile_version,sandbox_profile_id,sandbox_profile_version,approval_policy_json,status) "
            "VALUES (%s,%s,%s,2,'请处理任务第二版',%s,1,NULL,%s,1,%s,1,JSON_OBJECT('name','none'),'PUBLISHED')",
            (platform_id, tenant_id, employee_id, profile_id, workspace_id, sandbox_id),
        )
        cursor.execute(
            "INSERT INTO deployments (platform_id,tenant_id,deployment_id,employee_id,employee_version,status,created_by) "
            "VALUES (%s,%s,'deployment-a',%s,1,'ACTIVE',%s)",
            (platform_id, tenant_id, employee_id, user_id),
        )
        cursor.execute(
            "INSERT INTO deployments (platform_id,tenant_id,deployment_id,employee_id,employee_version,status,created_by) "
            "VALUES (%s,%s,'deployment-b',%s,2,'DISABLED',%s)",
            (platform_id, tenant_id, employee_id, user_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    MigrationRunner(connection_factory, project_migrations).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT scope_type,scope_id,route_id,status FROM model_route_bindings "
            "WHERE platform_id=%s AND tenant_id=%s",
            (platform_id, tenant_id),
        )
        assert cursor.fetchall() == [("user", user_id, route_id, "ACTIVE")]
        cursor.execute(
            "SELECT d.status,d.runtime_config_version,c.config_mode,c.execution_profile_id,"
            "c.execution_profile_version,c.model_route_id,"
            "JSON_UNQUOTE(JSON_EXTRACT(c.model_route_snapshot_json,'$.model_id')) "
            "FROM deployments d JOIN deployment_runtime_config_versions c "
            "ON c.platform_id=d.platform_id AND c.tenant_id=d.tenant_id "
            "AND c.deployment_id=d.deployment_id AND c.config_version=d.runtime_config_version "
            "WHERE d.platform_id=%s AND d.tenant_id=%s AND d.deployment_id='deployment-a'",
            (platform_id, tenant_id),
        )
        assert cursor.fetchone() == (
            "ACTIVE", 1, "OVERRIDE", profile_id, 1, route_id, "gpt-local"
        )
        cursor.execute(
            "SELECT c.model_route_snapshot_json FROM deployment_runtime_config_versions c "
            "WHERE c.platform_id=%s AND c.tenant_id=%s AND c.deployment_id='deployment-a'",
            (platform_id, tenant_id),
        )
        raw_route_snapshot = cursor.fetchone()[0]
        route_snapshot_dict = (
            json.loads(raw_route_snapshot)
            if isinstance(raw_route_snapshot, str)
            else raw_route_snapshot
        )
        from agent_platform.domain.model_routes import ModelRouteSnapshot

        restored_route_snapshot = ModelRouteSnapshot.from_snapshot_dict(route_snapshot_dict)
        assert restored_route_snapshot.tenant_id == tenant_id
        assert restored_route_snapshot.route_id == route_id
        assert restored_route_snapshot.route_alias == "local-route"
        assert restored_route_snapshot.connection_id == connection_id
        assert restored_route_snapshot.connection_version == 1
        assert restored_route_snapshot.provider_kind == "openai-compatible"
        assert restored_route_snapshot.model_id == "gpt-local"
        assert restored_route_snapshot.secret_ref is not None
        assert restored_route_snapshot.secret_ref.secret_id == "secret-ref-a"
        cursor.execute(
            "SELECT d.status,d.runtime_config_version,c.config_mode,c.workspace_profile_id,"
            "c.sandbox_profile_id,JSON_UNQUOTE(JSON_EXTRACT(c.approval_policy_json,'$.name')) "
            "FROM deployments d JOIN deployment_runtime_config_versions c "
            "ON c.platform_id=d.platform_id AND c.tenant_id=d.tenant_id "
            "AND c.deployment_id=d.deployment_id AND c.config_version=d.runtime_config_version "
            "WHERE d.platform_id=%s AND d.tenant_id=%s AND d.deployment_id='deployment-b'",
            (platform_id, tenant_id),
        )
        assert cursor.fetchone() == (
            "DISABLED", 1, "OVERRIDE", workspace_id, sandbox_id, "none"
        )
        cursor.execute(
            "SELECT model_alias FROM execution_profiles WHERE platform_id=%s AND tenant_id=%s AND profile_id=%s",
            (platform_id, tenant_id, profile_id),
        )
        assert cursor.fetchone()[0] == "legacy-gpt-local"
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 19
    finally:
        cursor.close()
        connection.close()

    from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
    from agent_platform.application.catalog_service import CatalogService
    from agent_platform.application.control_plane import ControlPlaneService
    from agent_platform.application.engine_providers import EngineProviderRegistry
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.infrastructure.mysql_catalog import MySqlCatalogRepository

    identity = IdentityContext(platform_id, tenant_id, user_id, frozenset({"admin", "member"}))
    runtime = FakeRuntimeAdapter()
    control_plane = ControlPlaneService(
        CatalogService(MySqlCatalogRepository(connection_factory)),
        runtime,
        engine_providers=EngineProviderRegistry.for_runtime(runtime, simulate_known_engines=True),
    )
    migrated_session = control_plane.create_session(identity, "deployment-a")
    assert migrated_session.model_route_id == route_id
    assert migrated_session.model_route_snapshot == restored_route_snapshot


def test_v009_down_restores_the_v008_schema_boundary(tmp_path: Path, disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    migration_directory = Path(__file__).parents[3] / "docs" / "migrations"
    connection_factory = lambda: mysql.connect(**config, database=database)
    v009_migrations = tmp_path / "migrations-v009"
    v009_migrations.mkdir()
    for version in range(1, 10):
        migration = next(path for path in migration_directory.glob(f"V{version:03d}__*.sql") if ".down." not in path.name)
        shutil.copyfile(migration, v009_migrations / migration.name)
    MigrationRunner(connection_factory, v009_migrations).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        rollback = migration_directory.joinpath(
            "V009__deployment_runtime_config.down.sql"
        ).read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 8
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('model_route_bindings','deployment_runtime_config_versions')"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() "
            "AND ((table_name='deployments' AND column_name='runtime_config_version') "
            "OR (table_name='sessions' AND column_name IN ('runtime_config_version','runtime_profile_source','runtime_model_route_source')))"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT is_nullable FROM information_schema.columns WHERE table_schema=DATABASE() "
            "AND table_name='execution_profiles' AND column_name='model_alias'"
        )
        assert cursor.fetchone()[0] == "NO"
    finally:
        cursor.close()
        connection.close()

def test_v008_down_restores_the_v007_schema_boundary(tmp_path: Path, disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    project_migrations = Path(__file__).parents[3] / "docs" / "migrations"
    migration_directory = tmp_path / "migrations-v008"
    migration_directory.mkdir()
    for version in range(1, 9):
        migration = next(
            path
            for path in project_migrations.glob(f"V{version:03d}__*.sql")
            if ".down." not in path.name
        )
        shutil.copyfile(migration, migration_directory / migration.name)
    connection_factory = lambda: mysql.connect(**config, database=database)
    MigrationRunner(connection_factory, migration_directory).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        rollback = project_migrations.joinpath(
            "V008__tenant_model_management.down.sql"
        ).read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()
        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 7
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('model_connections','model_catalog_items','model_test_records')"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=DATABASE() "
            "AND table_name='model_routes' AND column_name IN "
            "('model_connection_id','catalog_model_id','route_version')"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name='session_runtime_leases'"
        )
        assert cursor.fetchone()[0] == 1
    finally:
        cursor.close()
        connection.close()


def test_v018_down_removes_only_the_personal_queue_index(disposable_mysql_database, tmp_path: Path) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    migration_root = Path(__file__).parents[3] / "docs" / "migrations"
    v018_migrations = tmp_path / "v018-migrations"
    v018_migrations.mkdir()
    for path in migration_root.glob("V[0-9][0-9][0-9]__*.sql"):
        version = int(path.name[1:4])
        if version <= 18:
            shutil.copyfile(path, v018_migrations / path.name)
    MigrationRunner(connection_factory, v018_migrations).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        rollback = migration_root.joinpath(
            "V018__personal_run_queue_index.down.sql"
        ).read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()

        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 17
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='runs' "
            "AND index_name='idx_run_submitter_queue'"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT seq_in_index,column_name FROM information_schema.statistics "
            "WHERE table_schema=DATABASE() AND table_name='runs' "
            "AND index_name='fk_run_submitter' ORDER BY seq_in_index"
        )
        assert cursor.fetchall() == [
            (1, "platform_id"),
            (2, "tenant_id"),
            (3, "submitted_by_user_id"),
        ]
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.columns "
            "WHERE table_schema=DATABASE() AND table_name='runs' "
            "AND column_name IN ('run_id','submitted_by_user_id','created_at')"
        )
        assert cursor.fetchone()[0] == 3
    finally:
        cursor.close()
        connection.close()


def test_v019_down_removes_only_new_slot_and_preference_tables(disposable_mysql_database) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner, split_sql_statements

    database, config = disposable_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    migration_root = Path(__file__).parents[3] / "docs" / "migrations"
    MigrationRunner(connection_factory, migration_root).apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        rollback = migration_root.joinpath(
            "V019__sandbox_execution_slots.down.sql"
        ).read_text(encoding="utf-8")
        for statement in split_sql_statements(rollback):
            cursor.execute(statement)
        connection.commit()

        cursor.execute("SELECT MAX(version) FROM schema_version")
        assert cursor.fetchone()[0] == 18
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
            "AND table_name IN ('sandbox_execution_slots','user_sandbox_concurrency_preferences')"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute("SELECT COUNT(*) FROM sandbox_instances")
        assert cursor.fetchone()[0] == 0
    finally:
        cursor.close()
        connection.close()
