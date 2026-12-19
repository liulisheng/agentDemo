from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

import pytest

from agent_platform.adapters.model_secrets import EnvironmentModelSecretProvider
from agent_platform.adapters.runtime.harness import HarnessRuntimeAdapter
from agent_platform.adapters.sandbox.runtime_protocol import (
    decode_runtime_envelope,
    encode_runtime_result,
)
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.sandbox_runtime import SandboxRuntimeExecutor
from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.deployment_runtime import RuntimeOptions
from agent_platform.domain.execution import RuntimeStatus, UsageRecord
from agent_platform.domain.model_routes import ModelRouteSnapshot, SecretRef
from agent_platform.ports.runtime import (
    RuntimeCapabilities,
    RuntimeEvent,
    RuntimeRequest,
    RuntimeResult,
    RuntimeWorkspaceAccess,
)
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


class _UnknownRuntimeProvider(_BlockingRuntimeProvider):
    def execute_runtime(self, _handle, _payload, *, timeout_seconds, on_model_egress=None):
        del timeout_seconds, on_model_egress
        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN")


def test_unknown_runtime_logs_safe_model_egress_boundary_diagnostics(caplog):
    provider = _UnknownRuntimeProvider()
    executor = SandboxRuntimeExecutor(
        EnvironmentModelSecretProvider({"AGENT_PLATFORM_MODEL_SECRET_TENANT_RUN_KEY": "lease-secret"})
    )
    executor.configure_provider_registry(SandboxProviderRegistry([provider]))
    request = RuntimeRequest(
        run_id="run-unknown",
        session_ref="harness-pending:unknown-1",
        prompt="test",
        skill_instructions=(),
        allowed_tools=(),
        model_route_snapshot=ModelRouteSnapshot(
            tenant_id="tenant-a", route_id="route-a", route_version=1, route_alias="test",
            connection_id="connection-a", connection_version=1, provider_kind="openai-compatible",
            model_id="test-model", protocol="openai-completions",
            endpoint="https://model.example/v1",
            secret_ref=SecretRef("run-key", scope="tenant", provider="environment"),
        ),
        runtime_options=RuntimeOptions(timeout_seconds=30),
        metadata={"sandbox_runtime_class": "default"},
        sandbox_ref="provider-container-ref", sandbox_provider_kind="DOCKER",
        sandbox_instance_id="a" * 26,
    )

    with (
        caplog.at_level(logging.WARNING, logger="agent_platform.application.sandbox_runtime"),
        pytest.raises(DomainError) as error,
    ):
        executor.run(request)

    assert error.value.code == "SANDBOX_RUNTIME_EXECUTION_UNKNOWN"
    assert "boundary=provider_transport_unknown" in caplog.text
    assert "model_egress_requests=0" in caplog.text
    assert "last_http_status=None" in caplog.text
    assert "lease-secret" not in caplog.text


