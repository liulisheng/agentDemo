"""思考链策略和正文访问的应用层边界。"""

from __future__ import annotations

from collections.abc import Protocol

from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import ReasoningPolicy
from agent_platform.ports.storage import ObjectStore


class ReasoningPolicyRepository(Protocol):
    """策略仓储只负责当前租户的策略读写。"""

    def get_policy(self, identity: IdentityContext) -> ReasoningPolicy:
        ...

    def update_policy(self, identity: IdentityContext, policy: ReasoningPolicy) -> ReasoningPolicy:
        ...


def require_reasoning_admin(identity: IdentityContext) -> None:
    """策略和调试正文属于租户管理能力，普通成员不能通过前端隐藏绕过。"""

    if not {"owner", "admin"}.intersection(identity.roles):
        raise DomainError("FORBIDDEN", "需要租户管理员权限")


class ReasoningPolicyService:
    """校验租户策略和加密存储边界，再委托仓储保存。"""

    def __init__(self, repository: ReasoningPolicyRepository, object_store: ObjectStore | None) -> None:
        self.repository = repository
        self.object_store = object_store

    def get(self, identity: IdentityContext) -> ReasoningPolicy:
        return self.repository.get_policy(identity)

    def update(self, identity: IdentityContext, policy: ReasoningPolicy) -> ReasoningPolicy:
        require_reasoning_admin(identity)
        if policy.enabled and not bool(getattr(self.object_store, "encryption_enabled", False)):
            raise DomainError("OBJECT_ENCRYPTION_REQUIRED", "启用思考链保存前必须配置加密对象存储")
        return self.repository.update_policy(identity, policy)
