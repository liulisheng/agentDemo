from __future__ import annotations

from fastapi.testclient import TestClient

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.api.app import create_app
from agent_platform.ports.workspaces import WorkspaceProfile


def _authorized_route(client: TestClient, headers: dict[str, str]) -> str:
    connection = client.post(
        "/api/v1/model-connections",
        headers=headers,
        json={
            "name": "本地模型连接",
            "provider_kind": "openai-compatible",
            "protocol": "openai-chat-completions",
            "endpoint": "http://model.local/v1",
            "catalog_mode": "MANUAL",
        },
    ).json()
    client.post(
        f"/api/v1/model-connections/{connection['connection_id']}/models",
        headers=headers,
        json={"model_id": "model-a", "display_name": "模型 A"},
    )
    route = client.post(
        "/api/v1/model-routes",
        headers=headers,
        json={
            "alias": "route-a",
            "connection_id": connection["connection_id"],
            "catalog_model_id": "model-a",
            "model_name": "model-a",
        },
    )
    assert route.status_code == 201
    return route.json()["route_id"]


def _published_employee(client: TestClient, headers: dict[str, str]) -> str:
    skill = client.post(
        "/api/v1/skills",
        headers=headers,
        json={"name": "配置测试 Skill", "skill_type": "instruction", "instruction": "执行任务"},
    )
    assert skill.status_code == 201
    assert client.post(f"/api/v1/skills/{skill.json()['id']}/publish", headers=headers).status_code == 200
    employee = client.post(
        "/api/v1/digital-employees",
        headers=headers,
        json={"name": "配置测试员工", "role_name": "分析员", "description": "运行配置验收"},
    )
    assert employee.status_code == 201
    employee_id = employee.json()["id"]
    version = client.post(
        f"/api/v1/digital-employees/{employee_id}/versions",
        headers=headers,
        json={"system_prompt": "处理请求", "skill_ids": [skill.json()["id"]]},
    )
    assert version.status_code == 201
    assert client.post(
        f"/api/v1/digital-employees/{employee_id}/versions/1/publish", headers=headers
    ).status_code == 200
    return employee_id


