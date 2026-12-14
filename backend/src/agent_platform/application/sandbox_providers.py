"""服务端 SandboxProvider 能力目录和隔离策略路由。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from agent_platform.domain.common import DomainError
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxProviderKind
from agent_platform.ports.sandbox_provider import (
    SandboxProvider,
    SandboxProviderAvailability,
    SandboxProviderState,
)


@dataclass(frozen=True, slots=True)
class SandboxProviderOption:
    """管理 UI 可见的 Provider/runtime availability 摘要。"""

    provider_kind: str
    runtime_class: str
    availability: SandboxProviderAvailability


class SandboxProviderRegistry:
    """不允许 Run 自行注册 Provider；只路由管理员预先装配的后端。"""

    def __init__(self, providers: Iterable[SandboxProvider] = ()) -> None:
        self._providers: dict[str, SandboxProvider] = {}
        for provider in providers:
            self.register(provider)

    def register(self, provider: SandboxProvider) -> None:
        provider_kind = provider.provider_kind.upper().strip()
        if not provider_kind:
            raise ValueError("SandboxProvider must expose provider_kind")
        if provider_kind in self._providers:
            raise ValueError(f"SandboxProvider {provider_kind!r} already registered")
        self._providers[provider_kind] = provider

    def get(self, provider_kind: str) -> SandboxProvider | None:
        return self._providers.get(provider_kind.upper().strip())

    def options(self) -> tuple[SandboxProviderOption, ...]:
        values: list[SandboxProviderOption] = []
        for provider_kind in sorted(self._providers):
            provider = self._providers[provider_kind]
            for runtime_class in provider.availability().capabilities.runtime_classes:
                availability = provider.availability(runtime_class)
                if (
                    availability.state is SandboxProviderState.AVAILABLE
                    and not availability.capabilities.runtime_execution
                ):
                    availability = SandboxProviderAvailability(
                        SandboxProviderState.UNAVAILABLE,
                        "Provider 生命周期已接入，但真实 Run Runtime 尚未迁入该沙箱",
                        availability.capabilities,
                    )
                values.append(
                    SandboxProviderOption(
                        provider_kind,
                        runtime_class,
                        availability,
                    )
                )
        return tuple(values)

    def resolve(
        self, policy: ExecutionIsolationPolicy
    ) -> tuple[SandboxProvider, str] | None:
        """AUTO 仅选择已报 available 且声明目标 RuntimeClass 的 Provider。"""
        candidates = (
            sorted(self._providers)
            if policy.provider_kind is SandboxProviderKind.AUTO
            else (policy.provider_kind.value,)
        )
        for provider_kind in candidates:
            provider = self._providers.get(provider_kind)
            if provider is None:
                continue
            availability = provider.availability(policy.runtime_class)
            if (
                availability.state is SandboxProviderState.AVAILABLE
                and policy.runtime_class in availability.capabilities.runtime_classes
                and policy.network_policy
                in availability.capabilities.supported_network_policies
                and availability.capabilities.runtime_execution
            ):
                return provider, provider_kind
        return None

    def require_available(
        self, policy: ExecutionIsolationPolicy
    ) -> tuple[SandboxProvider, str]:
        resolved = self.resolve(policy)
        if resolved is None:
            raise DomainError(
                "SANDBOX_PROVIDER_UNAVAILABLE",
                "当前执行策略没有已验收且可用的 Sandbox Provider",
                {
                    "provider_kind": policy.provider_kind.value,
                    "runtime_class": policy.runtime_class,
                },
            )
        return resolved