def test_100_conversations_with_20_reused_sessions_finish_under_five_slots():
    class LoadProvider:
        provider_kind = "DOCKER"

        def __init__(self):
            self.active = 0
            self.maximum_active = 0
            self.session_runs: dict[str, list[str]] = {}
            self.lock = Lock()

        def availability(self, _runtime_class="default"):
            return SandboxProviderAvailability(
                SandboxProviderState.AVAILABLE,
                "deterministic load provider",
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
                    max_concurrent_slots=5,
                    concurrent_workspace_access=True,
                    per_run_model_egress=True,
                    concurrent_total_cpu_millis=5000,
                    concurrent_total_memory_mb=2560,
                    concurrent_total_pids=640,
                ),
            )

        def inspect(self, _handle):
            return SandboxProviderState.RUNNING

        def execute_slot(self, slot, payload, *, timeout_seconds, on_model_egress=None):
            del timeout_seconds, on_model_egress
            request = decode_runtime_envelope(payload).request
            assert request.run_id == slot.run_id
            assert len(request.authorized_workspaces) == 100
            assert request.workspace_ref in {item.workspace_id for item in request.authorized_workspaces}
            with self.lock:
                self.active += 1
                self.maximum_active = max(self.maximum_active, self.active)
                self.session_runs.setdefault(request.session_ref or "", []).append(request.run_id)
            try:
                time.sleep(0.02)
                return encode_runtime_result(
                    RuntimeResult(
                        text="验收完成",
                        status=RuntimeStatus.SUCCEEDED,
                        runtime_session_ref=request.session_ref or "",
                        runtime_result_ref=f"result-{request.run_id}",
                        usage=UsageRecord(2, 2, 4),
                        events=(RuntimeEvent("run_finished", "RESULT", {"status": "succeeded"}),),
                        capabilities=RuntimeCapabilities(cancellation=True),
                    )
                )
            finally:
                with self.lock:
                    self.active -= 1

    provider = LoadProvider()
    executor = SandboxRuntimeExecutor(
        EnvironmentModelSecretProvider({"AGENT_PLATFORM_MODEL_SECRET_TENANT_LOAD_KEY": "load-secret"})
    )
    executor.configure_provider_registry(SandboxProviderRegistry([provider]))
    route = ModelRouteSnapshot(
        tenant_id="tenant-a",
        route_id="route-load-test",
        route_version=1,
        route_alias="deterministic-load",
        connection_id="connection-load-test",
        connection_version=1,
        provider_kind="local-mock",
        model_id="load-model",
        protocol="openai-chat-completions",
        endpoint="http://mock.invalid/v1",
        secret_ref=SecretRef("load-key", scope="tenant", provider="environment"),
    )
    workspaces = tuple(
        RuntimeWorkspaceAccess(
            workspace_id=generate_database_id(),
            conversation_id=f"conversation-{index}",
            conversation_title=f"对话 {index}",
            workspace_profile_id="load-workspace-profile",
            workspace_profile_version=1,
            operations=("read", "create", "edit"),
            allowed_extensions=(".txt", ".md"),
            max_file_bytes=1024,
            max_files=20,
            max_total_bytes=4096,
            fencing_token=1,
            lease_expires_at=4102444800,
        )
        for index in range(100)
    )
    sessions: list[tuple[str, str]] = []

    def make_request(conversation_index: int, *, reuse_session: bool = False) -> RuntimeRequest:
        run_id = generate_database_id()
        if reuse_session:
            session_ref, session_home = sessions[conversation_index]
        else:
            session_home = run_id.encode().hex().ljust(64, "0")
            session_ref = f"harness-pending:{session_home}"
            sessions.append((session_ref, session_home))
        return RuntimeRequest(
            run_id=run_id,
            session_ref=session_ref,
            prompt=f"对话 {conversation_index}：完成本地验收。",
            skill_instructions=(),
            allowed_tools=(),
            model_route_snapshot=route,
            runtime_options=RuntimeOptions(timeout_seconds=30),
            workspace_ref=workspaces[conversation_index].workspace_id,
            workspace_fencing_token=1,
            workspace_operations=("read", "create", "edit"),
            authorized_workspaces=workspaces,
            harness_home_ref="harness-session:" + session_home,
            metadata={"platform_id": "plt-load", "tenant_id": "tenant-a"},
            sandbox_ref="shared-host-ref",
            sandbox_provider_kind="DOCKER",
            sandbox_instance_id="a" * 26,
            sandbox_execution_slot_ref="slot-ref-" + run_id,
            sandbox_execution_slot_fencing_token=1,
        )

    first_runs = [make_request(index) for index in range(100)]
    reused_runs = [make_request(index, reuse_session=True) for index in range(20)]

    def forbidden_local_factory(*_args):
        raise AssertionError("Worker-local Engine fallback is forbidden")

    adapter = HarnessRuntimeAdapter(
        forbidden_local_factory,
        engine_name="deepseek_harness",
        sandbox_runtime_executor=executor,
    )
    adapter.configure_sandbox_provider_registry(SandboxProviderRegistry([provider]))
    results = []
    for batch in (first_runs, reused_runs):
        with ThreadPoolExecutor(max_workers=5) as pool:
            results.extend(pool.map(adapter.run, batch))

    assert len(results) == 120
    assert all(result.status is RuntimeStatus.SUCCEEDED for result in results)
    assert all(result.text == "验收完成" for result in results)
    assert provider.maximum_active == 5
    assert all(
        len(provider.session_runs[session_ref]) == (2 if index < 20 else 1)
        for index, (session_ref, _home) in enumerate(sessions)
    )
