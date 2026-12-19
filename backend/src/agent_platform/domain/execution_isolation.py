"""不可变执行隔离策略及其安全下限校验。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum


class ExecutionIsolationMode(StrEnum):
    """Run 使用自动选择、受信 Worker 或隔离沙箱。"""

    AUTO_CAPABILITY = "AUTO_CAPABILITY"
    TRUSTED_WORKER = "TRUSTED_WORKER"
    SANDBOX_REQUIRED = "SANDBOX_REQUIRED"


class SandboxReuseScope(StrEnum):
    """复用边界；PER_USER 会有意共享该用户不同对话的运行状态。"""

    PER_USER = "PER_USER"
    PER_CONVERSATION = "PER_CONVERSATION"
    PER_RUN = "PER_RUN"


class SandboxProviderKind(StrEnum):
    """SandboxProvider 家族；AUTO 仅可解析到服务端标记可用的后端。"""

    AUTO = "AUTO"
    DOCKER = "DOCKER"
    KUBERNETES = "KUBERNETES"
    CUBESANDBOX = "CUBESANDBOX"
    FAKE = "FAKE"


TRUSTED_WORKER_CAPABILITIES = frozenset(
    {
        "workflow.status.read",
        "employee.directory.read",
        "data.catalog.read",
        "model.inference",
    }
)
@dataclass(frozen=True, slots=True)
class RunExecutionCapabilities:
    """Worker 准入检查所需的已解析能力摘要，不信任浏览器自报。"""

    capability_ids: tuple[str, ...] = ()
    has_workspace: bool = False
    has_mcp: bool = False
    executes_code: bool = False
    installs_dependencies: bool = False
    has_non_read_only_tools: bool = False

    def __post_init__(self) -> None:
        values = tuple(dict.fromkeys(self.capability_ids))
        if any(not isinstance(item, str) or not item.strip() for item in values):
            raise ValueError("capability_ids must contain nonblank strings")
        object.__setattr__(self, "capability_ids", values)


@dataclass(frozen=True, slots=True)
class TenantExecutionIsolationDefault:
    """租户管理员维护的策略默认修订。"""

    policy_version: int
    policy: ExecutionIsolationPolicy

    def __post_init__(self) -> None:
        if self.policy_version < 1:
            raise ValueError("policy_version must be positive")
        if not isinstance(self.policy, ExecutionIsolationPolicy):
            raise TypeError("policy must be an ExecutionIsolationPolicy")


_POLICY_FIELDS = frozenset(
    {
        "version",
        "mode",
        "reuse_scope",
        "provider_kind",
        "runtime_class",
        "trusted_capabilities",
        "max_active_sandboxes_per_user",
        "max_active_sandboxes_per_tenant",
        "idle_ttl_seconds",
        "cpu_limit_millis",
        "memory_limit_mb",
        "max_execution_seconds",
        "network_policy",
    }
)


@dataclass(frozen=True, slots=True)
class ExecutionIsolationPolicy:
    """租户或 Deployment 的不可变执行策略快照来源。"""

    version: int = 1
    mode: ExecutionIsolationMode | str = ExecutionIsolationMode.SANDBOX_REQUIRED
    reuse_scope: SandboxReuseScope | str = SandboxReuseScope.PER_CONVERSATION
    provider_kind: SandboxProviderKind | str = SandboxProviderKind.AUTO
    runtime_class: str = "default"
    trusted_capabilities: tuple[str, ...] = ()
    max_active_sandboxes_per_user: int = 1
    max_active_sandboxes_per_tenant: int = 10
    idle_ttl_seconds: int = 900
    cpu_limit_millis: int = 1000
    memory_limit_mb: int = 512
    max_execution_seconds: int = 300
    network_policy: str = "default-deny"

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "mode", ExecutionIsolationMode(self.mode))
        except ValueError as error:
            raise ValueError(f"invalid execution mode: {self.mode}") from error
        try:
            object.__setattr__(self, "reuse_scope", SandboxReuseScope(self.reuse_scope))
        except ValueError as error:
            raise ValueError(f"invalid reuse_scope: {self.reuse_scope}") from error
        try:
            object.__setattr__(self, "provider_kind", SandboxProviderKind(self.provider_kind))
        except ValueError as error:
            raise ValueError(f"invalid provider_kind: {self.provider_kind}") from error
        if self.version < 1:
            raise ValueError("policy version must be positive")
        if not isinstance(self.runtime_class, str) or not self.runtime_class.strip():
            raise ValueError("runtime_class must not be blank")
        if self.runtime_class not in {"default", "runc", "runsc", "cubesandbox-vm"}:
            raise ValueError("unsupported runtime_class")
        if self.provider_kind is SandboxProviderKind.CUBESANDBOX and self.runtime_class not in {
            "default",
            "cubesandbox-vm",
        }:
            raise ValueError("CubeSandbox runtime_class is incompatible with provider_kind")
        if self.provider_kind is SandboxProviderKind.KUBERNETES and self.runtime_class == "runc":
            object.__setattr__(self, "runtime_class", "default")
        for field_name in (
            "max_active_sandboxes_per_user",
            "max_active_sandboxes_per_tenant",
            "cpu_limit_millis",
            "memory_limit_mb",
            "max_execution_seconds",
        ):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{field_name} must be a positive integer")
        if self.max_active_sandboxes_per_user > self.max_active_sandboxes_per_tenant:
            raise ValueError("per-user sandbox limit cannot exceed tenant limit")
        if isinstance(self.idle_ttl_seconds, bool) or not isinstance(self.idle_ttl_seconds, int):
            raise TypeError("idle_ttl_seconds must be an integer")
        if not 0 <= self.idle_ttl_seconds <= 86_400:
            raise ValueError("idle_ttl_seconds must be between 0 and 86400")
        if self.max_execution_seconds > 86_400:
            raise ValueError("max_execution_seconds exceeds the platform limit")
        if self.network_policy not in {"default-deny", "model-gateway", "approved-egress"}:
            raise ValueError("unsupported network_policy")
        capabilities = tuple(dict.fromkeys(self.trusted_capabilities))
        if self.mode is ExecutionIsolationMode.TRUSTED_WORKER:
            if not capabilities or not set(capabilities) <= TRUSTED_WORKER_CAPABILITIES:
                raise ValueError("TRUSTED_WORKER 仅允许平台审核的固定只读能力")
        elif self.mode is ExecutionIsolationMode.AUTO_CAPABILITY:
            if capabilities:
                raise ValueError("AUTO_CAPABILITY 使用平台固定能力清单，不接受自定义 trusted_capabilities")
        elif capabilities:
            raise ValueError("trusted_capabilities are only valid for TRUSTED_WORKER mode")
        object.__setattr__(self, "trusted_capabilities", capabilities)

    @classmethod
    def resolve(
        cls,
        tenant_default: ExecutionIsolationPolicy | None,
        deployment_override: ExecutionIsolationPolicy | None,
    ) -> ExecutionIsolationPolicy:
        """Deployment 覆盖优先；缺少租户默认时采用强制沙箱平台默认值。"""

        if deployment_override is not None:
            return deployment_override
        if tenant_default is not None:
            return tenant_default
        return cls()

    def validate_platform_floor(
        self, minimum_mode: ExecutionIsolationMode | str
    ) -> None:
        """拒绝低于平台强制隔离下限的租户或 Deployment 策略。"""

        floor = ExecutionIsolationMode(minimum_mode)
        if (
            floor is ExecutionIsolationMode.SANDBOX_REQUIRED
            and self.mode in {
                ExecutionIsolationMode.TRUSTED_WORKER,
                ExecutionIsolationMode.AUTO_CAPABILITY,
            }
        ):
            raise ValueError("策略低于平台安全下限：平台要求 SANDBOX_REQUIRED")

    def validate_run_capabilities(self, capabilities: RunExecutionCapabilities) -> None:
        """无沙箱只允许显式审核的能力，任意未知能力默认拒绝。"""

        if self.mode is ExecutionIsolationMode.SANDBOX_REQUIRED:
            return
        if not isinstance(capabilities, RunExecutionCapabilities):
            raise TypeError("capabilities must be RunExecutionCapabilities")
        if (
            capabilities.has_workspace
            or capabilities.has_mcp
            or capabilities.executes_code
            or capabilities.installs_dependencies
            or capabilities.has_non_read_only_tools
        ):
            raise ValueError("TRUSTED_WORKER 不允许工作区、MCP、代码、依赖或非只读工具")
        unknown = set(capabilities.capability_ids).difference(self.trusted_capabilities)
        if unknown:
            raise ValueError(f"TRUSTED_WORKER 未授权能力：{min(unknown)}")

    def resolve_for_run_capabilities(
        self,
        capabilities: RunExecutionCapabilities,
        *,
        trusted_worker_supported: bool,
    ) -> ExecutionIsolationPolicy:
        """把管理员自动策略收敛为固定模式；风险、未知或不支持时一律要求沙箱。"""
        if self.mode is not ExecutionIsolationMode.AUTO_CAPABILITY:
            return self
        if not isinstance(capabilities, RunExecutionCapabilities):
            raise TypeError("capabilities must be RunExecutionCapabilities")
        safe = (
            trusted_worker_supported
            and not capabilities.has_workspace
            and not capabilities.has_mcp
            and not capabilities.executes_code
            and not capabilities.installs_dependencies
            and not capabilities.has_non_read_only_tools
            and set(capabilities.capability_ids) <= TRUSTED_WORKER_CAPABILITIES
        )
        if not safe:
            return replace(
                self,
                mode=ExecutionIsolationMode.SANDBOX_REQUIRED,
                trusted_capabilities=(),
            )
        resolved_capabilities = capabilities.capability_ids or ("model.inference",)
        return replace(
            self,
            mode=ExecutionIsolationMode.TRUSTED_WORKER,
            trusted_capabilities=resolved_capabilities,
        )

    def to_mapping(self) -> dict[str, object]:
        """以稳定 JSON 字段序列化，供数据库修订和 RunSnapshot 使用。"""

        return {
            "version": self.version,
            "mode": self.mode.value,
            "reuse_scope": self.reuse_scope.value,
            "provider_kind": self.provider_kind.value,
            "runtime_class": self.runtime_class,
            "trusted_capabilities": list(self.trusted_capabilities),
            "max_active_sandboxes_per_user": self.max_active_sandboxes_per_user,
            "max_active_sandboxes_per_tenant": self.max_active_sandboxes_per_tenant,
            "idle_ttl_seconds": self.idle_ttl_seconds,
            "cpu_limit_millis": self.cpu_limit_millis,
            "memory_limit_mb": self.memory_limit_mb,
            "max_execution_seconds": self.max_execution_seconds,
            "network_policy": self.network_policy,
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, object] | None) -> ExecutionIsolationPolicy:
        """只接受策略字段白名单，不允许通过 JSON 注入宿主执行参数。"""

        if value is None:
            return cls()
        if not isinstance(value, Mapping):
            raise TypeError("execution isolation policy must be an object")
        unknown = set(value).difference(_POLICY_FIELDS)
        if unknown:
            raise ValueError(f"unknown execution isolation policy field: {min(unknown)}")
        capabilities = value.get("trusted_capabilities", ())
        if not isinstance(capabilities, (list, tuple)) or any(
            not isinstance(item, str) for item in capabilities
        ):
            raise ValueError("trusted_capabilities must be a string array")
        return cls(
            version=_integer(value, "version", 1),
            mode=value.get("mode", ExecutionIsolationMode.SANDBOX_REQUIRED),
            reuse_scope=value.get("reuse_scope", SandboxReuseScope.PER_CONVERSATION),
            provider_kind=value.get("provider_kind", SandboxProviderKind.AUTO),
            runtime_class=_string(value, "runtime_class", "default"),
            trusted_capabilities=tuple(capabilities),
            max_active_sandboxes_per_user=_integer(
                value, "max_active_sandboxes_per_user", 1
            ),
            max_active_sandboxes_per_tenant=_integer(
                value, "max_active_sandboxes_per_tenant", 10
            ),
            idle_ttl_seconds=_integer(value, "idle_ttl_seconds", 900),
            cpu_limit_millis=_integer(value, "cpu_limit_millis", 1000),
            memory_limit_mb=_integer(value, "memory_limit_mb", 512),
            max_execution_seconds=_integer(value, "max_execution_seconds", 300),
            network_policy=_string(value, "network_policy", "default-deny"),
        )


def _integer(value: Mapping[str, object], key: str, default: int) -> int:
    raw = value.get(key, default)
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise TypeError(f"{key} must be an integer")
    return raw


def _string(value: Mapping[str, object], key: str, default: str) -> str:
    raw = value.get(key, default)
    if not isinstance(raw, str):
        raise TypeError(f"{key} must be a string")
    return raw
