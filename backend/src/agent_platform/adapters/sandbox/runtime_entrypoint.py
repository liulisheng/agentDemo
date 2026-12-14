"""sandbox Runtime 固定入口；stdin 承载单次请求，stdout 只返回标准 RuntimeResult。"""

from __future__ import annotations

import io
import os
import sys
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_platform.adapters.sandbox.model_relay import (
    SandboxModelRelay,
    SandboxModelRelayServer,
)
from agent_platform.adapters.sandbox.runtime_protocol import (
    SandboxRuntimeEnvelope,
    SandboxRuntimeProtocolError,
    decode_runtime_envelope,
    encode_runtime_result,
    read_runtime_frame,
    write_runtime_frame,
)
from agent_platform.adapters.sandbox.workspace import SandboxWorkspaceProvider
from agent_platform.ports.runtime import RuntimeResult


def _prepare_workspaces(envelope: SandboxRuntimeEnvelope, provider: SandboxWorkspaceProvider) -> None:
    request = envelope.request
    platform_id = request.metadata.get("platform_id", "")
    tenant_id = request.metadata.get("tenant_id", "")
    accesses = tuple(request.authorized_workspaces)
    if accesses:
        authorized_ids = {item.workspace_id for item in accesses}
        provider.retain_authorized_workspaces(authorized_ids)
        for item in accesses:
            provider.root_for_id(platform_id, tenant_id, item.workspace_id)
            provider.prepare_lease(
                platform_id,
                tenant_id,
                item.workspace_id,
                item.fencing_token,
                expires_at=datetime.fromtimestamp(item.lease_expires_at, UTC),
            )
        return

    # 兼容无挂载请求：复用的 Sandbox 不得残留前一 Run 的任何 Conversation 文件。
    workspace_id = request.workspace_ref
    provider.retain_authorized_workspaces({workspace_id} if workspace_id is not None else set())
    if workspace_id is None:
        return
    provider.root_for_id(platform_id, tenant_id, workspace_id)
    if request.workspace_fencing_token is None:
        raise ValueError("sandbox Workspace requires a fencing token")
    provider.prepare_lease(
        platform_id,
        tenant_id,
        workspace_id,
        request.workspace_fencing_token,
        expires_at=datetime.now(UTC) + timedelta(seconds=envelope.timeout_seconds + 30),
    )


def main() -> int:
    """仅加载固定 Harness 适配器；模型出站通过 Worker IPC，不让沙箱持有密钥。"""

    protocol_stdout = sys.stdout.buffer
    relay: SandboxModelRelay | None = None
    relay_server: SandboxModelRelayServer | None = None
    try:
        frame_type, payload = read_runtime_frame(sys.stdin.buffer, max_bytes=32 * 1024 * 1024)
        if frame_type != b"I":
            raise ValueError("sandbox Runtime requires an init frame")
        envelope = decode_runtime_envelope(payload)
        request = envelope.request
        # 目前 Sandbox MCP command/cwd 还没有受限镜像映射，运行时禁止静默改回 Worker 执行。
        if request.mcp_servers:
            raise ValueError("sandbox MCP process mapping is not configured")
        os.environ.pop("AGENT_PLATFORM_DEEPSEEK_LOCAL_CONFIG", None)
        os.environ["AGENT_PLATFORM_MCP_ALLOWED_COMMANDS"] = "[]"
        os.environ["AGENT_PLATFORM_MCP_ALLOWED_WORKING_DIRECTORY_ROOTS"] = "[]"

        if envelope.model_proxy_enabled:
            route = request.model_route_snapshot
            if route is None or route.secret_ref is not None:
                raise ValueError("sandbox model route must not contain a SecretRef")
            relay = SandboxModelRelay(sys.stdin.buffer, protocol_stdout)
            relay_server = SandboxModelRelayServer(relay)
            request = replace(
                request,
                model_route_snapshot=replace(route, endpoint=relay_server.endpoint),
                metadata={**request.metadata, "sandbox_model_proxy": "1"},
            )
        elif request.model_route_snapshot is not None:
            raise ValueError("sandbox ModelRoute requires a Worker egress proxy")

        workspace_provider = SandboxWorkspaceProvider()
        _prepare_workspaces(envelope, workspace_provider)

        # 延迟导入完整 API 装配器，避免引入 Worker 数据仓储或在沙箱连数据库。
        with redirect_stdout(io.StringIO()):
            from agent_platform.api.app import _build_runtime_adapter

            runtime = _build_runtime_adapter("deepseek", Path("/runtime-home"), workspace_provider)
            # 本进程已在 Provider 容器中；清除远端路由引用，避免递归调用 Worker 侧执行器。
            result = runtime.run(
                replace(
                    request,
                    sandbox_ref=None,
                    sandbox_provider_kind=None,
                    sandbox_instance_id=None,
                )
            )
        if not isinstance(result, RuntimeResult):
            raise TypeError("sandbox runtime returned an invalid result")
        if relay_server is not None:
            relay_server.close()
            relay_server = None
        if relay is not None:
            relay.close()
            relay = None
        write_runtime_frame(protocol_stdout, b"Z", encode_runtime_result(result))
        return 0
    except Exception:  # noqa: BLE001 — 不回显可能包含正文/凭据的 SDK 异常
        # Provider 只看到稳定错误帧；请求正文和上游错误不写 stdout/stderr。
        try:
            write_runtime_frame(protocol_stdout, b"X", b"SANDBOX_RUNTIME_EXECUTION_FAILED")
        except (BrokenPipeError, OSError, SandboxRuntimeProtocolError):
            # Provider pipe 已关闭时保持静默，不回退或打印异常内容。
            return 1
        return 0
    finally:
        if relay_server is not None:
            relay_server.close()
        if relay is not None:
            relay.close()


if __name__ == "__main__":
    raise SystemExit(main())
