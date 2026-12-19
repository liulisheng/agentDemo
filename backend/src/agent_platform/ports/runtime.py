"""平台与供应商 Runtime 之间的最小生命周期端口。"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol

from agent_platform.domain.deployment_runtime import RuntimeOptions
from agent_platform.domain.execution import RuntimeStatus, UsageRecord
from agent_platform.domain.mcp import McpServerProfile
from agent_platform.domain.model_routes import ModelRouteSnapshot
from agent_platform.domain.observability import SkillFilePackageSnapshot


@dataclass(frozen=True, slots=True)
class RuntimeCapabilities:
    """EngineProvider 选择时用于判断工具、协议、安全与生命周期能力。"""

    streaming: bool = False
    resume: bool = True
    cancellation: bool = False
    tool_calls: bool = False
    approvals: bool = False
    mcp: bool = False
    workspace: bool = False
    sandbox: bool = False
    trusted_worker_execution: bool = False
    simulation: bool = False
    reasoning: bool = False
    reasoning_effort: bool = False
    reasoning_budget: bool = False
    max_output_tokens: bool = False


@dataclass(frozen=True, slots=True)
class RuntimeSkillFile:
    """按固定 Skill 版本读取的文本文件；对象正文不进入 MySQL/Trace。"""

    skill_id: str
    skill_version: int
    path: str
    content: str = field(repr=False)
    content_sha256: str

    def __post_init__(self) -> None:
        if not self.skill_id.strip() or self.skill_version < 1:
            raise ValueError("Skill file requires a fixed skill version")
        if not self.path.strip() or "\x00" in self.path:
            raise ValueError("Skill file path must be nonblank text")
        if not isinstance(self.content, str):
            raise TypeError("Skill file content must be text")
        digest = self.content_sha256.lower()
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("Skill file digest must be a SHA-256 hex value")
        if hashlib.sha256(self.content.encode("utf-8")).hexdigest() != digest:
            raise ValueError("Skill file content digest does not match")
        object.__setattr__(self, "content_sha256", digest)


@dataclass(frozen=True, slots=True)
class RuntimeEmployeeContext:
    """RunSnapshot 固定的员工指令、Skill 顺序和模型路由，不含凭据。"""

    employee_id: str
    employee_version: int
    system_prompt: str = field(repr=False)
    skill_refs: tuple[tuple[str, int], ...] = ()
    skill_instructions: tuple[str, ...] = field(default=(), repr=False)
    skill_files: tuple[RuntimeSkillFile, ...] = ()
    model_route_id: str | None = None
    model_alias: str | None = None

    def __post_init__(self) -> None:
        if not self.employee_id.strip() or self.employee_version < 1:
            raise ValueError("employee context requires a fixed employee version")
        if not self.system_prompt.strip():
            raise ValueError("employee system_prompt must not be blank")
        refs = tuple((str(resource_id), int(version)) for resource_id, version in self.skill_refs)
        if any(not resource_id.strip() or version < 1 for resource_id, version in refs):
            raise ValueError("skill refs must contain fixed skill versions")
        instructions = tuple(self.skill_instructions)
        if any(not isinstance(item, str) or not item.strip() for item in instructions):
            raise ValueError("skill instructions must be nonblank text")
        files = tuple(self.skill_files)
        if any(not isinstance(item, RuntimeSkillFile) for item in files):
            raise TypeError("skill_files must contain RuntimeSkillFile values")
        if self.model_route_id is not None and not self.model_route_id.strip():
            raise ValueError("model_route_id must be nonblank when provided")
        if self.model_alias is not None and not self.model_alias.strip():
            raise ValueError("model_alias must be nonblank when provided")
        object.__setattr__(self, "skill_refs", refs)
        object.__setattr__(self, "skill_instructions", instructions)
        object.__setattr__(self, "skill_files", files)


@dataclass(frozen=True, slots=True)
class RuntimeToolDefinition:
    """运行时允许模型看到的精确 ToolVersion 和 JSON Schema。"""

    tool_id: str
    tool_version: int
    name: str
    description: str
    input_schema: Mapping[str, object]
    risk_level: str
    remote_tool_name: str | None = None

    def __post_init__(self) -> None:
        if not self.tool_id.strip() or self.tool_version < 1:
            raise ValueError("tool definition requires a fixed ToolVersion")
        if not self.name.strip() or any(character.isspace() for character in self.name):
            raise ValueError("tool name must be a nonblank token")
        if not self.description.strip():
            raise ValueError("tool description must not be blank")
        if self.remote_tool_name is not None and not self.remote_tool_name.strip():
            raise ValueError("remote_tool_name must be nonblank when provided")
        if not isinstance(self.input_schema, Mapping):
            raise TypeError("tool input schema must be an object")
        risk_level = self.risk_level.upper().strip()
        if risk_level not in {"READ", "PREVIEW"}:
            raise ValueError("risk_level must be READ or PREVIEW")
        object.__setattr__(self, "risk_level", risk_level)
        object.__setattr__(self, "input_schema", MappingProxyType(dict(self.input_schema)))


@dataclass(frozen=True, slots=True)
class RuntimeMcpServer:
    """Worker 可启动的精确 Stdio Profile 与本次 Run 的只读/预览工具子集。"""

    profile: McpServerProfile = field(repr=False)
    run_allowed_tool_names: tuple[str, ...]
    expected_tool_schema_sha256: Mapping[str, str]

    def __post_init__(self) -> None:
        allowed = tuple(self.run_allowed_tool_names)
        if not allowed or len(set(allowed)) != len(allowed):
            raise ValueError("MCP Run tool allowlist must be nonempty and unique")
        if not set(allowed) <= set(self.profile.enabled_tool_names):
            raise ValueError("MCP Run tool allowlist must be a subset of the Profile")
        digests = dict(self.expected_tool_schema_sha256)
        if set(digests) != set(allowed):
            raise ValueError("MCP Run tool schemas must match the allowlist")
        for digest in digests.values():
            normalized = str(digest).lower()
            if len(normalized) != 64 or any(char not in "0123456789abcdef" for char in normalized):
                raise ValueError("MCP Run tool schema digest must be SHA-256")
        object.__setattr__(self, "run_allowed_tool_names", allowed)
        object.__setattr__(self, "expected_tool_schema_sha256", MappingProxyType(digests))


@dataclass(frozen=True, slots=True)
class RuntimeWorkspaceAccess:
    """Run 已获授权访问的一个 Conversation Workspace，不含 Worker 宿主路径。"""

    workspace_id: str
    conversation_id: str
    conversation_title: str
    workspace_profile_id: str
    workspace_profile_version: int
    operations: tuple[str, ...]
    allowed_extensions: tuple[str, ...]
    max_file_bytes: int
    max_files: int
    max_total_bytes: int
    fencing_token: int
    lease_expires_at: float

    def __post_init__(self) -> None:
        if (
            not self.workspace_id.strip()
            or not self.conversation_id.strip()
            or not isinstance(self.conversation_title, str)
            or not self.workspace_profile_id.strip()
            or self.workspace_profile_version < 1
        ):
            raise ValueError("Runtime Workspace access requires fixed Conversation/Profile references")
        operations = tuple(dict.fromkeys(str(item).strip().lower() for item in self.operations))
        if any(item not in {"read", "create", "edit", "delete"} for item in operations):
            raise ValueError("Runtime Workspace operations are invalid")
        extensions = tuple(dict.fromkeys(str(item).strip().lower() for item in self.allowed_extensions))
        if any(not item.startswith(".") or "/" in item or "\\" in item for item in extensions):
            raise ValueError("Runtime Workspace extensions are invalid")
        if min(self.max_file_bytes, self.max_files, self.max_total_bytes, self.fencing_token) < 1:
            raise ValueError("Runtime Workspace quotas and fencing token must be positive")
        if not isinstance(self.lease_expires_at, (int, float)) or self.lease_expires_at <= 0:
            raise ValueError("Runtime Workspace lease expiration is invalid")


@dataclass(frozen=True, slots=True)
class RuntimeRequest:
    """平台传给 Runtime 的业务输入，不包含供应商私有上下文格式。"""

    run_id: str
    session_ref: str | None
    prompt: str
    skill_instructions: Sequence[str]
    allowed_tools: Sequence[str]
    workspace_ref: str | None = None
    workspace_fencing_token: int | None = None
    sandbox_ref: str | None = None
    sandbox_provider_kind: str | None = None
    sandbox_instance_id: str | None = None
    sandbox_execution_slot_ref: str | None = None
    sandbox_execution_slot_fencing_token: int | None = None
    thread_ref: str | None = None
    metadata: Mapping[str, str] = field(default_factory=dict)
    system_prompt: str = ""
    skill_file_packages: Sequence[SkillFilePackageSnapshot] = ()
    employee_context: RuntimeEmployeeContext | None = None
    tool_definitions: Sequence[RuntimeToolDefinition] = ()
    harness_home_ref: str | None = None
    mcp_servers: Sequence[RuntimeMcpServer] = ()
    model_route_snapshot: ModelRouteSnapshot | None = None
    max_tokens: int | None = None
    runtime_options: RuntimeOptions | None = None
    workspace_operations: Sequence[str] = ()
    workspace_allowed_extensions: Sequence[str] = ()
    workspace_max_file_bytes: int | None = None
    workspace_max_files: int | None = None
    workspace_max_total_bytes: int | None = None
    workspace_delete_recovery_days: int | None = None
    authorized_workspaces: Sequence[RuntimeWorkspaceAccess] = ()

    def __post_init__(self) -> None:
        for field_name in ("run_id", "prompt"):
            if not getattr(self, field_name).strip():
                raise ValueError(f"{field_name} must not be blank")
        definitions = tuple(self.tool_definitions)
        mcp_servers = tuple(self.mcp_servers)
        authorized_workspaces = tuple(self.authorized_workspaces)
        workspace_operations = tuple(dict.fromkeys(str(value).strip().lower() for value in self.workspace_operations))
        if any(value not in {"read", "create", "edit", "delete"} for value in workspace_operations):
            raise ValueError("workspace_operations contain an unsupported capability")
        if workspace_operations and self.workspace_ref is None:
            raise ValueError("workspace operations require an opaque workspace_ref")
        if any(not isinstance(item, RuntimeWorkspaceAccess) for item in authorized_workspaces):
            raise TypeError("authorized_workspaces must contain RuntimeWorkspaceAccess values")
        authorized_ids = tuple(item.workspace_id for item in authorized_workspaces)
        if len(authorized_ids) != len(set(authorized_ids)):
            raise ValueError("authorized_workspaces must contain unique workspace ids")
        if authorized_workspaces and self.workspace_ref not in set(authorized_ids):
            raise ValueError("authorized_workspaces must include the current workspace")
        if self.workspace_fencing_token is not None and self.workspace_fencing_token < 1:
            raise ValueError("workspace_fencing_token must be positive")
        if (self.sandbox_ref is None) != (self.sandbox_provider_kind is None):
            raise ValueError("sandbox_ref and sandbox_provider_kind must be provided together")
        if self.sandbox_ref is not None and not self.sandbox_ref.strip():
            raise ValueError("sandbox_ref must not be blank")
        if self.sandbox_provider_kind is not None and not self.sandbox_provider_kind.strip():
            raise ValueError("sandbox_provider_kind must not be blank")
        if self.sandbox_instance_id is not None and self.sandbox_ref is None:
            raise ValueError("sandbox_instance_id requires a sandbox_ref")
        if (self.sandbox_execution_slot_ref is None) != (self.sandbox_execution_slot_fencing_token is None):
            raise ValueError("sandbox execution slot reference and fencing token must be provided together")
        if self.sandbox_execution_slot_ref is not None:
            if self.sandbox_ref is None or not self.sandbox_execution_slot_ref.strip():
                raise ValueError("sandbox execution slot requires a sandbox host reference")
            if self.sandbox_execution_slot_fencing_token is None or self.sandbox_execution_slot_fencing_token < 1:
                raise ValueError("sandbox execution slot fencing token must be positive")
        if self.workspace_max_file_bytes is not None and self.workspace_max_file_bytes < 1:
            raise ValueError("workspace_max_file_bytes must be positive")
        if self.workspace_max_files is not None and self.workspace_max_files < 1:
            raise ValueError("workspace_max_files must be positive")
        if self.workspace_max_total_bytes is not None and self.workspace_max_total_bytes < 1:
            raise ValueError("workspace_max_total_bytes must be positive")
        if self.workspace_delete_recovery_days is not None and not 1 <= self.workspace_delete_recovery_days <= 30:
            raise ValueError("workspace_delete_recovery_days must be between 1 and 30")
        if any(not isinstance(item, RuntimeToolDefinition) for item in definitions):
            raise TypeError("tool_definitions must contain RuntimeToolDefinition values")
        if len({item.name for item in definitions}) != len(definitions):
            raise ValueError("tool definition names must be unique")
        if definitions and tuple(self.allowed_tools) != tuple(item.name for item in definitions):
            raise ValueError("allowed_tools must match the typed tool definitions in order")
        if self.employee_context is not None and not isinstance(
            self.employee_context, RuntimeEmployeeContext
        ):
            raise TypeError("employee_context must be a RuntimeEmployeeContext value")
        if self.model_route_snapshot is not None and not isinstance(
            self.model_route_snapshot, ModelRouteSnapshot
        ):
            raise TypeError("model_route_snapshot must be a ModelRouteSnapshot value")
        if self.max_tokens is not None and self.max_tokens < 1:
            raise ValueError("max_tokens must be positive when provided")
        if self.runtime_options is not None and not isinstance(self.runtime_options, RuntimeOptions):
            raise TypeError("runtime_options must be a RuntimeOptions value")
        if (
            self.employee_context is not None
            and self.employee_context.model_route_id is not None
            and self.model_route_snapshot is not None
            and self.employee_context.model_route_id != self.model_route_snapshot.route_id
        ):
            raise ValueError("model route snapshot must match the employee context")
        if self.harness_home_ref is not None and re.fullmatch(
            r"harness-session:[0-9a-f]{64}", self.harness_home_ref
        ) is None:
            raise ValueError("harness_home_ref must be an opaque harness-session reference")
        if any(not isinstance(server, RuntimeMcpServer) for server in mcp_servers):
            raise TypeError("mcp_servers must contain RuntimeMcpServer values")
        if len({(server.profile.profile_id, server.profile.version) for server in mcp_servers}) != len(
            mcp_servers
        ):
            raise ValueError("MCP Profile references must be unique within a Run")
        object.__setattr__(self, "tool_definitions", definitions)
        object.__setattr__(self, "mcp_servers", mcp_servers)
        object.__setattr__(self, "authorized_workspaces", authorized_workspaces)
        object.__setattr__(self, "workspace_operations", workspace_operations)
        object.__setattr__(self, "workspace_allowed_extensions", tuple(self.workspace_allowed_extensions))


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    """被适配器规范化的 Runtime 事件。"""

    event_type: str
    span_type: str
    payload: Mapping[str, object] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class RuntimeFailure:
    """Run 失败的稳定类别和可安全展示的模型 HTTP 摘要。"""

    category: str
    http_status: int | None = None
    provider_error_code: str | None = None
    provider_request_id: str | None = None

    def __post_init__(self) -> None:
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", self.category) is None:
            raise ValueError("runtime failure category must be a stable uppercase code")
        if self.http_status is not None and not 400 <= self.http_status <= 599:
            raise ValueError("runtime failure HTTP status must be between 400 and 599")
        if self.provider_error_code is not None and re.fullmatch(
            r"[A-Za-z0-9_.-]{1,64}", self.provider_error_code
        ) is None:
            raise ValueError("provider error code contains unsupported characters")
        if self.provider_request_id is not None and re.fullmatch(
            r"[A-Za-z0-9_.:-]{1,128}", self.provider_request_id
        ) is None:
            raise ValueError("provider request id contains unsupported characters")


@dataclass(frozen=True, slots=True)
class RuntimeResult:
    """与引擎无关的执行结果和 opaque 引用。"""

    text: str
    status: RuntimeStatus
    runtime_session_ref: str
    runtime_result_ref: str
    usage: UsageRecord
    events: tuple[RuntimeEvent, ...]
    capabilities: RuntimeCapabilities = field(default_factory=RuntimeCapabilities)
    runtime_thread_ref: str | None = None
    runtime_workspace_ref: str | None = None
    failure: RuntimeFailure | None = None


class RuntimeAdapter(Protocol):
    """所有 Runtime 适配器必须实现的最小生命周期协议。"""

    engine_name: str
    capabilities: RuntimeCapabilities

    def create_session(self, request: RuntimeRequest | None = None) -> str:
        ...

    def resume_session(self, session_ref: str) -> str:
        ...

    def run(self, request: RuntimeRequest) -> RuntimeResult:
        ...

    def cancel(self, session_ref: str) -> bool:
        ...


class SandboxedRuntimeExecutor(Protocol):
    """执行沙箱 Run 的端口；实现必须把请求送入 Provider 容器固定入口。"""

    def run(self, request: RuntimeRequest) -> RuntimeResult:
        ...

    def configure_provider_registry(self, registry: object) -> None:
        ...
