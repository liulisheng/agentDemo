import base64

from fastapi.testclient import TestClient

from agent_platform.api.app import create_app


def test_reasoning_policy_is_tenant_scoped_and_member_cannot_update() -> None:
    client = TestClient(create_app())

    admin = {"X-Fake-User": "admin-local"}
    member = {"X-Fake-User": "member-local"}
    other = {"X-Fake-User": "admin-other"}

    policy = client.get("/api/v1/runtime-debug/reasoning-policy", headers=admin)
    assert policy.status_code == 200
    assert policy.json()["enabled"] is False
    assert policy.json()["can_manage_reasoning"] is True

    member_policy = client.get("/api/v1/runtime-debug/reasoning-policy", headers=member)
    assert member_policy.status_code == 200
    assert member_policy.json()["can_manage_reasoning"] is False

    denied = client.put(
        "/api/v1/runtime-debug/reasoning-policy",
        headers=member,
        json={"enabled": False, "retention_days": 7, "max_bytes": 2097152},
    )
    assert denied.status_code == 403

    invalid = client.put(
        "/api/v1/runtime-debug/reasoning-policy",
        headers=admin,
        json={"enabled": False, "retention_days": 31, "max_bytes": 2097152},
    )
    assert invalid.status_code == 422

    other_policy = client.get("/api/v1/runtime-debug/reasoning-policy", headers=other)
    assert other_policy.status_code == 200
    assert other_policy.json()["can_manage_reasoning"] is True

    saved = client.put(
        "/api/v1/runtime-debug/reasoning-policy",
        headers=admin,
        json={"enabled": False, "retention_days": 5, "max_bytes": 4096},
    )
    assert saved.status_code == 200
    audit = client.get(
        "/api/v1/audit-events?resource_type=reasoning_policy&resource_id=tenant-a",
        headers=admin,
    )
    assert audit.status_code == 200
    assert any(item["event_type"] == "REASONING_POLICY_UPDATED" for item in audit.json()["items"])


def test_catalog_audit_allowlist_accepts_abandoned_capture_metadata() -> None:
    from agent_platform.adapters.identity.fake import FakeIdentityProvider

    client = TestClient(create_app())
    catalog = client.app.state.catalog_service
    identity = FakeIdentityProvider().resolve_identity("admin-local")

    event = catalog.record_reasoning_debug_event(
        identity,
        "REASONING_CAPTURE_ABANDONED",
        resource_type="run_reasoning",
        resource_id="run-capture-abandoned",
        payload={
            "run_id": "run-capture-abandoned",
            "payload_id": "payload-capture-abandoned",
            "reasoning_status": "UNAVAILABLE",
            "outcome": "SUCCESS",
        },
        actor_type="SYSTEM",
    )

    assert event.event_type == "REASONING_CAPTURE_ABANDONED"
    assert event.actor_type == "SYSTEM"
    assert "reasoning content" not in str(event.payload)
    cleanup_event = catalog.record_reasoning_debug_event(
        identity,
        "REASONING_PAYLOAD_CLEANED",
        resource_type="run_reasoning",
        resource_id="run-late-upload",
        payload={
            "run_id": "run-late-upload",
            "payload_id": "payload-late-upload",
            "reasoning_status": "UNAVAILABLE",
            "outcome": "SUCCESS",
        },
        actor_type="SYSTEM",
    )
    assert cleanup_event.event_type == "REASONING_PAYLOAD_CLEANED"


