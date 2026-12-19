"""MySQL integration tests for Conversation workspace fencing, manifests, and artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agent_platform.domain.common import DomainError

mysql = pytest.importorskip("mysql.connector")


class _RedactedMySqlConfig(dict[str, object]):
    def __repr__(self) -> str:
        return "MySQL test connection config(<redacted>)"


@pytest.fixture
def workspace_mysql_database():
    if os.environ.get("AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE") != "1":
        pytest.skip("set AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE=1 for disposable MySQL integration")
    database = f"agent_platform_workspace_test_{secrets.token_hex(5)}"
    config = _RedactedMySqlConfig(
        {
            "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
            "port": int(os.environ.get("MYSQL_PORT", "3306")),
            "user": os.environ.get("MYSQL_USER", "root"),
            "password": os.environ.get("MYSQL_PASSWORD", ""),
        }
    )
    root = mysql.connect(**config)
    cursor = root.cursor()
    try:
        cursor.execute(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        root.commit()
    finally:
        cursor.close()
        root.close()
    try:
        yield database, config
    finally:
        cleanup = mysql.connect(**config, autocommit=True)
        cursor = cleanup.cursor()
        try:
            cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
        finally:
            cursor.close()
            cleanup.close()


def _migrate_and_seed(connection_factory) -> None:
    from agent_platform.infrastructure.migrations import MigrationRunner

    MigrationRunner(connection_factory, Path(__file__).parents[3] / "docs" / "migrations").apply()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute("INSERT INTO platforms (platform_id,code,name,status) VALUES ('platform-a','local','本地平台','ACTIVE')")
        cursor.executemany(
            "INSERT INTO tenants (platform_id,tenant_id,code,name,status) VALUES ('platform-a',%s,%s,%s,'ACTIVE')",
            (("tenant-a", "tenant-a", "租户 A"), ("tenant-b", "tenant-b", "租户 B")),
        )
        cursor.execute(
            "INSERT INTO users (platform_id,tenant_id,user_id,external_subject,username,display_name,status) "
            "VALUES ('platform-a','tenant-a','user-a','subject-a','user-a','用户 A','ACTIVE')"
        )
        cursor.execute(
            "INSERT INTO sessions (platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status) "
            "VALUES ('platform-a','tenant-a','session-a','user-a','deepseek_harness','engine-session-a','ACTIVE')"
        )
        cursor.executemany(
            "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state) "
            "VALUES ('platform-a','tenant-a',%s,'session-a',%s,REPEAT('b',64),'RUNNING')",
            (("run-a", "idem-a"), ("run-b", "idem-b")),
        )
        cursor.execute(
            "INSERT INTO conversations (platform_id,tenant_id,conversation_id,title,is_group,status,created_by,conversation_mode) "
            "VALUES ('platform-a','tenant-a','conversation-a','工作区测试',FALSE,'ACTIVE','user-a','SINGLE_AGENT')"
        )
        cursor.execute(
            "INSERT INTO conversation_participants (platform_id,tenant_id,conversation_id,user_id,role) "
            "VALUES ('platform-a','tenant-a','conversation-a','user-a','owner')"
        )
        policy = json.dumps(
            {
                "files": True,
                "persistent": True,
                "file_operations": ["read", "create", "edit", "delete"],
                "allowed_extensions": [".txt"],
                "max_file_bytes": 1024,
                "max_files": 10,
                "max_total_bytes": 10240,
            }
        )
        cursor.execute(
            "INSERT INTO workspace_profiles (platform_id,tenant_id,workspace_profile_id,version,mode,project_id,policy_json,status) "
            "VALUES ('platform-a','tenant-a','profile-a',1,'persistent',NULL,%s,'PUBLISHED')",
            (policy,),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()


def _new_workspace(identity, provider):
    from agent_platform.domain.workspaces import ConversationWorkspace

    workspace = ConversationWorkspace.new(
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        conversation_id="conversation-a",
        profile_id="profile-a",
        profile_version=1,
        mode="persistent",
        retention_policy="conversation",
        storage_ref="workspace:pending",
        quota_bytes=10240,
        quota_files=10,
    )
    return replace(workspace, storage_ref=provider.create(workspace))


def test_mysql_workspace_lease_manifest_delete_restore_and_snapshot_restart(
    tmp_path: Path, workspace_mysql_database
) -> None:
    from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.domain.workspaces import WorkspaceFileEntry
    from agent_platform.infrastructure.mysql_execution import MySqlExecutionRepository
    from agent_platform.infrastructure.mysql_workspaces import MySqlConversationWorkspaceRepository

    database, config = workspace_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    _migrate_and_seed(connection_factory)
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset({"admin"}))
    repository = MySqlConversationWorkspaceRepository(connection_factory)
    provider = LocalWorkspaceProvider(tmp_path / "workspaces")
    workspace = _new_workspace(identity, provider)
    repository.create_workspace(identity, workspace)
    execution_repository = MySqlExecutionRepository(connection_factory)
    execution_repository.save_session_workspace_ref(identity, "session-a", workspace.storage_ref)
    # 同一 Session 的后续 Run 必须幂等复用工作区，不能把 MySQL rowcount=0 误判为会话不存在。
    execution_repository.save_session_workspace_ref(identity, "session-a", workspace.storage_ref)
    with pytest.raises(DomainError, match="不能切换到另一个 Conversation 工作区"):
        execution_repository.save_session_workspace_ref(identity, "session-a", "workspace:different")
    leased = repository.acquire_lease(
        identity, workspace.workspace_id, run_id="run-a", worker_id="worker-a",
        fencing_token=1, expires_at=datetime.now(UTC) + timedelta(seconds=60),
    )
    file = WorkspaceFileEntry.new(
        workspace.workspace_id, "report.txt", "text/plain", 4, "a" * 64, source_run_id="run-a"
    )
    recorded = repository.upsert_file(
        identity, workspace.workspace_id, file, expected_revision=leased.manifest_revision,
        run_id="run-a", worker_id="worker-a", fencing_token=1,
    )
    now = datetime.now(UTC)
    tombstone, deleted = repository.tombstone_file(
        identity, workspace.workspace_id, "report.txt", expected_revision=recorded.manifest_revision,
        run_id="run-a", worker_id="worker-a", fencing_token=1,
        expires_at=now + timedelta(days=7), now=now,
    )
    assert tombstone.state.value == "TOMBSTONED" and deleted.used_bytes == 0
    restored, restored_workspace = repository.restore_file(
        identity, workspace.workspace_id, "report.txt", expected_revision=deleted.manifest_revision,
        run_id="run-a", worker_id="worker-a", fencing_token=1, now=now,
    )
    assert restored.state.value == "ACTIVE" and restored_workspace.used_bytes == 4
    restarted_repository = MySqlConversationWorkspaceRepository(connection_factory)
    assert restarted_repository.get_workspace(identity, workspace.workspace_id).manifest_revision == restored_workspace.manifest_revision
    assert [item.relative_path for item in restarted_repository.list_files(identity, workspace.workspace_id)] == ["report.txt"]

    snapshot_data = {
        "employee_id": "employee-a", "employee_version": 1,
        "skill_version_ids": [], "tool_version_ids": [],
        "skill_version_refs": [], "tool_version_refs": [],
        "execution_profile_id": "profile-a", "execution_profile_version": 1,
        "engine_name": "deepseek_harness",
        "conversation_id": "conversation-a", "workspace_id": workspace.workspace_id,
        "workspace_profile_id": "profile-a", "workspace_profile_version": 1,
        "workspace_operations": ["read", "create", "edit"],
        "workspace_allowed_extensions": [".txt", ".md"],
        "workspace_max_file_bytes": 1024, "workspace_max_files": 10,
        "workspace_max_total_bytes": 1024, "workspace_delete_recovery_days": 7,
    }
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE runs SET snapshot_json=%s WHERE platform_id='platform-a' AND tenant_id='tenant-a' AND run_id='run-a'",
            (json.dumps(snapshot_data),),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    restored_run = execution_repository.get_run(identity, "run-a")
    assert restored_run.snapshot.workspace_id == workspace.workspace_id
    assert restored_run.snapshot.workspace_profile_version == 1
    assert restored_run.snapshot.workspace_operations == ("read", "create", "edit")
    with pytest.raises(DomainError, match="资源不存在"):
        repository.get_workspace(IdentityContext("platform-a", "tenant-b", "user-a", frozenset()), workspace.workspace_id)


def test_mysql_reclaimed_prestart_run_releases_only_old_worker_workspace_lease(
    tmp_path: Path, workspace_mysql_database,
) -> None:
    from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.infrastructure.mysql_workspaces import MySqlConversationWorkspaceRepository

    database, config = workspace_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    _migrate_and_seed(connection_factory)
    identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset({"admin"}))
    repository = MySqlConversationWorkspaceRepository(connection_factory)
    provider = LocalWorkspaceProvider(tmp_path / "recovered-workspaces")
    workspace = _new_workspace(identity, provider)
    repository.create_workspace(identity, workspace)
    old_lease = repository.acquire_lease(
        identity, workspace.workspace_id, run_id="run-a", worker_id="worker-old",
        fencing_token=1, expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    released = repository.release_superseded_run_leases(
        identity, "run-a", "worker-new",
    )
    recovered = repository.get_workspace(identity, workspace.workspace_id)
    new_lease = repository.acquire_lease(
        identity, workspace.workspace_id, run_id="run-a", worker_id="worker-new",
        fencing_token=old_lease.lease_fencing_token + 1,
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    assert released == 1
    assert recovered.lease_run_id is None and recovered.lease_worker_id is None
    assert new_lease.lease_worker_id == "worker-new"
    with pytest.raises(DomainError, match="fencing token"):
        repository.release_lease(
            identity, workspace.workspace_id, run_id="run-a", worker_id="worker-old",
            fencing_token=old_lease.lease_fencing_token,
        )


def test_mysql_workspace_collector_persists_artifact_versions_and_is_idempotent(
    tmp_path: Path, workspace_mysql_database
) -> None:
    from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
    from agent_platform.application.artifacts import ArtifactService
    from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
    from agent_platform.application.workspace_artifacts import WorkspaceArtifactCollector
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.infrastructure.mysql_artifacts import MySqlArtifactRepository
    from agent_platform.infrastructure.mysql_catalog import MySqlCatalogRepository
    from agent_platform.infrastructure.mysql_conversations import MySqlConversationRepository
    from agent_platform.infrastructure.mysql_storage import MySqlMediaAssetRepository
    from agent_platform.infrastructure.mysql_workspaces import MySqlConversationWorkspaceRepository
    from agent_platform.ports.storage import LocalObjectStore

    database, config = workspace_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    _migrate_and_seed(connection_factory)
    worker = IdentityContext("platform-a", "tenant-a", "worker-a", frozenset({"worker"}), auth_source="worker")
    workspace_repository = MySqlConversationWorkspaceRepository(connection_factory)
    provider = LocalWorkspaceProvider(tmp_path / "workspaces")
    workspace = _new_workspace(worker, provider)
    workspace_repository.create_workspace(worker, workspace)
    catalog_repository = MySqlCatalogRepository(connection_factory)
    service = ConversationWorkspaceService(
        workspace_repository,
        MySqlConversationRepository(connection_factory),
        catalog_repository.get_workspace_profile,
        storage_provider=provider,
    )
    object_store = LocalObjectStore(
        tmp_path / "objects", metadata_repository=MySqlMediaAssetRepository(connection_factory)
    )
    artifact_service = ArtifactService(MySqlArtifactRepository(connection_factory), object_store)
    collector = WorkspaceArtifactCollector(service, artifact_service, provider, catalog_repository.get_workspace_profile)
    (provider.root_for(workspace) / "summary.txt").write_text("run one", encoding="utf-8")

    first_lease = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id="conversation-a", run_id="run-a",
        worker_id="worker-a", ttl_seconds=60,
    )
    extended_shared_lease = service.extend_shared_worker_lease(
        worker, workspace.workspace_id, owner_run_id="run-a", owner_worker_id="worker-a",
        fencing_token=first_lease.lease_fencing_token, ttl_seconds=120,
    )
    assert extended_shared_lease.lease_run_id == "run-a"
    assert extended_shared_lease.lease_worker_id == "worker-a"
    assert extended_shared_lease.lease_fencing_token == first_lease.lease_fencing_token
    assert extended_shared_lease.lease_expires_at >= first_lease.lease_expires_at
    first = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id="conversation-a",
        workspace_profile_id="profile-a", workspace_profile_version=1, run_id="run-a",
        worker_id="worker-a", fencing_token=first_lease.lease_fencing_token,
        source_engine="deepseek_harness",
    )
    assert first.status == "SUCCEEDED" and len(first.artifacts) == 1
    first_artifact = first.artifacts[0]
    assert first_artifact.status.value == "READY"
    assert first_artifact.run_id == "run-a"
    assert first_artifact.content_sha256 == hashlib.sha256(b"run one").hexdigest()
    assert artifact_service.read_bytes(worker, first_artifact.artifact_id) == b"run one"
    replay = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id="conversation-a",
        workspace_profile_id="profile-a", workspace_profile_version=1, run_id="run-a",
        worker_id="worker-a", fencing_token=first_lease.lease_fencing_token,
        source_engine="deepseek_harness",
    )
    assert replay.unchanged_files == 1 and replay.artifacts == ()
    service.release_worker_lease(worker, workspace.workspace_id, run_id="run-a", worker_id="worker-a", fencing_token=first_lease.lease_fencing_token)

    (provider.root_for(workspace) / "summary.txt").write_text("run two", encoding="utf-8")
    second_lease = service.acquire_worker_lease(
        worker, workspace.workspace_id, conversation_id="conversation-a", run_id="run-b",
        worker_id="worker-b", ttl_seconds=60,
    )
    second = collector.collect(
        worker, workspace_id=workspace.workspace_id, conversation_id="conversation-a",
        workspace_profile_id="profile-a", workspace_profile_version=1, run_id="run-b",
        worker_id="worker-b", fencing_token=second_lease.lease_fencing_token,
        source_engine="deepseek_harness",
    )
    assert len(second.artifacts) == 1
    second_artifact = second.artifacts[0]
    assert second_artifact.artifact_id != first_artifact.artifact_id
    assert second_artifact.status.value == "READY" and second_artifact.run_id == "run-b"
    assert artifact_service.read_bytes(worker, first_artifact.artifact_id) == b"run one"
    assert artifact_service.read_bytes(worker, second_artifact.artifact_id) == b"run two"
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM execution_artifacts WHERE platform_id='platform-a' AND tenant_id='tenant-a' AND conversation_id='conversation-a'")
        assert cursor.fetchone()[0] == 2
        cursor.execute("SELECT COUNT(*) FROM media_assets WHERE platform_id='platform-a' AND tenant_id='tenant-a'")
        assert cursor.fetchone()[0] == 2
    finally:
        cursor.close()
        connection.close()


def test_mysql_workspace_manifest_accepts_authorized_sibling_slot_lease(
    tmp_path: Path, workspace_mysql_database,
) -> None:
    from agent_platform.adapters.workspace.local import LocalWorkspaceProvider
    from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
    from agent_platform.application.conversations import ConversationService
    from agent_platform.domain.execution_isolation import SandboxReuseScope
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.domain.sandbox import sha256_scope_key
    from agent_platform.domain.workspaces import WorkspaceFileEntry
    from agent_platform.infrastructure.mysql_execution_slot_repository import (
        MySqlSandboxExecutionSlotRepository,
    )
    from agent_platform.infrastructure.mysql_sandbox_repository import (
        MySqlSandboxInstanceRepository,
    )
    from agent_platform.infrastructure.mysql_workspaces import MySqlConversationWorkspaceRepository

    database, config = workspace_mysql_database
    connection_factory = lambda: mysql.connect(**config, database=database)
    _migrate_and_seed(connection_factory)
    identity = IdentityContext("platform-a", "tenant-a", "worker-a", frozenset(), auth_source="worker")
    owner_identity = IdentityContext("platform-a", "tenant-a", "user-a", frozenset(), auth_source="worker-owner")
    workspace_repository = MySqlConversationWorkspaceRepository(connection_factory)
    slot_repository = MySqlSandboxExecutionSlotRepository(connection_factory)
    workspace_repository.set_execution_slot_repository(slot_repository)
    provider = LocalWorkspaceProvider(tmp_path / "workspaces")
    workspace = _new_workspace(identity, provider)
    workspace_repository.create_workspace(identity, workspace)
    existing_lease = workspace_repository.acquire_lease(
        identity, workspace.workspace_id, run_id="run-a", worker_id="worker-a",
        fencing_token=1, expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )

    scope_hash = sha256_scope_key(identity.tenant_id, "user", "user-a")
    policy_hash = sha256_scope_key("per-user-policy")
    sibling_session = "session-c"
    sibling_run = "run-c"
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO user_sandbox_concurrency_preferences "
            "(platform_id,tenant_id,user_id,max_concurrent_runs) VALUES ('platform-a','tenant-a','user-a',2)",
        )
        cursor.execute(
            "INSERT INTO sessions (platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status) "
            "VALUES ('platform-a','tenant-a',%s,'user-a','deepseek_harness','engine-session-c','ACTIVE')",
            (sibling_session,),
        )
        snapshot = json.dumps({
            "sandbox_scope_key_hash": scope_hash,
            "sandbox_policy_fingerprint": policy_hash,
            "execution_isolation_policy": {"reuse_scope": "PER_USER"},
        })
        for run_id, session_id, worker_id, idem in (
            ("run-a", "session-a", "worker-a", "idem-a"),
            (sibling_run, sibling_session, "worker-c", "idem-c"),
        ):
            cursor.execute(
                "UPDATE runs SET state='RUNNING',worker_id=%s,fencing_token=1,submitted_by_user_id='user-a',"
                "snapshot_json=%s WHERE platform_id='platform-a' AND tenant_id='tenant-a' AND run_id=%s",
                (worker_id, snapshot, run_id),
            )
            if cursor.rowcount == 0 and run_id == sibling_run:
                cursor.execute(
                    "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state,"
                    "worker_id,fencing_token,submitted_by_user_id,snapshot_json) "
                    "VALUES ('platform-a','tenant-a',%s,%s,%s,REPEAT('c',64),'RUNNING',%s,1,'user-a',%s)",
                    (run_id, session_id, idem, worker_id, snapshot),
                )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    sandbox_repository = MySqlSandboxInstanceRepository(connection_factory)
    now = datetime.now(UTC)
    host = sandbox_repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, "user-a"),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=scope_hash,
        policy_fingerprint=policy_hash,
        policy_version=1,
        provider_kind="DOCKER",
        runtime_class="runc",
        run_id="run-a",
        worker_id="worker-a",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
    )
    assert host is not None
    host = sandbox_repository.mark_running(
        identity, host.sandbox_instance_id, run_id="run-a", worker_id="worker-a",
        fencing_token=host.fencing_token, provider_ref="parent-container-opaque", now=now,
    )
    host = sandbox_repository.activate_shared_host(
        identity, host.sandbox_instance_id, run_id="run-a", worker_id="worker-a",
        fencing_token=host.fencing_token, now=now,
    )
    expiry = now + timedelta(minutes=2)
    owner_slot = slot_repository.claim(
        owner_identity, sandbox_instance_id=host.sandbox_instance_id, run_id="run-a", session_id="session-a",
        worker_id="worker-a", max_slots=2, lease_expires_at=expiry,
        authorized_workspace_ids=(workspace.workspace_id,),
    )
    sibling_slot = slot_repository.claim(
        owner_identity, sandbox_instance_id=host.sandbox_instance_id, run_id=sibling_run, session_id=sibling_session,
        worker_id="worker-c", max_slots=2, lease_expires_at=expiry,
        authorized_workspace_ids=(workspace.workspace_id,),
    )
    assert owner_slot is not None and sibling_slot is not None
    assert slot_repository.bind_provider_slot(
        identity, owner_slot, worker_id="worker-a", fencing_token=owner_slot.fencing_token,
        provider_slot_ref=b"owner-slot",
    )
    assert slot_repository.bind_provider_slot(
        identity, sibling_slot, worker_id="worker-c", fencing_token=sibling_slot.fencing_token,
        provider_slot_ref=b"sibling-slot",
    )
    assert slot_repository.shared_workspace_lease_allows(
        identity, workspace_id=workspace.workspace_id, owner_run_id="run-a", owner_worker_id="worker-a",
        sibling_run_id=sibling_run, sibling_worker_id="worker-c",
    )

    owner_file = WorkspaceFileEntry.new(
        workspace.workspace_id, "owner.txt", "text/plain", 5, "a" * 64, source_run_id="run-a",
    )
    owner_update = workspace_repository.upsert_file(
        identity, workspace.workspace_id, owner_file,
        expected_revision=existing_lease.manifest_revision,
        run_id="run-a", worker_id="worker-a", fencing_token=existing_lease.lease_fencing_token,
    )
    file = WorkspaceFileEntry.new(
        workspace.workspace_id, "sibling.txt", "text/plain", 7, "f" * 64, source_run_id=sibling_run,
    )
    updated = workspace_repository.upsert_file(
        identity, workspace.workspace_id, file,
        expected_revision=existing_lease.manifest_revision,
        run_id=sibling_run, worker_id="worker-c", fencing_token=existing_lease.lease_fencing_token,
    )
    assert updated.manifest_revision == existing_lease.manifest_revision + 2
    assert owner_update.manifest_revision == existing_lease.manifest_revision + 1
    assert updated.used_bytes == 12

    workspace_service = ConversationWorkspaceService(
        workspace_repository,
        ConversationService(),
        lambda *_args, **_kwargs: None,
        execution_slot_repository=slot_repository,
    )
    sibling_files = workspace_service.list_files_for_run(
        identity,
        workspace.workspace_id,
        run_id=sibling_run,
        worker_id="worker-c",
        fencing_token=existing_lease.lease_fencing_token,
    )
    assert {item.relative_path for item in sibling_files} == {"owner.txt", "sibling.txt"}
