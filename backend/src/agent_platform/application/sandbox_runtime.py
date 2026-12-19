"""将固定 Run RuntimeRequest 送入已准备的 Sandbox Provider 执行。"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from threading import Event, RLock

from agent_platform.adapters.model_secrets import EnvironmentModelSecretProvider, ModelSecretError
from agent_platform.adapters.sandbox.runtime_protocol import (
    SandboxRuntimeEnvelope,
    SandboxRuntimeProtocolError,
    decode_runtime_result,
    encode_runtime_envelope,
)
from agent_platform.application.sandbox_model_egress import SandboxModelEgressLease
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.domain.common import DomainError
from agent_platform.domain.execution import RuntimeStatus, UsageRecord
from agent_platform.ports.runtime import (
    RuntimeCapabilities,
    RuntimeEvent,
    RuntimeRequest,
    RuntimeResult,
)
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxProviderState,
)

_logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _ActiveSandboxExecution:
    """保持当前 Provider 句柄和 Run egress lease，供用户取消时立即撤权。"""

    provider: object
    handle: SandboxHandle
    slot: SandboxExecutionSlot | None
    egress_lease: SandboxModelEgressLease
    cancel_requested: Event


class SandboxRuntimeExecutor:
    """只调用 Provider 固定入口；无沙箱引用时绝不自行回退到本地 Runtime。"""

    def __init__(
        self,
        model_secret_resolver: EnvironmentModelSecretProvider | None = None,
    ) -> None:
        self._registry: SandboxProviderRegistry | None = None
        self._model_secret_resolver = model_secret_resolver or EnvironmentModelSecretProvider()
        self._active: dict[str, _ActiveSandboxExecution] = {}
        self._lock = RLock()

    def configure_provider_registry(self, registry: SandboxProviderRegistry) -> None:
        """在 FastAPI/Worker 完成 Provider 装配后绑定后端注册表。"""

        self._registry = registry

    def run(self, request: RuntimeRequest) -> RuntimeResult:
        """验证 Provider/租约、短期解析凭据并通过 stdin 启动固定 Runtime 入口。"""

        if request.sandbox_ref is None or request.sandbox_provider_kind is None:
            raise DomainError("SANDBOX_RUNTIME_UNAVAILABLE", "隔离 Run 缺少已准备的 Sandbox 实例")
        if not request.sandbox_instance_id:
            raise DomainError("SANDBOX_RUNTIME_UNAVAILABLE", "隔离 Run 缺少 Sandbox 实例标识")
        if request.mcp_servers:
            # 当前 Sandbox 镜像还没有经过审计的 MCP command/cwd 映射，不能沿用 Worker 路径。
            raise DomainError("SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED", "当前沙箱没有已验收的 MCP 执行映射")
        if self._registry is None:
            raise DomainError("SANDBOX_RUNTIME_UNAVAILABLE", "Sandbox Runtime Provider 未装配")

        provider = self._registry.get(request.sandbox_provider_kind)
        runtime_class = request.metadata.get("sandbox_runtime_class", "default")
        if provider is None:
            raise DomainError("SANDBOX_RUNTIME_UNAVAILABLE", "Sandbox Runtime Provider 未注册")
        availability = provider.availability(runtime_class)
        if (
            availability.state is not SandboxProviderState.AVAILABLE
            or not availability.capabilities.runtime_execution
        ):
            raise DomainError(
                "SANDBOX_RUNTIME_UNAVAILABLE",
                "Provider 尚未通过 Run Runtime 执行验收",
                {"provider_kind": request.sandbox_provider_kind, "runtime_class": runtime_class},
            )

        handle = SandboxHandle(
            provider_kind=request.sandbox_provider_kind,
            opaque_ref=request.sandbox_ref,
            sandbox_instance_id=request.sandbox_instance_id,
        )
        if provider.inspect(handle) is not SandboxProviderState.RUNNING:
            raise DomainError("SANDBOX_STATE_UNKNOWN", "Sandbox 状态无法确认")
        slot = None
        if request.sandbox_execution_slot_ref is not None:
            slot = SandboxExecutionSlot(
                sandbox_instance_id=request.sandbox_instance_id,
                run_id=request.run_id,
                opaque_ref=request.sandbox_execution_slot_ref,
                fencing_token=request.sandbox_execution_slot_fencing_token or 0,
            )

        snapshot = request.model_route_snapshot
        if snapshot is None:
            raise DomainError(
                "ENGINE_CONFIGURATION_REQUIRED",
                "隔离 Run 必须固定 ModelRoute，不能使用 Worker 默认模型凭据",
            )
        secret = ""
        if snapshot is not None and snapshot.secret_ref is not None:
            try:
                secret = self._model_secret_resolver.resolve(snapshot.secret_ref)
            except ModelSecretError as error:
                raise DomainError(
                    "ENGINE_CONFIGURATION_REQUIRED",
                    "Run 模型凭据无法解析",
                    {"model_route_id": snapshot.route_id},
                ) from error

        timeout = request.runtime_options.timeout_seconds if request.runtime_options else None
        timeout = timeout or 300
        timeout = max(1, min(timeout, 3600))
        egress_lease = SandboxModelEgressLease(snapshot, secret, timeout_seconds=timeout)
        execution_key = request.session_ref or request.run_id
        active = _ActiveSandboxExecution(provider, handle, slot, egress_lease, Event())
        with self._lock:
            if execution_key in self._active:
                egress_lease.close()
                raise DomainError("SANDBOX_SESSION_BUSY", "同一 Harness Session 已有活动沙箱 Run")
            self._active[execution_key] = active
        try:
            sandbox_route = replace(
                snapshot,
                endpoint="http://127.0.0.1:18180/v1",
                secret_ref=None,
            )
            sandbox_request = replace(
                request,
                model_route_snapshot=sandbox_route,
                sandbox_execution_slot_ref=None,
                sandbox_execution_slot_fencing_token=None,
            )
            payload = encode_runtime_envelope(
                SandboxRuntimeEnvelope(
                    request=sandbox_request,
                    timeout_seconds=timeout,
                    model_proxy_enabled=True,
                )
            )
            if slot is None:
                result_bytes = provider.execute_runtime(
                    handle,
                    payload,
                    timeout_seconds=timeout,
                    on_model_egress=egress_lease.forward,
                )
            else:
                result_bytes = provider.execute_slot(
                    slot,
                    payload,
                    timeout_seconds=timeout,
                    on_model_egress=egress_lease.forward,
                )
            result = decode_runtime_result(result_bytes)
            if result.status is RuntimeStatus.UNKNOWN:
                self._log_unknown_result(request, egress_lease, "runtime_result_unknown")
            return result
        except RuntimeError as error:
            if active.cancel_requested.is_set():
                return self._cancelled_result(request)
            # Provider 只抛稳定类别；不把 subprocess stderr、prompt 或密钥传入 API/审计。
            code = str(error)
            prefix = "SANDBOX_RUNTIME_EXECUTION_FAILED:"
            if code.startswith(prefix):
                stage_parts = code[len(prefix):].split(":", 1)
                stage = stage_parts[0]
                detail_parts = stage_parts[1].split(":", 1) if len(stage_parts) > 1 else []
                error_type = detail_parts[0] if detail_parts else ""
                exit_code = detail_parts[1] if len(detail_parts) > 1 else ""
                if re.fullmatch(r"[A-Z_]{1,64}", stage):
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error_type):
                        if re.fullmatch(r"-?[0-9]+|none", exit_code):
                            _logger.warning(
                                "Sandbox Runtime 固定入口失败 stage=%s error_type=%s exit_code=%s",
                                stage, error_type, exit_code,
                            )
                        else:
                            _logger.warning("Sandbox Runtime 固定入口失败 stage=%s error_type=%s", stage, error_type)
                    else:
                        _logger.warning("Sandbox Runtime 固定入口失败 stage=%s", stage)
                code = "SANDBOX_RUNTIME_EXECUTION_FAILED"
            elif code == "SANDBOX_RUNTIME_EXECUTION_UNKNOWN":
                self._log_unknown_result(request, egress_lease, "provider_transport_unknown")
            if code not in {"SANDBOX_RUNTIME_EXECUTION_FAILED", "SANDBOX_RUNTIME_EXECUTION_UNKNOWN"}:
                code = "SANDBOX_RUNTIME_EXECUTION_FAILED"
            raise DomainError(code, "Sandbox Runtime 执行失败或结果未知") from error
        except SandboxRuntimeProtocolError as error:
            self._log_unknown_result(request, egress_lease, "runtime_protocol_error")
            raise DomainError("SANDBOX_RUNTIME_PROTOCOL_ERROR", "Sandbox Runtime 响应格式无效") from error
        finally:
            egress_lease.close()
            with self._lock:
                if self._active.get(execution_key) is active:
                    self._active.pop(execution_key, None)

    @staticmethod
    def _log_unknown_result(
        request: RuntimeRequest,
        egress_lease: SandboxModelEgressLease,
        boundary: str,
    ) -> None:
        """仅记录 Run 引用和出站计数，帮助区分模型代理与 Runtime 回执边界。"""

        diagnostics = egress_lease.diagnostic_snapshot()
        _logger.warning(
            "Sandbox Run 结果待确认 run_id=%s boundary=%s model_egress_requests=%s "
            "last_http_status=%s egress_transport_error_type=%s",
            request.run_id,
            boundary,
            diagnostics["request_count"],
            diagnostics["last_http_status"],
            diagnostics["transport_error_type"],
        )

    def cancel(self, session_ref: str) -> bool:
        """先关闭本次 egress lease，再停止沙箱使 Provider stdin/stdout Runtime 退出。"""

        with self._lock:
            active = self._active.get(session_ref)
            if active is None:
                return False
            active.cancel_requested.set()
            active.egress_lease.close()
        try:
            if active.slot is not None:
                active.provider.stop_execution_slot(active.slot)
                return active.provider.inspect_execution_slot(active.slot) is SandboxProviderState.STOPPED
            active.provider.stop(active.handle)
            return active.provider.inspect(active.handle) is SandboxProviderState.STOPPED
        except Exception:  # noqa: BLE001 — 未确认停止时由 Run Worker 围栏为 UNKNOWN 并销毁
            return False

    @staticmethod
    def _cancelled_result(request: RuntimeRequest) -> RuntimeResult:
        """确认容器进程已停后返回稳定 CANCELLED 结果，不保留任何凭据或正文。"""

        session_ref = request.session_ref or request.run_id
        return RuntimeResult(
            text="",
            status=RuntimeStatus.CANCELLED,
            runtime_session_ref=session_ref,
            runtime_result_ref="sandbox-runtime-cancelled",
            usage=UsageRecord(0, 0, 0),
            events=(
                RuntimeEvent(
                    "run_finished",
                    "RESULT",
                    {"status": RuntimeStatus.CANCELLED.value},
                ),
            ),
            capabilities=RuntimeCapabilities(cancellation=True),
        )
