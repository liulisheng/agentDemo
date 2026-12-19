from __future__ import annotations

import io
import socket
import tarfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

from agent_platform.adapters.sandbox.controller_protocol import (
    ControllerExecutionSlotClaims,
    ControllerHandleClaims,
    ControllerWorkspaceScope,
    decode_controller_handle,
    decode_controller_slot,
    encode_controller_frame,
    encode_controller_handle,
    encode_controller_slot,
    encode_workspace_bundle,
)
from agent_platform.adapters.sandbox.controller_server import (
    _DockerController,
    create_controller_app,
)
from agent_platform.adapters.sandbox.remote_docker import RemoteDockerSandboxProvider
from agent_platform.adapters.sandbox.runtime_protocol import (
    SandboxRuntimeEnvelope,
    encode_model_egress_request,
    encode_runtime_envelope,
)
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxProviderKind
from agent_platform.ports.runtime import RuntimeRequest
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxModelEgressRequest,
    SandboxModelEgressResponse,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
)


class _FakeDockerProvider:
    provider_kind = "DOCKER"

    def __init__(self):
        self._docker = None
        self._capabilities = SandboxProviderCapabilities(
            provider_kind="DOCKER",
            runtime_classes=("runc",),
            persistent_workspace_mount=True,
            network_policy=True,
            resource_limits=True,
            supports_reuse=True,
            runtime_execution=True,
        )
        self.created = []
        self.handles = {}
        self.slots = {}
        self.slot_specs = []
        self.workspace_uploads = []

    def _call(self, *args, **_kwargs):
        return "{}"

    def _archive_call(self, command, *, input_bytes=None, timeout=60):
        self.workspace_uploads.append((command, input_bytes, timeout))
        return b"workspace archive"

    def availability(self, runtime_class="runc"):
        return SandboxProviderAvailability(
            SandboxProviderState.AVAILABLE,
            "test controller available",
            self._capabilities,
        )

    def create(self, spec):
        handle = SandboxHandle("DOCKER", "a" * 64, spec.sandbox_instance_id)
        self.created.append(spec)
        self.handles[handle.opaque_ref] = handle
        return handle

    def start(self, _handle):
        return None

    def inspect(self, _handle):
        return SandboxProviderState.RUNNING

    def stop(self, _handle, *, timeout_seconds=10):
        return None

    def destroy(self, _handle):
        return None

    def start_execution_slot(self, handle, spec, *, fencing_token):
        self.slot_specs.append(spec)
        slot = SandboxExecutionSlot(handle.sandbox_instance_id, spec.run_id, "e" * 64, fencing_token)
        self.slots[slot.opaque_ref] = SandboxProviderState.RUNNING
        return slot

    def inspect_execution_slot(self, slot):
        return self.slots.get(slot.opaque_ref, SandboxProviderState.STOPPED)

    def stop_execution_slot(self, slot, *, timeout_seconds=10):
        self.slots[slot.opaque_ref] = SandboxProviderState.STOPPED

    def destroy_execution_slot(self, slot):
        self.slots[slot.opaque_ref] = SandboxProviderState.STOPPED


def _controller() -> tuple[_DockerController, _FakeDockerProvider]:
    controller = _DockerController()
    controller._token = "t" * 40
    controller._signing_key = b"k" * 40
    controller._image_ref = "sandbox/runtime@sha256:" + "c" * 64
    provider = _FakeDockerProvider()
    controller._provider = provider
    return controller, provider


def _create_payload(image_ref: str | None = None):
    return {
        "platform_id": "platform-a",
        "tenant_id": "tenant-a",
        "sandbox_instance_id": "a" * 26,
        "run_id": "b" * 26,
        "policy": ExecutionIsolationPolicy(
            provider_kind=SandboxProviderKind.DOCKER,
            runtime_class="runc",
        ).to_mapping(),
        "profile": {
            "profile_id": "run-test",
            "network_policy": "default-deny",
            "cpu_limit": 1,
            "memory_mb": 256,
        },
        "image_ref": image_ref or "sandbox/runtime@sha256:" + "c" * 64,
        "workspace_ids": ["d" * 26],
    }


def test_controller_requires_authentication_and_only_reports_fixed_capabilities():
    controller, _provider = _controller()
    client = TestClient(create_controller_app(controller))

    denied = client.get("/v1/provider/options?runtime_class=runc")
    allowed = client.get(
        "/v1/provider/options?runtime_class=runc",
        headers={"Authorization": "Bearer " + "t" * 40},
    )

    assert denied.status_code == 401
    assert allowed.status_code == 200
    assert allowed.json()["capabilities"]["runtime_execution"] is True
    assert client.get("/health").json()["service"] == "sandbox-controller"


