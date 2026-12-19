"""通过受限 Sandbox Controller 请求 Docker 操作；Worker 不直接访问 Docker socket。"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import stat
import tarfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from agent_platform.adapters.sandbox.controller_protocol import (
    ControllerWorkspaceScope,
    SandboxControllerProtocolError,
    decode_controller_frame,
    encode_controller_frame,
    encode_workspace_bundle,
)
from agent_platform.adapters.sandbox.docker import DockerSandboxProvider
from agent_platform.adapters.sandbox.runtime_protocol import (
    decode_model_egress_request,
    encode_model_egress_response,
)
from agent_platform.adapters.sandbox.runtime_transport import ModelEgressHandler
from agent_platform.domain.execution_isolation import SandboxProviderKind
from agent_platform.domain.workspaces import normalize_workspace_path
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxModelEgressResponse,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
    resolve_sandbox_workspace_mounts,
)

_REMOTE_REF = re.compile(r"^[A-Za-z0-9_.-]{80,512}$")
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
_MAX_RUNTIME_REQUEST_BYTES = 32 * 1024 * 1024
_MAX_RUNTIME_RESULT_BYTES = 4 * 1024 * 1024
_logger = logging.getLogger(__name__)


class RemoteDockerSandboxProvider:
    """Worker/API 侧 Docker Provider 门面，只通过内部认证 Controller 发起固定操作。"""

    provider_kind = SandboxProviderKind.DOCKER.value
    _FALLBACK_CAPABILITIES = SandboxProviderCapabilities(
        provider_kind=SandboxProviderKind.DOCKER.value,
        runtime_classes=("default", "runc", "runsc"),
        persistent_workspace_mount=True,
        network_policy=True,
        resource_limits=True,
        supports_reuse=True,
        runtime_execution=False,
    )

    def __init__(
        self,
        controller_url: str,
        controller_token: str,
        *,
        timeout_seconds: int = 30,
        runtime_image_ref: str = "",
    ) -> None:
        parsed = urlsplit(controller_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Sandbox Controller URL must be an absolute HTTP(S) origin")
        if not 1 <= timeout_seconds <= 120:
            raise ValueError("Sandbox Controller request timeout is invalid")
        self._base_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))
        self._controller_token = controller_token.strip()
        self._timeout = timeout_seconds
        self._runtime_image_ref = runtime_image_ref.strip()
        self._active_sockets: dict[str, Any] = {}
        self._active_lock = threading.Lock()

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        content_type: str = "application/json",
        extra_headers: dict[str, str] | None = None,
        timeout: int | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        if len(body or b"") > _MAX_ARCHIVE_BYTES:
            raise ValueError("Sandbox Controller request exceeds the local size limit")
        headers = {"Authorization": "Bearer " + self._controller_token}
        if body is not None:
            headers["Content-Type"] = content_type
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(
            self._base_url + path,
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self._timeout) as response:
                return response.status, response.read(_MAX_ARCHIVE_BYTES + 1), dict(response.headers.items())
        except urllib.error.HTTPError as error:
            payload = error.read(16 * 1024)
            try:
                error_body = json.loads(payload)
                detail = error_body.get("detail") if isinstance(error_body, dict) else None
                code = detail.get("code") if isinstance(detail, dict) else None
            except (json.JSONDecodeError, UnicodeDecodeError):
                code = None
            allowed = {
                "SANDBOX_CONTROLLER_AUTH_FAILED",
                "SANDBOX_CONTROLLER_UNCONFIGURED",
                "SANDBOX_CONTROLLER_IMAGE_DENIED",
                "SANDBOX_CONTROLLER_SCOPE_INVALID",
                "SANDBOX_CONTROLLER_SPEC_INVALID",
                "SANDBOX_NOT_FOUND",
                "SANDBOX_START_FAILED",
                "SANDBOX_STOP_FAILED",
                "SANDBOX_DESTROY_FAILED",
                "SANDBOX_CONCURRENCY_UNAVAILABLE",
                "SANDBOX_SLOT_SCOPE_INVALID",
                "SANDBOX_SLOT_SPEC_INVALID",
                "SANDBOX_SLOT_PROVISIONING_FAILED",
                "SANDBOX_SLOT_NOT_FOUND",
                "SANDBOX_SLOT_STOP_FAILED",
                "SANDBOX_SLOT_DESTROY_FAILED",
                "WORKSPACE_SCOPE_INVALID",
                "WORKSPACE_ARCHIVE_TOO_LARGE",
                "WORKSPACE_TRANSFER_REJECTED",
                "WORKSPACE_TRANSFER_FAILED",
                "SANDBOX_PROVIDER_UNAVAILABLE",
                "SANDBOX_RUNTIME_EXECUTION_FAILED",
                "SANDBOX_RUNTIME_EXECUTION_UNKNOWN",
            }
            raise RuntimeError(code if isinstance(code, str) and code in allowed else "SANDBOX_CONTROLLER_OPERATION_FAILED") from None
        except (OSError, TimeoutError, urllib.error.URLError):
            raise RuntimeError("SANDBOX_CONTROLLER_UNAVAILABLE") from None

    def availability(self, runtime_class: str = "default") -> SandboxProviderAvailability:
        if len(self._controller_token) < 32:
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Sandbox Controller 内部认证未配置",
                self._FALLBACK_CAPABILITIES,
            )
        try:
            _status, body, _headers = self._request(
                "GET", "/v1/provider/options?runtime_class=" + quote(runtime_class, safe="")
            )
            value = json.loads(body)
            if not isinstance(value, dict) or value.get("provider_kind") != "DOCKER":
                raise ValueError("Sandbox Controller returned an invalid provider response")
            capabilities = _capabilities_from_mapping(value.get("capabilities"))
            state = SandboxProviderState(str(value.get("status", "unavailable")).lower())
            return SandboxProviderAvailability(
                state,
                str(value.get("reason", "Sandbox Controller 状态未知")),
                capabilities,
            )
        except (RuntimeError, ValueError, TypeError, KeyError):
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Sandbox Controller 不可达或未完成 Runtime 验收",
                self._FALLBACK_CAPABILITIES,
            )

    def create(self, spec: SandboxLaunchSpec) -> SandboxHandle:
        availability = self.availability(spec.policy.runtime_class)
        if availability.state is not SandboxProviderState.AVAILABLE or not availability.capabilities.runtime_execution:
            raise RuntimeError("SANDBOX_PROVIDER_UNAVAILABLE")
        if not self._runtime_image_ref or spec.image_ref != self._runtime_image_ref:
            raise RuntimeError("SANDBOX_CONTROLLER_IMAGE_DENIED")
        mounts = resolve_sandbox_workspace_mounts(spec)
        payload = {
            "platform_id": spec.platform_id,
            "tenant_id": spec.tenant_id,
            "sandbox_instance_id": spec.sandbox_instance_id,
            "run_id": spec.run_id,
            "policy": spec.policy.to_mapping(),
            "profile": {
                "profile_id": spec.profile.profile_id,
                "network_policy": spec.profile.network_policy,
                "cpu_limit": spec.profile.cpu_limit,
                "memory_mb": spec.profile.memory_mb,
            },
            "image_ref": spec.image_ref,
            "workspace_ids": [item.workspace_id for item in mounts],
            "runtime_home_volume_id": spec.runtime_home_volume_id,
            "host_pids_limit": spec.host_pids_limit,
        }
        _status, body, _headers = self._request(
            "POST", "/v1/sandboxes", body=json.dumps(payload, separators=(",", ":")).encode()
        )
        value = json.loads(body)
        reference = value.get("opaque_ref")
        if not isinstance(reference, str) or _REMOTE_REF.fullmatch(reference) is None:
            raise RuntimeError("SANDBOX_CONTROLLER_INVALID_HANDLE")
        if value.get("sandbox_instance_id") != spec.sandbox_instance_id:
            raise RuntimeError("SANDBOX_CONTROLLER_SCOPE_MISMATCH")
        return SandboxHandle(self.provider_kind, reference, spec.sandbox_instance_id)

    def start(self, handle: SandboxHandle) -> None:
        self._validate_handle(handle)
        self._json_request("POST", f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/start", {})

    def inspect(self, handle: SandboxHandle) -> SandboxProviderState:
        self._validate_handle(handle)
        try:
            value = self._json_request("GET", f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}")
            return SandboxProviderState(str(value.get("status", "unknown")).lower())
        except (RuntimeError, ValueError):
            return SandboxProviderState.UNKNOWN

    def stop(self, handle: SandboxHandle, *, timeout_seconds: int = 10) -> None:
        self._validate_handle(handle)
        with self._active_lock:
            active = self._active_sockets.get(handle.opaque_ref)
        if active is not None:
            try:
                active.close()
            except Exception as error:  # noqa: BLE001 - continue with bounded Controller stop
                _logger.debug("Controller Runtime WebSocket close failed error_type=%s", type(error).__name__)
        self._json_request(
            "POST",
            f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/stop?timeout_seconds={max(1, min(timeout_seconds, 60))}",
        )

    def start_execution_slot(
        self, handle: SandboxHandle, spec: SandboxLaunchSpec, *, fencing_token: int
    ) -> SandboxExecutionSlot:
        """向 Controller 登记同一宿主容器内的逐 Run 执行槽位。"""
        self._validate_handle(handle)
        capabilities = self.availability(spec.policy.runtime_class).capabilities
        if not capabilities.concurrent_isolated_execution:
            raise RuntimeError("SANDBOX_CONCURRENCY_UNAVAILABLE")
        if (
            spec.sandbox_instance_id != handle.sandbox_instance_id
            or spec.slot_cpu_limit_millis is None
            or spec.slot_memory_limit_mb is None
            or spec.slot_pids_limit is None
        ):
            raise ValueError("sandbox slot launch spec is invalid")
        mounts = resolve_sandbox_workspace_mounts(spec)
        payload = {
            "run_id": spec.run_id,
            "fencing_token": fencing_token,
            "policy": spec.policy.to_mapping(),
            "profile": {
                "profile_id": spec.profile.profile_id,
                "network_policy": spec.profile.network_policy,
                "cpu_limit": spec.profile.cpu_limit,
                "memory_mb": spec.profile.memory_mb,
            },
            "slot_cpu_limit_millis": spec.slot_cpu_limit_millis,
            "slot_memory_limit_mb": spec.slot_memory_limit_mb,
            "slot_pids_limit": spec.slot_pids_limit,
            "workspace_ids": [mount.workspace_id for mount in mounts],
            "runtime_home_id": spec.runtime_home_id,
        }
        value = self._json_request(
            "POST", f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/slots", payload,
        )
        reference = value.get("opaque_ref")
        if not isinstance(reference, str) or _REMOTE_REF.fullmatch(reference) is None:
            raise RuntimeError("SANDBOX_CONTROLLER_INVALID_SLOT_HANDLE")
        if value.get("sandbox_instance_id") != spec.sandbox_instance_id:
            raise RuntimeError("SANDBOX_CONTROLLER_SCOPE_MISMATCH")
        return SandboxExecutionSlot(
            spec.sandbox_instance_id, spec.run_id, reference, fencing_token,
        )

    def execute_slot(
        self,
        slot: SandboxExecutionSlot,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: ModelEgressHandler | None = None,
    ) -> bytes:
        """通过 Controller 双向帧通道在宿主容器内执行指定 Run。"""
        self._validate_execution_slot(slot)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= _MAX_RUNTIME_REQUEST_BYTES:
            raise ValueError("sandbox Runtime request is empty or too large")
        if not 1 <= timeout_seconds <= 3600:
            raise ValueError("sandbox Runtime timeout is invalid")
        stage = "CONNECT_CONTROLLER"
        try:
            from websockets.sync.client import connect

            with connect(
                self._execution_slot_runtime_url(slot),
                additional_headers={"Authorization": "Bearer " + self._controller_token},
                open_timeout=min(10, timeout_seconds),
                close_timeout=2,
                max_size=_MAX_RUNTIME_REQUEST_BYTES,
                ping_interval=None,
            ) as socket:
                stage = "SEND_RUNTIME_REQUEST"
                with self._active_lock:
                    self._active_sockets[slot.opaque_ref] = socket
                socket.send(encode_controller_frame(b"I", payload))
                deadline = time.monotonic() + timeout_seconds
                while True:
                    stage = "WAIT_RUNTIME_FRAME"
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("sandbox Runtime deadline exceeded")
                    raw = socket.recv(timeout=remaining)
                    if not isinstance(raw, bytes):
                        raise SandboxControllerProtocolError("Controller returned a non-binary Runtime frame")
                    frame_type, frame_payload = decode_controller_frame(raw)
                    if frame_type == b"E":
                        stage = "MODEL_EGRESS"
                        request = decode_model_egress_request(frame_payload)
                        if on_model_egress is None:
                            response = SandboxModelEgressResponse(
                                request.request_id, 502, {"content-type": "application/json"},
                                b'{"error":{"type":"sandbox_model_proxy_error","message":"egress unavailable"}}',
                            )
                        else:
                            try:
                                response = on_model_egress(request)
                            except Exception:  # noqa: BLE001 — 不向 Controller 回传出站凭据或正文
                                response = SandboxModelEgressResponse(
                                    request.request_id, 502, {"content-type": "application/json"},
                                    b'{"error":{"type":"sandbox_model_proxy_error","message":"egress request failed"}}',
                                )
                        if response.status_code >= 400:
                            _logger.warning(
                                "Sandbox 模型出站返回错误 run_id=%s http_status=%s",
                                slot.run_id,
                                response.status_code,
                            )
                        stage = "SEND_MODEL_EGRESS_RESPONSE"
                        socket.send(encode_controller_frame(b"R", encode_model_egress_response(response)))
                        continue
                    if frame_type == b"Z":
                        stage = "READ_RUNTIME_RESULT"
                        if len(frame_payload) > _MAX_RUNTIME_RESULT_BYTES:
                            raise SandboxControllerProtocolError("Runtime result exceeds output limit")
                        return frame_payload
                    if frame_type == b"X":
                        prefix = b"SANDBOX_RUNTIME_EXECUTION_FAILED:"
                        if frame_payload.startswith(prefix):
                            details = frame_payload[len(prefix):].decode("ascii", errors="ignore").split(":")
                            stage = details[0]
                            error_type = details[1] if len(details) > 1 else ""
                            exit_code = details[2] if len(details) > 2 else ""
                            if stage and all(character.isupper() or character == "_" for character in stage):
                                suffix = ":" + stage
                                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error_type):
                                    suffix += ":" + error_type
                                if re.fullmatch(r"-?[0-9]+|none", exit_code):
                                    suffix += ":" + exit_code
                                raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_FAILED" + suffix)
                        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_FAILED")
                    raise SandboxControllerProtocolError("Controller returned an unexpected frame")
        except RuntimeError as error:
            if (
                str(error) in {"SANDBOX_RUNTIME_EXECUTION_FAILED", "SANDBOX_RUNTIME_EXECUTION_UNKNOWN"}
                or str(error).startswith("SANDBOX_RUNTIME_EXECUTION_FAILED:")
            ):
                if str(error) == "SANDBOX_RUNTIME_EXECUTION_UNKNOWN":
                    _logger.warning(
                        "Sandbox Controller Runtime 通道结果未知 run_id=%s stage=%s error_type=%s",
                        slot.run_id,
                        stage,
                        type(error).__name__,
                    )
                raise
            _logger.warning(
                "Sandbox Controller Runtime 通道中断 run_id=%s stage=%s error_type=%s",
                slot.run_id,
                stage,
                type(error).__name__,
            )
            raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN") from None
        except Exception as error:  # noqa: BLE001 — 只记录异常类型，不透出 WebSocket 错误正文
            _logger.warning(
                "Sandbox Controller Runtime 通道中断 run_id=%s stage=%s error_type=%s",
                slot.run_id,
                stage,
                type(error).__name__,
            )
            raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN") from None
        finally:
            with self._active_lock:
                self._active_sockets.pop(slot.opaque_ref, None)

    def inspect_execution_slot(self, slot: SandboxExecutionSlot) -> SandboxProviderState:
        self._validate_execution_slot(slot)
        try:
            value = self._json_request("GET", f"/v1/execution-slots/{quote(slot.opaque_ref, safe='')}")
            return SandboxProviderState(str(value.get("status", "unknown")).lower())
        except (RuntimeError, ValueError):
            return SandboxProviderState.UNKNOWN

    def stop_execution_slot(
        self, slot: SandboxExecutionSlot, *, timeout_seconds: int = 10
    ) -> None:
        self._validate_execution_slot(slot)
        with self._active_lock:
            active = self._active_sockets.get(slot.opaque_ref)
        if active is not None:
            try:
                active.close()
            except Exception as error:  # noqa: BLE001 — 继续通过 Controller 停止指定 Run 进程组
                _logger.debug("Controller slot WebSocket close failed error_type=%s", type(error).__name__)
        self._json_request(
            "POST", f"/v1/execution-slots/{quote(slot.opaque_ref, safe='')}/stop",
            {"timeout_seconds": max(1, min(timeout_seconds, 60))},
        )

    def destroy_execution_slot(self, slot: SandboxExecutionSlot) -> None:
        self._validate_execution_slot(slot)
        try:
            self._request("DELETE", f"/v1/execution-slots/{quote(slot.opaque_ref, safe='')}")
        except RuntimeError as error:
            if str(error) != "SANDBOX_SLOT_NOT_FOUND":
                raise

    def destroy(self, handle: SandboxHandle) -> None:
        self._validate_handle(handle)
        with self._active_lock:
            active = self._active_sockets.pop(handle.opaque_ref, None)
        if active is not None:
            try:
                active.close()
            except Exception as error:  # noqa: BLE001 - destroy remains idempotent
                _logger.debug("Controller Runtime WebSocket close failed error_type=%s", type(error).__name__)
        try:
            self._request("DELETE", f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}")
        except RuntimeError as error:
            if str(error) != "SANDBOX_NOT_FOUND":
                raise

    def sync_workspace_in(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int:
        self._validate_handle(handle)
        mounts = resolve_sandbox_workspace_mounts(spec)
        if not mounts:
            return 0
        archive_buffer = io.BytesIO()
        total_files = 0
        scopes = []
        with tarfile.open(fileobj=archive_buffer, mode="w") as archive:
            for mount in mounts:
                scopes.append(_scope_payload(mount))
                root_entry = tarfile.TarInfo(mount.workspace_id)
                root_entry.type = tarfile.DIRTYPE
                root_entry.mode = 0o700
                archive.addfile(root_entry)
                count = total_bytes = 0
                for parent, directories, filenames in os.walk(mount.workspace_root, followlinks=False):
                    root = Path(parent)
                    for name in list(directories):
                        candidate = root / name
                        info = candidate.lstat()
                        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                            raise PermissionError("Workspace contains a symlink or special directory")
                    for name in filenames:
                        candidate = root / name
                        info = candidate.lstat()
                        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                            raise PermissionError("Workspace contains a symlink or special file")
                        if candidate.suffix.lower() not in mount.allowed_extensions:
                            continue
                        if info.st_size > mount.max_file_bytes:
                            raise ValueError("Workspace file exceeds the per-file sandbox limit")
                        count += 1
                        total_bytes += info.st_size
                        if count > mount.max_files or total_bytes > mount.max_total_bytes:
                            raise ValueError("Workspace exceeds sandbox file or byte quotas")
                        relative = normalize_workspace_path(candidate.relative_to(mount.workspace_root).as_posix())
                        data = candidate.read_bytes()
                        entry = tarfile.TarInfo(f"{mount.workspace_id}/{relative}")
                        entry.size = len(data)
                        entry.mode = 0o600
                        archive.addfile(entry, io.BytesIO(data))
                total_files += count
        archive_bytes = archive_buffer.getvalue()
        if len(archive_bytes) > _MAX_ARCHIVE_BYTES:
            raise ValueError("Workspace archive exceeds Sandbox Controller transfer limit")
        bundle = encode_workspace_bundle(
            tuple(
                ControllerWorkspaceScope.from_mapping(item)
                for item in scopes
            ),
            archive_bytes,
        )
        result = self._request(
            "POST",
            f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/workspace/in",
            body=bundle,
            content_type="application/vnd.agent-platform.workspace-bundle",
            timeout=max(self._timeout, 60),
        )
        value = json.loads(result[1])
        if value.get("file_count") != total_files:
            raise RuntimeError("SANDBOX_CONTROLLER_WORKSPACE_COUNT_MISMATCH")
        return total_files

    def sync_workspace_out(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int:
        self._validate_handle(handle)
        count = 0
        for mount in resolve_sandbox_workspace_mounts(spec):
            _status, archive_bytes, _headers = self._request(
                "POST",
                f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/workspace/out",
                body=json.dumps({"workspace_id": mount.workspace_id}, separators=(",", ":")).encode(),
                timeout=max(self._timeout, 60),
            )
            if len(archive_bytes) > _MAX_ARCHIVE_BYTES:
                raise RuntimeError("WORKSPACE_ARCHIVE_TOO_LARGE")
            files: dict[str, bytes] = {}
            file_count = total_bytes = 0
            with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:*") as archive:
                for entry in archive.getmembers():
                    if entry.name in {"", ".", mount.workspace_id}:
                        continue
                    if not entry.isfile():
                        if entry.isdir():
                            continue
                        raise PermissionError("Sandbox output contains a symlink or special file")
                    relative = normalize_workspace_path(entry.name)
                    if Path(relative).suffix.lower() not in mount.allowed_extensions:
                        continue
                    if entry.size > mount.max_file_bytes:
                        raise ValueError("Sandbox output exceeds the per-file quota")
                    file_count += 1
                    total_bytes += entry.size
                    if file_count > mount.max_files or total_bytes > mount.max_total_bytes:
                        raise ValueError("Sandbox output exceeds the file or byte quota")
                    stream = archive.extractfile(entry)
                    if stream is None:
                        raise PermissionError("Sandbox output file cannot be read")
                    data = stream.read(entry.size + 1)
                    if len(data) != entry.size:
                        raise ValueError("Sandbox output changed while being collected")
                    files[relative] = data
            DockerSandboxProvider._replace_allowed_files(
                mount.workspace_root,
                files,
                mount.allowed_extensions,
            )
            count += len(files)
        return count

    def execute_runtime(
        self,
        handle: SandboxHandle,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: ModelEgressHandler | None = None,
    ) -> bytes:
        self._validate_handle(handle)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= _MAX_RUNTIME_REQUEST_BYTES:
            raise ValueError("sandbox Runtime request is empty or too large")
        if not 1 <= timeout_seconds <= 3600:
            raise ValueError("sandbox Runtime timeout is invalid")
        try:
            from websockets.sync.client import connect

            with connect(
                self._runtime_url(handle),
                additional_headers={"Authorization": "Bearer " + self._controller_token},
                open_timeout=min(10, timeout_seconds),
                close_timeout=2,
                max_size=_MAX_RUNTIME_REQUEST_BYTES,
                ping_interval=None,
            ) as socket:
                with self._active_lock:
                    self._active_sockets[handle.opaque_ref] = socket
                socket.send(encode_controller_frame(b"I", payload))
                deadline = time.monotonic() + timeout_seconds
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("sandbox Runtime deadline exceeded")
                    raw = socket.recv(timeout=remaining)
                    if not isinstance(raw, bytes):
                        raise SandboxControllerProtocolError("Controller returned a non-binary Runtime frame")
                    frame_type, frame_payload = decode_controller_frame(raw)
                    if frame_type == b"E":
                        request = decode_model_egress_request(frame_payload)
                        if on_model_egress is None:
                            response = SandboxModelEgressResponse(
                                request.request_id,
                                502,
                                {"content-type": "application/json"},
                                b'{"error":{"type":"sandbox_model_proxy_error","message":"egress unavailable"}}',
                            )
                        else:
                            try:
                                response = on_model_egress(request)
                            except Exception:  # noqa: BLE001 - egress errors never expose Secret or provider body
                                response = SandboxModelEgressResponse(
                                    request.request_id,
                                    502,
                                    {"content-type": "application/json"},
                                    b'{"error":{"type":"sandbox_model_proxy_error","message":"egress request failed"}}',
                                )
                        socket.send(encode_controller_frame(b"R", encode_model_egress_response(response)))
                        continue
                    if frame_type == b"Z":
                        if len(frame_payload) > _MAX_RUNTIME_RESULT_BYTES:
                            raise SandboxControllerProtocolError("Runtime result exceeds output limit")
                        return frame_payload
                    if frame_type == b"X":
                        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_FAILED")
                    raise SandboxControllerProtocolError("Controller returned an unexpected frame")
        except RuntimeError as error:
            if str(error) in {"SANDBOX_RUNTIME_EXECUTION_FAILED", "SANDBOX_RUNTIME_EXECUTION_UNKNOWN"}:
                raise
            raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN") from None
        except Exception:  # noqa: BLE001 - never return WebSocket or Docker details
            raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN") from None
        finally:
            with self._active_lock:
                self._active_sockets.pop(handle.opaque_ref, None)

    def _json_request(self, method: str, path: str, value: dict[str, Any] | None = None) -> dict[str, Any]:
        body = json.dumps(value, separators=(",", ":")).encode() if value is not None else None
        _status, response, _headers = self._request(method, path, body=body)
        try:
            decoded = json.loads(response)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise RuntimeError("SANDBOX_CONTROLLER_INVALID_RESPONSE") from error
        if not isinstance(decoded, dict):
            raise TypeError("SANDBOX_CONTROLLER_INVALID_RESPONSE")
        return decoded

    def _runtime_url(self, handle: SandboxHandle) -> str:
        if self._base_url.startswith("https://"):
            return "wss://" + self._base_url.removeprefix("https://") + f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/runtime"
        return "ws://" + self._base_url.removeprefix("http://") + f"/v1/sandboxes/{quote(handle.opaque_ref, safe='')}/runtime"

    def _execution_slot_runtime_url(self, slot: SandboxExecutionSlot) -> str:
        path = f"/v1/execution-slots/{quote(slot.opaque_ref, safe='')}/runtime"
        if self._base_url.startswith("https://"):
            return "wss://" + self._base_url.removeprefix("https://") + path
        return "ws://" + self._base_url.removeprefix("http://") + path

    @staticmethod
    def _validate_handle(handle: SandboxHandle) -> None:
        if (
            not isinstance(handle, SandboxHandle)
            or handle.provider_kind != "DOCKER"
            or _REMOTE_REF.fullmatch(handle.opaque_ref) is None
            or not re.fullmatch(r"[a-z2-7]{26}", handle.sandbox_instance_id)
        ):
            raise ValueError("sandbox handle does not belong to the remote Docker Provider")

    @staticmethod
    def _validate_execution_slot(slot: SandboxExecutionSlot) -> None:
        if (
            not isinstance(slot, SandboxExecutionSlot)
            or _REMOTE_REF.fullmatch(slot.opaque_ref) is None
            or not re.fullmatch(r"[a-z2-7]{26}", slot.sandbox_instance_id)
            or not re.fullmatch(r"[a-z2-7]{26}", slot.run_id)
        ):
            raise ValueError("execution slot does not belong to the remote Docker Provider")


def _scope_payload(mount) -> dict[str, Any]:
    return {
        "workspace_id": mount.workspace_id,
        "allowed_extensions": list(mount.allowed_extensions),
        "max_file_bytes": mount.max_file_bytes,
        "max_files": mount.max_files,
        "max_total_bytes": mount.max_total_bytes,
    }


def _capabilities_from_mapping(value: Any) -> SandboxProviderCapabilities:
    if not isinstance(value, dict):
        raise TypeError("Sandbox Controller capabilities are missing")
    return SandboxProviderCapabilities(
        provider_kind="DOCKER",
        runtime_classes=tuple(str(item) for item in value["runtime_classes"]),
        persistent_workspace_mount=bool(value["persistent_workspace_mount"]),
        persistent_runtime_session_home=bool(value.get("persistent_runtime_session_home", False)),
        network_policy=bool(value["network_policy"]),
        resource_limits=bool(value["resource_limits"]),
        supports_reuse=bool(value["supports_reuse"]),
        runtime_execution=bool(value["runtime_execution"]),
        supported_network_policies=tuple(str(item) for item in value["supported_network_policies"]),
        concurrent_isolated_execution=bool(value.get("concurrent_isolated_execution", False)),
        max_concurrent_slots=int(value.get("max_concurrent_slots", 1)),
        concurrent_workspace_access=bool(value.get("concurrent_workspace_access", False)),
        per_run_model_egress=bool(value.get("per_run_model_egress", False)),
        concurrent_total_cpu_millis=int(value.get("concurrent_total_cpu_millis", 0)),
        concurrent_total_memory_mb=int(value.get("concurrent_total_memory_mb", 0)),
        concurrent_total_pids=int(value.get("concurrent_total_pids", 0)),
        concurrent_pids_per_slot=int(value.get("concurrent_pids_per_slot", 128)),
    )
