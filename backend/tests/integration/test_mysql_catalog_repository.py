"""backend-owned MySQL catalog repositories 的 disposable integration tests。"""

from __future__ import annotations

import os
import secrets
from dataclasses import replace
from pathlib import Path

import pytest

mysql = pytest.importorskip("mysql.connector")


class _RedactedMySqlConfig(dict[str, object]):
    """避免 pytest 失败回溯打印测试库密码。"""

    def __repr__(self) -> str:
        return "MySQL catalog test config(<redacted>)"


@pytest.fixture
def mysql_catalog_database():
    if os.environ.get("AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE") != "1":
        pytest.skip("set AGENT_PLATFORM_MYSQL_TEST_ALLOW_CREATE_DATABASE=1 for disposable MySQL integration")
    database = f"agent_platform_catalog_test_{secrets.token_hex(5)}"
    config = _RedactedMySqlConfig({
        "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "port": int(os.environ.get("MYSQL_PORT", "3306")),
        "user": os.environ.get("MYSQL_USER", "root"),
        "password": os.environ.get("MYSQL_PASSWORD", ""),
    })
    root = mysql.connect(**config)
    cursor = root.cursor()
    try:
        cursor.execute(f"CREATE DATABASE `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        root.commit()
    finally:
        cursor.close()
        root.close()
    try:
        from agent_platform.infrastructure.migrations import MigrationRunner, PreflightAction

        runner = MigrationRunner(lambda: mysql.connect(**config, database=database), Path(__file__).parents[3] / "docs" / "migrations")
        result = runner.apply()
        if result.action is not PreflightAction.APPLY_MIGRATIONS:
            raise AssertionError(f"test database migration failed: {result}")
        connection = mysql.connect(**config, database=database)
        cursor = connection.cursor()
        try:
            cursor.execute(
                "INSERT INTO platforms (platform_id, code, name, status) VALUES (%s, %s, %s, %s)",
                ("plt-local", "platform-local", "本地平台", "ACTIVE"),
            )
            cursor.execute(
                "INSERT INTO tenants (platform_id, tenant_id, code, name, status) VALUES (%s, %s, %s, %s, %s)",
                ("plt-local", "tenant-a", "tenant-a", "租户 A", "ACTIVE"),
            )
            cursor.execute(
                "INSERT INTO tenants (platform_id, tenant_id, code, name, status) VALUES (%s, %s, %s, %s, %s)",
                ("plt-local", "tenant-b", "tenant-b", "租户 B", "ACTIVE"),
            )
            cursor.execute(
                "INSERT INTO users (platform_id, tenant_id, user_id, external_subject, username, display_name, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                ("plt-local", "tenant-a", "admin-local", "subject-admin-local", "admin-local", "本地管理员", "ACTIVE"),
            )
            cursor.execute(
                "INSERT INTO users (platform_id, tenant_id, user_id, external_subject, username, display_name, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                ("plt-local", "tenant-b", "admin-other", "subject-admin-other", "admin-other", "租户 B 管理员", "ACTIVE"),
            )
            connection.commit()
        finally:
            cursor.close()
            connection.close()
        yield database, config
    finally:
        cleanup = mysql.connect(**config)
        cursor = cleanup.cursor()
        try:
            cursor.execute(f"DROP DATABASE IF EXISTS `{database}`")
            cleanup.commit()
        finally:
            cursor.close()
            cleanup.close()


def test_mysql_catalog_repository_round_trips_versioned_resources_and_tenant_scope(mysql_catalog_database) -> None:
    from agent_platform.adapters.identity.fake import FakeIdentityProvider
    from agent_platform.domain.catalog import (
        Deployment,
        DigitalEmployee,
        DigitalEmployeeVersion,
        ExecutionProfile,
        LifecycleStatus,
        SkillType,
        SkillVersion,
        ToolVersion,
    )
    from agent_platform.domain.common import DomainError
    from agent_platform.domain.deployment_runtime import (
        DeploymentRuntimeConfig,
        DeploymentRuntimeMode,
    )
    from agent_platform.domain.execution_isolation import (
        ExecutionIsolationMode,
        ExecutionIsolationPolicy,
        SandboxProviderKind,
        SandboxReuseScope,
    )
    from agent_platform.domain.model_routes import (
        ModelCatalogItem,
        ModelCatalogSource,
        ModelConnection,
        ModelProfile,
        ModelRoute,
        SecretRef,
    )
    from agent_platform.infrastructure.mysql_catalog import MySqlCatalogRepository
    from agent_platform.ports.workspaces import SandboxProfile, WorkspaceMode, WorkspaceProfile

    database, config = mysql_catalog_database
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = MySqlCatalogRepository(lambda: mysql.connect(**config, database=database))
    tool = ToolVersion("tool-000000000001", identity.tenant_id, "echo", "回显文本", {"type": "object"}).publish()
    repository.save_tool(identity, tool)
    assert repository.get_tool(identity, tool.tool_id) == tool

    skill = SkillVersion(
        "skill-000000000001",
        identity.tenant_id,
        "回声 Skill",
        SkillType.TOOL_BUNDLE,
        "调用 echo",
        allowed_tool_ids=(tool.tool_id,),
    ).publish()
    repository.save_skill(identity, skill)
    assert repository.get_skill(identity, skill.skill_id) == skill

    profile = ExecutionProfile("profile-000000001", identity.tenant_id, "fake", "fake-model").publish()
    repository.save_profile(identity, profile)
    assert repository.get_profile(identity, profile.profile_id) == profile

    employee = DigitalEmployee("employee-000001", identity.tenant_id, "助手", "支持", "帮助用户")
    repository.save_employee(identity, employee)
    version = DigitalEmployeeVersion(
        employee.employee_id,
        identity.tenant_id,
        1,
        "你是支持助手",
        (skill.skill_id,),
        (tool.tool_id,),
        profile.profile_id,
        LifecycleStatus.PUBLISHED,
    )
    repository.save_employee_version(identity, version)
    assert repository.get_employee(identity, employee.employee_id) == employee
    assert repository.get_employee_version(identity, employee.employee_id, 1) == version

    deployment = Deployment("deployment-000001", identity.tenant_id, employee.employee_id, version)
    repository.save_deployment(identity, deployment)
    loaded = repository.get_deployment(identity, deployment.deployment_id)
    assert loaded.employee_version == version
    assert repository.list_deployments(identity) == (deployment,)
    isolation_policy = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.SANDBOX_REQUIRED,
        reuse_scope=SandboxReuseScope.PER_CONVERSATION,
        provider_kind=SandboxProviderKind.DOCKER,
    )
    config_revision = DeploymentRuntimeConfig(
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        deployment_id=deployment.deployment_id,
        config_version=1,
        config_mode=DeploymentRuntimeMode.OVERRIDE,
        execution_profile_id=profile.profile_id,
        execution_profile_version=profile.version,
        execution_isolation_policy=isolation_policy,
        created_by=identity.user_id,
    )
    saved_config = repository.save_deployment_runtime_config(
        identity, deployment.deployment_id, None, config_revision
    )
    assert saved_config.execution_isolation_policy == isolation_policy
    assert repository.get_deployment_runtime_config(
        identity, deployment.deployment_id
    ).execution_isolation_policy == isolation_policy
    tenant_default = repository.set_tenant_execution_isolation_default(
        identity, None, isolation_policy
    )
    assert tenant_default.policy_version == 1
    assert repository.get_tenant_execution_isolation_default(identity) == tenant_default


    bindings = repository.list_capability_bindings(identity, employee.employee_id, 1)
    assert [(binding.slot, binding.module_id, binding.module_version) for binding in bindings] == [
        ("skill", skill.skill_id, 1), ("tool", tool.tool_id, 1)
    ]

    connection = ModelConnection(
        connection_id="connection-model-000001",
        tenant_id=identity.tenant_id,
        name="Fake Model Connection",
        provider_kind="fake",
        protocol="openai-compatible",
        endpoint="fake://model",
        secret_ref=SecretRef("secret-ref-1"),
        catalog_mode="MANUAL",
    )
    repository.save_model_connection(identity, connection)
    assert repository.get_model_connection(identity, connection.connection_id) == connection
    assert repository.list_model_connections(identity) == (connection,)

    model_a = ModelCatalogItem(
        connection_id=connection.connection_id,
        tenant_id=identity.tenant_id,
        model_id="fake-model",
        display_name="Fake Model",
        capabilities={"chat": True},
        catalog_source=ModelCatalogSource.MANUAL,
    )
    model_b = ModelCatalogItem(
        connection_id=connection.connection_id,
        tenant_id=identity.tenant_id,
        model_id="fake-reasoning-model",
        display_name="Fake Reasoning Model",
        capabilities={"chat": True, "reasoning": True},
        catalog_source=ModelCatalogSource.MANUAL,
    )
    repository.save_model_catalog_item(identity, model_a)
    repository.save_model_catalog_item(identity, model_b)
    assert repository.list_model_catalog_items(identity, connection.connection_id) == (model_a, model_b)

    route = ModelRoute(
        "route-000000000001",
        identity.tenant_id,
        "fake-route",
        ModelProfile(
            "model-profile-route-000000000001",
            identity.tenant_id,
            "fake-model",
            "fake",
            "fake://model",
            secret_ref=SecretRef("secret-ref-1"),
            connection_id=connection.connection_id,
            catalog_model_id="fake-model",
        ),
    )
    repository.save_model_route(identity, route)
    assert repository.get_model_route(identity, route.route_id) == route

    legacy_route = ModelRoute(
        "route-000000000002",
        identity.tenant_id,
        "legacy-direct-route",
        ModelProfile(
            "model-profile-route-000000000002",
            identity.tenant_id,
            "legacy-model",
            "legacy-openai-compatible",
            "http://legacy.example/v1",
        ),
    )
    repository.save_model_route(identity, legacy_route)
    migrated_route = repository.get_model_route(identity, legacy_route.route_id)
    assert migrated_route.profile.connection_id is not None
    assert migrated_route.profile.catalog_model_id == "legacy-model"
    assert repository.get_model_connection(
        identity, migrated_route.profile.connection_id
    ).endpoint == "http://legacy.example/v1"

    workspace = WorkspaceProfile(
        "workspace-000000001",
        mode=WorkspaceMode.EPHEMERAL,
        project_id="project-1",
        files=True,
        repository=True,
        quota={"memory_mb": 512},
    )
    sandbox = SandboxProfile("sandbox-00000001", network_policy="deny-all", cpu_limit=2, memory_mb=1024)
    repository.save_workspace_profile(identity, workspace)
    repository.save_sandbox_profile(identity, sandbox)
    assert repository.get_workspace_profile(identity, workspace.profile_id) == workspace
    assert repository.latest_workspace_profile_version(identity, workspace.profile_id) == 1
    repository.save_workspace_profile(identity, workspace, version=2)
    assert repository.latest_workspace_profile_version(identity, workspace.profile_id) == 2
    assert repository.get_sandbox_profile(identity, sandbox.profile_id) == sandbox

    routed_profile = ExecutionProfile(
        "profile-000000002",
        identity.tenant_id,
        "fake",
        "fake-model",
        model_route_id=route.route_id,
        workspace_profile_id=workspace.profile_id,
        sandbox_profile_id=sandbox.profile_id,
    ).publish()
    repository.save_profile(identity, routed_profile)
    assert repository.get_profile_version(identity, routed_profile.profile_id, 1) == routed_profile

    tool_v2 = ToolVersion(tool.tool_id, identity.tenant_id, "echo-v2", "新版回显", {"type": "object"}, version=2).publish()
    repository.save_tool(identity, tool_v2)
    skill_v2 = SkillVersion(
        skill.skill_id,
        identity.tenant_id,
        "回声 Skill v2",
        SkillType.TOOL_BUNDLE,
        "调用 echo v2",
        allowed_tool_ids=(tool.tool_id,),
        version=2,
        status=LifecycleStatus.PUBLISHED,
        allowed_tool_versions=((tool.tool_id, 2),),
    )
    repository.save_skill(identity, skill_v2)
    assert repository.get_skill_version(identity, skill.skill_id, 1) == skill
    assert repository.get_skill(identity, skill.skill_id) == skill_v2
    assert repository.get_tool_version(identity, tool.tool_id, 1) == tool
    assert repository.get_tool(identity, tool.tool_id) == tool_v2
    with pytest.raises(DomainError) as immutable:
        repository.save_tool(identity, replace(tool, description="不能覆盖已发布版本"))
    assert immutable.value.code == "IMMUTABLE_VERSION"

    other = FakeIdentityProvider().resolve_identity("admin-other")
    with pytest.raises(DomainError) as error:
        repository.get_employee(other, employee.employee_id)
    assert error.value.code == "RESOURCE_NOT_FOUND"
    assert repository.list_model_connections(other) == ()
    with pytest.raises(DomainError) as hidden_catalog:
        repository.list_model_catalog_items(other, connection.connection_id)
    assert hidden_catalog.value.code == "RESOURCE_NOT_FOUND"
    with pytest.raises(DomainError) as hidden_model_connection:
        repository.get_model_connection(other, connection.connection_id)
    assert hidden_model_connection.value.code == "RESOURCE_NOT_FOUND"
    with pytest.raises(DomainError) as cross_tenant_connection:
        repository.save_model_connection(other, connection)
    assert cross_tenant_connection.value.code == "AUTHORIZATION_DENIED"
    with pytest.raises(DomainError) as cross_tenant_catalog:
        repository.save_model_catalog_item(
            other,
            ModelCatalogItem(
                connection_id=connection.connection_id,
                tenant_id=identity.tenant_id,
                model_id="model-cross-tenant",
                display_name="跨租户模型",
            ),
        )
    assert cross_tenant_catalog.value.code == "AUTHORIZATION_DENIED"
    other_platform = replace(identity, platform_id="plt-other")
    assert repository.list_model_connections(other_platform) == ()
    with pytest.raises(DomainError) as hidden_platform_connection:
        repository.get_model_connection(other_platform, connection.connection_id)
    assert hidden_platform_connection.value.code == "RESOURCE_NOT_FOUND"


