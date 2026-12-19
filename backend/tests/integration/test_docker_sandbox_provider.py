"""仅在显式 Docker smoke 环境中验证容器和 Conversation Workspace 同步。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import ClassVar

import pytest

from agent_platform.adapters.model_secrets import EnvironmentModelSecretProvider
from agent_platform.adapters.runtime.harness import HarnessRuntimeAdapter
from agent_platform.adapters.sandbox.controller_server import (
    _DockerController,
    create_controller_app,
)
from agent_platform.adapters.sandbox.docker import DockerSandboxProvider
from agent_platform.adapters.sandbox.remote_docker import RemoteDockerSandboxProvider
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.sandbox_runtime import SandboxRuntimeExecutor
from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.deployment_runtime import RuntimeOptions
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxProviderKind
from agent_platform.domain.model_routes import ModelRouteSnapshot, SecretRef
from agent_platform.ports.runtime import (
    RuntimeEmployeeContext,
    RuntimeRequest,
    RuntimeWorkspaceAccess,
)
from agent_platform.ports.sandbox_provider import (
    SandboxLaunchSpec,
    SandboxProviderState,
    SandboxWorkspaceMount,
)
from agent_platform.ports.workspaces import SandboxProfile


class _SandboxEgressMockHandler(BaseHTTPRequestHandler):
    requests: ClassVar[list[tuple[str, dict[str, object]]]] = []

    def do_POST(self) -> None:
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        type(self).requests.append((self.headers.get("Authorization", ""), payload))
        if len(type(self).requests) == 1:
            arguments = json.dumps(
                {"path": ("b" * 26) + "/shared-result.md", "content": "created in another authorized conversation"}
            )
            chunks = [
                {
                    "id": "sandbox-mock",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "contract-model",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": "mcp__python-tools__workspace_create",
                                            "arguments": arguments,
                                        },
                                    }
                                ],
                            },
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "sandbox-mock",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "contract-model",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                },
            ]
        else:
            chunks = [
                {
                    "id": "sandbox-mock",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "contract-model",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": "sandbox-platform-runtime-ok"},
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "sandbox-mock",
                    "object": "chat.completion.chunk",
                    "created": 1,
                    "model": "contract-model",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                },
            ]
        body = ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


def test_docker_sandbox_runs_deepseek_harness_in_the_container(tmp_path: Path) -> None:
    if os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_TEST") != "1":
        pytest.skip("set AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 for local Docker provider integration")
    image = os.environ.get("AGENT_PLATFORM_SANDBOX_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PLATFORM_SANDBOX_TEST_IMAGE to the sandbox runtime image digest")
    provider = DockerSandboxProvider(attested=True)
    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.DOCKER,
        runtime_class="runc",
        network_policy="default-deny",
        memory_limit_mb=512,
    )
    spec = SandboxLaunchSpec(
        platform_id="plt-local",
        tenant_id="tenant-a",
        sandbox_instance_id="d" * 26,
        run_id="e" * 26,
        policy=policy,
        profile=SandboxProfile("docker-harness-runtime", cpu_limit=1, memory_mb=512),
        image_ref=image,
    )
    handle = provider.create(spec)
    try:
        provider.start(handle)
        inspected = subprocess.run(
            ["docker", "inspect", handle.opaque_ref],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        details = json.loads(inspected.stdout)[0]
        assert details["HostConfig"]["ReadonlyRootfs"] is True
        assert details["HostConfig"]["NetworkMode"] == "none"
        assert details["HostConfig"]["CapDrop"] == ["ALL"]
        assert details["HostConfig"]["PidsLimit"] == 128
        assert any(
            mount["Type"] == "volume" and mount["Destination"] == "/workspace"
            for mount in details["Mounts"]
        )
        assert all(
            mount["Type"] == "tmpfs" or mount["Destination"] == "/workspace"
            for mount in details["Mounts"]
        )
        assert not any("docker.sock" in mount["Source"] for mount in details["Mounts"])
        script = r'''import json, os, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from harness_engine.core import EmployeeContext, EngineRequest
from harness_engine.engines.deepseek import DeepSeekHarnessEngine
assert os.geteuid() == 65532
assert not Path("/var/run/docker.sock").exists()
assert not list(Path("/var/lib/agent-platform").iterdir())
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        chunks = [
            {"id":"mock","object":"chat.completion.chunk","created":1,"model":"mock","choices":[{"index":0,"delta":{"role":"assistant","content":"isolated-runtime-ok"},"finish_reason":None}]},
            {"id":"mock","object":"chat.completion.chunk","created":1,"model":"mock","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]},
        ]
        body = ("".join("data: " + json.dumps(item) + "\n\n" for item in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *_args):
        pass
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
root = Path(tempfile.mkdtemp(prefix="sandbox-runtime-", dir="/runtime-home"))
config = Path(tempfile.mkdtemp(prefix="sandbox-config-", dir="/tmp")) / "provider.json"
config.write_text(json.dumps({"provider":"local-mock","model":"mock","base_url":f"http://127.0.0.1:{server.server_port}/v1","api_key":"local-only","api":"openai-completions"}))
request = EngineRequest(prompt="Reply with exactly isolated-runtime-ok", run_id="run-check", employee_context=EmployeeContext(employee_id="check", employee_version=1, system_prompt="Reply exactly as requested."), harness_home_ref="harness-session:" + "a" * 64)
engine = DeepSeekHarnessEngine.for_run_request(request, harness_state_root=root, profile="sdk-minimal", local_config=config, env={"NARB_NATIVE_CACHE_DIR":"/run/native-cache"}, initialize_timeout_seconds=30, request_timeout_seconds=15, shutdown_timeout_seconds=10)
try:
    engine.start()
    result = engine.run(request)
    assert result.status.value == "succeeded"
    assert result.text == "isolated-runtime-ok"
    print(json.dumps({"status":result.status.value,"text":result.text}))
finally:
    engine.close()
    server.shutdown()
'''
        result = subprocess.run(
            ["docker", "exec", "-i", handle.opaque_ref, "python", "-"],
            input=script,
            check=True,
            capture_output=True,
            text=True,
            timeout=90,
        )
        assert json.loads(result.stdout.strip().splitlines()[-1]) == {
            "status": "succeeded",
            "text": "isolated-runtime-ok",
        }
    finally:
        provider.stop(handle)
        provider.destroy(handle)


def test_docker_slots_share_per_user_volume_and_cancel_independently(record_property, tmp_path: Path) -> None:
    if os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_TEST") != "1":
        pytest.skip("set AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 for local Docker provider integration")
    image = os.environ.get("AGENT_PLATFORM_SANDBOX_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PLATFORM_SANDBOX_TEST_IMAGE to the sandbox runtime image digest")

    from time import perf_counter

    provider = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        concurrent_execution_attested=True,
        concurrent_workspace_access_attested=True,
        concurrent_max_slots=2,
        concurrent_total_cpu_millis=2000,
        concurrent_total_memory_mb=1024,
        concurrent_total_pids=256,
    )
    instance_id, run_a, run_b = (generate_database_id() for _ in range(3))
    workspace_id = generate_database_id()
    workspace_root = tmp_path / "authorized-workspace"
    workspace_root.mkdir()
    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.DOCKER,
        reuse_scope="PER_USER",
        runtime_class="runc",
        network_policy="default-deny",
        cpu_limit_millis=1000,
        memory_limit_mb=512,
    )

    def launch_spec(run_id: str) -> SandboxLaunchSpec:
        return SandboxLaunchSpec(
            platform_id="plt-local",
            tenant_id="tenant-a",
            sandbox_instance_id=instance_id,
            run_id=run_id,
            policy=policy,
            profile=SandboxProfile(f"slot-{run_id}", network_policy="default-deny", cpu_limit=1, memory_mb=512),
            image_ref=image,
            workspace_id=workspace_id,
            workspace_allowed_extensions=(".txt",),
            authorized_workspaces=(SandboxWorkspaceMount(
                workspace_root=workspace_root,
                workspace_id=workspace_id,
                allowed_extensions=(".txt",),
                max_file_bytes=1024,
                max_files=10,
                max_total_bytes=4096,
                conversation_title="授权工作区",
                conversation_id="conversation-slot-test",
                workspace_profile_id="profile-slot-test",
                workspace_profile_version=1,
                operations=("read", "create", "edit"),
                fencing_token=1,
                lease_expires_at=4102444800,
            ),),
            slot_cpu_limit_millis=1000,
            slot_memory_limit_mb=512,
            slot_pids_limit=128,
        )

    host = provider.create(launch_spec(run_a))
    slots = []
    cleanup_errors: list[str] = []
    start_time = perf_counter()
    try:
        provider.start(host)
        slots.append(provider.start_execution_slot(host, launch_spec(run_a), fencing_token=1))
        stage_one_seconds = perf_counter() - start_time
        record_property("stage_one_slots", len(slots))
        record_property("stage_one_startup_seconds", stage_one_seconds)
        slots.append(provider.start_execution_slot(host, launch_spec(run_b), fencing_token=1))
        startup_seconds = perf_counter() - start_time
        record_property("stage_two_slots", len(slots))
        record_property("concurrent_slot_count", len(slots))
        record_property("slot_startup_seconds", startup_seconds)

        shared_path = f"/workspace/{workspace_id}/slot-share.txt"
        subprocess.run(
            ["docker", "exec", host.opaque_ref, "mkdir", "-p", f"/workspace/{workspace_id}"],
            check=True, capture_output=True, timeout=20,
        )
        subprocess.run(
            ["docker", "exec", host.opaque_ref, "sh", "-c", f"printf shared > {shared_path}"],
            check=True, capture_output=True, timeout=20,
        )
        for slot in slots:
            shared = subprocess.run(
                ["docker", "exec", slot.opaque_ref, "cat", shared_path],
                check=True, capture_output=True, text=True, timeout=20,
            )
            assert shared.stdout == "shared"
            unauthorized = subprocess.run(
                ["docker", "exec", slot.opaque_ref, "test", "-e", f"/workspace/{generate_database_id()}"],
                check=False, capture_output=True, timeout=20,
            )
            assert unauthorized.returncode != 0

        for slot in slots:
            provider._call("exec", "-d", slot.opaque_ref, "sh", "-c", "sleep 120")
        stop_time = perf_counter()
        provider.stop_execution_slot(slots[0])
        stop_seconds = perf_counter() - stop_time
        record_property("slot_stop_seconds", stop_seconds)
        assert provider.inspect_execution_slot(slots[0]) is SandboxProviderState.STOPPED
        assert provider.inspect_execution_slot(slots[1]) is SandboxProviderState.RUNNING
        assert provider.inspect(host) is SandboxProviderState.RUNNING
        provider.destroy_execution_slot(slots[0])
        slots.pop(0)
        provider.stop_execution_slot(slots[0])
        provider.destroy_execution_slot(slots[0])
        slots.clear()
    finally:
        for slot in slots:
            try:
                provider.stop_execution_slot(slot)
                provider.destroy_execution_slot(slot)
            except RuntimeError as error:
                cleanup_errors.append(type(error).__name__)
        try:
            provider.stop(host)
        except RuntimeError as error:
            cleanup_errors.append(type(error).__name__)
        try:
            provider.destroy(host)
        except RuntimeError as error:
            cleanup_errors.append(type(error).__name__)
        record_property("cleanup_failures", len(cleanup_errors))
        if cleanup_errors:
            pytest.fail("Docker slot cleanup failed: " + ",".join(cleanup_errors))


@pytest.mark.parametrize(
    "provider_mode", ("host-runtime", "run-slot-runtime", "remote-run-slot-runtime"),
)
def test_sandbox_runtime_executor_runs_platform_request_and_discards_run_secret(
    tmp_path: Path, provider_mode: str,
) -> None:
    if os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_TEST") != "1":
        pytest.skip("set AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 for local Docker provider integration")
    image = os.environ.get("AGENT_PLATFORM_SANDBOX_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PLATFORM_SANDBOX_TEST_IMAGE to the sandbox runtime image digest")

    use_slot = provider_mode != "host-runtime"
    use_remote = provider_mode == "remote-run-slot-runtime"
    docker_provider = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        concurrent_execution_attested=use_slot,
        concurrent_workspace_access_attested=use_slot,
        concurrent_max_slots=2 if use_slot else 1,
        concurrent_total_cpu_millis=2000 if use_slot else 0,
        concurrent_total_memory_mb=1024 if use_slot else 0,
        concurrent_total_pids=256 if use_slot else 0,
    )
    provider = docker_provider
    controller = None
    controller_server = None
    controller_thread = None
    controller_listener = None
    controller_token = "t" * 40
    controller_signing_key = b"k" * 40
    if use_remote:
        import uvicorn

        controller = _DockerController()
        controller._token = controller_token
        controller._signing_key = controller_signing_key
        controller._image_ref = image
        controller._provider = docker_provider
        controller_listener = socket.socket()
        controller_listener.bind(("127.0.0.1", 0))
        controller_listener.listen()
        controller_port = controller_listener.getsockname()[1]
        controller_server = uvicorn.Server(
            uvicorn.Config(
                create_controller_app(controller), host="127.0.0.1", port=controller_port,
                log_level="critical", ws_max_size=33_554_437,
            )
        )
        controller_thread = Thread(
            target=controller_server.run, kwargs={"sockets": [controller_listener]}, daemon=True,
        )
        controller_thread.start()
        deadline = time.monotonic() + 5
        while not controller_server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert controller_server.started
        provider = RemoteDockerSandboxProvider(
            f"http://127.0.0.1:{controller_port}", controller_token,
            runtime_image_ref=image,
        )
    _SandboxEgressMockHandler.requests.clear()
    egress_server = ThreadingHTTPServer(("127.0.0.1", 0), _SandboxEgressMockHandler)
    egress_thread = Thread(target=egress_server.serve_forever, daemon=True)
    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.DOCKER,
        runtime_class="runc",
        network_policy="default-deny",
        memory_limit_mb=512,
    )
    spec = SandboxLaunchSpec(
        platform_id="plt-local",
        tenant_id="tenant-a",
        sandbox_instance_id="f" * 26,
        run_id="g" * 26,
        policy=policy,
        profile=SandboxProfile("docker-runtime-executor", cpu_limit=1, memory_mb=512),
        image_ref=image,
        runtime_home_id="a" * 64,
        runtime_home_volume_id="b" * 64,
        workspace_root=(tmp_path / "authorized-conversation").resolve(),
        workspace_id="a" * 26,
        workspace_allowed_extensions=(".md", ".txt"),
        workspace_max_file_bytes=2048,
        workspace_max_files=12,
        workspace_max_total_bytes=4096,
        authorized_workspaces=(
            SandboxWorkspaceMount(
                workspace_root=(tmp_path / "authorized-conversation").resolve(),
                workspace_id="a" * 26,
                allowed_extensions=(".md", ".txt"),
                max_file_bytes=2048,
                max_files=12,
                max_total_bytes=4096,
                conversation_title="当前对话",
                conversation_id="conversation-a",
                workspace_profile_id="profile-a",
                workspace_profile_version=1,
                operations=("read", "create", "edit"),
                fencing_token=1,
                lease_expires_at=4102444800,
            ),
            SandboxWorkspaceMount(
                workspace_root=(tmp_path / "shared-conversation").resolve(),
                workspace_id="b" * 26,
                allowed_extensions=(".md",),
                max_file_bytes=1024,
                max_files=5,
                max_total_bytes=2048,
                conversation_title="共享对话乙",
                conversation_id="conversation-b",
                workspace_profile_id="profile-b",
                workspace_profile_version=2,
                operations=("read", "create"),
                fencing_token=3,
                lease_expires_at=4102444800,
            ),
        ),
        **({
            "slot_cpu_limit_millis": 1000,
            "slot_memory_limit_mb": 512,
            "slot_pids_limit": 128,
        } if use_slot else {}),
    )
    if use_remote:
        # 对齐真实 PER_USER slot：一个 Run 会显式授权用户下的多个 Conversation Workspace。
        extra_mounts = list(spec.authorized_workspaces)
        for index in range(114):
            workspace_id = generate_database_id()
            workspace_root = tmp_path / f"shared-conversation-{index}"
            workspace_root.mkdir()
            extra_mounts.append(
                SandboxWorkspaceMount(
                    workspace_root=workspace_root,
                    workspace_id=workspace_id,
                    allowed_extensions=(".md",),
                    max_file_bytes=1024,
                    max_files=5,
                    max_total_bytes=2048,
                    conversation_title=f"共享对话{index}",
                    conversation_id=f"conversation-extra-{index}",
                    workspace_profile_id=f"profile-extra-{index}",
                    workspace_profile_version=1,
                    operations=("read",),
                    fencing_token=1,
                    lease_expires_at=4102444800,
                )
            )
        spec = replace(spec, authorized_workspaces=tuple(extra_mounts))
    spec.workspace_root.mkdir(parents=True)
    (spec.workspace_root / "input.md").write_text("authorized workspace input", encoding="utf-8")
    shared_workspace = tmp_path / "shared-conversation"
    shared_workspace.mkdir()
    unauthorized_workspace = tmp_path / "other-conversation"
    unauthorized_workspace.mkdir()
    (unauthorized_workspace / "private.md").write_text("must not be mounted", encoding="utf-8")
    request_accesses = tuple(
        RuntimeWorkspaceAccess(
            workspace_id=mount.workspace_id,
            conversation_id=mount.conversation_id,
            conversation_title=mount.conversation_title,
            workspace_profile_id=mount.workspace_profile_id,
            workspace_profile_version=mount.workspace_profile_version,
            operations=mount.operations,
            allowed_extensions=mount.allowed_extensions,
            max_file_bytes=mount.max_file_bytes,
            max_files=mount.max_files,
            max_total_bytes=mount.max_total_bytes,
            fencing_token=mount.fencing_token,
            lease_expires_at=mount.lease_expires_at,
        )
        for mount in spec.authorized_workspaces
    )
    handle = provider.create(spec)
    secret_ref = SecretRef("mock-runtime-key", scope="tenant", provider="environment")
    secret_env_name = EnvironmentModelSecretProvider.environment_name(secret_ref)
    secret_value = "run-only-test-credential"
    model_route = ModelRouteSnapshot(
        tenant_id="tenant-a",
        route_id="route-local-mock",
        route_version=1,
        route_alias="local-mock",
        connection_id="connection-local-mock",
        connection_version=1,
        provider_kind="local-mock",
        model_id="contract-model",
        protocol="openai-completions",
        endpoint=f"http://127.0.0.1:{egress_server.server_port}/v1",
        secret_ref=secret_ref,
    )
    request = RuntimeRequest(
        run_id="g" * 26,
        session_ref=None,
        prompt="Use workspace_create to create a file in the explicitly shared conversation workspace, then finish.",
        skill_instructions=(),
        allowed_tools=(),
        employee_context=RuntimeEmployeeContext(
            employee_id="employee-runtime-test",
            employee_version=1,
            system_prompt="只按要求返回固定文本。",
            model_route_id=model_route.route_id,
        ),
        harness_home_ref="harness-session:" + "d" * 64,
        model_route_snapshot=model_route,
        runtime_options=RuntimeOptions(timeout_seconds=75),
        workspace_ref="a" * 26,
        workspace_fencing_token=4,
        workspace_operations=("read", "create", "edit"),
        workspace_allowed_extensions=(".md", ".txt"),
        workspace_max_file_bytes=2048,
        workspace_max_files=12,
        workspace_max_total_bytes=4096,
        authorized_workspaces=request_accesses,
        metadata={
            "platform_id": "plt-local",
            "tenant_id": "tenant-a",
            "sandbox_runtime_class": "runc",
        },
        sandbox_ref="pending",
        sandbox_provider_kind="DOCKER",
        sandbox_instance_id="f" * 26,
    )
    slot = None
    try:
        provider.start(handle)
        request = replace(request, sandbox_ref=handle.opaque_ref)
        if use_slot:
            slot = provider.start_execution_slot(handle, spec, fencing_token=1)
            request = replace(
                request,
                sandbox_execution_slot_ref=slot.opaque_ref,
                sandbox_execution_slot_fencing_token=slot.fencing_token,
            )
        egress_thread.start()
        synced_files = provider.sync_workspace_in(handle, spec)
        if use_remote:
            assert synced_files >= 1
        else:
            assert synced_files == 1
        host_handle = controller.handle(handle.opaque_ref)[0] if controller is not None else handle
        unauthorized_check = subprocess.run(
            ["docker", "exec", host_handle.opaque_ref, "test", "-e", "/workspace/" + "c" * 26 + "/private.md"],
            check=False,
            capture_output=True,
            timeout=20,
        )
        assert unauthorized_check.returncode != 0
        secrets = EnvironmentModelSecretProvider({secret_env_name: secret_value})
        executor = SandboxRuntimeExecutor(secrets)

        def forbidden_local_factory(*_args):
            raise AssertionError("Worker-local Engine fallback is forbidden")

        runtime_adapter = HarnessRuntimeAdapter(
            forbidden_local_factory,
            engine_name="deepseek_harness",
            sandbox_runtime_executor=executor,
        )
        runtime_adapter.configure_sandbox_provider_registry(SandboxProviderRegistry([provider]))
        try:
            result = runtime_adapter.run(request)
        except DomainError as error:
            pytest.fail(
                f"Sandbox Runtime 返回 {type(error).__name__}; "
                f"模型出站请求数={len(_SandboxEgressMockHandler.requests)}",
                pytrace=True,
            )
        assert result.text == "sandbox-platform-runtime-ok"
        assert result.status.value == "succeeded"
        assert len(_SandboxEgressMockHandler.requests) == 2
        assert all(
            authorization == f"Bearer {secret_value}"
            for authorization, _payload in _SandboxEgressMockHandler.requests
        )
        assert all(
            any(
                tool.get("function", {}).get("name") == "mcp__python-tools__workspace_create"
                for tool in payload.get("tools", [])
            )
            for _authorization, payload in _SandboxEgressMockHandler.requests
        )
        assert all(
            any(
                str(tool.get("function", {}).get("name", "")).endswith("__workspace_list")
                for tool in payload.get("tools", [])
            )
            for _authorization, payload in _SandboxEgressMockHandler.requests
        ), [[tool.get("function", {}).get("name") for tool in payload.get("tools", [])] for _, payload in _SandboxEgressMockHandler.requests]
        assert provider.sync_workspace_out(handle, spec) == 2
        assert (shared_workspace / "shared-result.md").read_text(encoding="utf-8") == "created in another authorized conversation"
        assert secret_value not in json.dumps(
            json.loads(
                subprocess.run(
                    ["docker", "inspect", host_handle.opaque_ref],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                ).stdout
            )[0]["Config"]
        )
        if slot is not None:
            slot_handle = controller.execution_slot(slot.opaque_ref) if controller is not None else slot
            child_config = json.loads(
                subprocess.run(
                    ["docker", "inspect", slot_handle.opaque_ref],
                    check=True, capture_output=True, text=True, timeout=20,
                ).stdout
            )[0]["Config"]
            assert secret_value not in json.dumps(child_config)
        leftover = subprocess.run(
            ["docker", "exec", host_handle.opaque_ref, "python", "-c", f"import os; print(os.getenv({secret_env_name!r}, ''))"],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert leftover.stdout.strip() == ""
        if use_remote:
            # 先释放首个槽位，再用同一 PER_USER 宿主并行跑两个独立 Conversation。
            from concurrent.futures import ThreadPoolExecutor

            provider.stop_execution_slot(slot)
            provider.destroy_execution_slot(slot)
            slot = None
            (shared_workspace / "shared-result.md").unlink(missing_ok=True)
            _SandboxEgressMockHandler.requests.clear()
            concurrent_slots = []
            concurrent_requests = []
            try:
                for index in range(2):
                    run_id = generate_database_id()
                    run_spec = replace(spec, run_id=run_id)
                    run_slot = provider.start_execution_slot(
                        handle, run_spec, fencing_token=index + 2,
                    )
                    concurrent_slots.append(run_slot)
                    concurrent_requests.append(
                        replace(
                            request,
                            run_id=run_id,
                            session_ref=None,
                            harness_home_ref="harness-session:" + run_id.encode().hex().ljust(64, "0"),
                            workspace_ref=("a" if index == 0 else "b") * 26,
                            prompt=f"独立 Conversation {index}：完成并返回结果。",
                            sandbox_execution_slot_ref=run_slot.opaque_ref,
                            sandbox_execution_slot_fencing_token=run_slot.fencing_token,
                        )
                    )
                with ThreadPoolExecutor(max_workers=2) as pool:
                    concurrent_results = list(pool.map(runtime_adapter.run, concurrent_requests))
                assert [item.status.value for item in concurrent_results] == [
                    "succeeded", "succeeded",
                ]
                assert all(item.text == "sandbox-platform-runtime-ok" for item in concurrent_results)
                assert len(_SandboxEgressMockHandler.requests) >= 2
                assert len(concurrent_results) == 2
            finally:
                for run_slot in concurrent_slots:
                    provider.stop_execution_slot(run_slot)
                    provider.destroy_execution_slot(run_slot)
    finally:
        if slot is not None:
            provider.stop_execution_slot(slot)
            provider.destroy_execution_slot(slot)
        provider.stop(handle)
        provider.destroy(handle)
        docker_provider._call(
            "volume", "rm", "--force", docker_provider._runtime_home_volume_name(spec.runtime_home_volume_id),
        )
        if egress_thread.is_alive():
            egress_server.shutdown()
        egress_server.server_close()
        if controller_server is not None:
            controller_server.should_exit = True
            if controller_thread is not None:
                controller_thread.join(timeout=5)
            if controller_listener is not None:
                controller_listener.close()


def test_docker_sandbox_syncs_only_authorized_workspace_and_rejects_symlinks(tmp_path: Path) -> None:
    if os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_TEST") != "1":
        pytest.skip("set AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 for local Docker provider integration")
    image = os.environ.get("AGENT_PLATFORM_SANDBOX_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PLATFORM_SANDBOX_TEST_IMAGE to a locally available digest-pinned image")
    workspace = tmp_path / "host-workspace"
    workspace.mkdir()
    (workspace / "input.md").write_text("authorized input", encoding="utf-8")
    (workspace / "ignored.py").write_text("not allowed to enter the sandbox", encoding="utf-8")
    workspace_id = "a" * 26
    provider = DockerSandboxProvider(attested=True)
    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.DOCKER,
        runtime_class="runc",
        network_policy="default-deny",
    )
    spec = SandboxLaunchSpec(
        platform_id="plt-local",
        tenant_id="tenant-a",
        sandbox_instance_id="b" * 26,
        run_id="c" * 26,
        policy=policy,
        profile=SandboxProfile("docker-sandbox-integration", cpu_limit=1, memory_mb=256),
        image_ref=image,
        workspace_root=workspace.resolve(),
        workspace_id=workspace_id,
        workspace_allowed_extensions=(".md", ".txt"),
        workspace_max_file_bytes=1024,
        workspace_max_files=10,
        workspace_max_total_bytes=4096,
    )
    handle = provider.create(spec)
    try:
        provider.start(handle)
        assert provider.sync_workspace_in(handle, spec) == 1
        subprocess.run(
            [
                "docker", "exec", handle.opaque_ref, "sh", "-c",
                f"printf 'sandbox output' > /workspace/{workspace_id}/output.txt",
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        assert provider.sync_workspace_out(handle, spec) == 2
        assert (workspace / "input.md").read_text(encoding="utf-8") == "authorized input"
        assert (workspace / "output.txt").read_text(encoding="utf-8") == "sandbox output"
        assert (workspace / "ignored.py").read_text(encoding="utf-8") == "not allowed to enter the sandbox"
        hidden = subprocess.run(
            ["docker", "exec", handle.opaque_ref, "test", "-e", f"/workspace/{workspace_id}/ignored.py"],
            check=False,
            capture_output=True,
            timeout=20,
        )
        assert hidden.returncode != 0
        subprocess.run(
            [
                "docker", "exec", handle.opaque_ref, "sh", "-c",
                f"ln -s /etc/passwd /workspace/{workspace_id}/escape.md",
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        with pytest.raises(PermissionError, match="symlink or special file"):
            provider.sync_workspace_out(handle, spec)
    finally:
        provider.stop(handle)
        provider.destroy(handle)