def test_controller_extends_per_user_workspace_scope_after_validated_transfer():
    controller, provider = _controller()
    client = TestClient(create_controller_app(controller))
    headers = {"Authorization": "Bearer " + controller._token}
    later_workspace_id = "e" * 26
    host = client.post("/v1/sandboxes", headers=headers, json=_create_payload()).json()
    scope = ControllerWorkspaceScope(later_workspace_id, (".md",), 1024, 10, 4096)
    archive_buffer = io.BytesIO()
    with tarfile.open(fileobj=archive_buffer, mode="w") as archive:
        entry = tarfile.TarInfo(later_workspace_id)
        entry.type = tarfile.DIRTYPE
        archive.addfile(entry)
    bundle = encode_workspace_bundle((scope,), archive_buffer.getvalue())

    transferred = client.post(
        f"/v1/sandboxes/{host['opaque_ref']}/workspace/in",
        headers={**headers, "Content-Type": "application/vnd.agent-platform.workspace-bundle"},
        content=bundle,
    )

    assert transferred.status_code == 200
    assert transferred.json() == {"file_count": 0}
    assert controller.workspace_is_authorized(host["opaque_ref"], later_workspace_id)
    assert provider.workspace_uploads
    unauthorized = client.post(
        f"/v1/sandboxes/{host['opaque_ref']}/workspace/out",
        headers=headers,
        json={"workspace_id": "f" * 26},
    )
    assert unauthorized.status_code == 422
    authorized = client.post(
        f"/v1/sandboxes/{host['opaque_ref']}/workspace/out",
        headers=headers,
        json={"workspace_id": later_workspace_id},
    )
    assert authorized.status_code == 200


def test_controller_slot_routes_keep_child_container_reference_signed_and_fenced():
    controller, provider = _controller()
    provider._capabilities = replace(
        provider._capabilities,
        concurrent_isolated_execution=True,
        persistent_runtime_session_home=True,
        concurrent_workspace_access=True,
        per_run_model_egress=True,
        max_concurrent_slots=2,
        concurrent_total_cpu_millis=2000,
        concurrent_total_memory_mb=1024,
        concurrent_total_pids=256,
    )
    client = TestClient(create_controller_app(controller))
    headers = {"Authorization": "Bearer " + controller._token}
    host = client.post("/v1/sandboxes", headers=headers, json=_create_payload()).json()
    run_id = "f" * 26
    created = client.post(
        f"/v1/sandboxes/{host['opaque_ref']}/slots",
        headers=headers,
        json={
            "run_id": run_id,
            "fencing_token": 9,
            "policy": ExecutionIsolationPolicy(
                provider_kind=SandboxProviderKind.DOCKER, runtime_class="runc",
            ).to_mapping(),
            "profile": {
                "profile_id": "slot-test", "network_policy": "default-deny",
                "cpu_limit": 1, "memory_mb": 512,
            },
            "slot_cpu_limit_millis": 1000,
            "slot_memory_limit_mb": 512,
            "slot_pids_limit": 128,
            "workspace_ids": ["d" * 26],
            "runtime_home_id": "a" * 64,
        },
    )

    assert created.status_code == 200
    assert provider.slot_specs[0].authorized_workspace_ids == ("d" * 26,)
    assert provider.slot_specs[0].runtime_home_id == "a" * 64
    slot_reference = created.json()["opaque_ref"]
    claims = decode_controller_slot(slot_reference, controller._signing_key)
    assert claims.run_id == run_id and claims.fencing_token == 9
    assert claims.container_id == "e" * 64
    assert client.get(f"/v1/execution-slots/{slot_reference}", headers=headers).json() == {"status": "RUNNING"}
    assert client.post(
        f"/v1/execution-slots/{slot_reference}/stop", headers=headers, json={"timeout_seconds": 5},
    ).json() == {"status": "STOPPED"}
    assert client.get(f"/v1/sandboxes/{host['opaque_ref']}", headers=headers).json() == {"status": "RUNNING"}
    assert client.delete(f"/v1/execution-slots/{slot_reference}", headers=headers).json() == {"status": "DESTROYED"}


