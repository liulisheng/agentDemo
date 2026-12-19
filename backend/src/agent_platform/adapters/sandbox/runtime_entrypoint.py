"""sandbox Runtime 固定入口；stdin 承载单次请求，stdout 只返回标准 RuntimeResult。"""

from __future__ import annotations

import io
import os
import re
import subprocess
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

    if (
        os.environ.get("AGENT_PLATFORM_SLOT_PID_FILE")
        and os.environ.get("AGENT_PLATFORM_SLOT_GROUP_LEADER") != "1"
    ):
        # docker exec 的入口进程本身可能已是 process-group leader，不能再次 setsid。
        # 由固定 Python 入口派生 session leader，保证 fencing PID 精确指向可独立取消的 Run 进程组。
        child_environment = dict(os.environ)
        child_environment["AGENT_PLATFORM_SLOT_GROUP_LEADER"] = "1"
        try:
            child = subprocess.Popen(
                (sys.executable, "-m", "agent_platform.adapters.sandbox.runtime_entrypoint"),
                env=child_environment,
                start_new_session=True,
                stderr=subprocess.DEVNULL,
            )
            return child.wait()
        except OSError:
            return 1

    protocol_stdout = sys.stdout.buffer
    relay: SandboxModelRelay | None = None
    relay_server: SandboxModelRelayServer | None = None
    pid_file_value = os.environ.get("AGENT_PLATFORM_SLOT_PID_FILE", "")
    active_file_value = os.environ.get("AGENT_PLATFORM_SLOT_ACTIVE_FILE", "")
    pid_file: Path | None = None
    if pid_file_value:
        candidate = Path(pid_file_value)
        active_candidate = Path(active_file_value)
        if candidate.parent != Path("/run/agent-platform-slots") or re.fullmatch(
            r"[a-z2-7]{26}-[1-9][0-9]*\.pid", candidate.name
        ) is None or active_candidate != candidate.with_suffix(".active"):
            return 1
        pid_file = candidate
        # 子进程由 start_new_session 创建，确认其 PID/PGID 相同后才发布取消句柄。
        if os.getsid(0) != os.getpid():
            return 1
        try:
            descriptor = os.open(pid_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError:
            return 1
        with os.fdopen(descriptor, "w", encoding="ascii") as stream:
            stream.write(str(os.getpid()))
        # stop 先删除 active 标记；迟到启动的进程发现围栏已撤销后立即退出。
        if not active_candidate.is_file():
            pid_file.unlink(missing_ok=True)
            return 1
    runtime_home = Path(os.environ.get("AGENT_PLATFORM_RUNTIME_HOME", "/runtime-home"))
    try:
        runtime_home.resolve().relative_to(Path("/runtime-home").resolve())
    except ValueError:
        if pid_file is not None:
            pid_file.unlink(missing_ok=True)
        return 1
    runtime_home.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(runtime_home)
    temp_dir = os.environ.get("TMPDIR")
    if temp_dir:
        Path(temp_dir).mkdir(parents=True, exist_ok=True)
    stage = "DECODE_INPUT"
    try:
        frame_type, payload = read_runtime_frame(sys.stdin.buffer, max_bytes=32 * 1024 * 1024)
        if frame_type != b"I":
            raise ValueError("sandbox Runtime requires an init frame")
        envelope = decode_runtime_envelope(payload)
        request = envelope.request
        stage = "VALIDATE_RUNTIME_CAPABILITIES"
        # 目前 Sandbox MCP command/cwd 还没有受限镜像映射，运行时禁止静默改回 Worker 执行。
        if request.mcp_servers:
            raise ValueError("sandbox MCP process mapping is not configured")
        os.environ.pop("AGENT_PLATFORM_DEEPSEEK_LOCAL_CONFIG", None)
        os.environ["AGENT_PLATFORM_MCP_ALLOWED_COMMANDS"] = "[]"
        os.environ["AGENT_PLATFORM_MCP_ALLOWED_WORKING_DIRECTORY_ROOTS"] = "[]"

        if envelope.model_proxy_enabled:
            stage = "START_MODEL_RELAY"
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
        stage = "PREPARE_WORKSPACES"
        _prepare_workspaces(envelope, workspace_provider)

        # 延迟导入完整 API 装配器，避免引入 Worker 数据仓储或在沙箱连数据库。
        with redirect_stdout(io.StringIO()):
            stage = "INITIALIZE_RUNTIME"
            from agent_platform.api.app import _build_runtime_adapter

            runtime = _build_runtime_adapter("deepseek", runtime_home, workspace_provider)
            # 本进程已在 Provider 容器中；清除远端路由引用，避免递归调用 Worker 侧执行器。
            stage = "EXECUTE_RUNTIME"
            result = runtime.run(
                replace(
                    request,
                    sandbox_ref=None,
                    sandbox_provider_kind=None,
                    sandbox_instance_id=None,
                    sandbox_execution_slot_ref=None,
                    sandbox_execution_slot_fencing_token=None,
                )
            )
        if not isinstance(result, RuntimeResult):
            raise TypeError("sandbox runtime returned an invalid result")
        stage = "ENCODE_RESULT"
        if relay_server is not None:
            relay_server.close()
            relay_server = None
        if relay is not None:
            relay.close()
            relay = None
        write_runtime_frame(protocol_stdout, b"Z", encode_runtime_result(result))
        return 0
    except Exception as error:  # noqa: BLE001 — 只回传稳定阶段码和异常类型，不回显正文/凭据/异常消息
        # Provider 只看到稳定错误帧；请求正文和上游错误不写 stdout/stderr。
        try:
            safe_stage = stage.encode("ascii", errors="ignore")[:64]
            error_type = type(error).__name__
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error_type) is None:
                error_type = "Exception"
            exit_code_match = re.search(r"exit code: (-?[0-9]+)", str(error))
            safe_exit_code = exit_code_match.group(1) if exit_code_match is not None else "none"
            write_runtime_frame(
                protocol_stdout,
                b"X",
                b"SANDBOX_RUNTIME_EXECUTION_FAILED:" + safe_stage + b":" + error_type.encode("ascii")
                + b":" + safe_exit_code.encode("ascii"),
            )
        except (BrokenPipeError, OSError, SandboxRuntimeProtocolError):
            # Provider pipe 已关闭时保持静默，不回退或打印异常内容。
            return 1
        return 0
    finally:
        if relay_server is not None:
            relay_server.close()
        if relay is not None:
            relay.close()
        if pid_file is not None:
            try:
                if pid_file.read_text(encoding="ascii").strip() == str(os.getpid()):
                    pid_file.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
