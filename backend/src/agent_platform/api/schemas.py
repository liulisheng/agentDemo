"""最小闭环 HTTP 请求模型，身份和租户仍由依赖注入解析。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from agent_platform.domain.catalog import SkillType
from agent_platform.domain.resource_center import HubImportMode, HubResourceType, HubVisibility


class TenantAwareRequest(BaseModel):
    tenant_id: str | None = None


class PersonalSandboxConcurrencyRequest(BaseModel):
    """个人沙箱偏好请求；不允许请求体指定用户或租户身份。"""

    max_concurrent_runs_per_user: int = Field(ge=1, le=10)


class ToolCreateRequest(TenantAwareRequest):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    input_schema: dict[str, object] = Field(default_factory=lambda: {"type": "object"})
    protocol: str = "builtin"
    requires_recipient_credentials: bool = False
    auth_secret_ref: str | None = None


class ToolUpdateRequest(TenantAwareRequest):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, max_length=1024)
    input_schema: dict[str, object] | None = None


class SkillCreateRequest(TenantAwareRequest):
    name: str = Field(min_length=1, max_length=128)
    skill_type: SkillType
    instruction: str
    allowed_tool_ids: list[str] = Field(default_factory=list)


class EmployeeCreateRequest(TenantAwareRequest):
    name: str = Field(min_length=1, max_length=128)
    role_name: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1, max_length=1024)


class EmployeeUpdateRequest(TenantAwareRequest):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    role_name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = Field(default=None, min_length=1, max_length=1024)


class EmployeeVersionCreateRequest(TenantAwareRequest):
    system_prompt: str
    skill_ids: list[str] = Field(default_factory=list)
    tool_ids: list[str] = Field(default_factory=list)


class ResourceVersionRefRequest(BaseModel):
    resource_id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)


class EmployeeVersionUpdateRequest(TenantAwareRequest):
    system_prompt: str = Field(min_length=1, max_length=65535)
    skill_version_refs: list[ResourceVersionRefRequest] = Field(default_factory=list)
    tool_version_refs: list[ResourceVersionRefRequest] = Field(default_factory=list)


class EmployeeSkillBindingsUpdateRequest(TenantAwareRequest):
    skill_version_refs: list[ResourceVersionRefRequest] = Field(default_factory=list)


class EmployeeToolBindingsUpdateRequest(TenantAwareRequest):
    tool_version_refs: list[ResourceVersionRefRequest] = Field(default_factory=list)


class EmployeeVersionTestRequest(TenantAwareRequest):
    prompt: str = Field(min_length=1, max_length=8192)


class DeploymentCreateRequest(TenantAwareRequest):
    employee_id: str
    version: int


class SessionCreateRequest(TenantAwareRequest):
    deployment_id: str


class RunCreateRequest(TenantAwareRequest):
    prompt: str
    idempotency_key: str | None = None


class ReasoningPolicyUpdateRequest(TenantAwareRequest):
    enabled: bool = False
    retention_days: int = Field(default=7, ge=1, le=30)
    max_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=10 * 1024 * 1024)
    redaction_version: Literal["USER_SAFE_V1"] = "USER_SAFE_V1"

class ModelRouteCreateRequest(TenantAwareRequest):
    alias: str = Field(min_length=1, max_length=128)
    model_name: str | None = Field(default=None, min_length=1, max_length=255)
    provider: str = Field(default="fake", min_length=1, max_length=64)
    endpoint: str = Field(default="fake://model", min_length=1, max_length=1024)
    secret_id: str | None = None
    connection_id: str | None = Field(default=None, min_length=1, max_length=64)
    catalog_model_id: str | None = Field(default=None, min_length=1, max_length=255)
    parameters: dict[str, object] = Field(default_factory=dict)
    pricing_snapshot_ref: str | None = None


class ModelRouteUpdateRequest(TenantAwareRequest):
    expected_route_version: int = Field(ge=1)
    alias: str | None = Field(default=None, min_length=1, max_length=128)
    connection_id: str | None = Field(default=None, min_length=1, max_length=64)
    catalog_model_id: str | None = Field(default=None, min_length=1, max_length=255)
    model_name: str | None = Field(default=None, min_length=1, max_length=255)
    parameters: dict[str, object] | None = None
    pricing_snapshot_ref: str | None = None


class ModelConnectionCreateRequest(TenantAwareRequest):
    name: str = Field(min_length=1, max_length=128)
    provider_kind: str = "openai-compatible"
    protocol: str = "openai-chat-completions"
    endpoint: str = Field(min_length=1, max_length=1024)
    secret_id: str | None = Field(default=None, min_length=1, max_length=255)
    catalog_mode: str = "REMOTE"


class ModelConnectionUpdateRequest(TenantAwareRequest):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    provider_kind: str | None = Field(default=None, min_length=1, max_length=64)
    protocol: str | None = Field(default=None, min_length=1, max_length=64)
    endpoint: str | None = Field(default=None, min_length=1, max_length=1024)
    secret_id: str | None = Field(default=None, min_length=1, max_length=255)
    catalog_mode: str | None = None
    status: str | None = None


class ModelCatalogItemCreateRequest(TenantAwareRequest):
    model_id: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    capabilities: dict[str, object] = Field(default_factory=dict)
    context_window: int | None = Field(default=None, ge=1)


class ModelTestCreateRequest(TenantAwareRequest):
    confirmed_cost: bool = Field(
        description="管理员已确认本次会向所选模型发送真实测试请求并可能产生费用"
    )


class ConversationCreateRequest(TenantAwareRequest):
    title: str
    is_group: bool = False
    conversation_mode: Literal["SINGLE_AGENT", "TEAM"] = "SINGLE_AGENT"


class AgentBindingRequest(TenantAwareRequest):
    employee_id: str
    employee_name: str
    session_id: str


class MessageCreateRequest(TenantAwareRequest):
    sender_id: str
    text: str
    source: str = "user"
    routing_depth: int = 0


class ConversationTurnRequest(TenantAwareRequest):
    text: str = Field(min_length=1, max_length=65535)
    idempotency_key: str = Field(min_length=1, max_length=255)
    employee_id: str | None = Field(default=None, min_length=1, max_length=64)


class TeamCreateRequest(TenantAwareRequest):
    name: str = Field(min_length=1, max_length=255)


class TeamMemberCreateRequest(TenantAwareRequest):
    member_id: str | None = Field(default=None, min_length=1, max_length=64)
    employee_id: str = Field(min_length=1, max_length=64)
    employee_version: int = Field(ge=1)
    deployment_id: str = Field(min_length=1, max_length=64)
    role: Literal["MEMBER", "ROUTER", "FINALIZER"] = "MEMBER"
    engine_name: str = Field(min_length=1, max_length=64)
    model_route_id: str | None = Field(default=None, max_length=64)
    capabilities: list[str] = Field(default_factory=list)
    max_concurrency: int = Field(default=1, ge=1, le=100)


class TeamPolicyUpdateRequest(TenantAwareRequest):
    orchestration_mode: Literal["USER", "ROUTER", "HYBRID"]
    approval_mode: Literal["CONFIRM", "AUTO", "MANUAL"]
    max_concurrency: int = Field(default=3, ge=1, le=100)
    delivery_policy: Literal["CONFIRM", "ATTACHMENTS", "MANUAL"] = "CONFIRM"


class TeamRolesUpdateRequest(TenantAwareRequest):
    router_member_id: str = Field(min_length=1, max_length=64)
    finalizer_member_id: str = Field(min_length=1, max_length=64)


class OrchestrationCreateRequest(TenantAwareRequest):
    team_id: str = Field(min_length=1, max_length=64)
    team_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=255)
    plan: list[dict[str, object]] = Field(min_length=1, max_length=100)


class TeamTurnRequest(TenantAwareRequest):
    text: str = Field(min_length=1, max_length=65535)
    idempotency_key: str = Field(min_length=1, max_length=255)
    plan_intent: Literal["ROUTER_PROPOSE", "USER_PLAN_EXECUTE"] = "ROUTER_PROPOSE"


class TaskAssignRequest(TenantAwareRequest):
    member_id: str = Field(min_length=1, max_length=64)
    source: Literal["USER", "ROUTER", "SCHEDULER"] = "USER"


class ArtifactDeliveryRequest(TenantAwareRequest):
    artifact_ids: list[str] = Field(min_length=1, max_length=100)
    channel_name: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=255)


class TeamConversationCreateRequest(TenantAwareRequest):
    title: str = Field(min_length=1, max_length=255)
    team_id: str = Field(min_length=1, max_length=64)
    team_version: int = Field(ge=1)


class ContinueAsTeamRequest(TenantAwareRequest):
    team_id: str = Field(min_length=1, max_length=64)
    team_version: int = Field(ge=1)


class ToolApprovalApproveRequest(TenantAwareRequest):
    preview_sha256: str = Field(min_length=64, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=255)


class ToolApprovalRejectRequest(TenantAwareRequest):
    pass


class DeliveryCreateRequest(TenantAwareRequest):
    body: str
    idempotency_key: str

class ExecutionProfileCreateRequest(TenantAwareRequest):
    engine_name: str = "fake"
    model_alias: str | None = None
    model_route_id: str | None = None
    workspace_profile_id: str | None = None
    workspace_profile_version: int | None = None
    sandbox_profile_id: str | None = None
    sandbox_profile_version: int | None = None
    approval_policy: str = "none"


class ExecutionProfileVersionUpdateRequest(TenantAwareRequest):
    """完整替换一个 DRAFT ExecutionProfile 版本的引擎与环境策略。"""

    engine_name: str = Field(min_length=1, max_length=64)
    workspace_profile_id: str | None = Field(default=None, min_length=1, max_length=64)
    workspace_profile_version: int | None = Field(default=None, ge=1)
    sandbox_profile_id: str | None = Field(default=None, min_length=1, max_length=64)
    sandbox_profile_version: int | None = Field(default=None, ge=1)
    approval_policy: str = Field(default="none", min_length=1, max_length=64)


class ExecutionProfileDefaultRequest(TenantAwareRequest):
    profile_id: str | None = Field(default=None, min_length=1, max_length=64)
    profile_version: int | None = Field(default=None, ge=1)


class ModelRouteDefaultRequest(TenantAwareRequest):
    route_id: str | None = Field(default=None, min_length=1, max_length=64)


class RuntimeStrategyDefaultRequest(TenantAwareRequest):
    runtime_options: dict[str, object] | None = Field(default=None)


class TenantExecutionIsolationPolicyRequest(TenantAwareRequest):
    expected_policy_version: int | None = Field(default=None, ge=0)
    policy: dict[str, object]

class DeploymentRollbackRequest(TenantAwareRequest):
    employee_id: str
    version: int


class DeploymentRuntimeConfigRequest(TenantAwareRequest):
    expected_config_version: int | None = Field(default=None, ge=0)
    mode: str = Field(min_length=1, max_length=16)
    execution_profile_id: str | None = Field(default=None, min_length=1, max_length=64)
    execution_profile_version: int | None = Field(default=None, ge=1)
    model_route_id: str | None = Field(default=None, min_length=1, max_length=64)
    workspace_profile_id: str | None = Field(default=None, min_length=1, max_length=64)
    workspace_profile_version: int | None = Field(default=None, ge=1)
    sandbox_profile_id: str | None = Field(default=None, min_length=1, max_length=64)
    sandbox_profile_version: int | None = Field(default=None, ge=1)
    execution_isolation_policy: dict[str, object] | None = Field(default=None)
    approval_policy: dict[str, object] = Field(default_factory=dict)
    runtime_options: dict[str, object] = Field(default_factory=dict)


class DeploymentWorkspaceProfileRequest(TenantAwareRequest):
    """租户管理员为员工 Deployment 创建不可变的会话文件策略版本。"""
    files: bool = True
    file_operations: list[str] = Field(default_factory=lambda: ["read", "create", "edit"])
    allowed_extensions: list[str] = Field(default_factory=lambda: [".txt", ".md", ".csv", ".json"])
    max_file_bytes: int = Field(default=10485760, ge=1, le=104857600)
    max_files: int = Field(default=100, ge=1, le=10000)
    max_total_bytes: int = Field(default=104857600, ge=1, le=1073741824)
    delete_recovery_days: int = Field(default=7, ge=1, le=30)


class HubPackageCreateRequest(TenantAwareRequest):
    resource_type: HubResourceType
    source_resource_id: str
    source_resource_version: int
    visibility: HubVisibility = HubVisibility.PLATFORM


class HubPackageVersionCreateRequest(TenantAwareRequest):
    source_resource_id: str
    source_resource_version: int


class HubResourceImportRequest(TenantAwareRequest):
    hub_resource_id: str
    hub_version: int
    mode: HubImportMode


class HubGrantCreateRequest(TenantAwareRequest):
    recipient_tenant_id: str = Field(min_length=1, max_length=26)
    copy_allowed: bool = False
    reference_allowed: bool = False
    expires_at: datetime | None = None


class HubImportUpgradeRequest(TenantAwareRequest):
    hub_version: int = Field(ge=1)


class SkillFileCreateRequest(TenantAwareRequest):
    file_path: str
    content_text: str | None = None
    content_base64: str | None = None
    mime_type: str | None = None


class SkillFileUpdateRequest(SkillFileCreateRequest):
    expected_sha256: str


class SkillFileRenameRequest(TenantAwareRequest):
    file_path: str
    new_file_path: str
    expected_sha256: str
