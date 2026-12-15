from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.api.app import create_app
from agent_platform.domain.common import generate_database_id
from tests._runtime_config_helpers import configure_api_deployment


def _create_queued_employee_turns(client: TestClient, headers: dict[str, str], count: int = 2):
    skill = client.post(
        "/api/v1/skills",
        headers=headers,
        json={"name": "个人队列 Skill", "skill_type": "instruction", "instruction": "只读检查"},
    ).json()
    assert client.post(f"/api/v1/skills/{skill['id']}/publish", headers=headers).status_code == 200
    employee = client.post(
        "/api/v1/digital-employees",
        headers=headers,
        json={"name": "队列验收助手", "role_name": "分析助手", "description": "队列测试"},
    ).json()
    version = client.post(
        f"/api/v1/digital-employees/{employee['id']}/versions",
        headers=headers,
        json={"system_prompt": "只读分析", "skill_ids": [skill["id"]], "tool_ids": []},
    ).json()
    assert client.post(
        f"/api/v1/digital-employees/{employee['id']}/versions/{version['version']}/publish",
        headers=headers,
    ).status_code == 200
    deployment = client.post(
        "/api/v1/deployments",
        headers=headers,
        json={"employee_id": employee["id"], "version": version["version"]},
    ).json()
    configure_api_deployment(client, headers, deployment)
    turns = []
    for index in range(count):
        session = client.post(
            "/api/v1/sessions",
            headers=headers,
            json={"deployment_id": deployment["id"]},
        ).json()
        conversation = client.post(
            "/api/v1/conversations",
            headers=headers,
            json={"title": f"排队验收对话 {index + 1}", "is_group": False},
        ).json()
        binding = client.post(
            f"/api/v1/conversations/{conversation['id']}/bindings",
            headers=headers,
            json={
                "employee_id": employee["id"],
                "employee_name": employee["name"],
                "session_id": session["id"],
            },
        )
        assert binding.status_code == 201
        turn = client.post(
            f"/api/v1/conversations/{conversation['id']}/turns",
            headers=headers,
            json={
                "employee_id": employee["id"],
                "text": f"内部测试正文 {index + 1}",
                "idempotency_key": f"queued-run-{index + 1}",
            },
        )
        assert turn.status_code == 202, turn.text
        turns.append({"conversation": conversation, "turn": turn.json()})
    return turns


def test_user_can_page_and_cancel_only_their_single_agent_queued_runs():
    client = TestClient(create_app())
    headers = {"X-Fake-User": "admin-local"}
    turns = _create_queued_employee_turns(client, headers)
    service = client.app.state.control_plane_service
    run = next(iter(service._runs.values()))
    member = FakeIdentityProvider().resolve_identity("member-local")
    assert member.tenant_id == run.tenant_id
    other_user_run = replace(
        run,
        run_id=generate_database_id(),
        submitted_by_user_id=member.user_id,
        snapshot=replace(run.snapshot, conversation_id=None),
    )
    service._runs[(run.platform_id, run.tenant_id, other_user_run.run_id)] = other_user_run
    team_conversation = client.post(
        "/api/v1/conversations",
        headers=headers,
        json={"title": "不应进入单员工队列", "is_group": True, "conversation_mode": "TEAM"},
    ).json()
    team_run = replace(
        run,
        run_id=generate_database_id(),
        snapshot=replace(run.snapshot, conversation_id=team_conversation["id"]),
    )
    service._runs[(run.platform_id, run.tenant_id, team_run.run_id)] = team_run

    first_page = client.get("/api/v1/runs/queued", headers=headers, params={"limit": 1})
    assert first_page.status_code == 200, first_page.text
    page = first_page.json()
    assert page["total"] == 2
    assert len(page["items"]) == 1
    first = page["items"][0]
    assert first["status"] == "QUEUED"
    assert first["conversation_title"] in {turn["conversation"]["title"] for turn in turns}, [
        (run.session_id, run.snapshot.conversation_id, run.submitted_by_user_id)
        for run in client.app.state.control_plane_service._runs.values()
    ]
    assert set(first) == {
        "run_id", "status", "session_id", "employee_id", "employee_name",
        "conversation_id", "conversation_title", "created_at",
    }
    assert page["next_cursor"]

    second_page = client.get(
        "/api/v1/runs/queued",
        headers=headers,
        params={"limit": 1, "cursor": page["next_cursor"]},
    )
    assert second_page.status_code == 200, second_page.text
    assert second_page.json()["total"] == 2
    assert second_page.json()["next_cursor"] is None
    assert second_page.json()["items"][0]["run_id"] != first["run_id"]

    cancelled = client.post(f"/api/v1/runs/{first['run_id']}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    remaining = client.get("/api/v1/runs/queued", headers=headers)
    assert remaining.status_code == 200
    assert remaining.json()["total"] == 1
    assert all(item["run_id"] != first["run_id"] for item in remaining.json()["items"])


def test_queued_run_list_requires_identity_and_does_not_leak_other_tenants():
    client = TestClient(create_app())
    headers = {"X-Fake-User": "admin-local"}
    _create_queued_employee_turns(client, headers, count=1)

    missing_identity = client.get("/api/v1/runs/queued")
    other_tenant = client.get(
        "/api/v1/runs/queued",
        headers={"X-Fake-User": "admin-other"},
    )

    assert missing_identity.status_code == 401
    assert other_tenant.status_code == 200
    assert other_tenant.json()["items"] == []
    assert other_tenant.json()["total"] == 0


def test_queued_run_list_rejects_invalid_cursor_and_limits():
    client = TestClient(create_app())
    headers = {"X-Fake-User": "admin-local"}

    invalid_cursor = client.get(
        "/api/v1/runs/queued",
        headers=headers,
        params={"cursor": "not-a-cursor"},
    )
    invalid_limit = client.get(
        "/api/v1/runs/queued",
        headers=headers,
        params={"limit": 101},
    )

    assert invalid_cursor.status_code == 400
    assert invalid_limit.status_code == 422


def test_queue_filters_same_tenant_submitter_and_team_runs():
    client = TestClient(create_app())
    headers = {"X-Fake-User": "admin-local"}
    turns = _create_queued_employee_turns(client, headers, count=1)
    service = client.app.state.control_plane_service
    base_run = next(iter(service._runs.values()))
    team = client.post(
        "/api/v1/conversations",
        headers=headers,
        json={"title": "团队编排队列", "is_group": True, "conversation_mode": "TEAM"},
    ).json()
    team_run = replace(
        base_run,
        run_id=generate_database_id(),
        snapshot=replace(base_run.snapshot, conversation_id=team["id"]),
    )
    service._runs[(team_run.platform_id, team_run.tenant_id, team_run.run_id)] = team_run

    admin_identity = FakeIdentityProvider().resolve_identity("admin-local")
    member_identity = FakeIdentityProvider().resolve_identity("member-local")
    other_user_run = replace(
        base_run,
        run_id=generate_database_id(),
        submitted_by_user_id=member_identity.user_id,
        snapshot=replace(base_run.snapshot, conversation_id=None),
    )
    service._runs[(other_user_run.platform_id, other_user_run.tenant_id, other_user_run.run_id)] = other_user_run

    admin_page = service.list_queued_runs(admin_identity)
    member_page = service.list_queued_runs(member_identity)

    assert admin_page.total == 1
    assert [item.conversation_title for item in admin_page.items] == [turns[0]["conversation"]["title"]]
    assert member_page.total == 1
    assert [item.run_id for item in member_page.items] == [other_user_run.run_id]