def test_new_deployment_requires_configuration_and_runtime_revisions_are_concurrent() -> None:
    client = TestClient(create_app())
    admin = {"X-Fake-User": "admin-local"}
    member = {"X-Fake-User": "member-local"}
    other_admin = {"X-Fake-User": "admin-other"}
    employee_id = _published_employee(client, admin)
    profile = client.post(
        "/api/v1/execution-profiles", headers=admin, json={"engine_name": "codex_cli"}
    )
    assert profile.status_code == 201
    route_id = _authorized_route(client, admin)
    deployment = client.post(
        "/api/v1/deployments",
        headers=admin,
        json={"employee_id": employee_id, "version": 1},
    )
    assert deployment.status_code == 201
    deployment_id = deployment.json()["id"]
    assert deployment.json()["status"] == "PENDING_CONFIGURATION"
    assert deployment.json()["runtime_config_version"] is None

    pending_session = client.post(
        "/api/v1/sessions", headers=admin, json={"deployment_id": deployment_id}
    )
    assert pending_session.status_code == 409
    assert pending_session.json()["code"] == "RUNTIME_CONFIGURATION_REQUIRED"

    first = client.put(
        f"/api/v1/deployments/{deployment_id}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": None,
            "mode": "OVERRIDE",
            "execution_profile_id": profile.json()["id"],
            "execution_profile_version": profile.json()["version"],
            "model_route_id": None,
        },
    )
    assert first.status_code == 200
    assert first.json()["revision"]["config_version"] == 1
    assert first.json()["revision"]["execution_profile_id"] == profile.json()["id"]
    assert first.json()["revision"]["model_route_id"] is None
    assert first.json()["deployment_status"] == "ACTIVE"

    second = client.put(
        f"/api/v1/deployments/{deployment_id}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": 1,
            "mode": "OVERRIDE",
            "execution_profile_id": None,
            "execution_profile_version": None,
            "model_route_id": route_id,
        },
    )
    assert second.status_code == 200
    assert second.json()["revision"]["config_version"] == 2
    assert second.json()["revision"]["execution_profile_id"] is None
    assert second.json()["revision"]["model_route_id"] == route_id

    inherited = client.put(
        f"/api/v1/deployments/{deployment_id}/runtime-config",
        headers=admin,
        json={"expected_config_version": 2, "mode": "INHERIT"},
    )
    assert inherited.status_code == 200
    assert inherited.json()["revision"]["config_version"] == 3
    assert inherited.json()["revision"]["execution_profile_id"] is None
    assert inherited.json()["revision"]["model_route_id"] is None

    stale = client.put(
        f"/api/v1/deployments/{deployment_id}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": 2,
            "mode": "INHERIT",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "RUNTIME_CONFIG_REVISION_CONFLICT"

    assert client.put(
        f"/api/v1/deployments/{deployment_id}/runtime-config",
        headers=member,
        json={"expected_config_version": 3, "mode": "INHERIT"},
    ).status_code == 403
    assert client.get(
        f"/api/v1/deployments/{deployment_id}/runtime-config", headers=other_admin
    ).status_code == 404
    current = client.get(
        f"/api/v1/deployments/{deployment_id}/runtime-config", headers=member
    )
    assert current.status_code == 200
    assert current.json()["runtime_config_version"] == 3
    assert "secret_ref" not in current.text

    workspace_profile = WorkspaceProfile(
        "workspace-1", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit", "delete"),
    )
    client.app.state.catalog_service.repository.save_workspace_profile(
        FakeIdentityProvider().resolve_identity("admin-local"), workspace_profile
    )
    workspace_config = client.put(
        f"/api/v1/deployments/{deployment_id}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": 3,
            "mode": "OVERRIDE",
            "execution_profile_id": None,
            "execution_profile_version": None,
            "model_route_id": route_id,
            "workspace_profile_id": workspace_profile.profile_id,
            "workspace_profile_version": 1,
        },
    )
    assert workspace_config.status_code == 200, workspace_config.text
    assert workspace_config.json()["revision"]["workspace_profile_id"] == workspace_profile.profile_id

    new_workspace_policy = client.post(
        f"/api/v1/deployments/{deployment_id}/workspace-profile",
        headers=admin,
        json={
            "files": True,
            "file_operations": ["read", "create", "edit", "delete"],
            "allowed_extensions": [".md", ".csv"],
            "max_file_bytes": 2048,
            "max_files": 12,
            "max_total_bytes": 8192,
            "delete_recovery_days": 7,
        },
    )
    assert new_workspace_policy.status_code == 201, new_workspace_policy.text
    created_policy = new_workspace_policy.json()
    assert created_policy["workspace_profile_version"] == 5
    assert len(created_policy["workspace_profile_id"]) == 26
    policy_read = client.get(
        f"/api/v1/workspace-profiles/{created_policy['workspace_profile_id']}/versions/5",
        headers=member,
    )
    assert policy_read.status_code == 200
    assert policy_read.json()["file_operations"] == ["read", "create", "edit", "delete"]
    assert policy_read.json()["allowed_extensions"] == [".md", ".csv"]
    assert client.post(
        f"/api/v1/deployments/{deployment_id}/workspace-profile",
        headers=member,
        json={"files": True},
    ).status_code == 403
    assert client.get(
        f"/api/v1/workspace-profiles/{created_policy['workspace_profile_id']}/versions/5",
        headers=other_admin,
    ).status_code == 404

    unsupported_environment_overrides = (
        {"sandbox_profile_id": "sandbox-1", "sandbox_profile_version": 1},
        {"approval_policy": {"require_approval_for": ["all"]}},
    )
    for unsupported in unsupported_environment_overrides:
        response = client.put(
            f"/api/v1/deployments/{deployment_id}/runtime-config",
            headers=admin,
            json={
                "expected_config_version": 4,
                "mode": "OVERRIDE",
                "execution_profile_id": None,
                "execution_profile_version": None,
                "model_route_id": route_id,
                **unsupported,
            },
        )
        assert response.status_code == 409
        assert response.json()["code"] == "ENGINE_CAPABILITY_UNSUPPORTED"
    assert client.get(
        f"/api/v1/deployments/{deployment_id}/runtime-config", headers=admin
    ).json()["runtime_config_version"] == 4
    audit_types = {
        event.event_type for event in client.app.state.catalog_service.repository.audit_events
    }
    assert "DEPLOYMENT_RUNTIME_CONFIG_UPDATED" in audit_types
    client.close()


