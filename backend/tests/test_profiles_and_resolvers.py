import pytest

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.policy import PolicyResolver
from agent_platform.application.resolvers import AgentResolver, SkillResolver
from agent_platform.domain.catalog import ExecutionProfile, LifecycleStatus, SkillType
from agent_platform.domain.common import DomainError
from agent_platform.ports.workspaces import WorkspaceProfile
from tests._runtime_config_helpers import configure_in_memory_deployment


def test_policy_resolver_precedence_and_provenance() -> None:
    resolver = PolicyResolver()
    resolver.bind("system", "default", "profile-system")
    resolver.bind("platform", "plt-local", "profile-platform")
    resolver.bind("tenant", "tenant-a", "profile-tenant")
    resolver.bind("user", "admin-local", "profile-user")
    identity = FakeIdentityProvider().resolve_identity("admin-local")

    resolved = resolver.resolve(identity)

    assert resolved.profile_id == "profile-user"
    assert resolved.resolved_by_scope == "user"


def test_skill_and_agent_resolvers_freeze_snapshot() -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repo = InMemoryCatalogRepository()
    catalog = CatalogService(repo)
    tool = catalog.create_tool(identity, "echo", "回显", {"type": "object"})
    catalog.publish_tool(identity, tool.tool_id)
    skill = catalog.create_skill(identity, "分析", SkillType.INSTRUCTION, "分析输入", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "助手", "支持", "支持")
    version = catalog.create_employee_version(identity, employee.employee_id, "prompt", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = catalog.deploy(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, deployment)

    skills = SkillResolver(catalog).resolve(identity, deployment.employee_version)
    snapshot = AgentResolver(catalog).snapshot(identity, deployment)

    assert [item.skill_id for item in skills] == [skill.skill_id]
    assert snapshot.employee_version == version.version
    assert snapshot.skill_version_ids == (skill.skill_id,)


def test_execution_profile_is_immutable_after_publish() -> None:
    profile = ExecutionProfile("p-1", "tenant-a", "fake", "fake-model").publish()
    assert profile.status is LifecycleStatus.PUBLISHED
    with pytest.raises(DomainError) as error:
        profile.publish()
    assert error.value.code == "IMMUTABLE_VERSION"


def test_resolver_pins_workspace_profile_and_operations_to_conversation_run_snapshot() -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repo = InMemoryCatalogRepository()
    catalog = CatalogService(repo)
    workspace = WorkspaceProfile(
        "workspace-files", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit", "delete"),
    )
    repo.save_workspace_profile(identity, workspace, version=2)
    profile = catalog.create_profile(
        identity, "fake", "fake-model", workspace_profile_id=workspace.profile_id,
        workspace_profile_version=2,
    )
    tool_skill = catalog.create_skill(identity, "文件工作", SkillType.INSTRUCTION, "按需操作文件", [])
    catalog.publish_skill(identity, tool_skill.skill_id)
    employee = catalog.create_employee(identity, "文件助手", "整理", "整理会话文件")
    version = catalog.create_employee_version(identity, employee.employee_id, "在工作区操作", [tool_skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = catalog.deploy(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, deployment)

    resolver = AgentResolver(catalog)
    resolved = resolver.resolve(
        identity,
        deployment,
        runtime_profile_id=profile.profile_id,
        runtime_profile_version=profile.version,
        runtime_workspace_profile_id=workspace.profile_id,
        runtime_workspace_profile_version=2,
        conversation_id="conversation-files",
    )
    assert resolved.snapshot.conversation_id == "conversation-files"
    assert resolved.snapshot.workspace_profile_id == workspace.profile_id
    assert resolved.snapshot.workspace_profile_version == 2
    assert resolved.snapshot.workspace_operations == ("read", "create", "edit", "delete")

    restored = resolver.resolve_snapshot(identity, resolved.snapshot)
    assert restored.snapshot == resolved.snapshot
    assert restored.workspace_profile == workspace
