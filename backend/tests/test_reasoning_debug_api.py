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

    other_policy = client.get("/api/v1/runtime-debug/reasoning-policy", headers=other)
    assert other_policy.status_code == 200
    assert other_policy.json()["can_manage_reasoning"] is True


def test_reasoning_policy_requires_encrypted_store_when_enabled() -> None:
    client = TestClient(create_app())
    response = client.put(
        "/api/v1/runtime-debug/reasoning-policy",
        headers={"X-Fake-User": "admin-local"},
        json={"enabled": True, "retention_days": 7, "max_bytes": 2097152},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "OBJECT_ENCRYPTION_REQUIRED"