def test_backend_database_ids_round_trip_through_v001_v002_char26_keys(mysql_catalog_database) -> None:
    from agent_platform.domain.common import generate_database_id

    database, config = mysql_catalog_database
    identifiers = {
        "session": generate_database_id(),
        "run": generate_database_id(),
        "message": generate_database_id(),
        "upload": generate_database_id(),
        "cleanup": generate_database_id(),
    }
    assert all(len(value) == 26 for value in identifiers.values())
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO sessions (platform_id, tenant_id, session_id, user_id, engine_name, engine_session_id, status) "
            "VALUES ('plt-local','tenant-a',%s,'admin-local','fake','runtime-session-1','ACTIVE')",
            (identifiers["session"],),
        )
        digest = "a" * 64
        cursor.execute(
            "INSERT INTO runs (platform_id, tenant_id, run_id, session_id, idempotency_key, request_digest, state) "
            "VALUES ('plt-local','tenant-a',%s,%s,'idempotency-1',%s,'QUEUED')",
            (identifiers["run"], identifiers["session"], digest),
        )
        cursor.execute(
            "INSERT INTO messages (platform_id, tenant_id, message_id, session_id, run_id, sequence_no, role, status, content_ref, content_sha256, byte_length, content_type) "
            "VALUES ('plt-local','tenant-a',%s,%s,%s,1,'USER','COMPLETE','object:plt-local:tenant-a:prompt',%s,5,'text/plain')",
            (identifiers["message"], identifiers["session"], identifiers["run"], digest),
        )
        cursor.execute(
            "INSERT INTO content_upload_intents (platform_id, tenant_id, upload_id, session_id, message_id, run_id, object_ref, object_type, lease_expires_at) "
            "VALUES ('plt-local','tenant-a',%s,%s,%s,%s,'object:plt-local:tenant-a:chunk','STREAM_CHUNK',CURRENT_TIMESTAMP(6))",
            (identifiers["upload"], identifiers["session"], identifiers["message"], identifiers["run"]),
        )
        cursor.execute(
            "INSERT INTO content_gc_queue (platform_id, tenant_id, cleanup_id, object_ref, object_type) "
            "VALUES ('plt-local','tenant-a',%s,'object:plt-local:tenant-a:orphan','MEDIA_ASSET')",
            (identifiers["cleanup"],),
        )
        connection.commit()
        for table, column, key in (
            ("sessions", "session_id", "session"),
            ("runs", "run_id", "run"),
            ("messages", "message_id", "message"),
            ("content_upload_intents", "upload_id", "upload"),
            ("content_gc_queue", "cleanup_id", "cleanup"),
        ):
            cursor.execute(
                f"SELECT {column} FROM {table} WHERE platform_id='plt-local' AND tenant_id='tenant-a' AND {column}=%s",
                (identifiers[key],),
            )
            assert cursor.fetchone()[0] == identifiers[key]
    finally:
        cursor.close()
        connection.close()


