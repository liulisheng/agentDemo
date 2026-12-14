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

    def stop(self, handle: SandboxHandle, *, timeout_seconds: int = 10) -> None: ...

    def destroy(self, handle: SandboxHandle) -> None: ...
