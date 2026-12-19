"""跨 Worker 协调的沙箱实例与租约领域状态。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from agent_platform.domain.execution_isolation import (
    ExecutionIsolationPolicy,
    SandboxReuseScope,
)


class SandboxInstanceStatus(StrEnum):
    """实例从申请到清理的持久状态。"""

    PROVISIONING = "PROVISIONING"
    RUNNING = "RUNNING"
    IDLE = "IDLE"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class SandboxInstance:
    """平台管理的 opaque 沙箱实例、复用作用域及 fencing 租约。"""

    sandbox_instance_id: str
    platform_id: str
    tenant_id: str
    owner_user_hash: str
    scope_type: SandboxReuseScope | str
    scope_key_hash: str
    policy_fingerprint: str
    policy_version: int
    provider_kind: str
    runtime_class: str
    provider_ref: str | None
    status: SandboxInstanceStatus | str
    current_run_id: str | None = None
    current_worker_id: str | None = None
    fencing_token: int = 0
    lease_expires_at: datetime | None = None
    idle_expires_at: datetime | None = None

    def __post_init__(self) -> None:
        for field_name in (
            "sandbox_instance_id",
            "platform_id",
            "tenant_id",
            "provider_kind",
            "runtime_class",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must not be blank")
        object.__setattr__(self, "scope_type", SandboxReuseScope(self.scope_type))
        object.__setattr__(self, "status", SandboxInstanceStatus(self.status))
        for field_name in ("owner_user_hash", "scope_key_hash", "policy_fingerprint"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or len(value) != 64 or any(
                char not in "0123456789abcdef" for char in value
            ):
                raise ValueError(f"{field_name} must be a SHA-256 hex digest")
        if self.fencing_token < 0:
            raise ValueError("fencing_token must not be negative")
        if self.policy_version < 1:
            raise ValueError("policy_version must be positive")
        if self.status is SandboxInstanceStatus.RUNNING:
            has_run_lease = any((self.current_run_id, self.current_worker_id, self.lease_expires_at))
            if has_run_lease and not (
                self.current_run_id and self.current_worker_id and self.lease_expires_at is not None
            ):
                raise ValueError("RUNNING sandbox instance Run lease must be complete")
            if self.fencing_token < 1 or self.provider_ref is None:
                raise ValueError("RUNNING sandbox instance requires a fenced provider reference")
        if self.status is SandboxInstanceStatus.IDLE and (
            self.current_run_id is not None or self.current_worker_id is not None
        ):
            raise ValueError("IDLE sandbox instance cannot retain a Run or Worker lease")


def sha256_scope_key(*parts: str) -> str:
    """以长度前缀拼接作用域标识，避免分隔符碰撞并仅持久化摘要。"""

    digest = hashlib.sha256()
    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
    return digest.hexdigest()


def sandbox_scope_hash(
    policy: ExecutionIsolationPolicy,
    *,
    tenant_id: str,
    user_id: str,
    conversation_id: str | None,
    run_id: str,
) -> str:
    """按策略构造复用键；Conversation/Run 缺失时拒绝扩大为用户共享。"""

    if policy.reuse_scope is SandboxReuseScope.PER_USER:
        return sha256_scope_key(tenant_id, "user", user_id)
    if policy.reuse_scope is SandboxReuseScope.PER_CONVERSATION:
        if conversation_id is None or not conversation_id.strip():
            raise ValueError("PER_CONVERSATION sandbox requires a Conversation")
        return sha256_scope_key(tenant_id, "conversation", conversation_id)
    return sha256_scope_key(tenant_id, "run", run_id)


def sandbox_policy_hash(policy) -> str:
    """以稳定 JSON 摘要固定 Provider/runtime/配额策略版本。"""

    stable = json.dumps(policy.to_mapping(), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(stable.encode("utf-8")).hexdigest()
