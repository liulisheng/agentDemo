"""Provider 侧 Run Runtime IPC；只传递 RuntimeResult 和固定 ModelRoute 帧。"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from collections.abc import Callable, Sequence

from agent_platform.adapters.sandbox.runtime_protocol import (
    SandboxRuntimeProtocolError,
    decode_model_egress_request,
    encode_model_egress_response,
    read_runtime_frame,
    write_runtime_frame,
)
from agent_platform.ports.sandbox_provider import (
    SandboxModelEgressRequest,
    SandboxModelEgressResponse,
)

ModelEgressHandler = Callable[[SandboxModelEgressRequest], SandboxModelEgressResponse]


def execute_runtime_command(
    command: Sequence[str],
    payload: bytes,
    *,
    timeout_seconds: int,
    on_model_egress: ModelEgressHandler | None,
) -> bytes:
    """启动 Provider 固定入口，以有界帧转发固定路由模型请求，不暴露长期 Secret。"""

    try:
        process = subprocess.Popen(
            tuple(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
            start_new_session=True,
        )
    except OSError as error:
        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNAVAILABLE") from error

    deadline = time.monotonic() + timeout_seconds
    try:
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_FAILED")
        write_runtime_frame(process.stdin, b"I", payload)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("sandbox Runtime deadline exceeded")
            frame_type, frame_payload = read_runtime_frame(
                process.stdout,
                timeout_seconds=remaining,
            )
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
                    except Exception:  # noqa: BLE001 - egress errors must not expose route/Secret details
                        response = SandboxModelEgressResponse(
                            request.request_id,
                            502,
                            {"content-type": "application/json"},
                            b'{"error":{"type":"sandbox_model_proxy_error","message":"egress request failed"}}',
                        )
                if response.request_id != request.request_id:
                    raise SandboxRuntimeProtocolError("model egress correlation id mismatch")
                write_runtime_frame(
                    process.stdin,
                    b"R",
                    encode_model_egress_response(response),
                )
                continue
            if frame_type == b"Z":
                if len(frame_payload) > 4 * 1024 * 1024:
                    raise SandboxRuntimeProtocolError("Runtime result exceeds output limit")
                process.stdin.close()
                return frame_payload
            if frame_type == b"X":
                prefix = b"SANDBOX_RUNTIME_EXECUTION_FAILED:"
                if frame_payload.startswith(prefix):
                    parts = frame_payload[len(prefix):].decode("ascii", errors="ignore").split(":")
                    stage = parts[0]
                    if stage and all(character.isupper() or character == "_" for character in stage):
                        error_type = parts[1] if len(parts) > 1 else ""
                        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error_type):
                            exit_code = parts[2] if len(parts) > 2 else ""
                            if re.fullmatch(r"-?[0-9]+|none", exit_code):
                                raise RuntimeError(
                                    "SANDBOX_RUNTIME_EXECUTION_FAILED:" + stage + ":"
                                    + error_type + ":" + exit_code
                                )
                            raise RuntimeError(
                                "SANDBOX_RUNTIME_EXECUTION_FAILED:" + stage + ":" + error_type
                            )
                        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_FAILED:" + stage)
                raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_FAILED")
            raise SandboxRuntimeProtocolError("unexpected Provider Runtime frame")
    except (OSError, EOFError, TimeoutError, SandboxRuntimeProtocolError) as error:
        raise RuntimeError("SANDBOX_RUNTIME_EXECUTION_UNKNOWN") from error
    finally:
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        if process.stdin is not None:
            process.stdin.close()
        if process.stdout is not None:
            process.stdout.close()