def test_mysql_model_test_queue_claims_and_fences_terminal_result(mysql_catalog_database) -> None:
    from agent_platform.adapters.identity.fake import FakeIdentityProvider
    from agent_platform.domain.common import generate_database_id
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.domain.model_routes import (
        ModelConnection,
        ModelTestKind,
        ModelTestRecord,
        ModelTestResult,
        ModelTestState,
        UsageStatus,
    )
    from agent_platform.infrastructure.mysql_catalog import MySqlCatalogRepository

    database, config = mysql_catalog_database
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = MySqlCatalogRepository(lambda: mysql.connect(**config, database=database))
    connection = ModelConnection(
        connection_id=generate_database_id(),
        tenant_id=identity.tenant_id,
        name="Worker queue connection",
        provider_kind="openai-compatible",
        protocol="openai-chat-completions",
        endpoint="http://localhost:63072/v1",
    )
    repository.save_model_connection(identity, connection)
    queued = ModelTestRecord(
        test_id=generate_database_id(),
        tenant_id=identity.tenant_id,
        connection_id=connection.connection_id,
        test_kind=ModelTestKind.CONNECTION,
        state=ModelTestState.QUEUED,
        snapshot={"operation": "SYNC_MODELS"},
        created_by_user_id=identity.user_id,
    )
    repository.save_model_test_record(identity, queued)

    claimed = repository.claim_next_model_test(
        identity.platform_id, "worker-model-test", lease_seconds=30
    )
    assert claimed is not None
    assert claimed.test_id == queued.test_id
    assert claimed.state is ModelTestState.RUNNING
    assert claimed.worker_id == "worker-model-test"
    assert claimed.fencing_token == 1
    worker_identity = IdentityContext(
        identity.platform_id,
        identity.tenant_id,
        "worker-model-test",
        frozenset(),
        auth_source="worker",
    )
    assert repository.heartbeat_model_test(
        worker_identity,
        claimed.test_id,
        "worker-model-test",
        claimed.fencing_token,
        lease_seconds=30,
    )
    result = ModelTestResult(
        ModelTestState.SUCCEEDED,
        latency_ms=31,
        provider_request_id="catalog-request-1",
        usage_status=UsageStatus.EXACT,
    )
    assert not repository.finish_model_test(
        worker_identity,
        replace(claimed, fencing_token=claimed.fencing_token + 1),
        result,
    )
    assert repository.finish_model_test(worker_identity, claimed, result)
    finished = repository.get_model_test_record(identity, queued.test_id)
    assert finished.state is ModelTestState.SUCCEEDED
    assert finished.provider_request_id == "catalog-request-1"
    assert finished.lease_expires_at is None
    assert not repository.finish_model_test(worker_identity, claimed, result)

    uncertain = replace(
        queued,
        test_id=generate_database_id(),
        state=ModelTestState.QUEUED,
        worker_id=None,
        fencing_token=0,
        lease_expires_at=None,
        started_at=None,
        finished_at=None,
    )
    repository.save_model_test_record(identity, uncertain)
    old_claim = repository.claim_next_model_test(
        identity.platform_id, "worker-expired", lease_seconds=30
    )
    assert old_claim is not None and old_claim.test_id == uncertain.test_id
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE model_test_records SET lease_expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND "
            "WHERE platform_id=%s AND tenant_id=%s AND test_id=%s",
            (identity.platform_id, identity.tenant_id, uncertain.test_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    assert repository.claim_next_model_test(
        identity.platform_id, "worker-replacement", lease_seconds=30
    ) is None
    expired = repository.get_model_test_record(identity, uncertain.test_id)
    assert expired.state is ModelTestState.UNKNOWN
    assert expired.error_category == "WORKER_LEASE_EXPIRED"
    assert expired.fencing_token == old_claim.fencing_token + 1


def test_mysql_sandbox_instances_serialize_reuse_and_fence_stale_workers(mysql_catalog_database) -> None:
    import json
    from datetime import UTC, datetime, timedelta

    from agent_platform.adapters.identity.fake import FakeIdentityProvider
    from agent_platform.domain.common import DomainError, generate_database_id
    from agent_platform.domain.execution_isolation import (
        ExecutionIsolationPolicy,
        SandboxProviderKind,
        SandboxReuseScope,
    )
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.domain.sandbox import sha256_scope_key
    from agent_platform.infrastructure.mysql_execution import MySqlExecutionRepository
    from agent_platform.infrastructure.mysql_sandbox_repository import (
        MySqlSandboxInstanceRepository,
    )

    database, config = mysql_catalog_database
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repository = MySqlSandboxInstanceRepository(lambda: mysql.connect(**config, database=database))
    profile_id = generate_database_id()
    employee_id = generate_database_id()
    deployment_id = generate_database_id()
    session_id = generate_database_id()
    session_b_id = generate_database_id()
    run_a = generate_database_id()
    run_b = generate_database_id()
    policy = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_CONVERSATION,
        provider_kind=SandboxProviderKind.DOCKER,
    )
    owner_hash = sha256_scope_key(identity.tenant_id, identity.user_id)
    scope_hash = sha256_scope_key(identity.tenant_id, "conversation", "conversation-a")
    fingerprint = sha256_scope_key("docker", "conversation-v1")
    run_snapshot = json.dumps(
        {
            "employee_id": employee_id,
            "employee_version": 1,
            "skill_version_ids": [],
            "tool_version_ids": [],
            "skill_version_refs": [],
            "tool_version_refs": [],
            "execution_profile_id": profile_id,
            "execution_profile_version": 1,
            "execution_isolation_policy": policy.to_mapping(),
            "sandbox_scope_key_hash": scope_hash,
            "sandbox_owner_user_hash": owner_hash,
            "sandbox_policy_fingerprint": fingerprint,
            "workspace_id": None,
        }
    )
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO execution_profiles "
            "(platform_id,tenant_id,profile_id,version,engine_name,model_alias,tool_policy_json,"
            "approval_policy_json,context_policy_json,status) VALUES (%s,%s,%s,1,'fake',NULL,'[]','{}','{}','PUBLISHED')",
            (identity.platform_id, identity.tenant_id, profile_id),
        )
        cursor.execute(
            "INSERT INTO digital_employees "
            "(platform_id,tenant_id,employee_id,owner_user_id,name,role_name,description,status) "
            "VALUES (%s,%s,%s,%s,'测试员工','测试','沙箱仓储测试','ACTIVE')",
            (identity.platform_id, identity.tenant_id, employee_id, identity.user_id),
        )
        cursor.execute(
            "INSERT INTO digital_employee_versions "
            "(platform_id,tenant_id,employee_id,version,system_prompt,execution_profile_id,"
            "execution_profile_version,approval_policy_json,status) "
            "VALUES (%s,%s,%s,1,'测试',%s,1,'{}','PUBLISHED')",
            (identity.platform_id, identity.tenant_id, employee_id, profile_id),
        )
        cursor.execute(
            "INSERT INTO deployments "
            "(platform_id,tenant_id,deployment_id,employee_id,employee_version,status) "
            "VALUES (%s,%s,%s,%s,1,'ACTIVE')",
            (identity.platform_id, identity.tenant_id, deployment_id, employee_id),
        )
        cursor.execute(
            "INSERT INTO sessions "
            "(platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status,deployment_id) "
            "VALUES (%s,%s,%s,%s,'fake',%s,'ACTIVE',%s)",
            (identity.platform_id, identity.tenant_id, session_id, identity.user_id, session_id, deployment_id),
        )
        cursor.execute(
            "INSERT INTO sessions "
            "(platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status,deployment_id) "
            "VALUES (%s,%s,%s,%s,'fake',%s,'ACTIVE',%s)",
            (
                identity.platform_id, identity.tenant_id, session_b_id,
                identity.user_id, session_b_id, deployment_id,
            ),
        )
        for run_id, run_session_id in ((run_a, session_id), (run_b, session_b_id)):
            cursor.execute(
                "INSERT INTO runs "
                "(platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state,snapshot_json) "
                "VALUES (%s,%s,%s,%s,%s,%s,'QUEUED',%s)",
                (
                    identity.platform_id,
                    identity.tenant_id,
                    run_id,
                    run_session_id,
                    run_id,
                    "a" * 64,
                    run_snapshot,
                ),
            )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    now = datetime.now(UTC)
    execution_repository = MySqlExecutionRepository(
        lambda: mysql.connect(**config, database=database)
    )
    claim = execution_repository.claim_next_queued_run(
        identity.platform_id, "worker-old", lease_seconds=300
    )
    assert claim is not None
    first = repository.reserve(
        identity,
        owner_user_hash=owner_hash,
        scope_type=SandboxReuseScope.PER_CONVERSATION,
        scope_key_hash=scope_hash,
        policy_fingerprint=fingerprint,
        policy_version=policy.version,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=claim.run_id,
        worker_id=claim.worker_id,
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
    )
    assert first is not None
    other_identity = FakeIdentityProvider().resolve_identity("admin-other")
    with pytest.raises(DomainError) as cross_tenant:
        repository.mark_stopped(
            other_identity,
            first.sandbox_instance_id,
            provider_ref="container:opaque",
        )
    assert cross_tenant.value.code == "RESOURCE_NOT_FOUND"
    blocked_user_scope = repository.reserve(
        identity,
        owner_user_hash=owner_hash,
        scope_type=SandboxReuseScope.PER_CONVERSATION,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "conversation", "conversation-b"),
        policy_fingerprint=fingerprint,
        policy_version=policy.version,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=run_b,
        worker_id="worker-quota",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
    )
    assert blocked_user_scope is None
    blocked_tenant_slot = repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, "user-b"),
        scope_type=SandboxReuseScope.PER_CONVERSATION,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "conversation", "conversation-c"),
        policy_fingerprint=fingerprint,
        policy_version=policy.version,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=run_b,
        worker_id="worker-tenant-quota",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=1,
        now=now,
    )
    assert blocked_tenant_slot is None
    second_claim = execution_repository.claim_next_queued_run(
        identity.platform_id, "worker-new", lease_seconds=300
    )
    assert second_claim is None
    worker = IdentityContext(
        identity.platform_id, identity.tenant_id, "worker-old", frozenset(), auth_source="worker"
    )
    assert execution_repository.defer_claimed_run(
        worker, claim.run_id, claim.worker_id, claim.fencing_token,
        "SANDBOX_SCOPE_OR_QUOTA_BUSY",
    )
    deferred_run = execution_repository.get_run(identity, claim.run_id)
    assert deferred_run.status.value == "queued"
    assert deferred_run.error_category == "SANDBOX_SCOPE_OR_QUOTA_BUSY"
    assert execution_repository.claim_next_queued_run(
        identity.platform_id, "worker-new", lease_seconds=300
    ) is None
    running = repository.mark_running(
        identity,
        first.sandbox_instance_id,
        run_id=claim.run_id,
        worker_id=claim.worker_id,
        fencing_token=first.fencing_token,
        provider_ref="container:opaque",
        now=now + timedelta(seconds=1),
    )
    released = repository.release(
        identity,
        first.sandbox_instance_id,
        run_id=claim.run_id,
        worker_id=claim.worker_id,
        fencing_token=running.fencing_token,
        idle_expires_at=now + timedelta(minutes=10),
        now=now + timedelta(seconds=2),
    )
    assert released.status == "IDLE"
    # run_b 使用另一个 Conversation scope，且本人额度已被 first 的空闲实例占满，
    # 应只在服务端能确认其不兼容复用时返回阻塞原因。
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT snapshot_json FROM runs WHERE platform_id=%s AND tenant_id=%s AND run_id=%s",
            (identity.platform_id, identity.tenant_id, run_b),
        )
        queued_snapshot = json.loads(cursor.fetchone()[0])
        queued_snapshot["sandbox_scope_key_hash"] = sha256_scope_key(
            identity.tenant_id, "conversation", "conversation-b"
        )
        cursor.execute(
            "UPDATE runs SET snapshot_json=%s,submitted_by_user_id=%s "
            "WHERE platform_id=%s AND tenant_id=%s AND run_id=%s",
            (json.dumps(queued_snapshot), identity.user_id, identity.platform_id, identity.tenant_id, run_b),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT state,submitted_by_user_id,"
            "JSON_UNQUOTE(JSON_EXTRACT(snapshot_json,'$.execution_isolation_policy.mode')),"
            "JSON_UNQUOTE(JSON_EXTRACT(snapshot_json,'$.execution_isolation_policy.max_active_sandboxes_per_user')),"
            "JSON_UNQUOTE(JSON_EXTRACT(snapshot_json,'$.sandbox_owner_user_hash')) "
            "FROM runs WHERE platform_id=%s AND tenant_id=%s AND run_id=%s",
            (identity.platform_id, identity.tenant_id, run_b),
        )
        assert cursor.fetchone() == ("QUEUED", identity.user_id, "SANDBOX_REQUIRED", "1", owner_hash)
    finally:
        cursor.close()
        connection.close()
    used, idle, blocked = repository.personal_usage(
        identity, run_ids=(run_b,), now=now + timedelta(seconds=3)
    )
    assert used == 1 and idle[0]["id"] == first.sandbox_instance_id
    assert blocked == [{"run_id": run_b, "used": 1, "limit": 1}]
    other_usage = repository.personal_usage(
        other_identity, run_ids=(run_b,), now=now + timedelta(seconds=3)
    )
    assert other_usage == (0, [], [])
    next_claim = execution_repository.claim_next_queued_run(
        identity.platform_id, "worker-new", lease_seconds=300
    )
    assert next_claim is not None
    reused = repository.reserve(
        identity,
        owner_user_hash=owner_hash,
        scope_type=SandboxReuseScope.PER_CONVERSATION,
        scope_key_hash=scope_hash,
        policy_fingerprint=fingerprint,
        policy_version=policy.version,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=next_claim.run_id,
        worker_id=next_claim.worker_id,
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now + timedelta(seconds=3),
    )
    assert reused is not None
    assert reused.sandbox_instance_id == first.sandbox_instance_id
    assert reused.fencing_token == first.fencing_token + 1
    worker = IdentityContext(
        identity.platform_id, identity.tenant_id, "worker-old", frozenset(), auth_source="worker"
    )
    with pytest.raises(DomainError) as error:
        repository.release(
            worker,
            first.sandbox_instance_id,
            run_id=run_a,
            worker_id="worker-old",
            fencing_token=running.fencing_token,
            idle_expires_at=None,
            now=now + timedelta(seconds=4),
        )
    assert error.value.code == "SANDBOX_STALE_FENCE"
    expired = repository.reclaim_expired_leases(now + timedelta(minutes=6))
    assert len(expired) == 1
    assert expired[0].sandbox_instance_id == first.sandbox_instance_id
    assert expired[0].status == "STOPPING"
    assert expired[0].fencing_token == reused.fencing_token + 1
    stopped = repository.mark_stopped(
        identity,
        first.sandbox_instance_id,
        provider_ref="container:opaque",
    )
    assert stopped.status == "STOPPED"
    post_reclaim_claim = execution_repository.claim_next_queued_run(
        identity.platform_id, "worker-post-reclaim", lease_seconds=300,
    )
    assert post_reclaim_claim is not None and post_reclaim_claim.run_id == run_b
    retried_after_reclaim = repository.reserve(
        identity,
        owner_user_hash=owner_hash,
        scope_type=SandboxReuseScope.PER_CONVERSATION,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "conversation", "conversation-b"),
        policy_fingerprint=fingerprint,
        policy_version=policy.version,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=run_b,
        worker_id="worker-after-reclaim",
        lease_expires_at=now + timedelta(minutes=8),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now + timedelta(minutes=7),
    )
    assert retried_after_reclaim is not None

