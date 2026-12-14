"""只在专用容器中持有 Docker socket 的窄接口 Sandbox Controller。"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import struct
import threading
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict
from starlette.responses import Response

from agent_platform.adapters.sandbox.controller_protocol import (
    ControllerHandleClaims,
    ControllerWorkspaceScope,
    SandboxControllerProtocolError,
    decode_controller_frame,
    decode_controller_handle,
    decode_workspace_bundle,
    encode_controller_handle,
    validate_workspace_archive,
)
from agent_platform.adapters.sandbox.docker import DockerSandboxProvider
from agent_platform.adapters.sandbox.runtime_protocol import (
    decode_runtime_envelope,
)
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy
from agent_platform.ports.sandbox_provider import (
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProviderState,
)
from agent_platform.ports.workspaces import SandboxProfile

_WORKSPACE_ID = re.compile(r"^[a-z2-7]{26}$")
_MAX_RUNTIME_FRAME = 32 * 1024 * 1024
_MAX_RESULT_FRAME = 4 * 1024 * 1024
_MAX_WORKSPACE_ARCHIVE = 64 * 1024 * 1024


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _CreateSandboxRequest(_StrictModel):
    platform_id: str
    tenant_id: str
    sandbox_instance_id: str
    run_id: str
    policy: dict[str, Any]
    profile: dict[str, Any]
    image_ref: str
    workspace_ids: list[str]


class _WorkspaceOutRequest(_StrictModel):
    workspace_id: str


class _DockerController:
    """校验内部调用，再把请求映射成固定 Docker Provider 操作。"""

    def __init__(self) -> None:
        self._token = os.environ.get("AGENT_PLATFORM_SANDBOX_CONTROLLER_TOKEN", "")
        self._signing_key = os.environ.get("AGENT_PLATFORM_SANDBOX_CONTROLLER_HANDLE_KEY", "").encode()
        self._image_ref = os.environ.get("AGENT_PLATFORM_SANDBOX_IMAGE", "")
        self._provider = DockerSandboxProvider(
            docker_binary=os.environ.get("AGENT_PLATFORM_CONTROLLER_DOCKER_BINARY", "docker"),
            attested=os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_ATTESTED") == "1",
            runtime_execution_attested=(
                os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_RUNTIME_EXECUTION_ATTESTED") == "1"
            ),
        )
        # Workspace allowlist 跟随 Controller 内存 handle 生命周期；重启后旧 handle 不再能读写文件。
        self._workspace_ids: dict[str, frozenset[str]] = {}
        self._workspace_lock = threading.Lock()

    def authenticate(self, authorization: str | None) -> None:
        if len(self._token) < 32 or not self._signing_key or len(self._signing_key) < 32:
            raise HTTPException(status_code=503, detail={"code": "SANDBOX_CONTROLLER_UNCONFIGURED"})
        expected = "Bearer " + self._token
        if not isinstance(authorization, str) or not hmac.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail={"code": "SANDBOX_CONTROLLER_AUTH_FAILED"})

    def availability(self, runtime_class: str):
        if not self._image_ref or "@sha256:" not in self._image_ref:
            base = self._provider.availability(runtime_class)
            return {
                "status": "unavailable",
                "reason": "Sandbox Runtime 镜像摘要尚未固定",
                "capabilities": _capabilities(base.capabilities, runtime_execution=False),
            }
        base = self._provider.availability(runtime_class)
        if base.state.value != "available" or not base.capabilities.runtime_execution:
            return {
                "status": base.state.value,
                "reason": base.reason,
                "capabilities": _capabilities(base.capabilities, runtime_execution=False),
            }
        try:
            self._provider._call("image", "inspect", self._image_ref, timeout=10)
        except RuntimeError:
            return {
                "status": "unavailable",
                "reason": "固定 Sandbox Runtime 镜像未预加载到 Docker Engine",
                "capabilities": _capabilities(base.capabilities, runtime_execution=False),
            }
        return {
            "status": "available",
            "reason": base.reason,
            "capabilities": _capabilities(base.capabilities, runtime_execution=True),
        }

    def create(self, value: _CreateSandboxRequest) -> dict[str, str]:
        if not self._image_ref or value.image_ref != self._image_ref:
            raise HTTPException(status_code=422, detail={"code": "SANDBOX_CONTROLLER_IMAGE_DENIED"})
        if (
            not value.platform_id.strip()
            or not value.tenant_id.strip()
            or not _WORKSPACE_ID.fullmatch(value.sandbox_instance_id)
            or not _WORKSPACE_ID.fullmatch(value.run_id)
            or len(value.workspace_ids) > 256
            or any(not _WORKSPACE_ID.fullmatch(item) for item in value.workspace_ids)
            or len(set(value.workspace_ids)) != len(value.workspace_ids)
        ):
            raise HTTPException(status_code=422, detail={"code": "SANDBOX_CONTROLLER_SCOPE_INVALID"})
        try:
            policy = ExecutionIsolationPolicy.from_mapping(value.policy)
            if policy.provider_kind.value not in {"AUTO", "DOCKER"}:
                raise ValueError("provider kind is not Docker")
            if policy.runtime_class not in {"default", "runc"}:
                raise ValueError("only runc is enabled by this local controller")
            profile_fields = {"profile_id", "network_policy", "cpu_limit", "memory_mb"}
            if set(value.profile).difference(profile_fields):
                raise ValueError("sandbox profile contains unsupported fields")
            profile = SandboxProfile(
                profile_id=str(value.profile["profile_id"]),
                network_policy=str(value.profile.get("network_policy", "default-deny")),
                cpu_limit=int(value.profile.get("cpu_limit", 1)),
                memory_mb=int(value.profile.get("memory_mb", 512)),
            )
            spec = SandboxLaunchSpec(
                platform_id=value.platform_id,
                tenant_id=value.tenant_id,
                sandbox_instance_id=value.sandbox_instance_id,
                run_id=value.run_id,
                policy=policy,
                profile=profile,
                image_ref=self._image_ref,
                workspace_id=value.workspace_ids[0] if value.workspace_ids else None,
            )
            inner = self._provider.create(spec)
            claims = ControllerHandleClaims(
                inner.opaque_ref,
                inner.sandbox_instance_id,
                DockerSandboxProvider._hash(value.platform_id),
                DockerSandboxProvider._hash(value.tenant_id),
            )
            reference = encode_controller_handle(claims, self._signing_key)
            with self._workspace_lock:
                self._workspace_ids[reference] = frozenset(value.workspace_ids)
            return {"opaque_ref": reference, "sandbox_instance_id": inner.sandbox_instance_id}
        except (ValueError, TypeError, KeyError, SandboxControllerProtocolError) as error:
            raise HTTPException(status_code=422, detail={"code": "SANDBOX_CONTROLLER_SPEC_INVALID"}) from error
        except RuntimeError as error:
            code = str(error)
            if code not in {"SANDBOX_PROVIDER_UNAVAILABLE", "DOCKER_PROVIDER_UNAVAILABLE"}:
                code = "SANDBOX_PROVISIONING_FAILED"
            raise HTTPException(status_code=503, detail={"code": code}) from error

    def handle(self, reference: str) -> tuple[SandboxHandle, ControllerHandleClaims]:
        try:
            claims = decode_controller_handle(reference, self._signing_key)
        except SandboxControllerProtocolError as error:
            raise HTTPException(status_code=404, detail={"code": "SANDBOX_NOT_FOUND"}) from error
        return (
            SandboxHandle("DOCKER", claims.container_id, claims.instance_id),
            claims,
        )

    def workspace_is_authorized(self, reference: str, workspace_id: str) -> bool:
        """仅允许在创建该沙箱时由控制面声明的 Workspace 目录间传输文件。"""

        with self._workspace_lock:
            return workspace_id in self._workspace_ids.get(reference, frozenset())

    def forget_workspace_scope(self, reference: str) -> None:
        with self._workspace_lock:
            self._workspace_ids.pop(reference, None)


def _capabilities(value, *, runtime_execution: bool) -> dict[str, Any]:
    return {
        "provider_kind": value.provider_kind,
        "runtime_classes": list(value.runtime_classes),
        "persistent_workspace_mount": value.persistent_workspace_mount,
        "network_policy": value.network_policy,
        "resource_limits": value.resource_limits,
        "supports_reuse": value.supports_reuse,
        "runtime_execution": runtime_execution,
        "supported_network_policies": list(value.supported_network_policies),
    }


def _bearer(websocket: WebSocket) -> str | None:
    return websocket.headers.get("authorization")


def _decode_scopes(value: str | None) -> tuple[ControllerWorkspaceScope, ...]:
    if value is None:
        return ()
    try:
        data = json.loads(value)
    except json.JSONDecodeError as error:
        raise HTTPException(status_code=422, detail={"code": "WORKSPACE_SCOPE_INVALID"}) from error
    if not isinstance(data, list) or len(data) > 256:
        raise HTTPException(status_code=422, detail={"code": "WORKSPACE_SCOPE_INVALID"})
    try:
        scopes = tuple(ControllerWorkspaceScope.from_mapping(item) for item in data)
    except SandboxControllerProtocolError as error:
        raise HTTPException(status_code=422, detail={"code": "WORKSPACE_SCOPE_INVALID"}) from error
    if len({item.workspace_id for item in scopes}) != len(scopes):
        raise HTTPException(status_code=422, detail={"code": "WORKSPACE_SCOPE_INVALID"})
    return scopes


async def _read_exactly(reader: asyncio.StreamReader, count: int, *, deadline: float) -> bytes:
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise TimeoutError
    return await asyncio.wait_for(reader.readexactly(count), timeout=remaining)


async def _read_frame(reader: asyncio.StreamReader, *, deadline: float) -> tuple[bytes, bytes, bytes]:
    header = await _read_exactly(reader, 5, deadline=deadline)
    frame_type = header[:1]
    size = struct.unpack("!I", header[1:])[0]
    if size > _MAX_RUNTIME_FRAME or frame_type not in {b"E", b"Z", b"X"}:
        raise SandboxControllerProtocolError("runtime output frame is invalid")
    payload = await _read_exactly(reader, size, deadline=deadline)
    return frame_type, payload, header + payload


async def _read_runtime_frame_or_disconnect(
    websocket: WebSocket,
    reader: asyncio.StreamReader,
    *,
    deadline: float,
) -> tuple[bytes, bytes, bytes]:
    """等待 Runtime stdout 时仍监听 Worker 取消/断连，及时结束 docker exec。"""

    frame_task = asyncio.create_task(_read_frame(reader, deadline=deadline))
    disconnect_task = asyncio.create_task(websocket.receive())
    try:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError
        done, _pending = await asyncio.wait(
            {frame_task, disconnect_task},
            timeout=remaining,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if not done:
            raise TimeoutError
        if disconnect_task in done:
            message = disconnect_task.result()
            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))
            raise SandboxControllerProtocolError("unexpected Worker frame while Runtime is idle")
        return frame_task.result()
    finally:
        for task in (frame_task, disconnect_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(frame_task, disconnect_task, return_exceptions=True)


def create_controller_app(controller: _DockerController | None = None) -> FastAPI:
    """组装只承载固定 Docker Provider RPC 的私有 Controller API。"""

    active = controller or _DockerController()
    app = FastAPI(title="Agent Platform Sandbox Controller", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "sandbox-controller"}

    @app.get("/v1/provider/options")
    def provider_options(
        runtime_class: str = "runc",
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        active.authenticate(authorization)
        option = active.availability(runtime_class)
        return {
            "provider_kind": "DOCKER",
            "runtime_class": runtime_class,
            **option,
        }

    @app.post("/v1/sandboxes")
    def create_sandbox(
        request: _CreateSandboxRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        active.authenticate(authorization)
        return active.create(request)

    @app.post("/v1/sandboxes/{reference}/start")
    def start_sandbox(reference: str, authorization: str | None = Header(default=None)) -> dict[str, str]:
        active.authenticate(authorization)
        handle, _claims = active.handle(reference)
        try:
            active._provider.start(handle)
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail={"code": "SANDBOX_START_FAILED"}) from error
        return {"status": "RUNNING"}

    @app.get("/v1/sandboxes/{reference}")
    def inspect_sandbox(reference: str, authorization: str | None = Header(default=None)) -> dict[str, str]:
        active.authenticate(authorization)
        handle, _claims = active.handle(reference)
        state = active._provider.inspect(handle)
        return {"status": state.value.upper()}

    @app.post("/v1/sandboxes/{reference}/stop")
    def stop_sandbox(
        reference: str,
        timeout_seconds: int = 10,
        authorization: str | None = Header(default=None),
    ) -> dict[str, str]:
        active.authenticate(authorization)
        handle, _claims = active.handle(reference)
        try:
            active._provider.stop(handle, timeout_seconds=max(1, min(timeout_seconds, 60)))
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail={"code": "SANDBOX_STOP_FAILED"}) from error
        return {"status": "STOPPED"}

    @app.delete("/v1/sandboxes/{reference}")
    def destroy_sandbox(reference: str, authorization: str | None = Header(default=None)) -> dict[str, str]:
        active.authenticate(authorization)
        handle, _claims = active.handle(reference)
        try:
            active._provider.destroy(handle)
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail={"code": "SANDBOX_DESTROY_FAILED"}) from error
        active.forget_workspace_scope(reference)
        return {"status": "DESTROYED"}

    @app.post("/v1/sandboxes/{reference}/workspace/in")
    async def workspace_in(
        reference: str,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, int]:
        active.authenticate(authorization)
        handle, _claims = active.handle(reference)
        length = request.headers.get("content-length")
        maximum_bundle_size = _MAX_WORKSPACE_ARCHIVE + 1024 * 1024 + 4
        if length and (not length.isdecimal() or int(length) > maximum_bundle_size):
            raise HTTPException(status_code=413, detail={"code": "WORKSPACE_ARCHIVE_TOO_LARGE"})
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > maximum_bundle_size:
                raise HTTPException(status_code=413, detail={"code": "WORKSPACE_ARCHIVE_TOO_LARGE"})
            body.extend(chunk)
        bundle = bytes(body)
        try:
            scopes, archive = decode_workspace_bundle(bundle)
            allowed_ids = active._workspace_ids.get(reference, frozenset())
            if not scopes or any(scope.workspace_id not in allowed_ids for scope in scopes):
                raise SandboxControllerProtocolError("workspace scope was not authorized at sandbox creation")
            file_count = validate_workspace_archive(archive, scopes)
            await asyncio.to_thread(
                active._provider._archive_call,
                (active._provider._docker, "exec", "-i", handle.opaque_ref, "tar", "-xf", "-", "-C", "/workspace"),
                input_bytes=archive,
                timeout=60,
            )
        except (SandboxControllerProtocolError, RuntimeError, ValueError) as error:
            raise HTTPException(status_code=422, detail={"code": "WORKSPACE_TRANSFER_REJECTED"}) from error
        return {"file_count": file_count}

    @app.post("/v1/sandboxes/{reference}/workspace/out")
    def workspace_out(
        reference: str,
        request: _WorkspaceOutRequest,
        authorization: str | None = Header(default=None),
    ) -> Response:
        active.authenticate(authorization)
        handle, _claims = active.handle(reference)
        workspace_id = request.workspace_id
        if (
            _WORKSPACE_ID.fullmatch(workspace_id) is None
            or not active.workspace_is_authorized(reference, workspace_id)
        ):
            raise HTTPException(status_code=422, detail={"code": "WORKSPACE_SCOPE_INVALID"})
        try:
            archive = active._provider._archive_call(
                (active._provider._docker, "exec", handle.opaque_ref, "tar", "-cf", "-", "-C", f"/workspace/{workspace_id}", "."),
                timeout=60,
            )
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail={"code": "WORKSPACE_TRANSFER_FAILED"}) from error
        if len(archive) > _MAX_WORKSPACE_ARCHIVE:
            raise HTTPException(status_code=413, detail={"code": "WORKSPACE_ARCHIVE_TOO_LARGE"})
        return Response(archive, media_type="application/x-tar")

    @app.websocket("/v1/sandboxes/{reference}/runtime")
    async def runtime(websocket: WebSocket, reference: str) -> None:
        try:
            active.authenticate(_bearer(websocket))
            handle, _claims = active.handle(reference)
            if active._provider.inspect(handle) is not SandboxProviderState.RUNNING:
                await websocket.close(code=4409, reason="SANDBOX_STATE_UNKNOWN")
                return
        except HTTPException as error:
            await websocket.close(code=4401 if error.status_code == 401 else 4503, reason="SANDBOX_CONTROLLER_UNAVAILABLE")
            return

        await websocket.accept()
        process: asyncio.subprocess.Process | None = None
        try:
            initial_frame = await asyncio.wait_for(websocket.receive_bytes(), timeout=5)
            frame_type, payload = decode_controller_frame(initial_frame)
            if frame_type != b"I":
                raise SandboxControllerProtocolError("runtime requires an init frame")
            envelope = decode_runtime_envelope(payload)
            process = await asyncio.create_subprocess_exec(
                active._provider._docker,
                "exec",
                "-i",
                handle.opaque_ref,
                "python",
                "-m",
                "agent_platform.adapters.sandbox.runtime_entrypoint",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
            if process.stdin is None or process.stdout is None:
                raise SandboxControllerProtocolError("runtime exec pipes are unavailable")
            process.stdin.write(initial_frame)
            await process.stdin.drain()
            deadline = asyncio.get_running_loop().time() + envelope.timeout_seconds
            while True:
                frame_type, frame_payload, raw_frame = await _read_runtime_frame_or_disconnect(
                    websocket,
                    process.stdout,
                    deadline=deadline,
                )
                if frame_type == b"Z" and len(frame_payload) > _MAX_RESULT_FRAME:
                    raise SandboxControllerProtocolError("runtime result exceeds limit")
                await websocket.send_bytes(raw_frame)
                if frame_type == b"E":
                    response_frame = await asyncio.wait_for(websocket.receive_bytes(), timeout=max(0.1, deadline - asyncio.get_running_loop().time()))
                    response_type, _response_payload = decode_controller_frame(response_frame)
                    if response_type != b"R":
                        raise SandboxControllerProtocolError("model egress response frame is invalid")
                    process.stdin.write(response_frame)
                    await process.stdin.drain()
                    continue
                if frame_type in {b"Z", b"X"}:
                    break
                raise SandboxControllerProtocolError("runtime output frame is invalid")
            await websocket.close(code=1000)
        except (TimeoutError, WebSocketDisconnect, asyncio.IncompleteReadError, OSError, SandboxControllerProtocolError, ValueError):
            try:
                await websocket.close(code=1011, reason="SANDBOX_RUNTIME_EXECUTION_FAILED")
            except RuntimeError:
                pass
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=2)
                except TimeoutError:
                    process.kill()
                    await process.wait()
            if process is not None and process.stdin is not None:
                process.stdin.close()

    return app


app = create_controller_app()