def test_controller_rejects_arbitrary_fields_and_unpinned_or_unapproved_images():
    controller, provider = _controller()
    client = TestClient(create_controller_app(controller))
    auth = {"Authorization": "Bearer " + "t" * 40}

    extra = client.post("/v1/sandboxes", headers=auth, json={**_create_payload(), "command": ["sh"]})
    wrong_image = client.post(
        "/v1/sandboxes",
        headers=auth,
        json=_create_payload("attacker/image@sha256:" + "e" * 64),
    )

    assert extra.status_code == 422
    assert wrong_image.status_code == 422
    assert provider.created == []


def test_controller_signs_provider_handle_and_rejects_forged_refs():
    controller, provider = _controller()
    client = TestClient(create_controller_app(controller))
    auth = {"Authorization": "Bearer " + "t" * 40}

    created = client.post("/v1/sandboxes", headers=auth, json=_create_payload())

    assert created.status_code == 200
    ref = created.json()["opaque_ref"]
    claims = decode_controller_handle(ref, b"k" * 40)
    assert claims.container_id == "a" * 64
    assert claims.instance_id == "a" * 26
    assert provider.created[0].workspace_id == "d" * 26

    forged = client.get("/v1/sandboxes/" + ("f" * 100), headers=auth)
    assert forged.status_code == 404


def test_controller_fences_workspace_transfers_to_create_allowlist():
    controller, provider = _controller()
    provider._docker = "docker-fake"
    provider._archive_call = lambda *_args, **_kwargs: b"authorized"
    client = TestClient(create_controller_app(controller))
    auth = {"Authorization": "Bearer " + "t" * 40}
    created = client.post("/v1/sandboxes", headers=auth, json=_create_payload())
    ref = created.json()["opaque_ref"]

    allowed = client.post(
        f"/v1/sandboxes/{ref}/workspace/out",
        headers=auth,
        json={"workspace_id": "d" * 26},
    )
    forbidden = client.post(
        f"/v1/sandboxes/{ref}/workspace/out",
        headers=auth,
        json={"workspace_id": "e" * 26},
    )

    assert created.status_code == 200
    assert allowed.status_code == 200
    assert allowed.content == b"authorized"
    assert forbidden.status_code == 422


def test_remote_runtime_frame_relay_returns_model_egress_to_worker(tmp_path: Path):
    controller, provider = _controller()
    egress = SandboxModelEgressRequest(
        "request-1",
        "POST",
        "/chat/completions",
        {"content-type": "application/json"},
        b'{"model":"fixed-model"}',
    )
    egress_frame = encode_controller_frame(
        b"E",
        encode_model_egress_request(egress),
    )
    fake_docker = tmp_path / "docker-fake"
    fake_docker.write_text(
        "#!/usr/bin/env python3\n"
        "import struct,sys\n"
        "stream=sys.stdin.buffer\n"
        "def read(n):\n"
        " v=stream.read(n)\n"
        " if len(v)!=n: raise SystemExit(2)\n"
        " return v\n"
        "head=read(5)\n"
        "read(struct.unpack('!I',head[1:])[0])\n"
        f"sys.stdout.buffer.write({egress_frame!r})\n"
        "sys.stdout.buffer.flush()\n"
        "head=read(5)\n"
        "payload=read(struct.unpack('!I',head[1:])[0])\n"
        "if head[:1]!=b'R' or b'bW9jay11cHN0cmVhbS1yZXN1bHQ=' not in payload: raise SystemExit(3)\n"
        "result=b'controller-relayed-runtime-result'\n"
        "sys.stdout.buffer.write(b'Z'+struct.pack('!I',len(result))+result)\n"
        "sys.stdout.buffer.flush()\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o700)
    provider._docker = str(fake_docker)

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            create_controller_app(controller),
            host="127.0.0.1",
            port=port,
            log_level="critical",
            ws_max_size=33_554_437,
        )
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        remote = RemoteDockerSandboxProvider(
            f"http://127.0.0.1:{port}",
            "t" * 40,
            runtime_image_ref="sandbox/runtime@sha256:" + "f" * 64,
        )
        handle = SandboxHandle(
            "DOCKER",
            encode_controller_handle(
                ControllerHandleClaims("a" * 64, "b" * 26, "c" * 24, "d" * 24),
                b"k" * 40,
            ),
            "b" * 26,
        )
        runtime_request = RuntimeRequest(
            run_id="r" * 26,
            session_ref=None,
            prompt="test prompt",
            skill_instructions=(),
            allowed_tools=(),
            metadata={"platform_id": "platform-a", "tenant_id": "tenant-a"},
        )
        envelope = SandboxRuntimeEnvelope(
            runtime_request,
            timeout_seconds=10,
            model_proxy_enabled=False,
        )
        forwarded = []

        result = remote.execute_runtime(
            handle,
            encode_runtime_envelope(envelope),
            timeout_seconds=10,
            on_model_egress=lambda request: (
                forwarded.append(request)
                or SandboxModelEgressResponse(
                    request.request_id,
                    200,
                    {"content-type": "application/json"},
                    b"mock-upstream-result",
                )
            ),
        )

        assert result == b"controller-relayed-runtime-result"
        assert forwarded == [egress]

        slot_reference = encode_controller_slot(
            ControllerExecutionSlotClaims("e" * 64, "b" * 26, "r" * 26, "c" * 24, "d" * 24, 6),
            b"k" * 40,
        )
        provider.slots["e" * 64] = SandboxProviderState.RUNNING
        controller._slot_workspace_ids[slot_reference] = frozenset()
        controller._slot_home_ids[slot_reference] = "f" * 64
        slot = SandboxExecutionSlot("b" * 26, "r" * 26, slot_reference, 6)
        slot_forwarded = []
        slot_result = remote.execute_slot(
            slot,
            encode_runtime_envelope(envelope),
            timeout_seconds=10,
            on_model_egress=lambda request: (
                slot_forwarded.append(request)
                or SandboxModelEgressResponse(
                    request.request_id, 200, {"content-type": "application/json"}, b"mock-upstream-result",
                )
            ),
        )
        assert slot_result == b"controller-relayed-runtime-result"
        assert slot_forwarded == [egress]
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()


