from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from agent_platform.adapters.model_secrets import EnvironmentModelSecretProvider
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.sandbox_runtime import SandboxRuntimeExecutor
from agent_platform.domain.deployment_runtime import RuntimeOptions
from agent_platform.domain.execution import RuntimeStatus
from agent_platform.domain.model_routes import ModelRouteSnapshot, SecretRef
from agent_platform.ports.runtime import RuntimeRequest
from agent_platform.ports.sandbox_provider import (
    SandboxModelEgressRequest,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
)


class _BlockingRuntimeProvider:
    provider_kind = "DOCKER"

    def __init__(self) -> None:
        self.started = Event()
        self.stopped = Event()
        self.state = SandboxProviderState.RUNNING
        self.cancel_egress_status: int | None = None

    def availability(self, _runtime_class="default"):
        return SandboxProviderAvailability(
            SandboxProviderState.AVAILABLE,
            "test provider",
            SandboxProviderCapabilities(
                provider_kind=self.provider_kind,
                runtime_classes=("default",),
                persistent_workspace_mount=False,
                network_policy=True,
                resource_limits=True,
                supports_reuse=True,
                runtime_execution=True,
            ),
        )

    def inspect(self, _handle):
        return self.state

    def stop(self, _handle, *, timeout_seconds=10):
        del timeout_seconds
        self.state = SandboxProviderState.STOPPED
        self.stopped.set()

    def execute_runtime(self, _handle, _payload, *, timeout_seconds, on_model_egress=None):
        del timeout_seconds
        self.started.set()
        assert self.stopped.wait(3)
        assert on_model_egress is not None
        response = on_model_egress(
            SandboxModelEgressRequest(
                request_id="after-cancel",
                method="POST",
                path="/v1/chat/completions",
                headers={},
                body=b"{}",
            )
        )
        self.cancel_egress_status = response.status_code
        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN")


def test_cancel_stops_sandbox_and_revokes_run_egress_lease():
    provider = _BlockingRuntimeProvider()
    executor = SandboxRuntimeExecutor(
        EnvironmentModelSecretProvider({"AGENT_PLATFORM_MODEL_SECRET_TENANT_RUN_KEY": "lease-secret"})
    )
    executor.configure_provider_registry(SandboxProviderRegistry([provider]))
    secret_ref = SecretRef("run-key", scope="tenant", provider="environment")
    request = RuntimeRequest(
        run_id="run-cancel",
        session_ref="harness-pending:cancel-1",
        prompt="test",
        skill_instructions=(),
        allowed_tools=(),
        model_route_snapshot=ModelRouteSnapshot(
            tenant_id="tenant-a",
            route_id="route-a",
            route_version=1,
            route_alias="test",
            connection_id="connection-a",
            connection_version=1,
            provider_kind="openai-compatible",
            model_id="test-model",
            protocol="openai-completions",
            endpoint="https://model.example/v1",
            secret_ref=secret_ref,
        ),
        runtime_options=RuntimeOptions(timeout_seconds=30),
        metadata={"sandbox_runtime_class": "default"},
        sandbox_ref="provider-container-ref",
        sandbox_provider_kind="DOCKER",
        sandbox_instance_id="a" * 26,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        result_future = pool.submit(executor.run, request)
        assert provider.started.wait(2)
        assert executor.cancel(request.session_ref)
        result = result_future.result(timeout=3)

    assert result.status is RuntimeStatus.CANCELLED
    assert provider.state is SandboxProviderState.STOPPED
    assert provider.cancel_egress_status == 401
