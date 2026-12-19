import pytest

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.engine_providers import EngineProviderRegistry
from agent_platform.application.policy import PolicyResolver
from agent_platform.application.resolvers import AgentResolver, SkillResolver
from agent_platform.domain.catalog import ExecutionProfile, LifecycleStatus, SkillType
from agent_platform.domain.common import DomainError
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationMode,
    ExecutionIsolationPolicy,
)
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


def test_worker_mode_rejects_unmapped_custom_tool_and_accepts_fixed_capability() -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repo = InMemoryCatalogRepository()
    catalog = CatalogService(repo)
    skill = catalog.create_skill(identity, "只读", SkillType.INSTRUCTION, "只读查询", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "只读员工", "查询", "查询")
    version = catalog.create_employee_version(identity, employee.employee_id, "只读", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(
        catalog, identity, catalog.deploy(identity, employee.employee_id, version.version)
    )
    policy = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.TRUSTED_WORKER,
        trusted_capabilities=("workflow.status.read",),
    )
    repo.set_tenant_execution_isolation_default(identity, None, policy)
    resolver = AgentResolver(
        catalog,
        engine_providers=EngineProviderRegistry.for_runtime(FakeRuntimeAdapter()),
    )

    accepted = resolver.resolve(identity, deployment)
    assert accepted.snapshot.execution_isolation_policy == policy

    unapproved = catalog.create_tool(identity, "custom_shell", "用户自定义命令", {"type": "object"})
    catalog.publish_tool(identity, unapproved.tool_id)
    tool_skill = catalog.create_skill(
        identity, "命令技能", SkillType.INSTRUCTION, "运行命令", [unapproved.tool_id]
    )
    catalog.publish_skill(identity, tool_skill.skill_id)
    employee_with_tool = catalog.create_employee(identity, "工具员工", "运行", "不应放行")
    tool_version = catalog.create_employee_version(
        identity, employee_with_tool.employee_id, "运行", [tool_skill.skill_id], [unapproved.tool_id]
    )
    catalog.publish_employee_version(identity, employee_with_tool.employee_id, tool_version.version)
    tool_deployment = configure_in_memory_deployment(
        catalog, identity, catalog.deploy(identity, employee_with_tool.employee_id, tool_version.version)
    )

    with pytest.raises(DomainError) as error:
        resolver.resolve(identity, tool_deployment)
    assert error.value.code == "EXECUTION_ISOLATION_REQUIRED"


def test_auto_capability_resolver_pins_worker_for_model_only_and_sandbox_for_unknown_tool() -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    repo = InMemoryCatalogRepository()
    catalog = CatalogService(repo)
    resolver = AgentResolver(
        catalog,
        engine_providers=EngineProviderRegistry.for_runtime(FakeRuntimeAdapter()),
    )
    policy = ExecutionIsolationPolicy(mode=ExecutionIsolationMode.AUTO_CAPABILITY)
    repo.set_tenant_execution_isolation_default(identity, None, policy)

    plain_skill = catalog.create_skill(identity, "基础回答", SkillType.INSTRUCTION, "回答问题", [])
    catalog.publish_skill(identity, plain_skill.skill_id)
    plain_employee = catalog.create_employee(identity, "纯模型", "回答", "纯模型")
    plain_version = catalog.create_employee_version(
        identity, plain_employee.employee_id, "回答", [plain_skill.skill_id], []
    )
    catalog.publish_employee_version(identity, plain_employee.employee_id, plain_version.version)
    plain_deployment = configure_in_memory_deployment(
        catalog, identity, catalog.deploy(identity, plain_employee.employee_id, plain_version.version)
    )
    plain = resolver.resolve(identity, plain_deployment)
    assert plain.snapshot.execution_isolation_policy.mode is ExecutionIsolationMode.TRUSTED_WORKER
    assert plain.snapshot.execution_isolation_selection_mode == "AUTO_CAPABILITY"
    assert plain.snapshot.execution_isolation_rules_version == 1
    assert resolver.resolve_snapshot(identity, plain.snapshot).snapshot == plain.snapshot

    custom = catalog.create_tool(identity, "custom_lookup", "自定义查询", {"type": "object"})
    catalog.publish_tool(identity, custom.tool_id)
    skill = catalog.create_skill(identity, "自定义能力", SkillType.INSTRUCTION, "按需查询", [custom.tool_id])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "未知能力", "查询", "查询")
    version = catalog.create_employee_version(
        identity, employee.employee_id, "只读提示", [skill.skill_id], [custom.tool_id]
    )
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(
        catalog, identity, catalog.deploy(identity, employee.employee_id, version.version)
    )
    unknown = resolver.resolve(identity, deployment)
    assert unknown.snapshot.execution_isolation_policy.mode is ExecutionIsolationMode.SANDBOX_REQUIRED
    assert unknown.snapshot.execution_isolation_selection_mode == "AUTO_CAPABILITY"