def test_v017_execution_isolation_schema_has_tenant_keys_and_chinese_comments(mysql_catalog_database) -> None:
    """使用 information_schema 锁定本 change 新增对象的租户边界与中文元数据。"""
    database, config = mysql_catalog_database
    connection = mysql.connect(**config, database=database)
    cursor = connection.cursor()
    try:
        expected_tables = {
            "tenant_execution_isolation_defaults": "租户作用域的默认执行隔离策略",
            "sandbox_instances": "平台管理的租户沙箱实例及复用租约",
        }
        for table, expected_comment in expected_tables.items():
            cursor.execute(
                "SELECT table_comment FROM information_schema.TABLES "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            )
            row = cursor.fetchone()
            assert row is not None and expected_comment in row[0]
            cursor.execute(
                "SELECT column_name, column_comment FROM information_schema.COLUMNS "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            )
            columns = cursor.fetchall()
            assert columns and all(comment and any("\u3400" <= char <= "\u9fff" for char in comment) for _, comment in columns)
            assert any(name == "tenant_id" for name, _ in columns)

        cursor.execute(
            "SELECT column_comment FROM information_schema.COLUMNS "
            "WHERE table_schema = DATABASE() AND table_name = 'deployment_runtime_config_versions' "
            "AND column_name = 'execution_isolation_policy_json'"
        )
        row = cursor.fetchone()
        assert row is not None and row[0] and any("\u3400" <= char <= "\u9fff" for char in row[0])
    finally:
        cursor.close()
        connection.close()


