"""仅在显式 Docker smoke 环境中验证容器和 Conversation Workspace 同步。"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import ClassVar

import pytest

from agent_platform.adapters.model_secrets import EnvironmentModelSecretProvider
from agent_platform.adapters.runtime.harness import HarnessRuntimeAdapter
from agent_platform.adapters.sandbox.docker import DockerSandboxProvider
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.sandbox_runtime import SandboxRuntimeExecutor
from agent_platform.domain.deployment_runtime import RuntimeOptions
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxProviderKind
from agent_platform.domain.model_routes import ModelRouteSnapshot, SecretRef
from agent_platform.ports.runtime import (
    RuntimeEmployeeContext,
    RuntimeRequest,
    RuntimeWorkspaceAccess,
)
from agent_platform.ports.sandbox_provider import SandboxLaunchSpec, SandboxWorkspaceMount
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
        assert all(mount["Type"] == "tmpfs" for mount in details["Mounts"])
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


def test_sandbox_runtime_executor_runs_platform_request_and_discards_run_secret(tmp_path: Path) -> None:
    if os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_TEST") != "1":
        pytest.skip("set AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 for local Docker provider integration")
    image = os.environ.get("AGENT_PLATFORM_SANDBOX_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PLATFORM_SANDBOX_TEST_IMAGE to the sandbox runtime image digest")

    provider = DockerSandboxProvider(attested=True, runtime_execution_attested=True)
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
    )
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
    request = replace(request, sandbox_ref=handle.opaque_ref)
    try:
        provider.start(handle)
        egress_thread.start()
        assert provider.sync_workspace_in(handle, spec) == 1
        unauthorized_check = subprocess.run(
            ["docker", "exec", handle.opaque_ref, "test", "-e", "/workspace/" + "c" * 26 + "/private.md"],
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
        result = runtime_adapter.run(request)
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
                    ["docker", "inspect", handle.opaque_ref],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                ).stdout
            )[0]["Config"]
        )
        leftover = subprocess.run(
            ["docker", "exec", handle.opaque_ref, "python", "-c", f"import os; print(os.getenv({secret_env_name!r}, ''))"],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert leftover.stdout.strip() == ""
    finally:
        provider.stop(handle)
        provider.destroy(handle)
        if egress_thread.is_alive():
            egress_server.shutdown()
        egress_server.server_close()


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
