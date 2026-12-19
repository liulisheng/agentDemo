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
    SandboxExecutionSlot,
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


class _BlockingSlotProvider(_BlockingRuntimeProvider):
    """测试 Provider 仅终止逐 Run 槽位，宿主及并列槽位状态保持运行。"""

    def __init__(self) -> None:
        super().__init__()
        self.slot_state = SandboxProviderState.RUNNING
        self.execution_slot: SandboxExecutionSlot | None = None

    def availability(self, _runtime_class="default"):
        return SandboxProviderAvailability(
            SandboxProviderState.AVAILABLE,
            "test isolated slot provider",
            SandboxProviderCapabilities(
                provider_kind=self.provider_kind,
                runtime_classes=("default",),
                persistent_workspace_mount=True,
                network_policy=True,
                resource_limits=True,
                supports_reuse=True,
                runtime_execution=True,
                concurrent_isolated_execution=True,
                persistent_runtime_session_home=True,
                max_concurrent_slots=2,
                concurrent_workspace_access=True,
                per_run_model_egress=True,
                concurrent_total_cpu_millis=2000,
                concurrent_total_memory_mb=1024,
                concurrent_total_pids=256,
            ),
        )

    def execute_slot(self, slot, _payload, *, timeout_seconds, on_model_egress=None):
        del timeout_seconds
        self.execution_slot = slot
        self.started.set()
        assert self.stopped.wait(3)
        assert on_model_egress is not None
        response = on_model_egress(
            SandboxModelEgressRequest(
                request_id="after-slot-cancel", method="POST",
                path="/v1/chat/completions", headers={}, body=b"{}",
            )
        )
        self.cancel_egress_status = response.status_code
        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN")

    def inspect_execution_slot(self, _slot):
        return self.slot_state

    def stop_execution_slot(self, _slot, *, timeout_seconds=10):
        del timeout_seconds
        self.slot_state = SandboxProviderState.STOPPED
        self.stopped.set()


def test_cancel_stops_only_run_slot_and_revokes_its_egress_lease():
    provider = _BlockingSlotProvider()
    executor = SandboxRuntimeExecutor(
        EnvironmentModelSecretProvider({"AGENT_PLATFORM_MODEL_SECRET_TENANT_RUN_KEY": "lease-secret"})
    )
    executor.configure_provider_registry(SandboxProviderRegistry([provider]))
    secret_ref = SecretRef("run-key", scope="tenant", provider="environment")
    request = RuntimeRequest(
        run_id="run-slot-cancel",
        session_ref="harness-pending:slot-cancel-1",
        prompt="test",
        skill_instructions=(),
        allowed_tools=(),
        model_route_snapshot=ModelRouteSnapshot(
            tenant_id="tenant-a", route_id="route-a", route_version=1, route_alias="test",
            connection_id="connection-a", connection_version=1, provider_kind="openai-compatible",
            model_id="test-model", protocol="openai-completions",
            endpoint="https://model.example/v1", secret_ref=secret_ref,
        ),
        runtime_options=RuntimeOptions(timeout_seconds=30),
        metadata={"sandbox_runtime_class": "default"},
        sandbox_ref="provider-container-ref", sandbox_provider_kind="DOCKER",
        sandbox_instance_id="a" * 26,
        sandbox_execution_slot_ref="provider-slot-ref",
        sandbox_execution_slot_fencing_token=7,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        result_future = pool.submit(executor.run, request)
        assert provider.started.wait(2)
        assert executor.cancel(request.session_ref)
        result = result_future.result(timeout=3)

    assert result.status is RuntimeStatus.CANCELLED
    assert provider.execution_slot is not None
    assert provider.execution_slot.run_id == request.run_id
    assert provider.execution_slot.fencing_token == 7
    assert provider.slot_state is SandboxProviderState.STOPPED
    assert provider.state is SandboxProviderState.RUNNING
    assert provider.cancel_egress_status == 401