def test_mysql_execution_slot_claim_is_atomic_and_session_scoped(mysql_catalog_database) -> None:
    import json
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime, timedelta

    from agent_platform.adapters.identity.fake import FakeIdentityProvider
    from agent_platform.domain.common import generate_database_id
    from agent_platform.domain.execution_isolation import SandboxReuseScope
    from agent_platform.domain.identity import IdentityContext
    from agent_platform.domain.sandbox import sha256_scope_key
    from agent_platform.infrastructure.mysql_execution_slot_repository import (
        MySqlSandboxExecutionSlotRepository,
    )
    from agent_platform.infrastructure.mysql_sandbox_repository import (
        MySqlSandboxInstanceRepository,
    )

    database, config = mysql_catalog_database
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    worker_identity = IdentityContext(
        identity.platform_id, identity.tenant_id, "worker-slot-test", frozenset(), auth_source="worker",
    )
    connection_factory = lambda: mysql.connect(**config, database=database)
    sandbox_repository = MySqlSandboxInstanceRepository(connection_factory)
    slot_repository = MySqlSandboxExecutionSlotRepository(connection_factory)
    now = datetime.now(UTC)
    bootstrap_run_id = generate_database_id()
    bootstrap_session_id = generate_database_id()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO user_sandbox_concurrency_preferences "
            "(platform_id,tenant_id,user_id,max_concurrent_runs) VALUES (%s,%s,%s,2)",
            (identity.platform_id, identity.tenant_id, identity.user_id),
        )
        cursor.execute(
            "INSERT INTO sessions (platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status) "
            "VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE')",
            (identity.platform_id, identity.tenant_id, bootstrap_session_id, identity.user_id,
             "fake", "slot-bootstrap-" + bootstrap_session_id),
        )
        cursor.execute(
            "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state,submitted_by_user_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,'STARTING',%s)",
            (identity.platform_id, identity.tenant_id, bootstrap_run_id, bootstrap_session_id,
             "slot-bootstrap-" + bootstrap_run_id, "d" * 64, identity.user_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    instance = sandbox_repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "user", identity.user_id),
        policy_fingerprint=sha256_scope_key("slot-policy"),
        policy_version=1,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=bootstrap_run_id,
        worker_id="slot-bootstrap-worker",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
    )
    assert instance is not None
    instance = sandbox_repository.mark_running(
        identity,
        instance.sandbox_instance_id,
        run_id=instance.current_run_id or "",
        worker_id=instance.current_worker_id or "",
        fencing_token=instance.fencing_token,
        provider_ref="provider-opaque-slot-test",
        now=now,
    )
    instance = sandbox_repository.activate_shared_host(
        identity, instance.sandbox_instance_id,
        run_id=instance.current_run_id or "", worker_id=instance.current_worker_id or "",
        fencing_token=instance.fencing_token, now=now,
    )
    second_reservation = sandbox_repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=sha256_scope_key(identity.tenant_id, "user", identity.user_id),
        policy_fingerprint=sha256_scope_key("slot-policy"),
        policy_version=1,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=generate_database_id(),
        worker_id="second-run-worker",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=1,
        max_active_sandboxes_per_tenant=5,
        now=now,
        share_running=True,
    )
    assert second_reservation is not None
    assert second_reservation.sandbox_instance_id == instance.sandbox_instance_id
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT COUNT(*) FROM sandbox_instances WHERE platform_id=%s AND tenant_id=%s "
            "AND owner_user_hash=%s AND status IN ('PROVISIONING','RUNNING','IDLE','STOPPING','UNKNOWN')",
            (identity.platform_id, identity.tenant_id, sha256_scope_key(identity.tenant_id, identity.user_id)),
        )
        assert cursor.fetchone()[0] == 1
    finally:
        cursor.close()
        connection.close()
    expires = now + timedelta(minutes=1)
    run_ids = (generate_database_id(), generate_database_id())
    session_ids = (generate_database_id(), generate_database_id())
    authorized_workspace_id = generate_database_id()
    scope_hash = sha256_scope_key(identity.tenant_id, "user", identity.user_id)
    policy_hash = sha256_scope_key("slot-policy")
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        for index, (run_id, session_id) in enumerate(zip(run_ids, session_ids, strict=True)):
            cursor.execute(
                "INSERT INTO sessions (platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status) "
                "VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE')",
                (identity.platform_id, identity.tenant_id, session_id, identity.user_id,
                 "fake", f"slot-concurrent-{index}-{session_id}"),
            )
            snapshot = {
                "sandbox_scope_key_hash": scope_hash,
                "sandbox_policy_fingerprint": policy_hash,
                "execution_isolation_policy": {"reuse_scope": "PER_USER"},
            }
            cursor.execute(
                "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state,"
                "worker_id,fencing_token,submitted_by_user_id,snapshot_json) "
                "VALUES (%s,%s,%s,%s,%s,%s,'RUNNING',%s,1,%s,%s)",
                (identity.platform_id, identity.tenant_id, run_id, session_id, f"slot-idem-{index}",
                 "e" * 64, f"slot-worker-{index + 1}", identity.user_id, json.dumps(snapshot)),
            )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    def claim(index: int):
        zero_index = index - 1
        return slot_repository.claim(
            worker_identity,
            sandbox_instance_id=instance.sandbox_instance_id,
            run_id=run_ids[zero_index],
            session_id=session_ids[zero_index],
            worker_id=f"slot-worker-{index}",
            max_slots=2,
            lease_expires_at=expires,
            owner_user_id=identity.user_id,
            authorized_workspace_ids=(authorized_workspace_id,),
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        grants = list(pool.map(claim, (1, 2)))
    assert all(grant is not None for grant in grants)
    assert len({grant.sandbox_instance_id for grant in grants if grant is not None}) == 1
    assert grants[0].slot_id != grants[1].slot_id
    leases = [grant for grant in grants if grant is not None]
    for lease, worker in zip(leases, ("slot-worker-1", "slot-worker-2"), strict=True):
        assert slot_repository.bind_provider_slot(
            identity, lease, worker_id=worker, fencing_token=lease.fencing_token,
            provider_slot_ref=(worker + "-opaque").encode(),
        )
    assert slot_repository.active_workspace_ids(
        identity, instance.sandbox_instance_id,
    ) == frozenset({authorized_workspace_id})
    assert slot_repository.shared_workspace_lease_allows(
        identity,
        workspace_id=authorized_workspace_id,
        owner_run_id=run_ids[0],
        owner_worker_id="slot-worker-1",
        sibling_run_id=run_ids[1],
        sibling_worker_id="slot-worker-2",
    )

    # 即使异常状态中出现同用户第二个宿主，用户偏好仍是全局额度，不能每个宿主各领两个槽位。
    extra_run_id, extra_session_id = generate_database_id(), generate_database_id()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "INSERT INTO sessions (platform_id,tenant_id,session_id,user_id,engine_name,engine_session_id,status) "
            "VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE')",
            (identity.platform_id, identity.tenant_id, extra_session_id, identity.user_id,
             "fake", "slot-extra-" + extra_session_id),
        )
        cursor.execute(
            "INSERT INTO runs (platform_id,tenant_id,run_id,session_id,idempotency_key,request_digest,state,"
            "worker_id,fencing_token,submitted_by_user_id,snapshot_json) "
            "VALUES (%s,%s,%s,%s,%s,%s,'RUNNING',%s,1,%s,%s)",
            (identity.platform_id, identity.tenant_id, extra_run_id, extra_session_id,
             "slot-extra-" + extra_run_id, "f" * 64, "slot-extra-worker", identity.user_id,
             json.dumps({"sandbox_scope_key_hash": scope_hash, "sandbox_policy_fingerprint": "x" * 64,
                         "execution_isolation_policy": {"reuse_scope": "PER_USER"}})),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    extra_host = sandbox_repository.reserve(
        identity,
        owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
        scope_type=SandboxReuseScope.PER_USER,
        scope_key_hash=scope_hash,
        policy_fingerprint=sha256_scope_key("different-policy"),
        policy_version=1,
        provider_kind="DOCKER",
        runtime_class="default",
        run_id=extra_run_id,
        worker_id="slot-extra-worker",
        lease_expires_at=now + timedelta(minutes=5),
        idle_ttl_seconds=60,
        max_active_sandboxes_per_user=3,
        max_active_sandboxes_per_tenant=5,
        now=now,
    )
    assert extra_host is not None and extra_host.sandbox_instance_id != instance.sandbox_instance_id
    extra_host = sandbox_repository.mark_running(
        identity, extra_host.sandbox_instance_id, run_id=extra_run_id, worker_id="slot-extra-worker",
        fencing_token=extra_host.fencing_token, provider_ref="extra-host-ref", now=now,
    )
    assert slot_repository.idle_host_if_empty(
        identity, extra_host.sandbox_instance_id, idle_expires_at=None,
    ) == ("RUNNING", "extra-host-ref")
    extra_host = sandbox_repository.activate_shared_host(
        identity, extra_host.sandbox_instance_id, run_id=extra_run_id, worker_id="slot-extra-worker",
        fencing_token=extra_host.fencing_token, now=now,
    )
    assert slot_repository.claim(
        worker_identity, sandbox_instance_id=extra_host.sandbox_instance_id, run_id=extra_run_id,
        session_id=extra_session_id, worker_id="slot-extra-worker", max_slots=2,
        lease_expires_at=expires, owner_user_id=identity.user_id,
    ) is None
    assert not slot_repository.shared_workspace_lease_allows(
        identity,
        workspace_id=generate_database_id(),
        owner_run_id=run_ids[0],
        owner_worker_id="slot-worker-1",
        sibling_run_id=run_ids[1],
        sibling_worker_id="slot-worker-2",
    )
    assert slot_repository.mark_unknown(
        identity, leases[1], worker_id="slot-worker-2", fencing_token=leases[1].fencing_token,
    )
    fenced = slot_repository.fence_expired(
        now=expires + timedelta(seconds=1), worker_id="slot-reclaimer",
        platform_id=identity.platform_id,
    )
    assert len(fenced) == 2
    assert all(lease.fencing_token == 2 and lease.worker_id == "slot-reclaimer" for lease in fenced)
    assert not slot_repository.renew(
        identity, leases[0], worker_id="slot-worker-1", fencing_token=leases[0].fencing_token,
        lease_expires_at=expires + timedelta(minutes=1),
    )
    first_release = slot_repository.release_shared_slot(
        identity, fenced[0], worker_id="slot-reclaimer", fencing_token=fenced[0].fencing_token,
        idle_expires_at=None,
    )
    assert first_release[0] == "RUNNING"
    last_release = slot_repository.release_shared_slot(
        identity, fenced[1], worker_id="slot-reclaimer", fencing_token=fenced[1].fencing_token,
        idle_expires_at=None,
    )
    assert last_release[0] == "STOPPING"
    sandbox_repository.mark_stopped(
        identity, instance.sandbox_instance_id, provider_ref="provider-opaque-slot-test",
    )
    orphaned_token = leases[0].fencing_token + 2
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE sandbox_execution_slots SET state='UNKNOWN',worker_id=%s,fencing_token=%s,"
            "lease_expires_at=NULL,provider_slot_ref=%s WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s",
            ("stale-reclaimer", orphaned_token, b"stopped-orphan-ref", identity.platform_id,
             identity.tenant_id, leases[0].slot_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    orphaned = slot_repository.fence_expired(
        now=expires + timedelta(minutes=2), worker_id="replacement-reclaimer",
        platform_id=identity.platform_id,
    )
    recovered = next(item for item in orphaned if item.slot_id == leases[0].slot_id)
    assert recovered.state.value == "STOPPING"
    assert recovered.fencing_token == orphaned_token + 1
    assert slot_repository.release_shared_slot(
        identity, recovered, worker_id="replacement-reclaimer",
        fencing_token=recovered.fencing_token, idle_expires_at=None,
    ) == ("STOPPED", None)

    # 偏好改为 1 后，即使 Provider/claim 传入 2，第二个 Run 也只能排队，不会得到 Provider 槽位。
    single_run = generate_database_id()
    single_session = generate_database_id()
    waiting_run = generate_database_id()
    waiting_session = generate_database_id()
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE user_sandbox_concurrency_preferences SET max_concurrent_runs=1 "
            "WHERE platform_id=%s AND tenant_id=%s AND user_id=%s",
            (identity.platform_id, identity.tenant_id, identity.user_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    single_slot = slot_repository.claim(
        worker_identity, sandbox_instance_id=extra_host.sandbox_instance_id, run_id=single_run,
        session_id=single_session, worker_id="single-slot-worker", max_slots=2,
        lease_expires_at=expires, owner_user_id=identity.user_id,
    )
    assert single_slot is not None
    assert slot_repository.claim(
        worker_identity, sandbox_instance_id=extra_host.sandbox_instance_id, run_id=waiting_run,
        session_id=waiting_session, worker_id="waiting-slot-worker", max_slots=2,
        lease_expires_at=expires, owner_user_id=identity.user_id,
    ) is None

    legacy_token = recovered.fencing_token + 2
    connection = connection_factory()
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE sandbox_instances SET status='RUNNING',provider_ref=%s,current_run_id=%s,"
            "current_worker_id=%s,fencing_token=fencing_token+1,lease_expires_at=%s,idle_expires_at=NULL "
            "WHERE platform_id=%s AND tenant_id=%s AND sandbox_instance_id=%s",
            ("provider-opaque-slot-test", run_ids[0], "legacy-worker", expires,
             identity.platform_id, identity.tenant_id, instance.sandbox_instance_id),
        )
        cursor.execute(
            "UPDATE runs SET state='UNKNOWN',worker_id=NULL,lease_expires_at=NULL "
            "WHERE platform_id=%s AND tenant_id=%s AND run_id=%s",
            (identity.platform_id, identity.tenant_id, run_ids[0]),
        )
        cursor.execute(
            "UPDATE sandbox_execution_slots SET state='UNKNOWN',worker_id=%s,fencing_token=%s,"
            "provider_slot_ref=%s,lease_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s AND slot_id=%s",
            ("legacy-reclaimer", legacy_token, b"legacy-stopped-child", identity.platform_id,
             identity.tenant_id, leases[0].slot_id),
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    legacy_fence = slot_repository.fence_expired(
        now=expires + timedelta(minutes=3), worker_id="replacement-reclaimer",
        platform_id=identity.platform_id,
    )
    legacy_slot = next(item for item in legacy_fence if item.slot_id == leases[0].slot_id)
    assert slot_repository.release_shared_slot(
        identity, legacy_slot, worker_id="replacement-reclaimer",
        fencing_token=legacy_slot.fencing_token, idle_expires_at=None,
    ) == ("STOPPING", "provider-opaque-slot-test")
    stopped_host = sandbox_repository.get_instance(identity, instance.sandbox_instance_id)
    assert stopped_host.status.value == "STOPPING"
    assert stopped_host.current_run_id is None and stopped_host.current_worker_id is None
    sandbox_repository.mark_stopped(
        identity, instance.sandbox_instance_id, provider_ref="provider-opaque-slot-test",
    )
