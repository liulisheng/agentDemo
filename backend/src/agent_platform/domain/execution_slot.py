"""逐 Run 执行槽位的租约与围栏领域状态。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ExecutionSlotState(StrEnum):
    """槽位生命周期；UNKNOWN/STOPPING 槽位不得重新分配。"""

    PROVISIONING = "PROVISIONING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class SandboxExecutionSlotLease:
    """属于单个 Run 的持久租约，不包含可向客户端公开的 Provider 引用。"""

    slot_id: str
    platform_id: str
    tenant_id: str
    sandbox_instance_id: str
    run_id: str
    session_id: str
    worker_id: str | None
    fencing_token: int
    state: ExecutionSlotState
    lease_expires_at: datetime | None
    provider_slot_ref: bytes | None = None
    authorized_workspace_ids: tuple[str, ...] = ()
