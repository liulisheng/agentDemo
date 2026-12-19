"""Sandbox Provider 的能力、可用性与生命周期协议。"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy
from agent_platform.ports.workspaces import SandboxProfile

_WORKSPACE_ID = re.compile(r"^[a-z2-7]{26}$")
_RUNTIME_HOME_ID = re.compile(r"^[a-f0-9]{64}$")


class SandboxProviderState(StrEnum):
    """Provider/实例的稳定状态，便于 UI 与调度器一致处理。"""

    AVAILABLE = "available"
    DRAINING = "draining"
    UNAVAILABLE = "unavailable"
    PROVISIONING = "provisioning"
    RUNNING = "running"
    STOPPED = "stopped"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class SandboxProviderCapabilities:
    """后端已部署能力摘要；缺失能力不能由请求方参数绕过。"""

    provider_kind: str
    runtime_classes: tuple[str, ...]
    persistent_workspace_mount: bool
    network_policy: bool
    resource_limits: bool
    supports_reuse: bool
    runtime_execution: bool = False
    supported_network_policies: tuple[str, ...] = ("default-deny",)
    persistent_runtime_session_home: bool = False
    # 只有经过逐 Run 取消与隔离验收的 Provider 才能显式开启；缺省安全退化为串行。
    concurrent_isolated_execution: bool = False
    max_concurrent_slots: int = 1
    concurrent_workspace_access: bool = False
    per_run_model_egress: bool = False
    concurrent_total_cpu_millis: int = 0
    concurrent_total_memory_mb: int = 0
    concurrent_total_pids: int = 0
    concurrent_pids_per_slot: int = 128

    def __post_init__(self) -> None:
        if self.max_concurrent_slots < 1:
            raise ValueError("max_concurrent_slots must be positive")
        if not self.concurrent_isolated_execution and self.max_concurrent_slots != 1:
            raise ValueError("non-isolated providers must expose exactly one execution slot")
        if self.concurrent_isolated_execution and not (
            self.supports_reuse and self.runtime_execution and self.resource_limits
            and self.persistent_runtime_session_home
            and self.concurrent_workspace_access and self.per_run_model_egress
            and self.concurrent_total_cpu_millis > 0
            and self.concurrent_total_memory_mb > 0
            and self.concurrent_total_pids > 0
            and self.concurrent_pids_per_slot > 0
        ):
            raise ValueError(
                "concurrent execution requires isolated workspace access, per-Run model egress, "
                "reuse, runtime execution, and an aggregate CPU/memory/PID budget"
            )

    def safe_slot_limit(self, policy) -> int:
        """按 Run 策略和宿主总预算计算可安全并行的槽位数。"""
        if not self.concurrent_isolated_execution:
            return 1
        return max(0, min(
            self.max_concurrent_slots,
            self.concurrent_total_cpu_millis // policy.cpu_limit_millis,
            self.concurrent_total_memory_mb // policy.memory_limit_mb,
            self.concurrent_total_pids // self.concurrent_pids_per_slot,
        ))


@dataclass(frozen=True, slots=True)
class SandboxProviderAvailability:
    """服务端探测结果，不允许客户端自报为 available。"""

    state: SandboxProviderState
    reason: str
    capabilities: SandboxProviderCapabilities


@dataclass(frozen=True, slots=True)
class SandboxWorkspaceMount:
    """一个由控制面已授权的独立 Conversation Workspace 沙箱挂载。"""

    workspace_root: Path = field(repr=False)
    workspace_id: str
    allowed_extensions: tuple[str, ...]
    max_file_bytes: int
    max_files: int
    max_total_bytes: int
    conversation_title: str = ""
    conversation_id: str = ""
    workspace_profile_id: str = ""
    workspace_profile_version: int = 0
    operations: tuple[str, ...] = ()
    fencing_token: int = 0
    lease_expires_at: float = 0


@dataclass(frozen=True, slots=True)
class SandboxLaunchSpec:
    """由受信控制面组装的容器启动请求，不含租户自选命令或主机路径。"""

    platform_id: str
    tenant_id: str
    sandbox_instance_id: str
    run_id: str
    policy: ExecutionIsolationPolicy
    profile: SandboxProfile
    image_ref: str
    workspace_root: Path | None = None
    workspace_id: str | None = None
    workspace_allowed_extensions: tuple[str, ...] = ()
    workspace_max_file_bytes: int = 10 * 1024 * 1024
    workspace_max_files: int = 100
    workspace_max_total_bytes: int = 100 * 1024 * 1024
    authorized_workspaces: tuple[SandboxWorkspaceMount, ...] = ()
    # Controller RPC 只传 opaque Workspace ID；宿主路径始终留在 Worker。
    authorized_workspace_ids: tuple[str, ...] = ()
    # 来自 Harness Session Home 摘要；Provider 用独立持久卷恢复同一 Session 的后续 Run。
    runtime_home_id: str | None = None
    # 每用户持久 Home 卷挂载到宿主容器；各 Session 使用其下独立目录。
    runtime_home_volume_id: str | None = None
    host_pids_limit: int | None = None
    slot_cpu_limit_millis: int | None = None
    slot_memory_limit_mb: int | None = None
    slot_pids_limit: int | None = None

    def __post_init__(self) -> None:
        if (
            len(self.authorized_workspace_ids) != len(set(self.authorized_workspace_ids))
            or any(not _WORKSPACE_ID.fullmatch(value) for value in self.authorized_workspace_ids)
        ):
            raise ValueError("authorized workspace IDs are invalid")
        if self.runtime_home_id is not None and _RUNTIME_HOME_ID.fullmatch(self.runtime_home_id) is None:
            raise ValueError("runtime home identifier is invalid")
        if (
            self.runtime_home_volume_id is not None
            and _RUNTIME_HOME_ID.fullmatch(self.runtime_home_volume_id) is None
        ):
            raise ValueError("runtime home volume identifier is invalid")
        if self.host_pids_limit is not None and self.host_pids_limit < 1:
            raise ValueError("host PID limit must be positive")
        if self.authorized_workspaces and self.authorized_workspace_ids and {
            mount.workspace_id for mount in self.authorized_workspaces
        } != set(self.authorized_workspace_ids):
            raise ValueError("authorized workspace IDs must match mounted Workspace scopes")
        slot_limits = (
            self.slot_cpu_limit_millis, self.slot_memory_limit_mb, self.slot_pids_limit,
        )
        if any(value is not None for value in slot_limits):
            if any(value is None or value < 1 for value in slot_limits):
                raise ValueError("slot resource limits must all be positive when provided")
            if (
                self.slot_cpu_limit_millis > self.policy.cpu_limit_millis
                or self.slot_memory_limit_mb > self.policy.memory_limit_mb
            ):
                raise ValueError("slot resource limits must not exceed the Run policy")


def resolve_sandbox_workspace_mounts(
    spec: SandboxLaunchSpec,
) -> tuple[SandboxWorkspaceMount, ...]:
    """解析显式授权挂载；兼容单 Workspace 字段但不推导其他路径。"""

    if spec.authorized_workspaces:
        mounts = tuple(spec.authorized_workspaces)
    elif spec.workspace_root is not None and spec.workspace_id is not None:
        mounts = (
            SandboxWorkspaceMount(
                workspace_root=spec.workspace_root,
                workspace_id=spec.workspace_id,
                allowed_extensions=spec.workspace_allowed_extensions,
                max_file_bytes=spec.workspace_max_file_bytes,
                max_files=spec.workspace_max_files,
                max_total_bytes=spec.workspace_max_total_bytes,
            ),
        )
    else:
        return ()

    workspace_ids: set[str] = set()
    for mount in mounts:
        if not isinstance(mount, SandboxWorkspaceMount) or not _WORKSPACE_ID.fullmatch(mount.workspace_id):
            raise ValueError("authorized Sandbox Workspace ID is invalid")
        if mount.workspace_id in workspace_ids:
            raise ValueError("authorized Sandbox Workspace IDs must be unique")
        workspace_ids.add(mount.workspace_id)
        root = mount.workspace_root
        if root.is_symlink() or not root.is_dir() or root.resolve() != root:
            raise PermissionError("authorized Workspace must be a canonical real directory")
        if min(mount.max_file_bytes, mount.max_files, mount.max_total_bytes) < 1:
            raise ValueError("authorized Workspace quotas must be positive")
        if any(
            not extension.startswith(".") or "/" in extension or "\\" in extension
            for extension in mount.allowed_extensions
        ):
            raise ValueError("authorized Workspace file extensions are invalid")
    return mounts


@dataclass(frozen=True, slots=True)
class SandboxHandle:
    """Provider opaque instance handle；宿主 ID 只能留在服务端。"""

    provider_kind: str
    opaque_ref: str
    sandbox_instance_id: str


@dataclass(frozen=True, slots=True)
class SandboxExecutionSlot:
    """单 Run 的 Provider 不透明执行引用；其取消范围不得扩大到宿主实例。"""

    sandbox_instance_id: str
    run_id: str
    opaque_ref: str = field(repr=False)
    fencing_token: int

    def __post_init__(self) -> None:
        if not self.sandbox_instance_id or not self.run_id or not self.opaque_ref:
            raise ValueError("execution slot identifiers must not be blank")
        if len(self.opaque_ref.encode("utf-8")) > 512:
            raise ValueError("execution slot provider reference is too large")
        if self.fencing_token < 1:
            raise ValueError("execution slot fencing_token must be positive")


@dataclass(frozen=True, slots=True)
class SandboxModelEgressRequest:
    """沙箱发起的固定 ModelRoute 请求，不含目标 URL 或长期凭据。"""

    request_id: str
    method: str
    path: str
    headers: Mapping[str, str]
    body: bytes = field(repr=False)


@dataclass(frozen=True, slots=True)
class SandboxModelEgressResponse:
    """受信控制面返回的单次模型响应；正文仅在运行期内存传递。"""

    request_id: str
    status_code: int
    headers: Mapping[str, str]
    body: bytes = field(repr=False)


class SandboxProvider(Protocol):
    """容器/VMM 生命周期协议；Provider 自己执行安全参数校验。"""

    @property
    def provider_kind(self) -> str: ...

    def availability(self, runtime_class: str = "default") -> SandboxProviderAvailability: ...

    def create(self, spec: SandboxLaunchSpec) -> SandboxHandle: ...

    def start(self, handle: SandboxHandle) -> None: ...

    def inspect(self, handle: SandboxHandle) -> SandboxProviderState: ...

    def sync_workspace_in(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int: ...

    def sync_workspace_out(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int: ...

    def execute_runtime(
        self,
        handle: SandboxHandle,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: Callable[[SandboxModelEgressRequest], SandboxModelEgressResponse] | None = None,
    ) -> bytes: ...

    def start_execution_slot(
        self, handle: SandboxHandle, spec: SandboxLaunchSpec, *, fencing_token: int
    ) -> SandboxExecutionSlot:
        """在既有宿主内启动隔离 Run；仅 capability 显式支持时调度器才调用。"""
        ...

    def execute_slot(
        self,
        slot: SandboxExecutionSlot,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: Callable[[SandboxModelEgressRequest], SandboxModelEgressResponse] | None = None,
    ) -> bytes:
        """仅在指定槽位执行，并将模型出站授权限定到该 Run。"""
        ...

    def inspect_execution_slot(self, slot: SandboxExecutionSlot) -> SandboxProviderState:
        """检查单 Run 进程树状态，不能用宿主状态推断槽位已停止。"""
        ...

    def stop_execution_slot(
        self, slot: SandboxExecutionSlot, *, timeout_seconds: int = 10
    ) -> None:
        """只终止指定 Run 的进程树，不得停止共享宿主或其他槽位。"""
        ...

    def destroy_execution_slot(self, slot: SandboxExecutionSlot) -> None:
        """仅在槽位状态确认为 STOPPED 后移除其 Provider 子执行单元。"""
        ...

    def stop(self, handle: SandboxHandle, *, timeout_seconds: int = 10) -> None: ...

    def destroy(self, handle: SandboxHandle) -> None: ...