def test_deployment_cannot_weaken_platform_default_to_worker_without_tenant_allowance() -> None:
    client = TestClient(create_app())
    admin = {"X-Fake-User": "admin-local"}
    employee_id = _published_employee(client, admin)
    profile = client.post(
        "/api/v1/execution-profiles", headers=admin, json={"engine_name": "fake"}
    )
    assert profile.status_code == 201
    deployment = client.post(
        "/api/v1/deployments",
        headers=admin,
        json={"employee_id": employee_id, "version": 1},
    )
    assert deployment.status_code == 201
    response = client.put(
        f"/api/v1/deployments/{deployment.json()['id']}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": None,
            "mode": "OVERRIDE",
            "execution_profile_id": profile.json()["id"],
            "execution_profile_version": profile.json()["version"],
            "execution_isolation_policy": {
                "mode": "TRUSTED_WORKER",
                "trusted_capabilities": ["workflow.status.read"],
            },
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_ARGUMENT"


def test_deployment_runtime_config_exposes_effective_isolation_and_rejects_unavailable_provider():
    client = TestClient(create_app())
    admin = {"X-Fake-User": "admin-local"}
    member = {"X-Fake-User": "member-local"}
    employee_id = _published_employee(client, admin)
    profile = client.post(
        "/api/v1/execution-profiles", headers=admin, json={"engine_name": "fake"}
    ).json()
    deployment = client.post(
        "/api/v1/deployments",
        headers=admin,
        json={"employee_id": employee_id, "version": 1},
    ).json()
    policy = {
        "mode": "SANDBOX_REQUIRED",
        "reuse_scope": "PER_CONVERSATION",
        "provider_kind": "AUTO",
        "runtime_class": "default",
        "trusted_capabilities": [],
        "max_active_sandboxes_per_user": 1,
        "max_active_sandboxes_per_tenant": 10,
        "idle_ttl_seconds": 600,
        "cpu_limit_millis": 1000,
        "memory_limit_mb": 512,
        "max_execution_seconds": 300,
        "network_policy": "default-deny",
    }
    saved = client.put(
        f"/api/v1/deployments/{deployment['id']}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": None,
            "mode": "OVERRIDE",
            "execution_profile_id": profile["id"],
            "execution_profile_version": profile["version"],
            "execution_isolation_policy": policy,
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"]["execution_isolation_policy"]["reuse_scope"] == "PER_CONVERSATION"
    effective = client.get(
        f"/api/v1/deployments/{deployment['id']}/runtime-config", headers=admin
    )
    assert effective.json()["execution_isolation_policy_source"] == "DEPLOYMENT_OVERRIDE"
    read_only = client.get(
        f"/api/v1/deployments/{deployment['id']}/runtime-config", headers=member
    )
    assert read_only.status_code == 200
    assert read_only.json()["effective_execution_isolation_policy"] == policy | {"version": 1}
    auto_policy = {**policy, "mode": "AUTO_CAPABILITY"}
    tenant_auto = client.put(
        "/api/v1/execution-isolation-policy/tenant",
        headers=admin,
        json={"expected_policy_version": None, "policy": auto_policy},
    )
    assert tenant_auto.status_code == 200, tenant_auto.text
    auto_saved = client.put(
        f"/api/v1/deployments/{deployment['id']}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": 1,
            "mode": "OVERRIDE",
            "execution_profile_id": profile["id"],
            "execution_profile_version": profile["version"],
            "execution_isolation_policy": auto_policy,
        },
    )
    assert auto_saved.status_code == 200, auto_saved.text
    assert auto_saved.json()["revision"]["execution_isolation_policy"]["mode"] == "AUTO_CAPABILITY"
    unavailable = client.put(
        f"/api/v1/deployments/{deployment['id']}/runtime-config",
        headers=admin,
        json={
            "expected_config_version": 2,
            "mode": "OVERRIDE",
            "execution_profile_id": profile["id"],
            "execution_profile_version": profile["version"],
            "execution_isolation_policy": {**policy, "provider_kind": "DOCKER"},
        },
    )
    assert unavailable.status_code == 409
    assert unavailable.json()["code"] == "SANDBOX_PROVIDER_UNAVAILABLE"
