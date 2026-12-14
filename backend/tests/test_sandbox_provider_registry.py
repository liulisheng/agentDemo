import pytest

from agent_platform.adapters.sandbox.fake import FakeSandboxProvider
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.domain.common import DomainError
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationPolicy,
    SandboxProviderKind,
)
from agent_platform.ports.sandbox_provider import SandboxProviderState


def test_registry_resolves_only_an_available_provider_and_reports_capabilities():
    registry = SandboxProviderRegistry([FakeSandboxProvider()])
    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.AUTO,
        runtime_class="default",
    )

    provider, kind = registry.require_available(policy)

    assert kind == "FAKE"
    assert provider.provider_kind == "FAKE"
    options = registry.options()
    assert len(options) == 1
    assert options[0].availability.state is SandboxProviderState.AVAILABLE
    assert options[0].availability.capabilities.runtime_execution is True


def test_registry_fails_closed_when_provider_or_runtime_is_unavailable():
    registry = SandboxProviderRegistry()
    with pytest.raises(DomainError) as error:
        registry.require_available(ExecutionIsolationPolicy())
    assert error.value.code == "SANDBOX_PROVIDER_UNAVAILABLE"

    registry.register(FakeSandboxProvider())
    with pytest.raises(DomainError) as error:
        registry.require_available(ExecutionIsolationPolicy(runtime_class="runsc"))
    assert error.value.code == "SANDBOX_PROVIDER_UNAVAILABLE"