def test_reasoning_policy_requires_encrypted_store_when_enabled() -> None:
    client = TestClient(create_app())
    response = client.put(
        "/api/v1/runtime-debug/reasoning-policy",
        headers={"X-Fake-User": "admin-local"},
        json={"enabled": True, "retention_days": 7, "max_bytes": 2097152},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "OBJECT_ENCRYPTION_REQUIRED"


def test_run_reasoning_requires_conversation_participation_and_admin_can_delete(tmp_path) -> None:
    from agent_platform.adapters.identity.fake import FakeIdentityProvider
    from agent_platform.domain.catalog import SkillType
    from agent_platform.domain.reasoning_debug import ReasoningPolicy
    from agent_platform.ports.storage import LocalObjectStore, SecretRef
    from agent_platform.ports.workspaces import FakeSecretProvider
    from tests._runtime_config_helpers import configure_in_memory_deployment

    key = bytes(range(32))
    store = LocalObjectStore(
        tmp_path / "objects",
        require_encryption=True,
        encryption_secret_ref=SecretRef("secret/reasoning-api"),
        encryption_key_version="v1",
        key_provider=FakeSecretProvider({
            "secret/reasoning-api@v1": {"key_base64": base64.b64encode(key).decode("ascii")}
        }),
    )
    client = TestClient(create_app(object_store=store))
    provider = FakeIdentityProvider()
    admin = provider.resolve_identity("admin-local")
    member = provider.resolve_identity("member-local")
    catalog = client.app.state.catalog_service
    skill = catalog.create_skill(admin, "分析技能", SkillType.INSTRUCTION, "分析用户问题", [])
    catalog.publish_skill(admin, skill.skill_id)
    employee = catalog.create_employee(admin, "分析助手", "分析", "定位运行问题")
    version = catalog.create_employee_version(admin, employee.employee_id, "你是分析助手", [skill.skill_id], [])
    catalog.publish_employee_version(admin, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(
        catalog,
        admin,
        catalog.deploy(admin, employee.employee_id, version.version),
    )
    control_plane = client.app.state.control_plane_service
    control_plane.update_reasoning_policy(admin, ReasoningPolicy(enabled=True))
    session = control_plane.create_session(admin, deployment.deployment_id)
    conversation_service = client.app.state.conversation_service
    conversation = conversation_service.create_conversation(member, "成员排障对话", is_group=False)
    conversation_service.bind_agent(
        member,
        conversation.conversation_id,
        employee.employee_id,
        employee.name,
        session.session_id,
    )
    run = control_plane.create_run(member, session.session_id, "分析 alice@example.com 的请求", "reasoning-api-run")
    conversation_service.note_run(
        member,
        conversation.conversation_id,
        employee.employee_id,
        run.run_id,
        run.status.value.upper(),
    )

    participant_response = client.get(
        f"/api/v1/runs/{run.run_id}/reasoning",
        headers={"X-Fake-User": "member-local"},
    )
    assert participant_response.status_code == 200
    assert participant_response.json()["view"] == "USER_SAFE"
    assert participant_response.json()["content"]
    assert "alice@example.com" not in participant_response.text
    assert "Cache-Control" in participant_response.headers
    assert participant_response.headers["Cache-Control"] == "no-store"

    admin_response = client.get(
        f"/api/v1/runs/{run.run_id}/reasoning",
        headers={"X-Fake-User": "admin-local"},
    )
    assert admin_response.status_code == 200
    assert admin_response.json()["view"] == "ADMIN_DEBUG"
    assert "alice@example.com" in admin_response.text

    denied_delete = client.delete(
        f"/api/v1/runs/{run.run_id}/reasoning",
        headers={"X-Fake-User": "member-local"},
    )
    assert denied_delete.status_code == 403

    deleted = client.delete(
        f"/api/v1/runs/{run.run_id}/reasoning",
        headers={"X-Fake-User": "admin-local"},
    )
    assert deleted.status_code == 200
    assert control_plane.get_reasoning_payload(admin, run.run_id).object_ref is None
    assert client.get(
        f"/api/v1/runs/{run.run_id}/reasoning",
        headers={"X-Fake-User": "admin-local"},
    ).json()["status"] == "DELETED"

    private_conversation = conversation_service.create_conversation(admin, "管理员私有对话", is_group=False)
    private_run = control_plane.create_run(admin, session.session_id, "仅管理员可见", "reasoning-private-run")
    conversation_service.note_run(
        admin,
        private_conversation.conversation_id,
        employee.employee_id,
        private_run.run_id,
        private_run.status.value.upper(),
    )
    not_participant = client.get(
        f"/api/v1/runs/{private_run.run_id}/reasoning",
        headers={"X-Fake-User": "member-local"},
    )
    assert not_participant.status_code == 404

    cross_tenant = client.get(
        f"/api/v1/runs/{run.run_id}/reasoning",
        headers={"X-Fake-User": "admin-other"},
    )
    assert cross_tenant.status_code == 404

    audit = client.get(
        "/api/v1/audit-events?resource_type=run_reasoning&resource_id=" + run.run_id,
        headers={"X-Fake-User": "admin-local"},
    )
    assert audit.status_code == 200
    events = audit.json()["items"]
    assert {item["event_type"] for item in events} >= {
        "REASONING_PAYLOAD_READ",
        "REASONING_PAYLOAD_DELETED",
    }
    assert all("alice@example.com" not in str(item["payload"]) for item in events)
