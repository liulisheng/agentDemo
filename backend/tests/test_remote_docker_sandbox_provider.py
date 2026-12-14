from __future__ import annotations

import io
import json
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_platform.adapters.sandbox.controller_protocol import (
    ControllerHandleClaims,
    decode_workspace_bundle,
    encode_controller_handle,
    validate_workspace_archive,
)
from agent_platform.adapters.sandbox.remote_docker import RemoteDockerSandboxProvider
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxProviderKind
from agent_platform.ports.sandbox_provider import (
    SandboxLaunchSpec,
    SandboxProviderState,
    SandboxWorkspaceMount,
)
from agent_platform.ports.workspaces import SandboxProfile


def test_remote_docker_provider_uses_only_authenticated_fixed_controller_routes():
    token = "t" * 40
    signing_key = b"k" * 40
    opaque_ref = encode_controller_handle(
        ControllerHandleClaims("a" * 64, "b" * 26, "c" * 24, "d" * 24),
        signing_key,
    )
    calls: list[tuple[str, str, dict[str, str], dict[str, object] | None]] = []

    class Handler(BaseHTTPRequestHandler):
        status = "available"

        def _respond(self, status: int, value: dict[str, object] | None = None) -> None:
            payload = json.dumps(value or {}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            body = None
            calls.append(("GET", self.path, dict(self.headers), body))
            if self.headers.get("Authorization") != "Bearer " + token:
                self._respond(401, {"detail": {"code": "SANDBOX_CONTROLLER_AUTH_FAILED"}})
                return
            if self.path.startswith("/v1/provider/options"):
                self._respond(200, {
                    "provider_kind": "DOCKER",
                    "runtime_class": "runc",
                    "status": self.status,
                    "reason": "test status",
                    "capabilities": {
                        "provider_kind": "DOCKER",
                        "runtime_classes": ["runc"],
                        "persistent_workspace_mount": True,
                        "network_policy": True,
                        "resource_limits": True,
                        "supports_reuse": True,
                        "runtime_execution": self.status == "available",
                        "supported_network_policies": ["default-deny"],
                    },
                })
                return
            if self.path == f"/v1/sandboxes/{opaque_ref}":
                self._respond(200, {"status": "RUNNING"})
                return
            self._respond(404, {"detail": {"code": "SANDBOX_NOT_FOUND"}})

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.loads(raw) if raw else None
            calls.append(("POST", self.path, dict(self.headers), body))
            if self.headers.get("Authorization") != "Bearer " + token:
                self._respond(401, {"detail": {"code": "SANDBOX_CONTROLLER_AUTH_FAILED"}})
                return
            if self.path == "/v1/sandboxes":
                self._respond(200, {"opaque_ref": opaque_ref, "sandbox_instance_id": "b" * 26})
                return
            self._respond(200, {"status": "ok"})

        def do_DELETE(self) -> None:
            calls.append(("DELETE", self.path, dict(self.headers), None))
            if self.headers.get("Authorization") != "Bearer " + token:
                self._respond(401, {"detail": {"code": "SANDBOX_CONTROLLER_AUTH_FAILED"}})
                return
            self._respond(200, {"status": "DESTROYED"})

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        provider = RemoteDockerSandboxProvider(
            f"http://127.0.0.1:{server.server_port}",
            token,
            runtime_image_ref="registry.local/runtime@sha256:" + "f" * 64,
        )
        assert provider.availability("runc").state is SandboxProviderState.AVAILABLE
        spec = SandboxLaunchSpec(
            platform_id="platform-a",
            tenant_id="tenant-a",
            sandbox_instance_id="b" * 26,
            run_id="e" * 26,
            policy=ExecutionIsolationPolicy(
                provider_kind=SandboxProviderKind.DOCKER,
                runtime_class="runc",
            ),
            profile=SandboxProfile("controller-test", cpu_limit=1, memory_mb=256),
            image_ref="registry.local/runtime@sha256:" + "f" * 64,
        )
        handle = provider.create(spec)
        assert handle.opaque_ref == opaque_ref
        assert provider.inspect(handle) is SandboxProviderState.RUNNING
        provider.start(handle)
        provider.stop(handle)
        provider.destroy(handle)

        create_call = next(call for call in calls if call[1] == "/v1/sandboxes")
        assert create_call[2]["Authorization"] == "Bearer " + token
        assert create_call[3] is not None
        assert "command" not in create_call[3]
        assert "workspace_root" not in create_call[3]
        assert any(path.endswith("/start") for _method, path, _headers, _body in calls)
        assert any(path.endswith("/stop?timeout_seconds=10") for _method, path, _headers, _body in calls)
        assert any(method == "DELETE" for method, _path, _headers, _body in calls)

        Handler.status = "unavailable"
        assert provider.availability("runc").state is SandboxProviderState.UNAVAILABLE
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_remote_workspace_transfer_preserves_authorized_conversation_directories(tmp_path: Path):
    token = "w" * 40
    signing_key = b"z" * 40
    opaque_ref = encode_controller_handle(
        ControllerHandleClaims("a" * 64, "b" * 26, "c" * 24, "d" * 24),
        signing_key,
    )
    transfers: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: bytes, content_type: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self.headers.get("Authorization") != "Bearer " + token:
                self._send(401, b"{}")
                return
            value = {
                "provider_kind": "DOCKER",
                "status": "available",
                "reason": "test status",
                "capabilities": {
                    "runtime_classes": ["runc"],
                    "persistent_workspace_mount": True,
                    "network_policy": True,
                    "resource_limits": True,
                    "supports_reuse": True,
                    "runtime_execution": True,
                    "supported_network_policies": ["default-deny"],
                },
            }
            self._send(200, json.dumps(value).encode())

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.headers.get("Authorization") != "Bearer " + token:
                self._send(401, b"{}")
                return
            if self.path == "/v1/sandboxes":
                self._send(200, json.dumps({
                    "opaque_ref": opaque_ref,
                    "sandbox_instance_id": "b" * 26,
                }).encode())
                return
            if self.path.endswith("/workspace/in"):
                scopes, archive = decode_workspace_bundle(raw)
                file_count = validate_workspace_archive(archive, scopes)
                transfers.extend(("in", scope.workspace_id) for scope in scopes)
                self._send(200, json.dumps({"file_count": file_count}).encode())
                return
            if self.path.endswith("/workspace/out"):
                workspace_id = json.loads(raw)["workspace_id"]
                transfers.append(("out", workspace_id))
                output = io.BytesIO()
                with tarfile.open(fileobj=output, mode="w") as archive:
                    data = ("result-" + workspace_id).encode()
                    entry = tarfile.TarInfo("answer.txt")
                    entry.size = len(data)
                    archive.addfile(entry, io.BytesIO(data))
                self._send(200, output.getvalue(), "application/x-tar")
                return
            self._send(404, b"{}")

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    first = tmp_path / "conversation-a"
    second = tmp_path / "conversation-b"
    first.mkdir()
    second.mkdir()
    (first / "input.txt").write_text("only conversation a", encoding="utf-8")
    (second / "input.txt").write_text("only conversation b", encoding="utf-8")
    mounts = (
        SandboxWorkspaceMount(first, "c" * 26, (".txt",), 1024, 10, 4096),
        SandboxWorkspaceMount(second, "d" * 26, (".txt",), 1024, 10, 4096),
    )
    try:
        provider = RemoteDockerSandboxProvider(
            f"http://127.0.0.1:{server.server_port}",
            token,
            runtime_image_ref="registry.local/runtime@sha256:" + "f" * 64,
        )
        spec = SandboxLaunchSpec(
            platform_id="platform-a",
            tenant_id="tenant-a",
            sandbox_instance_id="b" * 26,
            run_id="e" * 26,
            policy=ExecutionIsolationPolicy(
                provider_kind=SandboxProviderKind.DOCKER,
                runtime_class="runc",
            ),
            profile=SandboxProfile("controller-test", cpu_limit=1, memory_mb=256),
            image_ref="registry.local/runtime@sha256:" + "f" * 64,
            authorized_workspaces=mounts,
        )
        handle = provider.create(spec)

        assert provider.sync_workspace_in(handle, spec) == 2
        assert provider.sync_workspace_out(handle, spec) == 2
        assert (first / "answer.txt").read_text(encoding="utf-8") == "result-" + "c" * 26
        assert (second / "answer.txt").read_text(encoding="utf-8") == "result-" + "d" * 26
        assert transfers == [
            ("in", "c" * 26),
            ("in", "d" * 26),
            ("out", "c" * 26),
            ("out", "d" * 26),
        ]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