def test_remote_stop_closes_the_controller_owned_runtime_process(tmp_path: Path):
    controller, provider = _controller()
    marker = tmp_path / "runtime-started"
    stopped = tmp_path / "runtime-stopped"
    fake_docker = tmp_path / "docker-fake"
    fake_docker.write_text(
        "#!/usr/bin/env python3\n"
        "import os,signal,struct,sys,time\n"
        "from pathlib import Path\n"
        f"marker=Path({str(marker)!r})\n"
        f"stopped=Path({str(stopped)!r})\n"
        "def stop(*_):\n"
        " stopped.write_text('stopped')\n"
        " raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "stream=sys.stdin.buffer\n"
        "head=stream.read(5)\n"
        "if len(head)!=5: raise SystemExit(2)\n"
        "size=struct.unpack('!I',head[1:])[0]\n"
        "if len(stream.read(size))!=size: raise SystemExit(2)\n"
        "marker.write_text(str(os.getpid()))\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    fake_docker.chmod(0o700)
    provider._docker = str(fake_docker)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            create_controller_app(controller),
            host="127.0.0.1",
            port=port,
            log_level="critical",
            ws_max_size=33_554_437,
        )
    )
    server_thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    server_thread.start()
    worker_result: list[str] = []
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        remote = RemoteDockerSandboxProvider(
            f"http://127.0.0.1:{port}",
            "t" * 40,
            runtime_image_ref="sandbox/runtime@sha256:" + "f" * 64,
        )
        handle = SandboxHandle(
            "DOCKER",
            encode_controller_handle(
                ControllerHandleClaims("a" * 64, "b" * 26, "c" * 24, "d" * 24),
                b"k" * 40,
            ),
            "b" * 26,
        )
        request = RuntimeRequest(
            run_id="r" * 26,
            session_ref=None,
            prompt="cancel this sandbox run",
            skill_instructions=(),
            allowed_tools=(),
            metadata={"platform_id": "platform-a", "tenant_id": "tenant-a"},
        )
        payload = encode_runtime_envelope(SandboxRuntimeEnvelope(request, timeout_seconds=60))

        def execute() -> None:
            try:
                remote.execute_runtime(handle, payload, timeout_seconds=60, on_model_egress=None)
            except Exception as error:  # noqa: BLE001 - cancellation returns a bounded transport failure
                worker_result.append(str(error))

        worker_thread = threading.Thread(target=execute, daemon=True)
        worker_thread.start()
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists(), "Controller did not start the fixed Runtime process"

        remote.stop(handle, timeout_seconds=1)

        worker_thread.join(timeout=5)
        assert not worker_thread.is_alive()
        deadline = time.monotonic() + 5
        while not stopped.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert stopped.exists(), "Controller did not terminate its Runtime process"
        assert worker_result
    finally:
        server.should_exit = True
        server_thread.join(timeout=5)
        listener.close()
