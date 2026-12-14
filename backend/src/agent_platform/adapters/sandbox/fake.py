"""只用于 Fake 应用和测试的内存沙箱 Provider，不提供安全边界。"""

from __future__ import annotations

from secrets import token_hex

from agent_platform.domain.execution_isolation import SandboxProviderKind
from agent_platform.ports.sandbox_provider import (
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
)


class FakeSandboxProvider:
    """模拟生命周期状态，永不执行用户命令或访问真实容器引擎。"""

    provider_kind = SandboxProviderKind.FAKE.value
    _CAPABILITIES = SandboxProviderCapabilities(
        provider_kind=SandboxProviderKind.FAKE.value,
        runtime_classes=("default",),
        persistent_workspace_mount=False,
        network_policy=False,
        resource_limits=False,
        supports_reuse=True,
        runtime_execution=True,
        supported_network_policies=("default-deny",),
    )

    def __init__(self) -> None:
        self._states: dict[str, SandboxProviderState] = {}

    def availability(self, runtime_class: str = "default") -> SandboxProviderAvailability:
        if runtime_class != "default":
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Fake Provider 仅支持测试运行时",
                self._CAPABILITIES,
            )
        return SandboxProviderAvailability(
            SandboxProviderState.AVAILABLE,
            "仅 Fake 演示和测试可用；不提供真实隔离",
            self._CAPABILITIES,
        )

    def create(self, spec: SandboxLaunchSpec) -> SandboxHandle:
        if self.availability(spec.policy.runtime_class).state is not SandboxProviderState.AVAILABLE:
            raise RuntimeError("SANDBOX_PROVIDER_UNAVAILABLE")
        opaque = "fake-" + token_hex(16)
        self._states[opaque] = SandboxProviderState.PROVISIONING
        return SandboxHandle(self.provider_kind, opaque, spec.sandbox_instance_id)

    def start(self, handle: SandboxHandle) -> None:
        self._validate(handle)
        self._states[handle.opaque_ref] = SandboxProviderState.RUNNING

    def inspect(self, handle: SandboxHandle) -> SandboxProviderState:
        self._validate(handle)
        return self._states.get(handle.opaque_ref, SandboxProviderState.UNKNOWN)

    def stop(self, handle: SandboxHandle, *, timeout_seconds: int = 10) -> None:
        del timeout_seconds
        self._validate(handle)
        if handle.opaque_ref in self._states:
            self._states[handle.opaque_ref] = SandboxProviderState.STOPPED

    def destroy(self, handle: SandboxHandle) -> None:
        self._validate(handle)
        self._states.pop(handle.opaque_ref, None)

    def _validate(self, handle: SandboxHandle) -> None:
        if handle.provider_kind != self.provider_kind:
            raise ValueError("sandbox handle does not belong to Fake Provider")
