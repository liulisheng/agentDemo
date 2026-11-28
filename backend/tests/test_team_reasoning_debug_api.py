from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.api.app import create_app
from agent_platform.api.route_modules.reasoning_debug import get_orchestration_reasoning
from agent_platform.domain.common import DomainError


def test_team_reasoning_summary_keeps_router_and_child_runs_separate() -> None:
    identity = FakeIdentityProvider().resolve_identity("member-local")
    team_members = (
        SimpleNamespace(member_id="router-member", employee_id="employee-router", role=SimpleNamespace(value="ROUTER")),
        SimpleNamespace(member_id="member-1", employee_id="employee-analysis", role=SimpleNamespace(value="MEMBER")),
        SimpleNamespace(member_id="finalizer-member", employee_id="employee-finalizer", role=SimpleNamespace(value="FINALIZER")),
    )
    tasks = (
        SimpleNamespace(task_id="task-analysis", title="区域分析", assigned_member_id="member-1", preferred_member_id=None),
        SimpleNamespace(task_id="task-finalize", title="结果汇总", assigned_member_id="finalizer-member", preferred_member_id=None),
    )
    attempts = {
        "task-analysis": (SimpleNamespace(run_id="member-run"),),
        "task-finalize": (SimpleNamespace(run_id="finalizer-run"),),
    }

    class Repository:
        def list_events(self, _identity, _orchestration_id):
            return (SimpleNamespace(payload={"router_run_id": "router-run"}),)

        def list_tasks(self, _identity, _orchestration_id, limit):
            assert limit == 100
            return SimpleNamespace(items=tasks)

        def list_attempts(self, _identity, task_id):
            return attempts[task_id]

    class Orchestrations:
        repository = Repository()
        teams = SimpleNamespace(get=lambda _identity, _team_id, _version: SimpleNamespace(
            members=team_members,
            router_member_id="router-member",
        ))

        def get(self, _identity, orchestration_id):
            return SimpleNamespace(
                orchestration_id=orchestration_id,
                conversation_id="team-conversation",
                team_id="team-1",
                team_version=1,
            )

    class Conversations:
        def get_conversation(self, _identity, conversation_id):
            assert conversation_id == "team-conversation"
            return object()

    class ControlPlane:
        catalog = None

        def get_reasoning_payload(self, _identity, run_id):
            return SimpleNamespace(status=SimpleNamespace(value="AVAILABLE"), run_id=run_id)

    result = get_orchestration_reasoning(
        "orchestration-1",
        identity,
        ControlPlane(),
        Conversations(),
        Orchestrations(),
    )

    assert [item["role"] for item in result["items"]] == ["ROUTER", "MEMBER", "FINALIZER"]
    assert [item["run_id"] for item in result["items"]] == ["router-run", "member-run", "finalizer-run"]
    assert [item["task_id"] for item in result["items"]] == [None, "task-analysis", "task-finalize"]


def test_member_getting_unbound_run_reasoning_is_not_found() -> None:
    client = TestClient(create_app())
    response = client.get(
        "/api/v1/runs/run-without-conversation/reasoning",
        headers={"X-Fake-User": "member-local"},
    )
    assert response.status_code == 404


def test_team_reasoning_summary_requires_conversation_participation() -> None:
    identity = FakeIdentityProvider().resolve_identity("member-local")

    class Orchestrations:
        repository = SimpleNamespace(list_events=lambda *_args: (), list_tasks=lambda *_args, **_kwargs: SimpleNamespace(items=()))
        teams = SimpleNamespace(get=lambda *_args: SimpleNamespace(members=(), router_member_id=None))

        def get(self, *_args):
            return SimpleNamespace(
                orchestration_id="orchestration-private",
                conversation_id="conversation-private",
                team_id="team-1",
                team_version=1,
            )

    class Conversations:
        def get_conversation(self, *_args):
            raise DomainError("RESOURCE_NOT_FOUND", "会话不存在")

    with pytest.raises(DomainError) as unauthorized:
        get_orchestration_reasoning(
            "orchestration-private",
            identity,
            SimpleNamespace(catalog=None),
            Conversations(),
            Orchestrations(),
        )
    assert unauthorized.value.code == "RESOURCE_NOT_FOUND"
