"""把目录部署、Session、Run、Runtime 和 Trace 串成最小同步闭环。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from threading import Event, Lock, Thread, get_ident

from agent_platform.application.catalog_service import CatalogService
from agent_platform.application.context import BusinessContextAssembler
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.engine_providers import (
    EngineProviderRegistry,
    validate_profile_worker_policy,
)
from agent_platform.application.raw_payload import LocalRawPayloadStore, RawPayloadPolicy
from agent_platform.application.reasoning_debug import (
    InMemoryReasoningDebugRepository,
    ReasoningPayloadRepository,
    ReasoningPolicyService,
)
from agent_platform.application.resolvers import AgentResolver, ResolvedAgent
from agent_platform.application.runtime_defaults import RuntimeDefaultsService
from agent_platform.application.sandbox_leases import (
    PreparedSandboxExecution,
    SandboxLeaseService,
    SandboxPreparation,
)
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.application.workspace_artifacts import WorkspaceArtifactCollector
from agent_platform.domain.catalog import (
    AuditEventRecord,
    Deployment,
    ExecutionProfile,
    LifecycleStatus,
    compute_tool_input_schema_sha256,
)
from agent_platform.domain.common import DomainError, generate_database_id
from agent_platform.domain.context import BusinessContextPolicy
from agent_platform.domain.conversations import ConversationMode, Message, MessageSource
from agent_platform.domain.deployment_runtime import DeploymentRuntimeConfig, RuntimeOptions
from agent_platform.domain.execution import RuntimeReference, RuntimeStatus, UsageRecord
from agent_platform.domain.execution_isolation import ExecutionIsolationMode, SandboxReuseScope
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.mcp import McpProfileStatus, McpRiskLevel, ToolApprovalRequest
from agent_platform.domain.model_routes import ModelRouteSnapshot
from agent_platform.domain.observability import (
    RunRecord,
    RunSnapshot,
    RunTimeline,
    SessionRecord,
    SpanType,
    TraceSpan,
)
from agent_platform.domain.reasoning_debug import (
    ReasoningCapture,
    ReasoningPayloadIndex,
    ReasoningPayloadStatus,
    ReasoningPolicy,
    ReasoningSegment,
    ReasoningView,
)
from agent_platform.domain.sandbox import SandboxInstance, sha256_scope_key
from agent_platform.ports.conversation_repository import ConversationRepository
from agent_platform.ports.execution_repository import (
    AssistantMessageRef,
    ExecutionRepository,
    QueuedRunSummary,
)
from agent_platform.ports.mcp import McpRepository
from agent_platform.ports.model_provider import ModelAuthorizationProvider
from agent_platform.ports.resource_center import ResourceCenterRepository
from agent_platform.ports.runtime import (
    RuntimeAdapter,
    RuntimeEmployeeContext,
    RuntimeEvent,
    RuntimeRequest,
    RuntimeResult,
    RuntimeWorkspaceAccess,
)
from agent_platform.ports.sandbox_provider import (
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProviderState,
    SandboxWorkspaceMount,
)
from agent_platform.ports.storage import ObjectStore, UploadRequest
from agent_platform.ports.workspaces import SandboxProfile

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class QueuedRunPage:
    """工作台个人队列的摘要页，不包含 Run 正文或运行凭据。"""

    items: tuple[QueuedRunSummary, ...]
    next_cursor: str | None
    total: int


class ControlPlaneService:
    """按 Session 固定的 EngineProvider 执行 Run，并保存租户级 Trace。"""

    def __init__(
        self,
        catalog: CatalogService,
        runtime: RuntimeAdapter,
        persistence: ExecutionRepository | None = None,
        object_store: ObjectStore | None = None,
        resource_center_repository: ResourceCenterRepository | None = None,
        mcp_repository: McpRepository | None = None,
        conversation_repository: ConversationRepository | None = None,
        conversation_lookup: ConversationService | None = None,
        model_authorization_provider: ModelAuthorizationProvider | None = None,
        runtime_defaults: RuntimeDefaultsService | None = None,
        engine_providers: EngineProviderRegistry | None = None,
        reasoning_policy_service: ReasoningPolicyService | None = None,
        reasoning_payload_repository: ReasoningPayloadRepository | None = None,
        workspace_service: ConversationWorkspaceService | None = None,
        workspace_artifact_collector: WorkspaceArtifactCollector | None = None,
        sandbox_lease_service: SandboxLeaseService | None = None,
        sandbox_provider_registry: SandboxProviderRegistry | None = None,
    ) -> None:
        self.catalog = catalog
        self.runtime = runtime
        self.persistence = persistence
        self.object_store = object_store
        self.mcp_repository = mcp_repository
        self.conversation_repository = conversation_repository
        self.conversation_lookup = conversation_lookup
        self.workspace_service = workspace_service
        self.workspace_artifact_collector = workspace_artifact_collector
        self.sandbox_lease_service = sandbox_lease_service
        self.sandbox_provider_registry = sandbox_provider_registry
        self.runtime_defaults = runtime_defaults
        self.engine_providers = engine_providers
        self.reasoning_payload_repository = reasoning_payload_repository or InMemoryReasoningDebugRepository()
        if reasoning_policy_service is None:
            reasoning_policy_service = ReasoningPolicyService(
                self.reasoning_payload_repository,
                object_store,
            )
        self.reasoning_policy_service = reasoning_policy_service
        self.reasoning_raw_store = LocalRawPayloadStore(object_store) if object_store is not None else None
        self.agent_resolver = AgentResolver(
            catalog,
            resource_center_repository,
            object_store=object_store,
            mcp_repository=mcp_repository,
            model_authorization_provider=model_authorization_provider,
            engine_providers=engine_providers,
        )
        self.context_assembler = BusinessContextAssembler(BusinessContextPolicy())
        self._sessions: dict[tuple[str, str, str], SessionRecord] = {}
        self._runs: dict[tuple[str, str, str], RunRecord] = {}
        self._spans: dict[str, list[TraceSpan]] = {}
        self._usage: dict[str, UsageRecord] = {}
        self._idempotency: dict[tuple[str, str, str, str], str] = {}
        self._local_submission_locks: dict[tuple[str, str, str, str], tuple[Lock, int]] = {}
        self._local_submission_locks_guard = Lock()

    @staticmethod
    def _scope(identity: IdentityContext, resource_id: str) -> tuple[str, str, str]:
        return identity.platform_id, identity.tenant_id, resource_id

    @staticmethod
    def _harness_home_id(identity: IdentityContext, session_id: str) -> str:
        """从租户身份和 Session ID 生成不含用户路径的稳定 Harness Home 摘要。"""
        return hashlib.sha256(
            f"{identity.platform_id}\0{identity.tenant_id}\0{session_id}".encode()
        ).hexdigest()

    @staticmethod
    def _harness_home_volume_id(identity: IdentityContext) -> str:
        """按用户固定持久卷，Session 状态分别保存在卷内摘要子目录。"""
        return hashlib.sha256(
            f"{identity.platform_id}\0{identity.tenant_id}\0user\0{identity.user_id}".encode()
        ).hexdigest()

    def _reasoning_policy(self, identity: IdentityContext) -> ReasoningPolicy:
        """新 Run 创建时读取一次策略，后续只使用快照，避免管理员更新影响运行中的 Run。"""

        return self.reasoning_policy_service.get(identity)

    def prepare_claimed_sandbox(
        self,
        identity: IdentityContext,
        run: RunRecord,
        *,
        worker_id: str,
    ) -> SandboxPreparation:
        """Runtime 出站前预留工作区和沙箱；队列繁忙时不启动 Run。"""
        policy = run.snapshot.execution_isolation_policy
        if policy.mode is ExecutionIsolationMode.TRUSTED_WORKER:
            return SandboxPreparation(sandbox_required=False)
        if self.sandbox_provider_registry is None or self.sandbox_lease_service is None:
            raise DomainError("SANDBOX_PROVIDER_UNAVAILABLE", "Sandbox Provider 未配置")
        resolved = self.sandbox_provider_registry.resolve(policy)
        if resolved is None:
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_PROVIDER_UNAVAILABLE",
                resource_type="sandbox_queue",
                resource_id=run.run_id,
                worker_id=worker_id,
            )
            raise DomainError(
                "SANDBOX_PROVIDER_UNAVAILABLE",
                "当前隔离策略没有已验收且可用的 Provider",
                {
                    "provider_kind": policy.provider_kind.value,
                    "runtime_class": policy.runtime_class,
                },
            )
        provider, provider_kind = resolved
        availability = provider.availability(policy.runtime_class)
        if not availability.capabilities.runtime_execution:
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_PROVIDER_UNAVAILABLE",
                resource_type="sandbox_queue",
                resource_id=run.run_id,
                worker_id=worker_id,
                provider_kind=provider_kind,
            )
            raise DomainError(
                "SANDBOX_PROVIDER_UNAVAILABLE",
                "Provider 仅完成生命周期接入，尚未把 Runtime 执行迁入沙箱",
                {"provider_kind": provider_kind},
            )
        if (
            run.snapshot.workspace_id is not None
            and not availability.capabilities.persistent_workspace_mount
        ):
            raise DomainError(
                "SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED",
                "当前沙箱 Provider 不支持 Conversation Workspace 同步",
                {"provider_kind": provider_kind, "capability": "persistent_workspace_mount"},
            )

        concurrency_owner = IdentityContext(
            identity.platform_id,
            identity.tenant_id,
            run.submitted_by_user_id or "",
            frozenset(),
            auth_source="worker-owner",
        )
        preferred_slots = int(
            self.sandbox_lease_service.repository.get_concurrency_preference(concurrency_owner)
        )
        provider_slot_limit = availability.capabilities.safe_slot_limit(policy)
        concurrent_slots_enabled = bool(
            policy.reuse_scope is SandboxReuseScope.PER_USER
            and availability.capabilities.concurrent_isolated_execution
            and availability.capabilities.persistent_runtime_session_home
            and availability.capabilities.concurrent_workspace_access
            and availability.capabilities.per_run_model_egress
            and provider_slot_limit > 0
        )
        slot_limit = min(preferred_slots, provider_slot_limit)

        workspace_lease = None
        workspace_leases: list[object] = []
        workspace_mounts: list[SandboxWorkspaceMount] = []
        runtime_workspace_accesses: list[RuntimeWorkspaceAccess] = []

        def release_workspace_reservations() -> None:
            """按获取顺序反向释放部分 Workspace 锁，避免配额排队时遗留写租约。"""

            if self.workspace_service is None:
                return
            for leased in reversed(workspace_leases):
                # sibling Run 只延长了宿主已有的 Workspace fence；不能用当前 Run 身份释放 owner 的租约。
                lease_run_id = leased.lease_run_id or run.run_id
                lease_worker_id = leased.lease_worker_id or worker_id
                if lease_run_id != run.run_id or lease_worker_id != worker_id:
                    continue
                try:
                    self.workspace_service.release_worker_lease(
                        identity,
                        leased.workspace_id,
                        run_id=lease_run_id,
                        worker_id=lease_worker_id,
                        fencing_token=leased.lease_fencing_token,
                    )
                except Exception as release_error:  # noqa: BLE001 - fencing expires and reclaimer repairs failures
                    _logger.warning(
                        "释放 Sandbox Workspace lease 失败 workspace=%s error_type=%s",
                        leased.workspace_id,
                        type(release_error).__name__,
                    )
            workspace_leases.clear()

        if (
            self.workspace_service is not None
            and run.status is RuntimeStatus.STARTING
            and run.started_at is None
            and callable(getattr(self.persistence, "is_run_lease_current", None))
            and self.persistence.is_run_lease_current(
                identity, run.run_id, worker_id, run.fencing_token,
            )
        ):
            # 只在新 Worker 已持有最新 Run fence 且尚未启动 Runtime 时接管同 Run 旧 Worker 锁。
            self.workspace_service.release_superseded_run_leases(
                identity, run.run_id, worker_id,
            )

        if run.snapshot.workspace_id is not None:
            if self.workspace_service is None or run.snapshot.conversation_id is None:
                raise DomainError("WORKSPACE_UNAVAILABLE", "Run 缺少可授权的 Conversation 工作区")
            if run.submitted_by_user_id is None:
                raise DomainError("WORKSPACE_UNAVAILABLE", "Run 缺少可信 Workspace owner")
            # PER_USER 的目录列表基于提交者 participant 记录，不使用 Worker user_id 或 client 参数。
            owner_identity = IdentityContext(
                identity.platform_id,
                identity.tenant_id,
                run.submitted_by_user_id,
                frozenset(),
                auth_source="worker-owner",
            )
            participant_workspaces = self.workspace_service.list_authorized_participant_workspaces(
                owner_identity
            )
            by_workspace_id = {
                access.workspace.workspace_id: access for access in participant_workspaces
            }
            current_access = by_workspace_id.get(run.snapshot.workspace_id)
            if current_access is None or current_access.workspace.conversation_id != run.snapshot.conversation_id:
                raise DomainError("RESOURCE_NOT_FOUND", "Run Workspace 不属于当前用户")
            selected_accesses = (
                participant_workspaces
                if policy.reuse_scope is SandboxReuseScope.PER_USER
                else (current_access,)
            )
            timeout = run.snapshot.runtime_options.timeout_seconds or policy.max_execution_seconds
            try:
                for access in sorted(
                    selected_accesses,
                    key=lambda item: item.workspace.workspace_id,
                ):
                    workspace = access.workspace
                    is_current = workspace.workspace_id == run.snapshot.workspace_id
                    operations = (
                        run.snapshot.workspace_operations
                        if is_current
                        else access.profile.file_operations or ()
                    )
                    extensions = (
                        run.snapshot.workspace_allowed_extensions
                        if is_current
                        else access.profile.allowed_extensions
                    )
                    max_file_bytes = (
                        run.snapshot.workspace_max_file_bytes
                        if is_current and run.snapshot.workspace_max_file_bytes is not None
                        else access.profile.max_file_bytes
                    )
                    max_files = (
                        run.snapshot.workspace_max_files
                        if is_current and run.snapshot.workspace_max_files is not None
                        else access.profile.max_files
                    )
                    max_total_bytes = (
                        run.snapshot.workspace_max_total_bytes
                        if is_current and run.snapshot.workspace_max_total_bytes is not None
                        else access.profile.max_total_bytes
                    )
                    leased = None
                    if (
                        concurrent_slots_enabled
                        and self.persistence is not None
                        and self.sandbox_lease_service.slot_repository is not None
                    ):
                        try:
                            current_workspace_lease = self.workspace_service.get_workspace(
                                identity, workspace.workspace_id,
                            )
                            owner_run_id = current_workspace_lease.lease_run_id
                            owner_worker_id = current_workspace_lease.lease_worker_id
                            if (
                                current_workspace_lease.status.value == "LEASED"
                                and owner_run_id is not None
                                and owner_worker_id is not None
                                and self.sandbox_lease_service.slot_repository.has_active_run(
                                    identity, owner_run_id,
                                )
                            ):
                                owner_run = self.persistence.get_run(identity, owner_run_id)
                                if (
                                    owner_run.submitted_by_user_id == run.submitted_by_user_id
                                    and owner_run.status in {
                                        RuntimeStatus.STARTING, RuntimeStatus.RUNNING, RuntimeStatus.CANCELLING,
                                    }
                                    and owner_run.snapshot.execution_isolation_policy.reuse_scope is SandboxReuseScope.PER_USER
                                    and owner_run.snapshot.sandbox_scope_key_hash == run.snapshot.sandbox_scope_key_hash
                                    and owner_run.snapshot.sandbox_policy_fingerprint == run.snapshot.sandbox_policy_fingerprint
                                ):
                                    leased = self.workspace_service.extend_shared_worker_lease(
                                        identity,
                                        workspace.workspace_id,
                                        owner_run_id=owner_run_id,
                                        owner_worker_id=owner_worker_id,
                                        fencing_token=current_workspace_lease.lease_fencing_token,
                                        ttl_seconds=min(max(timeout, 1), 3600),
                                    )
                        except DomainError as error:
                            if error.code not in {"RESOURCE_NOT_FOUND", "AUTHORIZATION_DENIED"}:
                                raise
                    if leased is None:
                        leased = self.workspace_service.acquire_worker_lease(
                            identity,
                            workspace.workspace_id,
                            conversation_id=workspace.conversation_id,
                            run_id=run.run_id,
                            worker_id=worker_id,
                            ttl_seconds=min(max(timeout, 1), 3600),
                        )
                    workspace_leases.append(leased)
                    workspace_lease = leased if is_current else workspace_lease
                    lease_expiry = leased.lease_expires_at
                    if lease_expiry is None:
                        raise DomainError("WORKSPACE_LEASE_INVALID", "Workspace lease 缺少过期时间")
                    workspace_mounts.append(
                        SandboxWorkspaceMount(
                            workspace_root=access.root,
                            workspace_id=workspace.workspace_id,
                            allowed_extensions=tuple(extensions),
                            max_file_bytes=max_file_bytes,
                            max_files=max_files,
                            max_total_bytes=max_total_bytes,
                            conversation_title=access.conversation_title,
                            conversation_id=workspace.conversation_id,
                            workspace_profile_id=workspace.workspace_profile_id,
                            workspace_profile_version=workspace.workspace_profile_version,
                            operations=tuple(operations),
                            fencing_token=leased.lease_fencing_token,
                            lease_expires_at=lease_expiry.timestamp(),
                        )
                    )
                    runtime_workspace_accesses.append(
                        RuntimeWorkspaceAccess(
                            workspace_id=workspace.workspace_id,
                            conversation_id=workspace.conversation_id,
                            conversation_title=access.conversation_title,
                            workspace_profile_id=workspace.workspace_profile_id,
                            workspace_profile_version=workspace.workspace_profile_version,
                            operations=tuple(operations),
                            allowed_extensions=tuple(extensions),
                            max_file_bytes=max_file_bytes,
                            max_files=max_files,
                            max_total_bytes=max_total_bytes,
                            fencing_token=leased.lease_fencing_token,
                            lease_expires_at=lease_expiry.timestamp(),
                        )
                    )
            except DomainError as error:
                release_workspace_reservations()
                if error.code in {"WORKSPACE_LEASE_HELD", "WORKSPACE_LEASE_CONFLICT"}:
                    self._record_sandbox_audit(
                        identity,
                        run,
                        "SANDBOX_RUN_QUEUED",
                        resource_type="sandbox_queue",
                        resource_id=run.run_id,
                        worker_id=worker_id,
                        queue_reason="WORKSPACE_SCOPE_BUSY",
                    )
                    return SandboxPreparation(
                        sandbox_required=True,
                        queue_reason="WORKSPACE_SCOPE_BUSY",
                    )
                raise
            except Exception:
                release_workspace_reservations()
                raise

        try:
            grant = self.sandbox_lease_service.acquire(
                identity,
                policy,
                submitted_by_user_id=run.submitted_by_user_id or "",
                conversation_id=run.snapshot.conversation_id,
                run_id=run.run_id,
                worker_id=worker_id,
                provider_kind=provider_kind,
                share_running=concurrent_slots_enabled,
            )
        except Exception:
            # acquire 可因存储异常失败；此前获取的 Workspace 部分租约仍属于本 Run，需按 fence 释放。
            release_workspace_reservations()
            raise
        if grant.instance is None:
            release_workspace_reservations()
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_RUN_QUEUED",
                resource_type="sandbox_queue",
                resource_id=run.run_id,
                worker_id=worker_id,
                queue_reason=grant.queue_reason or "SANDBOX_QUOTA_REACHED",
                provider_kind=provider_kind,
            )
            return SandboxPreparation(
                sandbox_required=True,
                queue_reason=grant.queue_reason or "SANDBOX_QUOTA_REACHED",
            )
        instance = grant.instance

        def build_launch_spec(host: SandboxInstance) -> SandboxLaunchSpec:
            """为该 Run 生成受策略约束的执行上下文，即使宿主已复用也不复用旧 Run 参数。"""
            current_mount = next(
                (mount for mount in workspace_mounts if mount.workspace_id == run.snapshot.workspace_id),
                None,
            )
            image_ref = os.environ.get("AGENT_PLATFORM_SANDBOX_IMAGE", "")
            if provider_kind == "FAKE":
                image_ref = "fake/runtime@sha256:" + ("0" * 64)
            return SandboxLaunchSpec(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                sandbox_instance_id=host.sandbox_instance_id,
                run_id=run.run_id,
                policy=policy,
                profile=SandboxProfile(
                    profile_id=f"run-{run.run_id}",
                    network_policy=policy.network_policy,
                    cpu_limit=max(1, (
                        min(
                            policy.cpu_limit_millis * slot_limit,
                            availability.capabilities.concurrent_total_cpu_millis,
                        ) if concurrent_slots_enabled else policy.cpu_limit_millis
                    ) // 1000),
                    memory_mb=(
                        min(
                            policy.memory_limit_mb * slot_limit,
                            availability.capabilities.concurrent_total_memory_mb,
                        ) if concurrent_slots_enabled else policy.memory_limit_mb
                    ),
                ),
                image_ref=image_ref,
                runtime_home_id=self._harness_home_id(identity, run.session_id),
                runtime_home_volume_id=self._harness_home_volume_id(identity),
                host_pids_limit=(
                    min(
                        availability.capabilities.concurrent_total_pids,
                        availability.capabilities.concurrent_pids_per_slot * slot_limit,
                    ) if concurrent_slots_enabled else None
                ),
                workspace_root=current_mount.workspace_root if current_mount is not None else None,
                workspace_id=run.snapshot.workspace_id,
                workspace_allowed_extensions=run.snapshot.workspace_allowed_extensions,
                workspace_max_file_bytes=run.snapshot.workspace_max_file_bytes or 10 * 1024 * 1024,
                workspace_max_files=run.snapshot.workspace_max_files or 100,
                workspace_max_total_bytes=run.snapshot.workspace_max_total_bytes or 100 * 1024 * 1024,
                authorized_workspaces=tuple(workspace_mounts),
                authorized_workspace_ids=tuple(mount.workspace_id for mount in workspace_mounts),
                slot_cpu_limit_millis=(
                    min(
                        policy.cpu_limit_millis,
                        availability.capabilities.concurrent_total_cpu_millis // slot_limit,
                    ) if concurrent_slots_enabled else None
                ),
                slot_memory_limit_mb=(
                    min(
                        policy.memory_limit_mb,
                        availability.capabilities.concurrent_total_memory_mb // slot_limit,
                    ) if concurrent_slots_enabled else None
                ),
                slot_pids_limit=(
                    min(
                        availability.capabilities.concurrent_pids_per_slot,
                        availability.capabilities.concurrent_total_pids // slot_limit,
                    ) if concurrent_slots_enabled else None
                ),
            )

        def start_concurrent_slot(
            host: SandboxInstance, handle: SandboxHandle, launch_spec: SandboxLaunchSpec
        ) -> tuple[object, SandboxExecutionSlot] | None:
            """claim→启动→绑定逐 Run 槽位，任何不确定清理都保留租约。"""
            slot_lease = self.sandbox_lease_service.claim_execution_slot(
                identity, host, run_id=run.run_id, session_id=run.session_id,
                worker_id=worker_id, owner_user_id=run.submitted_by_user_id or "",
                max_slots=slot_limit,
                lease_seconds=policy.max_execution_seconds + 30,
                authorized_workspace_ids=launch_spec.authorized_workspace_ids,
            )
            if slot_lease is None:
                state, _ = self.sandbox_lease_service.idle_shared_host_if_empty(
                    identity, host.sandbox_instance_id, idle_ttl_seconds=policy.idle_ttl_seconds,
                )
                if state == "STOPPING":
                    provider.stop(handle)
                    provider.destroy(handle)
                    self.sandbox_lease_service.mark_stopped(identity, host)
                return None
            try:
                execution_slot = provider.start_execution_slot(
                    handle, launch_spec, fencing_token=slot_lease.fencing_token,
                )
                if not self.sandbox_lease_service.bind_execution_slot(
                    identity, slot_lease, worker_id=worker_id,
                    provider_slot_ref=execution_slot.opaque_ref,
                ):
                    provider.stop_execution_slot(execution_slot)
                    if provider.inspect_execution_slot(execution_slot) is SandboxProviderState.STOPPED:
                        self.sandbox_lease_service.release_execution_slot(
                            identity, slot_lease, worker_id=worker_id,
                            idle_ttl_seconds=policy.idle_ttl_seconds,
                        )
                    else:
                        self.sandbox_lease_service.abandon_execution_slot(
                            identity, slot_lease, worker_id=worker_id,
                        )
                    raise RuntimeError("SANDBOX_SLOT_FENCE_REJECTED")
                return slot_lease, execution_slot
            except Exception as error:
                self.sandbox_lease_service.abandon_execution_slot(
                    identity, slot_lease, worker_id=worker_id,
                )
                raise DomainError(
                    "SANDBOX_SLOT_PROVISIONING_FAILED",
                    "Run 执行槽位创建失败或结果未知",
                ) from error
        if grant.reused:
            handle = SandboxHandle(provider_kind, instance.provider_ref or "", instance.sandbox_instance_id)
            if provider.inspect(handle) is not SandboxProviderState.RUNNING:
                self.sandbox_lease_service.release_after_run(
                    identity, policy, instance, run_id=run.run_id, worker_id=worker_id
                )
                release_workspace_reservations()
                raise DomainError("SANDBOX_STATE_UNKNOWN", "复用沙箱健康状态无法确认")
            launch_spec = build_launch_spec(instance)
            if concurrent_slots_enabled and instance.current_run_id is not None:
                # 从 IDLE 复用时 reserve 会暂时写入当前 Run lease；领取 slot 前必须切到共享宿主模式。
                if instance.current_run_id != run.run_id or instance.current_worker_id != worker_id:
                    release_workspace_reservations()
                    raise DomainError("SANDBOX_LEASE_CONFLICT", "空闲沙箱租约不属于当前 Run")
                instance = self.sandbox_lease_service.activate_shared_host(
                    identity, instance, run_id=run.run_id, worker_id=worker_id,
                    idle_grace_seconds=max(policy.idle_ttl_seconds, policy.max_execution_seconds + 30),
                )
            if workspace_mounts:
                try:
                    active_workspace_ids = (
                        self.sandbox_lease_service.active_workspace_ids(
                            identity, instance.sandbox_instance_id,
                        ) if concurrent_slots_enabled else frozenset()
                    )
                    new_mounts = tuple(
                        mount for mount in workspace_mounts
                        if mount.workspace_id not in active_workspace_ids
                    )
                    if new_mounts:
                        provider.sync_workspace_in(
                            handle,
                            replace(
                                launch_spec,
                                authorized_workspaces=new_mounts,
                                authorized_workspace_ids=tuple(mount.workspace_id for mount in new_mounts),
                            ),
                        )
                except Exception as error:
                    release_workspace_reservations()
                    raise DomainError(
                        "SANDBOX_PROVISIONING_FAILED",
                        "复用沙箱 Workspace 同步失败，Run 未进入 Runtime",
                    ) from error
            slot_lease = None
            execution_slot = None
            if concurrent_slots_enabled:
                try:
                    slot = start_concurrent_slot(instance, handle, launch_spec)
                except Exception:
                    release_workspace_reservations()
                    raise
                if slot is None:
                    release_workspace_reservations()
                    return SandboxPreparation(
                        sandbox_required=True, queue_reason="SANDBOX_SLOT_LIMIT_REACHED",
                    )
                slot_lease, execution_slot = slot
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_INSTANCE_REUSED",
                resource_type="sandbox_instance",
                resource_id=instance.sandbox_instance_id,
                worker_id=worker_id,
                provider_kind=provider_kind,
                policy_fingerprint=instance.policy_fingerprint,
                reuse_scope=instance.scope_type.value,
            )
            return SandboxPreparation(
                sandbox_required=True,
                prepared=PreparedSandboxExecution(
                    instance=instance,
                    provider=provider,
                    handle=handle,
                    workspace_lease=workspace_lease,
                    reused=True,
                    launch_spec=launch_spec,
                    workspace_leases=tuple(workspace_leases),
                    authorized_workspaces=tuple(runtime_workspace_accesses),
                    slot_lease=slot_lease,
                    execution_slot=execution_slot,
                ),
            )

        try:
            launch_spec = build_launch_spec(instance)
            handle = provider.create(launch_spec)
            self.sandbox_lease_service.attach_provider_ref(
                identity, instance, run_id=run.run_id, worker_id=worker_id,
                provider_ref=handle.opaque_ref,
            )
            provider.start(handle)
            if workspace_mounts:
                provider.sync_workspace_in(handle, launch_spec)
            ready = self.sandbox_lease_service.mark_provider_ready(
                identity,
                instance,
                run_id=run.run_id,
                worker_id=worker_id,
                provider_ref=handle.opaque_ref,
            )
            slot_lease = None
            execution_slot = None
            if concurrent_slots_enabled:
                ready = self.sandbox_lease_service.activate_shared_host(
                    identity, ready, run_id=run.run_id, worker_id=worker_id,
                    idle_grace_seconds=max(policy.idle_ttl_seconds, policy.max_execution_seconds + 30),
                )
                slot = start_concurrent_slot(ready, handle, launch_spec)
                if slot is None:
                    release_workspace_reservations()
                    return SandboxPreparation(
                        sandbox_required=True, queue_reason="SANDBOX_SLOT_LIMIT_REACHED",
                    )
                slot_lease, execution_slot = slot
        except Exception as error:
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_PROVISIONING_FAILED",
                resource_type="sandbox_instance",
                resource_id=instance.sandbox_instance_id,
                worker_id=worker_id,
                provider_kind=provider_kind,
                policy_fingerprint=instance.policy_fingerprint,
            )
            release_workspace_reservations()
            raise DomainError(
                "SANDBOX_PROVISIONING_FAILED",
                "沙箱创建或启动失败，未在 Worker 宿主机执行",
            ) from error
        self._record_sandbox_audit(
            identity,
            run,
            "SANDBOX_INSTANCE_PROVISIONED",
            resource_type="sandbox_instance",
            resource_id=ready.sandbox_instance_id,
            worker_id=worker_id,
            provider_kind=provider_kind,
            policy_fingerprint=ready.policy_fingerprint,
            reuse_scope=ready.scope_type.value,
        )
        return SandboxPreparation(
            sandbox_required=True,
            prepared=PreparedSandboxExecution(
                instance=ready,
                provider=provider,
                handle=handle,
                workspace_lease=workspace_lease,
                reused=False,
                launch_spec=launch_spec,
                workspace_leases=tuple(workspace_leases),
                authorized_workspaces=tuple(runtime_workspace_accesses),
                slot_lease=slot_lease,
                execution_slot=execution_slot,
            ),
        )

    def release_prepared_sandbox(
        self,
        identity: IdentityContext,
        run: RunRecord,
        *,
        worker_id: str,
        prepared: PreparedSandboxExecution,
        force_destroy: bool = False,
    ) -> None:
        """终态 Run 释放租约；仅策略允许时保留健康空闲实例。"""
        workspace_leases = prepared.workspace_leases or (
            (prepared.workspace_lease,) if prepared.workspace_lease is not None else ()
        )

        def release_workspace_leases(*, reconcile_per_user: bool = False) -> None:
            """仅在同一 per-user SandboxInstance 最后一个 slot 结束后释放共享 Workspace locks。"""
            if self.workspace_service is None:
                return
            leases_by_id = {lease.workspace_id: lease for lease in workspace_leases}
            owner_id = run.submitted_by_user_id
            if (
                reconcile_per_user
                and owner_id is not None
                and self.persistence is not None
            ):
                owner_identity = IdentityContext(
                    identity.platform_id, identity.tenant_id, owner_id,
                    frozenset(), auth_source="worker-owner",
                )
                try:
                    accesses = self.workspace_service.list_authorized_participant_workspaces(owner_identity)
                except DomainError as error:
                    if error.code not in {"RESOURCE_NOT_FOUND", "AUTHORIZATION_DENIED"}:
                        raise
                    accesses = ()
                for access in accesses:
                    try:
                        lease = self.workspace_service.get_workspace(
                            owner_identity, access.workspace.workspace_id,
                        )
                        if (
                            lease.status.value != "LEASED"
                            or lease.lease_run_id is None
                            or lease.lease_worker_id is None
                        ):
                            continue
                        holder = self.persistence.get_run(owner_identity, lease.lease_run_id)
                        if (
                            holder.submitted_by_user_id == owner_id
                            and holder.snapshot.execution_isolation_policy.reuse_scope is SandboxReuseScope.PER_USER
                            and holder.snapshot.sandbox_scope_key_hash == prepared.instance.scope_key_hash
                            and holder.snapshot.sandbox_policy_fingerprint == prepared.instance.policy_fingerprint
                        ):
                            leases_by_id[lease.workspace_id] = lease
                    except DomainError as error:
                        if error.code not in {"RESOURCE_NOT_FOUND", "AUTHORIZATION_DENIED"}:
                            raise
            for lease in reversed(tuple(leases_by_id.values())):
                lease_owner_run = lease.lease_run_id or run.run_id
                lease_owner_worker = lease.lease_worker_id or worker_id
                try:
                    released_workspace = self.workspace_service.release_worker_lease_if_owned(
                        identity,
                        lease.workspace_id,
                        run_id=lease_owner_run,
                        worker_id=lease_owner_worker,
                        fencing_token=lease.lease_fencing_token,
                    )
                    if released_workspace is not None:
                        self._append_span(
                            run.trace_id,
                            run_id=run.run_id,
                            span_type=SpanType.WORKSPACE,
                            status="released",
                            parent_span_id=run.span_id,
                            attributes={
                                "workspace_id": released_workspace.workspace_id,
                                "fencing_token": released_workspace.lease_fencing_token,
                                "manifest_revision": released_workspace.manifest_revision,
                                "shared_per_user": len(leases_by_id) > 1,
                            },
                        )
                except Exception as error:  # noqa: BLE001 — lease expiry recovery remains fenced
                    _logger.warning("释放 Workspace lease 失败: %s", type(error).__name__)
        policy = (
            replace(run.snapshot.execution_isolation_policy, idle_ttl_seconds=0)
            if force_destroy
            else run.snapshot.execution_isolation_policy
        )
        if prepared.slot_lease is not None and prepared.execution_slot is not None:
            slot = prepared.execution_slot
            try:
                if prepared.provider.inspect_execution_slot(slot) is not SandboxProviderState.STOPPED:
                    prepared.provider.stop_execution_slot(slot)
                if prepared.provider.inspect_execution_slot(slot) is not SandboxProviderState.STOPPED:
                    self.sandbox_lease_service.abandon_execution_slot(
                        identity, prepared.slot_lease, worker_id=worker_id,
                    )
                    raise DomainError("SANDBOX_SLOT_CLEANUP_UNKNOWN", "Run 槽位停止状态无法确认")
                prepared.provider.destroy_execution_slot(slot)
                host_state, provider_ref = self.sandbox_lease_service.release_execution_slot(
                    identity,
                    prepared.slot_lease,
                    worker_id=worker_id,
                    idle_ttl_seconds=policy.idle_ttl_seconds,
                )
                if provider_ref != prepared.handle.opaque_ref:
                    raise DomainError("SANDBOX_STATE_UNKNOWN", "共享宿主 Provider 引用与租约不匹配")
            except Exception as error:
                self.sandbox_lease_service.abandon_execution_slot(
                    identity, prepared.slot_lease, worker_id=worker_id,
                )
                if isinstance(error, DomainError):
                    raise
                raise DomainError(
                    "SANDBOX_SLOT_CLEANUP_UNKNOWN", "Run 槽位回收失败，额度继续保留",
                ) from error
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_EXECUTION_SLOT_RELEASED",
                resource_type="sandbox_execution_slot",
                resource_id=prepared.slot_lease.slot_id,
                worker_id=worker_id,
                fencing_token=prepared.slot_lease.fencing_token,
                host_status=host_state,
            )
            if host_state == "STOPPING":
                prepared.provider.stop(prepared.handle)
                prepared.provider.destroy(prepared.handle)
                stopped = self.sandbox_lease_service.mark_stopped(identity, prepared.instance)
                self._record_sandbox_audit(
                    identity,
                    run,
                    "SANDBOX_INSTANCE_RECLAIMED",
                    resource_type="sandbox_instance",
                    resource_id=stopped.sandbox_instance_id,
                    worker_id=worker_id,
                    provider_kind=stopped.provider_kind,
                    policy_fingerprint=stopped.policy_fingerprint,
                    sandbox_status=stopped.status.value,
                )
            if host_state != "RUNNING":
                release_workspace_leases(reconcile_per_user=True)
            return
        release_workspace_leases()
        released = self.sandbox_lease_service.release_after_run(
            identity,
            policy,
            prepared.instance,
            run_id=run.run_id,
            worker_id=worker_id,
        )
        self._record_sandbox_audit(
            identity,
            run,
            "SANDBOX_RUN_RELEASED",
            resource_type="sandbox_instance",
            resource_id=released.sandbox_instance_id,
            worker_id=worker_id,
            provider_kind=released.provider_kind,
            policy_fingerprint=released.policy_fingerprint,
            sandbox_status=released.status.value,
        )
        if released.status.value == "STOPPING":
            prepared.provider.stop(prepared.handle)
            prepared.provider.destroy(prepared.handle)
            stopped = self.sandbox_lease_service.mark_stopped(identity, released)
            self._record_sandbox_audit(
                identity,
                run,
                "SANDBOX_INSTANCE_RECLAIMED",
                resource_type="sandbox_instance",
                resource_id=stopped.sandbox_instance_id,
                worker_id=worker_id,
                provider_kind=stopped.provider_kind,
                policy_fingerprint=stopped.policy_fingerprint,
                sandbox_status=stopped.status.value,
            )

    def record_sandbox_queue_event(
        self, identity: IdentityContext, run: RunRecord, *, worker_id: str, reason: str
    ) -> None:
        self._record_sandbox_audit(
            identity,
            run,
            "SANDBOX_RUN_QUEUED",
            resource_type="sandbox_queue",
            resource_id=run.run_id,
            worker_id=worker_id,
            queue_reason=reason,
        )

    def renew_prepared_sandbox_slot(
        self, identity: IdentityContext, prepared: PreparedSandboxExecution, *,
        worker_id: str, lease_seconds: int,
    ) -> bool:
        """续租已准备的逐 Run 槽位；旧 fencing token 不得延长过期 Run。"""
        if prepared.slot_lease is None or self.sandbox_lease_service is None:
            return True
        return self.sandbox_lease_service.renew_execution_slot(
            identity, prepared.slot_lease, worker_id=worker_id, lease_seconds=lease_seconds,
        )

    def _record_sandbox_audit(
        self,
        identity: IdentityContext,
        run: RunRecord | None,
        event_type: str,
        *,
        resource_type: str,
        resource_id: str,
        **attributes: object,
    ) -> None:
        """只记录租约/策略元数据；不写 prompt、文件正文、Secret 或 Provider 引用。"""
        policy_version = (
            run.snapshot.execution_isolation_policy.version
            if run is not None
            else int(attributes.pop("policy_version", 1))
        )
        event_payload: dict[str, object] = {
            "worker_id": attributes.pop("worker_id", None),
            "policy_version": policy_version,
            **attributes,
        }
        if run is not None:
            event_payload["run_id"] = run.run_id
        event = AuditEventRecord(
            event_id=self._new_id("audit"),
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            actor_type="SYSTEM",
            actor_user_id=None,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            payload=event_payload,
            created_at=datetime.now(UTC),
            policy_version=str(policy_version),
        )
        self.catalog.record_audit_event(identity, event)

    def reclaim_expired_sandboxes(self, *, limit: int = 100) -> int:
        """Worker 回收失租 Run 槽位与到期宿主；不确认销毁前不释放额度。"""
        if self.sandbox_lease_service is None or self.sandbox_provider_registry is None:
            return 0
        reclaimed = 0
        for slot in self.sandbox_lease_service.fence_expired_execution_slots(
            worker_id="sandbox-reclaimer",
            limit=limit,
        ):
            identity = IdentityContext(
                slot.platform_id, slot.tenant_id, "sandbox-reclaimer", frozenset(), auth_source="worker",
            )
            host = self.sandbox_lease_service.repository.get_instance(
                identity, slot.sandbox_instance_id,
            )
            provider = self.sandbox_provider_registry.get(host.provider_kind) if host is not None else None
            if host is None or provider is None or slot.provider_slot_ref is None:
                self.sandbox_lease_service.abandon_execution_slot(
                    identity, slot, worker_id="sandbox-reclaimer",
                )
                continue
            handle = (
                SandboxHandle(host.provider_kind, host.provider_ref, host.sandbox_instance_id)
                if host.provider_ref is not None else None
            )
            try:
                execution_slot = SandboxExecutionSlot(
                    slot.sandbox_instance_id, slot.run_id,
                    slot.provider_slot_ref.decode("utf-8"), slot.fencing_token,
                )
                if provider.inspect_execution_slot(execution_slot) is not SandboxProviderState.STOPPED:
                    provider.stop_execution_slot(execution_slot)
                if provider.inspect_execution_slot(execution_slot) is not SandboxProviderState.STOPPED:
                    self.sandbox_lease_service.abandon_execution_slot(
                        identity, slot, worker_id="sandbox-reclaimer",
                    )
                    continue
                provider.destroy_execution_slot(execution_slot)
                host_state, provider_ref = self.sandbox_lease_service.release_execution_slot(
                    identity, slot, worker_id="sandbox-reclaimer", idle_ttl_seconds=0,
                )
                if provider_ref is not None and (handle is None or provider_ref != handle.opaque_ref):
                    continue
                reclaimed += 1
                if host_state == "STOPPING":
                    if handle is None:
                        raise RuntimeError("stopping sandbox host has no Provider reference")
                    provider.stop(handle)
                    provider.destroy(handle)
                    self.sandbox_lease_service.mark_stopped(identity, host)
            except Exception as error:  # noqa: BLE001 — 未确认的槽位保持 UNKNOWN 并占用配额
                self.sandbox_lease_service.abandon_execution_slot(
                    identity, slot, worker_id="sandbox-reclaimer",
                )
                _logger.warning("Sandbox slot 回收失败 error_type=%s", type(error).__name__)

        candidates = {
            item.sandbox_instance_id: item
            for item in (
                *self.sandbox_lease_service.reclaim_expired_leases(limit=limit),
                *self.sandbox_lease_service.expired_idle(limit=limit),
            )
        }
        for instance in candidates.values():
            provider = self.sandbox_provider_registry.get(instance.provider_kind)
            if provider is None or instance.provider_ref is None:
                continue
            identity = IdentityContext(
                instance.platform_id,
                instance.tenant_id,
                "sandbox-reclaimer",
                frozenset(),
                auth_source="worker",
            )
            handle = SandboxHandle(
                instance.provider_kind,
                instance.provider_ref,
                instance.sandbox_instance_id,
            )
            try:
                state = provider.inspect(handle)
                if state not in {SandboxProviderState.STOPPED, SandboxProviderState.UNKNOWN}:
                    provider.stop(handle)
                provider.destroy(handle)
                stopped = self.sandbox_lease_service.mark_stopped(identity, instance)
                self._record_sandbox_audit(
                    identity,
                    None,
                    "SANDBOX_INSTANCE_RECLAIMED",
                    resource_type="sandbox_instance",
                    resource_id=stopped.sandbox_instance_id,
                    worker_id="sandbox-reclaimer",
                    policy_version=stopped.policy_version,
                    provider_kind=stopped.provider_kind,
                    policy_fingerprint=stopped.policy_fingerprint,
                    sandbox_status=stopped.status.value,
                )
                reclaimed += 1
            except Exception as error:  # noqa: BLE001 - 未确认资源回收时保留额度并重试
                _logger.warning(
                    "回收 Sandbox 失败 instance_id=%s error_type=%s",
                    instance.sandbox_instance_id,
                    type(error).__name__,
                )
        return reclaimed

    @staticmethod
    def _pin_reasoning_policy(
        identity: IdentityContext,
        snapshot: RunSnapshot,
        policy: ReasoningPolicy | None = None,
    ) -> RunSnapshot:
        return replace(snapshot, reasoning_policy=policy or ReasoningPolicy.default())

    @staticmethod
    def _reasoning_segment(event: RuntimeEvent, sequence: int) -> ReasoningSegment | None:
        """只从明确的 reasoning 事件读取正文，不把普通消息或工具返回当成思考链。"""

        if event.event_type not in ReasoningCapture._ALLOWLIST:
            return None
        payload = event.payload
        data = payload.get("data", payload)
        if not isinstance(data, Mapping):
            return None
        text = data.get("text", data.get("content"))
        if not isinstance(text, str) or not text:
            return None
        created_at = data.get("created_at")
        return ReasoningSegment(
            sequence=sequence,
            event_type=event.event_type,
            text=text,
            created_at=str(created_at) if isinstance(created_at, str) else None,
        )

    def _persist_reasoning_payload(
        self,
        identity: IdentityContext,
        run: RunRecord,
        events: tuple[RuntimeEvent, ...],
        *,
        forbidden_texts: tuple[str, ...] = (),
    ) -> ReasoningPayloadIndex:
        """将可选思考正文与普通 Trace 分开保存；捕获失败不能改变 Run 终态。"""

        policy = run.snapshot.reasoning_policy
        if not policy.enabled:
            payload = ReasoningPayloadIndex.unavailable(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                run_id=run.run_id,
                redaction_version=policy.redaction_version,
                status=ReasoningPayloadStatus.DISABLED,
            )
            return self.reasoning_payload_repository.insert_payload(payload)

        # 每个 Run 只有通过 fencing/idempotency 完成提交的执行者可捕获；状态预检阻止撤销后的重复上传。
        try:
            capture_index = self.reasoning_payload_repository.get_payload(identity, run.run_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND":
                raise
            # 没有可写的 CAPTURING 索引时不上传正文，避免策略/删除墓碑竞态产生无主对象。
            return ReasoningPayloadIndex.unavailable(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                run_id=run.run_id,
                redaction_version=policy.redaction_version,
                status=ReasoningPayloadStatus.UNAVAILABLE,
                now=datetime.now(UTC),
            )
        if capture_index.status is not ReasoningPayloadStatus.CAPTURING or capture_index.object_ref is not None:
            # Run 完成受 fencing 和 run_id 唯一索引约束；撤销或已完成的索引不启动第二次上传。
            return capture_index

        capture = ReasoningCapture(policy)
        capture_sequence = 0
        for event in events:
            segment = self._reasoning_segment(event, capture_sequence + 1)
            if segment is not None:
                capture.append(segment)
                capture_sequence += 1
        result = capture.finish(view=ReasoningView.ADMIN_DEBUG, forbidden_texts=forbidden_texts)
        if result.status in {ReasoningPayloadStatus.DISABLED, ReasoningPayloadStatus.UNAVAILABLE}:
            payload = ReasoningPayloadIndex.unavailable(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                run_id=run.run_id,
                redaction_version=policy.redaction_version,
                status=result.status,
            )
            return self.reasoning_payload_repository.insert_payload(payload)

        now = datetime.now(UTC)
        stored_segments = result.segments
        stored_truncated = result.truncated

        def serialize_segments(segments: tuple[ReasoningSegment, ...], truncated: bool) -> bytes:
            return json.dumps(
                {
                    "schema_version": 1,
                    "redaction_version": policy.redaction_version,
                    "admin_debug": {
                        "truncated": truncated,
                        "segments": [
                            {
                                "sequence": segment.sequence,
                                "event_type": segment.event_type,
                                "text": segment.text,
                                "created_at": segment.created_at,
                            }
                            for segment in segments
                        ],
                    },
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")

        document = serialize_segments(stored_segments, stored_truncated)
        if len(document) > policy.max_bytes:
            # 极多极短 delta 会让 JSON 索引开销大于文本；合并后再按完整对象字节上限截断。
            merged_text = "\n".join(segment.text for segment in stored_segments)
            first_segment = stored_segments[0]
            empty_segment = replace(first_segment, text="")
            envelope_size = len(serialize_segments((empty_segment,), True))
            text_budget = max(0, policy.max_bytes - envelope_size)
            merged_bytes = merged_text.encode("utf-8")[:text_budget]
            merged_text = merged_bytes.decode("utf-8", errors="ignore")
            stored_segments = (replace(first_segment, text=merged_text),)
            stored_truncated = True
            document = serialize_segments(stored_segments, True)
            while len(document) > policy.max_bytes and merged_text:
                merged_text = merged_text[:-1]
                stored_segments = (replace(first_segment, text=merged_text),)
                document = serialize_segments(stored_segments, True)
        if self.reasoning_raw_store is None:
            status = ReasoningPayloadStatus.UNAVAILABLE
            payload = ReasoningPayloadIndex.unavailable(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                run_id=run.run_id,
                redaction_version=policy.redaction_version,
                status=status,
                now=now,
            )
            return self.reasoning_payload_repository.insert_payload(payload)
        try:
            raw_ref = self.reasoning_raw_store.save(
                identity,
                document,
                RawPayloadPolicy(enabled=True, retention_days=policy.retention_days),
            )
            if raw_ref is None:
                raise ValueError("reasoning raw payload policy unexpectedly disabled")
            payload = ReasoningPayloadIndex(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                payload_id=generate_database_id(),
                run_id=run.run_id,
                object_ref=raw_ref.object_ref,
                content_sha256=raw_ref.sha256,
                size_bytes=raw_ref.size_bytes,
                encryption_key_version=raw_ref.encryption_key_version,
                redaction_version=policy.redaction_version,
                status=ReasoningPayloadStatus.TRUNCATED if stored_truncated else result.status,
                retention_expires_at=policy.expires_at(now=now),
                created_at=now,
                orchestration_id=run.orchestration_id,
                task_id=run.task_id,
            )
        except Exception as error:  # noqa: BLE001 - optional debug storage cannot fail a Run.
            _logger.warning("reasoning payload capture unavailable: %s", type(error).__name__)
            payload = ReasoningPayloadIndex.unavailable(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                run_id=run.run_id,
                redaction_version=policy.redaction_version,
                status=ReasoningPayloadStatus.UNAVAILABLE,
                now=now,
            )
        persisted = self.reasoning_payload_repository.insert_payload(payload)
        if payload.object_ref is not None and (
            persisted.object_ref != payload.object_ref
            or persisted.status in {
                ReasoningPayloadStatus.UNAVAILABLE,
                ReasoningPayloadStatus.EXPIRED,
                ReasoningPayloadStatus.DELETED,
            }
        ):
            # 不同引用说明有重复写入者；该新对象从未被索引，先尝试删除。失败时其 MediaAsset 保留期限仍由全局 GC 扫描。
            try:
                if self.reasoning_raw_store is None:
                    raise DomainError("OBJECT_STORE_UNAVAILABLE", "思考链对象存储不可用")
                self.reasoning_raw_store.delete(identity, payload.object_ref)
                if persisted.object_ref == payload.object_ref:
                    self.reasoning_payload_repository.clear_object_ref(identity, run.run_id)
            except Exception as error:  # noqa: BLE001 — 撤销状态保留对象引用供后台重试
                _logger.warning(
                    "revoked reasoning upload cleanup deferred run_id=%s error_type=%s",
                    run.run_id,
                    type(error).__name__,
                )
        return persisted

    def _begin_reasoning_capture(self, identity: IdentityContext, run: RunRecord) -> None:
        """Run 开始前发布状态索引，便于工作台轮询且不创建明文对象。"""

        policy = run.snapshot.reasoning_policy
        status = ReasoningPayloadStatus.CAPTURING if policy.enabled else ReasoningPayloadStatus.DISABLED
        now = datetime.now(UTC)
        payload = ReasoningPayloadIndex(
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            payload_id=generate_database_id(),
            run_id=run.run_id,
            object_ref=None,
            content_sha256=None,
            size_bytes=0,
            encryption_key_version=None,
            redaction_version=policy.redaction_version,
            status=status,
            retention_expires_at=policy.expires_at(now=now) if policy.enabled else None,
            created_at=now,
            orchestration_id=run.orchestration_id,
            task_id=run.task_id,
        )
        self.reasoning_payload_repository.insert_payload(payload)

    @staticmethod
    def _reasoning_forbidden_texts(
        run: RunRecord,
        prompt: str,
        resolved_agent: ResolvedAgent,
        events: tuple[RuntimeEvent, ...] = (),
    ) -> tuple[str, ...]:
        """过滤员工/Skill 指令、团队内部提示及同次执行的完整工具数据。"""

        values = [resolved_agent.system_prompt, *resolved_agent.skill_instructions]
        values.extend(item.content for item in resolved_agent.skill_file_contents)
        if run.orchestration_id is not None or run.snapshot.reasoning_prompt_private:
            values.append(prompt)
        for event in events:
            if event.span_type.upper() != "TOOL" and not event.event_type.startswith("tool/"):
                continue
            data = event.payload.get("data", event.payload)
            if not isinstance(data, Mapping):
                continue
            for field in (
                "arguments",
                "input",
                "parameters",
                "tool_input",
                "output",
                "result",
                "response",
                "tool_output",
                "return_value",
            ):
                if field in data:
                    values.extend(ControlPlaneService._tool_payload_texts(data[field]))
        return tuple(value for value in values if isinstance(value, str) and value)

    @staticmethod
    def _tool_payload_texts(value: object) -> tuple[str, ...]:
        """收集工具参数/返回的序列化内容和字符串叶子，供捕获器阻止整段回流。"""

        texts: list[str] = []
        try:
            texts.append(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
        except (TypeError, ValueError):
            pass
        pending = [value]
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, Mapping):
                pending.extend(item.keys())
                pending.extend(item.values())
            elif isinstance(item, (list, tuple, set, frozenset)):
                pending.extend(item)
        return tuple(texts)

    def _mark_reasoning_unavailable(self, identity: IdentityContext, run_id: str) -> None:
        """已开始但未正常完成的可选思考捕获不得永久停留在 CAPTURING。"""

        try:
            payload = self.reasoning_payload_repository.get_payload(identity, run_id)
            if payload.status is ReasoningPayloadStatus.CAPTURING:
                self.reasoning_payload_repository.update_status(
                    identity,
                    run_id,
                    ReasoningPayloadStatus.UNAVAILABLE,
                    expected_status=ReasoningPayloadStatus.CAPTURING,
                )
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND":
                _logger.warning("reasoning capture status update failed: %s", error.code)
        except Exception as error:  # noqa: BLE001 — status repair cannot alter Run handling.
            _logger.warning("reasoning capture status update failed: %s", type(error).__name__)

    def _persist_reasoning_best_effort(
        self,
        identity: IdentityContext,
        run: RunRecord,
        events: tuple[RuntimeEvent, ...],
        *,
        forbidden_texts: tuple[str, ...] = (),
    ) -> None:
        try:
            self._persist_reasoning_payload(identity, run, events, forbidden_texts=forbidden_texts)
        except Exception as error:  # noqa: BLE001 - optional debug storage cannot fail a Run.
            _logger.warning("reasoning payload persistence skipped: %s", type(error).__name__)
            self._mark_reasoning_unavailable(identity, run.run_id)

    @staticmethod
    def _new_id(prefix: str) -> str:
        del prefix  # 存储主键不编码资源类型，保持与 V001/V002 CHAR(26) 兼容。
        return generate_database_id()

    def _get_session(self, identity: IdentityContext, session_id: str) -> SessionRecord:
        try:
            return self._sessions[self._scope(identity, session_id)]
        except KeyError as error:
            raise DomainError("RESOURCE_NOT_FOUND", "资源不存在", {"resource": "session"}) from error

    def _get_run(self, identity: IdentityContext, run_id: str) -> RunRecord:
        try:
            return self._runs[self._scope(identity, run_id)]
        except KeyError as error:
            raise DomainError("RESOURCE_NOT_FOUND", "资源不存在", {"resource": "run"}) from error

    def _append_span(
        self,
        trace_id: str,
        *,
        run_id: str,
        span_type: SpanType,
        status: str,
        parent_span_id: str | None,
        attributes: dict[str, object] | None = None,
    ) -> TraceSpan:
        spans = self._spans.setdefault(trace_id, [])
        span = TraceSpan(
            span_id=self._new_id("span"),
            trace_id=trace_id,
            parent_span_id=parent_span_id,
            run_id=run_id,
            span_type=span_type,
            status=status,
            attributes={
                **(attributes or {}),
                "created_at": datetime.now(UTC).isoformat(),
            },
            sequence=len(spans) + 1,
        )
        spans.append(span)
        return span

    def _assistant_message_ref(
        self, identity: IdentityContext, run: RunRecord
    ) -> AssistantMessageRef | None:
        """为确定性 Run 结果生成 Conversation 消息引用；旧同步 Run 无 Conversation 时跳过。"""

        if (
            self.conversation_repository is None
            or self.object_store is None
            or not run.result_ref
            or not run.result_text
            # 团队 Router/Task Run 的用户可见答复由 TeamTurn/Task 协调器写入，
            # 避免 Worker 通用答复和 Router 摘要争用同一个 run_id 消息标识。
            or run.orchestration_id is not None
        ):
            return None
        try:
            conversation_id = self.conversation_repository.get_conversation_id_for_run(
                identity, run.run_id
            )
        except DomainError as error:
            if error.code == "RESOURCE_NOT_FOUND":
                return None
            raise
        content = run.result_text.encode("utf-8")
        return AssistantMessageRef(
            message_id=run.run_id,
            conversation_id=conversation_id,
            sender_id=run.submitted_by_user_id or identity.user_id,
            content_ref=run.result_ref,
            content_sha256=hashlib.sha256(content).hexdigest(),
            byte_length=len(content),
            content_type="text/plain; charset=utf-8",
        )

    def _save_assistant_message_after_approval(
        self,
        identity: IdentityContext,
        run: RunRecord,
        message: AssistantMessageRef | None,
    ) -> None:
        """审批事务已固定 Run 后补写答复索引；幂等仓储会复用同一 Run 的消息。"""

        if message is None or self.conversation_repository is None:
            return
        self.conversation_repository.save_message(
            identity,
            Message(
                message.message_id,
                message.conversation_id,
                identity.platform_id,
                identity.tenant_id,
                message.sender_id,
                run.result_text,
                MessageSource.AGENT,
            ),
            session_id=run.session_id,
            run_id=run.run_id,
            content_ref=message.content_ref,
            content_sha256=message.content_sha256,
            byte_length=message.byte_length,
            content_type=message.content_type,
        )

    def _require_active_deployment(self, identity: IdentityContext, deployment_id: str) -> Deployment:
        deployment = self.catalog.resolve_deployment(identity, deployment_id)
        if deployment.status is LifecycleStatus.PENDING_CONFIGURATION:
            raise DomainError(
                "RUNTIME_CONFIGURATION_REQUIRED",
                "部署尚未配置接收方运行环境",
                {"deployment_id": deployment_id},
            )
        # 只用部署状态准入。固定版本下线后，已上线的部署仍可运行。
        if deployment.status is LifecycleStatus.DISABLED:
            raise DomainError("DEPLOYMENT_DISABLED", "部署已下线", {"deployment_id": deployment_id})
        if deployment.status is not LifecycleStatus.ACTIVE:
            raise DomainError("INVALID_STATE", "部署当前未上线")
        if deployment.runtime_config_version is None:
            raise DomainError(
                "RUNTIME_CONFIGURATION_REQUIRED",
                "部署没有固定的运行配置修订",
                {"deployment_id": deployment_id},
            )
        return deployment

    def _resolve_session_agent(
        self,
        identity: IdentityContext,
        session: SessionRecord,
        deployment: Deployment,
        *,
        model_authorization_identity: IdentityContext | None = None,
        conversation_id: str | None = None,
        workspace_id: str | None = None,
    ) -> ResolvedAgent:
        """Run 使用 Session 固定的员工版本和运行配置，不读取 Deployment 新默认。"""

        employee_version = self.catalog.repository.get_employee_version(
            identity, session.employee_id or deployment.employee_id, session.employee_version
        )
        pinned_deployment = replace(deployment, employee_version=employee_version)
        resolver_options: dict[str, object] = {}
        if session.model_route_snapshot is not None:
            resolver_options["model_route_snapshot_override"] = session.model_route_snapshot
        return self.agent_resolver.resolve(
            identity,
            pinned_deployment,
            runtime_profile_id=session.execution_profile_id,
            runtime_profile_version=session.execution_profile_version,
            runtime_model_route_id=session.model_route_id,
            runtime_model_alias=session.model_alias,
            runtime_config_version=session.runtime_config_version,
            runtime_profile_source=session.runtime_profile_source,
            runtime_model_route_source=session.runtime_model_route_source,
            runtime_options=session.runtime_options,
            runtime_workspace_profile_id=session.workspace_profile_id,
            runtime_workspace_profile_version=session.workspace_profile_version,
            conversation_id=conversation_id,
            workspace_id=workspace_id,
            model_authorization_identity=model_authorization_identity,
            **resolver_options,
        )

    def _runtime_for_run(self, session: SessionRecord, run: RunRecord) -> RuntimeAdapter:
        """Worker 依据 RunSnapshot 选引擎，并与所属 Session 固定引擎交叉校验。"""

        selected_engine = run.snapshot.engine_name or session.engine_name
        if not selected_engine.strip():
            raise DomainError(
                "ENGINE_PROVIDER_UNAVAILABLE",
                "RunSnapshot 未固定 EngineProvider",
                {"run_id": run.run_id},
            )
        if session.engine_name and selected_engine != session.engine_name:
            raise DomainError(
                "ENGINE_PROVIDER_UNAVAILABLE",
                "RunSnapshot 的 EngineProvider 与 Session 固定值不一致",
                {"engine_name": selected_engine},
            )
        if self.engine_providers is None:
            return self.runtime
        return self.engine_providers.resolve(selected_engine).adapter

    def _runtime_is_simulation(self, engine_name: str) -> bool:
        """Fake Runtime 只模拟结果，不执行用户代码；simulation 不宣称真实沙箱隔离。"""
        if self.engine_providers is not None:
            try:
                provider = self.engine_providers.resolve(engine_name)
                return provider.simulation or provider.capabilities.simulation
            except DomainError:
                return False
        return getattr(self.runtime, "engine_name", None) == "fake"

    def _resolve_session_runtime(
        self, identity: IdentityContext, deployment: Deployment
    ) -> tuple[
        DeploymentRuntimeConfig,
        ExecutionProfile,
        str | None,
        str,
        str,
        ModelRouteSnapshot | None,
        RuntimeOptions,
    ]:
        """按 Deployment 修订和独立默认解析引擎/模型，并固定各自来源。"""

        repository = self.catalog.repository
        config = repository.get_deployment_runtime_config(identity, deployment.deployment_id)
        if config is None or config.config_version != deployment.runtime_config_version:
            raise DomainError(
                "RUNTIME_CONFIGURATION_REQUIRED",
                "Deployment 没有可用的运行配置修订",
                {"deployment_id": deployment.deployment_id},
            )
        resolved_strategy_default = (
            self.runtime_defaults.resolve_runtime_strategy_default(identity)
            if self.runtime_defaults is not None
            else None
        )
        strategy_default = (
            resolved_strategy_default.runtime_options
            if resolved_strategy_default is not None
            else RuntimeOptions.defaults()
        )
        runtime_options = RuntimeOptions.from_mapping(config.runtime_options).resolve(strategy_default)

        profile: ExecutionProfile | None = None
        profile_source: str | None = None
        if config.execution_profile_id is not None:
            profile = repository.get_profile_version(
                identity,
                config.execution_profile_id,
                config.execution_profile_version or 1,
            )
            profile_source = "DEPLOYMENT_OVERRIDE"
        elif self.runtime_defaults is not None:
            resolved_profile = self.runtime_defaults.resolve_engine_profile_default(identity)
            if resolved_profile is not None:
                profile = resolved_profile.profile
                profile_source = resolved_profile.source
        else:
            for scope_type, scope_id, source in (
                ("user", identity.user_id, "USER_DEFAULT"),
                ("tenant", identity.tenant_id, "TENANT_DEFAULT"),
                ("platform", identity.platform_id, "PLATFORM_DEFAULT"),
            ):
                binding = repository.get_engine_profile_default(identity, scope_type, scope_id)
                if binding is None or binding.status != "ACTIVE":
                    continue
                profile = repository.get_profile_version(
                    identity, binding.profile_id, binding.profile_version
                )
                profile_source = source
                break
        if profile is None:
            raise DomainError(
                "RUNTIME_CONFIGURATION_REQUIRED",
                "没有可用于新 Session 的 ExecutionProfile 默认或 Deployment 覆盖",
                {"deployment_id": deployment.deployment_id},
            )
        if profile.status is not LifecycleStatus.PUBLISHED:
            raise DomainError(
                "DEPENDENCY_VALIDATION_ERROR",
                "Session 运行配置引用的 ExecutionProfile 已不可用",
                {"profile_id": profile.profile_id, "version": profile.version},
            )
        validate_profile_worker_policy(profile)
        if config.sandbox_profile_id is not None and (
                config.sandbox_profile_id != profile.sandbox_profile_id
                or config.sandbox_profile_version != profile.sandbox_profile_version
        ):
            raise DomainError(
                "ENGINE_CAPABILITY_UNSUPPORTED",
                "Deployment 配置含未由 ExecutionProfile/Worker 固定的 Sandbox 覆盖",
                {"deployment_id": deployment.deployment_id},
            )
        required_approvals = config.approval_policy.get("require_approval_for", [])
        legacy_approval_name = config.approval_policy.get("name")
        if required_approvals or (
            legacy_approval_name is not None
            and str(legacy_approval_name) != profile.approval_policy
        ):
            raise DomainError(
                "ENGINE_CAPABILITY_UNSUPPORTED",
                "Deployment 附加审批策略尚未接入当前 Worker 工具审批流程",
                {"deployment_id": deployment.deployment_id},
            )

        route_id: str | None = None
        route_source = "SYSTEM_DEFAULT"
        route_snapshot: ModelRouteSnapshot | None = None
        if config.model_route_id is not None:
            route_id = config.model_route_id
            route_source = "DEPLOYMENT_OVERRIDE"
            if config.model_route_snapshot is not None:
                route_snapshot = ModelRouteSnapshot.from_snapshot_dict(
                    config.model_route_snapshot
                )
            if self.runtime_defaults is not None:
                self.runtime_defaults.get_selectable_model_route(identity, route_id)
            else:
                repository.get_model_route(identity, route_id)
        elif self.runtime_defaults is not None:
            resolved_route = self.runtime_defaults.resolve_model_route_default(identity)
            if resolved_route is not None:
                route_id = resolved_route.route.route_id
                route_source = resolved_route.source
            else:
                route_id = (
                    deployment.employee_version.model_route_id or profile.model_route_id
                )
                if route_id is not None:
                    self.runtime_defaults.get_selectable_model_route(identity, route_id)
                    route_source = "LEGACY_PROFILE"
                elif profile.model_alias is not None:
                    route_source = "LEGACY_PROFILE"
        else:
            for scope_type, scope_id, source in (
                ("user", identity.user_id, "USER_DEFAULT"),
                ("tenant", identity.tenant_id, "TENANT_DEFAULT"),
                ("platform", identity.platform_id, "PLATFORM_DEFAULT"),
            ):
                binding = repository.get_model_route_default(identity, scope_type, scope_id)
                if binding is None or binding.status != "ACTIVE":
                    continue
                route_id = binding.route_id
                route_source = source
                break
            if route_id is None:
                route_id = deployment.employee_version.model_route_id or profile.model_route_id
                if route_id is not None:
                    repository.get_model_route(identity, route_id)
                    route_source = "LEGACY_PROFILE"
                elif profile.model_alias is not None:
                    route_source = "LEGACY_PROFILE"

        return (
            config,
            profile,
            route_id,
            str(profile_source),
            route_source,
            route_snapshot,
            runtime_options,
        )

    def create_session(self, identity: IdentityContext, deployment_id: str) -> SessionRecord:
        deployment = self._require_active_deployment(identity, deployment_id)
        (
            runtime_config,
            profile,
            model_route_id,
            profile_source,
            model_route_source,
            model_route_snapshot,
            runtime_options,
        ) = self._resolve_session_runtime(identity, deployment)
        if model_route_snapshot is not None:
            pinned_model_route = self.agent_resolver.resolve_model_route_snapshot(
                identity,
                model_route_id,
                snapshot_override=model_route_snapshot,
            )
        else:
            pinned_model_route = self.agent_resolver.resolve_model_route_snapshot(
                identity, model_route_id
            )
        if self.engine_providers is not None:
            employee_version = deployment.employee_version
            selected_tools = tuple(
                self.catalog.repository.get_tool_version(identity, tool_id, version)
                for tool_id, version in employee_version.tool_version_refs
            )
            provider = self.engine_providers.validate(
                profile,
                pinned_model_route,
                requires_tools=bool(selected_tools),
                requires_mcp=any(tool.protocol == "mcp" for tool in selected_tools),
                runtime_options=runtime_options,
            )
            engine_name = provider.engine_name
        else:
            self._validate_engine_model_compatibility(profile, pinned_model_route)
            engine_name = profile.engine_name
        workspace_profile_id = runtime_config.workspace_profile_id or profile.workspace_profile_id
        workspace_profile_version = (
            runtime_config.workspace_profile_version
            if runtime_config.workspace_profile_id is not None
            else profile.workspace_profile_version
        )
        if workspace_profile_id is not None:
            if workspace_profile_version is None:
                raise DomainError("DEPENDENCY_VALIDATION_ERROR", "WorkspaceProfile 缺少固定版本")
            workspace_profile = self.catalog.repository.get_workspace_profile(
                identity, workspace_profile_id, version=workspace_profile_version
            )
            if not workspace_profile.files or not workspace_profile.file_operations:
                raise DomainError("DEPENDENCY_VALIDATION_ERROR", "WorkspaceProfile 未启用文件操作")
            if self.engine_providers is not None:
                provider = self.engine_providers.resolve(engine_name)
                if not provider.capabilities.workspace:
                    raise DomainError(
                        "ENGINE_CAPABILITY_UNSUPPORTED",
                        "当前 EngineProvider 不支持会话文件工作区",
                        {"engine_name": engine_name, "capability": "workspace"},
                    )
        session_id = self._new_id("session")
        trace_id = self._new_id("trace")
        session = SessionRecord(
            session_id=session_id,
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            deployment_id=deployment.deployment_id,
            trace_id=trace_id,
            employee_version=deployment.employee_version.version,
            employee_id=deployment.employee_version.employee_id,
            execution_profile_id=profile.profile_id,
            execution_profile_version=profile.version,
            model_route_id=model_route_id,
            model_alias=profile.model_alias if model_route_id is None else None,
            model_route_snapshot=pinned_model_route,
            runtime_config_version=runtime_config.config_version,
            runtime_profile_source=profile_source,
            runtime_model_route_source=model_route_source,
            runtime_options=runtime_options,
            workspace_profile_id=workspace_profile_id,
            workspace_profile_version=workspace_profile_version,
            engine_name=engine_name,
            harness_home_ref=(
                "harness-session:"
                + self._harness_home_id(identity, session_id)
            ),
        )
        session_span = self._append_span(
            trace_id,
            run_id="",
            span_type=SpanType.SESSION,
            status="started",
            parent_span_id=None,
            attributes={
                "session_id": session_id,
                "deployment_id": deployment_id,
                "employee_version": deployment.employee_version.version,
                "runtime_config_version": runtime_config.config_version,
                "execution_profile_id": profile.profile_id,
                "engine_name": engine_name,
                "model_route_id": model_route_id,
                "runtime_profile_source": profile_source,
                "runtime_model_route_source": model_route_source,
            },
        )
        session.span_id = session_span.span_id
        self._sessions[self._scope(identity, session_id)] = session
        if self.persistence is not None and hasattr(self.persistence, "save_session"):
            self.persistence.save_session(identity, session, engine_name=engine_name)
        elif self.persistence is not None and hasattr(self.persistence, "register_session"):
            self.persistence.register_session(identity, session_id, deployment_id, trace_id)
        return session

    @staticmethod
    def _validate_engine_model_compatibility(
        profile: ExecutionProfile,
        route: ModelRouteSnapshot | None,
    ) -> None:
        """在创建 Session 前拒绝已知引擎无法消费的模型协议，不替换用户路由。"""

        if route is None or profile.engine_name == "fake":
            return
        normalized_engine = profile.engine_name.casefold().replace("-", "_")
        supported_protocols = {
            "codex_cli": {
                "openai-compatible",
                "openai-chat-completions",
                "openai-completions",
                "openai-responses",
            },
            "deepseek": {
                "openai-compatible",
                "openai-chat-completions",
                "openai-completions",
            },
            "deepseek_harness": {
                "openai-compatible",
                "openai-chat-completions",
                "openai-completions",
            },
        }.get(normalized_engine)
        if supported_protocols is not None and route.protocol not in supported_protocols:
            raise DomainError(
                "ENGINE_MODEL_INCOMPATIBLE",
                "当前 ExecutionProfile 不支持所选 ModelRoute 协议",
                {
                    "engine_name": profile.engine_name,
                    "model_route_id": route.route_id,
                    "protocol": route.protocol,
                },
            )

    def _build_runtime_request(
        self,
        identity: IdentityContext,
        session: SessionRecord,
        run: RunRecord,
        prompt: str,
        resolved_agent: ResolvedAgent,
    ) -> RuntimeRequest:
        """只用 RunSnapshot 组装 Runtime 输入，不读取当前员工或 Deployment 默认。"""

        snapshot = run.snapshot
        if snapshot.workspace_id is not None:
            if (
                self.workspace_service is None
                or snapshot.conversation_id is None
                or snapshot.workspace_profile_id is None
                or snapshot.workspace_profile_version is None
            ):
                raise DomainError("WORKSPACE_UNAVAILABLE", "RunSnapshot 缺少工作区固定上下文")
            self.workspace_service.validate_run_workspace(
                identity,
                snapshot.workspace_id,
                conversation_id=snapshot.conversation_id,
                workspace_profile_id=snapshot.workspace_profile_id,
                workspace_profile_version=snapshot.workspace_profile_version,
            )
        return RuntimeRequest(
            run_id=run.run_id,
            session_ref=session.runtime_session_ref,
            harness_home_ref=session.harness_home_ref,
            prompt=prompt,
            workspace_ref=snapshot.workspace_id,
            skill_instructions=resolved_agent.skill_instructions,
            allowed_tools=resolved_agent.allowed_tools,
            system_prompt=resolved_agent.system_prompt,
            skill_file_packages=resolved_agent.skill_file_packages,
            employee_context=RuntimeEmployeeContext(
                employee_id=snapshot.employee_id,
                employee_version=snapshot.employee_version,
                system_prompt=resolved_agent.system_prompt,
                skill_refs=snapshot.skill_version_refs,
                skill_instructions=resolved_agent.skill_instructions,
                skill_files=resolved_agent.skill_file_contents,
                model_route_id=snapshot.model_route_id,
                model_alias=snapshot.model_alias,
            ),
            tool_definitions=resolved_agent.tool_definitions,
            mcp_servers=resolved_agent.mcp_servers,
            model_route_snapshot=snapshot.model_route_snapshot,
            runtime_options=snapshot.runtime_options,
            workspace_operations=snapshot.workspace_operations,
            workspace_allowed_extensions=snapshot.workspace_allowed_extensions,
            workspace_max_file_bytes=snapshot.workspace_max_file_bytes,
            workspace_max_files=snapshot.workspace_max_files,
            workspace_max_total_bytes=snapshot.workspace_max_total_bytes,
            workspace_delete_recovery_days=snapshot.workspace_delete_recovery_days,
            metadata={
                "execution_mode": "session_run",
                "engine_name": snapshot.engine_name or session.engine_name,
                "runtime_config_version": str(snapshot.runtime_config_version or ""),
                "platform_id": run.platform_id,
                "tenant_id": run.tenant_id,
                **({"conversation_id": snapshot.conversation_id} if snapshot.conversation_id else {}),
            },
        )

    def _collect_workspace_outputs(
        self,
        identity: IdentityContext,
        session: SessionRecord,
        run: RunRecord,
        workspace_lease,
        worker_id: str | None,
        result: RuntimeResult | None,
    ) -> RuntimeResult | None:
        """在 fencing lease 内收集完整文件，并将收集失败与 Runtime 终态分开记录。"""

        if workspace_lease is None or self.workspace_artifact_collector is None:
            return result
        try:
            collection = self.workspace_artifact_collector.collect(
                identity,
                workspace_id=run.snapshot.workspace_id or "",
                conversation_id=run.snapshot.conversation_id or "",
                workspace_profile_id=run.snapshot.workspace_profile_id or "",
                workspace_profile_version=run.snapshot.workspace_profile_version or 1,
                run_id=run.run_id,
                worker_id=worker_id or workspace_lease.lease_worker_id or f"sync-{identity.user_id}",
                fencing_token=workspace_lease.lease_fencing_token,
                source_engine=run.snapshot.engine_name or session.engine_name,
            )
            collection_status = collection.status
            attributes = {
                "artifact_count": len(collection.artifacts),
                "unchanged_file_count": collection.unchanged_files,
                "tombstoned_file_count": collection.tombstoned_files,
                "failure_count": len(collection.failures),
                "error_codes": [failure.error_code for failure in collection.failures],
                "manifest_revision": collection.manifest_revision,
            }
        except Exception as error:  # noqa: BLE001 - Runtime 终态已确定，收集失败单独可见
            _logger.warning("Workspace Artifact 收集失败: %s", type(error).__name__)
            collection_status = "FAILED"
            attributes = {
                "artifact_count": 0,
                "unchanged_file_count": 0,
                "tombstoned_file_count": 0,
                "failure_count": 1,
                "error_codes": ["WORKSPACE_COLLECTION_FAILED"],
            }
        self._append_span(
            session.trace_id,
            run_id=run.run_id,
            span_type=SpanType.WORKSPACE,
            status="collection_failed" if collection_status in {"FAILED", "PARTIAL_FAILED"} else "collected",
            parent_span_id=run.span_id,
            attributes=attributes,
        )
        if result is None:
            return None
        return replace(
            result,
            events=(
                *result.events,
                RuntimeEvent(
                    "workspace_collection_completed",
                    "WORKSPACE",
                    {
                        "status": collection_status,
                        "artifact_count": attributes["artifact_count"],
                        "failure_count": attributes["failure_count"],
                    },
                ),
            ),
        )

    def _event_to_span(
        self,
        trace_id: str,
        run: RunRecord,
        event: RuntimeEvent,
    ) -> TraceSpan | None:
        if event.event_type in {"run_started", "run_finished"}:
            return None
        type_by_name = {
            "TOOL": SpanType.TOOL,
            "RUNTIME": SpanType.RUNTIME,
            "MODEL": SpanType.MODEL,
            "RESULT": SpanType.RESULT,
        }
        span_type = type_by_name.get(event.span_type, SpanType.RUNTIME)
        if event.event_type == "tool/call":
            status = "running"
        elif event.event_type == "tool/result":
            data = event.payload.get("data", event.payload)
            message = data.get("message", {}) if isinstance(data, Mapping) else {}
            status = "failed" if isinstance(message, Mapping) and message.get("isError") else "succeeded"
        else:
            status = "failed" if event.event_type == "tool_denied" else "succeeded"
        attributes = self._trace_event_attributes(event)
        return self._append_span(
            trace_id,
            run_id=run.run_id,
            span_type=span_type,
            status=status,
            parent_span_id=run.span_id,
            attributes=attributes,
        )

    @staticmethod
    def _trace_event_attributes(event: RuntimeEvent) -> dict[str, object]:
        """只把可审计元数据写入 Trace；调用参数和工具正文留在内存供审批处理。"""

        payload = event.payload
        data = payload.get("data", payload)
        if not isinstance(data, Mapping):
            return {"event_type": event.event_type}

        attributes: dict[str, object] = {"event_type": event.event_type}
        for key in ("turn", "step", "source", "role", "provider", "model", "reason"):
            value = data.get(key)
            if isinstance(value, (str, int, float, bool)):
                attributes[key] = value

        if event.event_type == "tool/call":
            name = data.get("name")
            call_id = data.get("callId")
            if isinstance(name, str):
                attributes["tool_name"] = name
            if isinstance(call_id, str):
                attributes["call_id"] = call_id
            arguments = data.get("arguments")
            if arguments is not None:
                try:
                    normalized = (
                        json.loads(arguments)
                        if isinstance(arguments, str)
                        else arguments
                    )
                    canonical = json.dumps(
                        normalized,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        allow_nan=False,
                    ).encode("utf-8")
                except (TypeError, ValueError, json.JSONDecodeError):
                    canonical = str(arguments).encode("utf-8")
                attributes["arguments_sha256"] = hashlib.sha256(canonical).hexdigest()
                attributes["arguments_size_bytes"] = len(canonical)
            return attributes

        if event.event_type == "tool/result":
            message = data.get("message", {})
            if not isinstance(message, Mapping):
                message = {}
            call_id = message.get("toolCallId")
            if isinstance(call_id, str):
                attributes["tool_call_id"] = call_id
            is_error = message.get("isError")
            if isinstance(is_error, bool):
                attributes["is_error"] = is_error
            content = message.get("content")
            if isinstance(content, str):
                result_bytes = content.encode("utf-8")
            else:
                text_parts = [
                    str(item.get("text"))
                    for item in content
                    if isinstance(item, Mapping)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                ] if isinstance(content, list) else []
                result_bytes = (
                    "\n".join(text_parts).encode("utf-8")
                    if text_parts
                    else json.dumps(
                        content,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                        default=str,
                    ).encode("utf-8")
                )
            attributes["result_sha256"] = hashlib.sha256(result_bytes).hexdigest()
            attributes["result_size_bytes"] = len(result_bytes)
            return attributes

        for key in ("tool_name", "error_category", "error_code", "call_id", "status"):
            value = data.get(key)
            if isinstance(value, (str, int, float, bool)):
                attributes[key] = value
        return attributes

    def _create_approval_from_preview(
        self,
        identity: IdentityContext,
        run: RunRecord,
        session: SessionRecord,
        tool_definitions: tuple[object, ...],
        events: tuple[RuntimeEvent, ...],
        trace_spans: tuple[TraceSpan, ...],
        usage: UsageRecord,
        runtime_reference: RuntimeReference,
        *,
        run_fencing_token: int,
        result_ref: str | None = None,
    ) -> ToolApprovalRequest | None:
        """把成功 PREVIEW 的结果固定为加密审批对象，不在 Harness 内暴露 WRITE 工具。"""

        if (
            self.mcp_repository is None
            or self.conversation_repository is None
            or self.object_store is None
            or run.submitted_by_user_id is None
        ):
            return None

        calls: dict[str, tuple[object, dict[str, object]]] = {}
        for event in events:
            if event.event_type != "tool/call":
                continue
            data = event.payload.get("data", event.payload)
            if not isinstance(data, Mapping):
                continue
            call_id = data.get("callId")
            reported_name = data.get("name")
            if not isinstance(call_id, str) or not isinstance(reported_name, str):
                continue
            matching = [
                definition
                for definition in tool_definitions
                if getattr(definition, "remote_tool_name", None)
                and (
                    reported_name == definition.remote_tool_name
                    or reported_name.endswith("__" + str(definition.remote_tool_name))
                )
            ]
            if len(matching) != 1:
                continue
            raw_arguments = data.get("arguments", {})
            try:
                arguments = json.loads(raw_arguments) if isinstance(raw_arguments, str) else raw_arguments
            except json.JSONDecodeError:
                continue
            if isinstance(arguments, dict):
                calls[call_id] = (matching[0], arguments)

        for event in events:
            if event.event_type != "tool/result":
                continue
            data = event.payload.get("data", event.payload)
            if not isinstance(data, Mapping):
                continue
            message = data.get("message", {})
            if not isinstance(message, Mapping) or message.get("isError") is True:
                continue
            call_id = message.get("toolCallId")
            call = calls.get(call_id) if isinstance(call_id, str) else None
            if call is None:
                continue
            definition, preview_arguments = call
            preview_tool = self.catalog.repository.get_tool_version(
                identity, str(definition.tool_id), int(definition.tool_version)
            )
            if (
                preview_tool.protocol != "mcp"
                or preview_tool.mcp_risk_level is not McpRiskLevel.PREVIEW
                or preview_tool.remote_tool_name is None
                or preview_tool.mcp_server_profile_id is None
                or preview_tool.mcp_server_profile_version is None
            ):
                continue

            content = message.get("content", [])
            text_parts = [
                item["text"]
                for item in content
                if isinstance(item, Mapping)
                and item.get("type") == "text"
                and isinstance(item.get("text"), str)
            ] if isinstance(content, list) else []
            try:
                preview_result = json.loads("\n".join(text_parts))
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(preview_result, dict):
                continue
            confirmation_code = preview_result.get("confirmation_code")
            if not isinstance(confirmation_code, str) or not confirmation_code.strip():
                continue

            write_tools = []
            for tool_id, tool_version in run.snapshot.tool_version_refs:
                candidate = self.catalog.repository.get_tool_version(identity, tool_id, tool_version)
                if (
                    candidate.status is LifecycleStatus.PUBLISHED
                    and candidate.protocol == "mcp"
                    and candidate.mcp_risk_level is McpRiskLevel.WRITE
                    and candidate.preview_tool_name == preview_tool.remote_tool_name
                    and candidate.mcp_server_profile_id == preview_tool.mcp_server_profile_id
                    and candidate.mcp_server_profile_version == preview_tool.mcp_server_profile_version
                ):
                    write_tools.append(candidate)
            if len(write_tools) != 1:
                raise DomainError("MCP_CATALOG_DRIFT", "PREVIEW 未唯一绑定到已发布 WRITE ToolVersion")
            write_tool = write_tools[0]
            profile = self.mcp_repository.get_profile(
                identity,
                str(write_tool.mcp_server_profile_id),
                int(write_tool.mcp_server_profile_version),
            )
            if (
                profile.status is not McpProfileStatus.ACTIVE
                or write_tool.remote_tool_name not in profile.enabled_tool_names
                or write_tool.input_schema_sha256
                != compute_tool_input_schema_sha256(write_tool.input_schema)
            ):
                raise DomainError("MCP_CATALOG_DRIFT", "WRITE ToolVersion 与活动 MCP Profile 不一致")

            write_arguments = dict(preview_arguments)
            write_arguments["confirmation_code"] = confirmation_code
            required_fields = write_tool.input_schema.get("required", [])
            if not isinstance(required_fields, list) or any(
                not isinstance(name, str) or name not in write_arguments
                for name in required_fields
            ):
                raise DomainError("MCP_PREVIEW_ARGUMENT_MISMATCH", "PREVIEW 参数不足以生成完整 WRITE 参数")

            preview_payload = preview_result.get("preview", preview_result)
            safe_preview = self._sanitize_approval_preview(preview_payload, confirmation_code)
            preview_document = {
                "preview": safe_preview,
                "writes_performed": preview_result.get("writes_performed", False),
            }
            preview_bytes = self._canonical_json(preview_document)
            arguments_bytes = self._canonical_json(write_arguments)
            if not bool(getattr(self.object_store, "encryption_enabled", False)):
                raise DomainError(
                    "OBJECT_ENCRYPTION_REQUIRED",
                    "MCP 写操作审批参数与预览必须保存到启用静态加密的对象存储",
                )
            arguments_ref, arguments_digest = self._store_approval_object(
                identity, f"approval-{run.run_id}-arguments.json", arguments_bytes
            )
            preview_ref, preview_digest = self._store_approval_object(
                identity, f"approval-{run.run_id}-preview.json", preview_bytes
            )
            conversation_id = self.conversation_repository.get_conversation_id_for_run(
                identity, run.run_id
            )
            now = datetime.now(UTC)
            request = ToolApprovalRequest(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                approval_id=self._new_id("approval"),
                run_id=run.run_id,
                session_id=session.session_id,
                conversation_id=conversation_id,
                requested_by=run.submitted_by_user_id,
                tool_invocation_id=next(
                    span.span_id
                    for span in trace_spans
                    if span.span_type is SpanType.TOOL
                    and span.attributes.get("call_id") == call_id
                    and span.attributes.get("event_type") == "tool/call"
                ),
                tool_id=write_tool.tool_id,
                tool_version=write_tool.version,
                mcp_server_profile_id=write_tool.mcp_server_profile_id,
                mcp_server_profile_version=write_tool.mcp_server_profile_version,
                arguments_ref=arguments_ref,
                arguments_sha256=arguments_digest,
                preview_ref=preview_ref,
                preview_sha256=preview_digest,
                expires_at=now + timedelta(minutes=15),
            )
            created = self.mcp_repository.create_tool_approval(
                identity,
                request,
                run_fencing_token=run_fencing_token,
                trace_spans=trace_spans,
                usage=usage,
                runtime_reference=runtime_reference,
                result_ref=result_ref,
            )
            run.status = RuntimeStatus.AWAITING_APPROVAL
            return created
        return None

    def _store_approval_object(
        self, identity: IdentityContext, filename: str, content: bytes
    ) -> tuple[str, str]:
        digest = hashlib.sha256(content).hexdigest()
        upload = self.object_store.create_upload_intent(
            UploadRequest(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                filename=filename,
                mime_type="application/json",
                size_bytes=len(content),
                retention_policy="session",
                expected_sha256=digest,
            )
        )
        asset = self.object_store.complete_upload(upload.upload_id, content)
        return asset.object_ref, digest

    @staticmethod
    def _canonical_json(value: object) -> bytes:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

    @classmethod
    def _sanitize_approval_preview(cls, value: object, confirmation_code: str) -> object:
        """移除确认码和任何疑似凭据字段后，才生成用户可见预览对象。"""

        sensitive_markers = (
            "confirmation_code",
            "password",
            "secret",
            "token",
            "credential",
            "authorization",
            "api_key",
        )
        if isinstance(value, Mapping):
            return {
                str(key): cls._sanitize_approval_preview(item, confirmation_code)
                for key, item in value.items()
                if not any(marker in str(key).lower() for marker in sensitive_markers)
            }
        if isinstance(value, list):
            return [cls._sanitize_approval_preview(item, confirmation_code) for item in value]
        if isinstance(value, str) and confirmation_code:
            return value.replace(confirmation_code, "[已隐藏]")
        return value

    def _get_idempotent_run(
        self,
        identity: IdentityContext,
        session_id: str,
        idempotency_key: str | None,
        prompt_digest: str,
    ) -> RunRecord | None:
        if not idempotency_key:
            return None
        local_run_id = self._idempotency.get((*self._scope(identity, session_id), idempotency_key))
        if local_run_id is not None:
            previous = self._get_run(identity, local_run_id)
        elif self.persistence is not None and hasattr(self.persistence, "get_run_by_idempotency"):
            previous = self.persistence.get_run_by_idempotency(identity, session_id, idempotency_key)
        else:
            return None
        if previous is None:
            return None
        if previous.prompt_digest != prompt_digest:
            raise DomainError("IDEMPOTENCY_CONFLICT", "幂等键对应的请求内容已改变")
        return previous if local_run_id is not None else self._load_result(identity, previous)

    @contextmanager
    def _serialize_local_submission(self, key: tuple[str, str, str, str]) -> Iterator[None]:
        # 总锁只保护锁表。登记等候者后才等单键锁，并在最后一个请求退出时清理。
        with self._local_submission_locks_guard:
            entry = self._local_submission_locks.get(key)
            lock, users = entry if entry is not None else (Lock(), 0)
            self._local_submission_locks[key] = (lock, users + 1)
        try:
            with lock:
                yield
        finally:
            with self._local_submission_locks_guard:
                _, users = self._local_submission_locks[key]
                if users == 1:
                    del self._local_submission_locks[key]
                else:
                    self._local_submission_locks[key] = (lock, users - 1)

    def create_run(
        self,
        identity: IdentityContext,
        session_id: str,
        prompt: str,
        idempotency_key: str | None = None,
        *,
        reasoning_prompt_private: bool = False,
    ) -> RunRecord:
        """提交新运行或按当前租户和会话的幂等键返回原运行。"""

        if not prompt.strip():
            raise DomainError("INVALID_ARGUMENT", "prompt 不能为空")
        session = self.get_session(identity, session_id)
        persistent_submission = self.persistence is not None and hasattr(self.persistence, "submit_run")
        local_key = None
        if idempotency_key and not persistent_submission:
            local_key = (*self._scope(identity, session_id), idempotency_key)
        guard = self._serialize_local_submission(local_key) if local_key is not None else nullcontext()
        with guard:
            prepared = self._prepare_run(
                identity,
                session,
                prompt,
                idempotency_key,
                reasoning_prompt_private=reasoning_prompt_private,
            )
            if isinstance(prepared, RunRecord):
                return prepared
            run, resolved_agent = prepared
            run_key = self._scope(identity, run.run_id)
            if local_key is not None:
                # 发布独立的运行中记录，重放不会读到执行线程逐步填充的结果。
                self._runs[run_key] = replace(run, status=RuntimeStatus.RUNNING)
                self._idempotency[local_key] = run.run_id

        try:
            return self._execute_run(
                identity,
                session,
                prompt,
                idempotency_key,
                run,
                resolved_agent,
                persistent_submission=persistent_submission,
            )
        except Exception:
            self._mark_reasoning_unavailable(identity, run.run_id)
            if local_key is not None and self._runs[run_key].status is RuntimeStatus.RUNNING:
                # 已登记的运行若在准备调用或整理结果时异常，也保留原幂等记录。
                self._runs[run_key] = replace(
                    run, status=RuntimeStatus.UNKNOWN, error_category="RUNTIME_RESULT_UNKNOWN"
                )
            raise

    def prepare_conversation_turn(
        self,
        identity: IdentityContext,
        session_id: str,
        conversation_id: str,
        prompt: str,
    ) -> RunRecord:
        """基于固定 Session/Deployment 快照生成 QUEUED Run，不启动 Runtime。"""

        if not prompt.strip() or not conversation_id.strip():
            raise DomainError("INVALID_ARGUMENT", "conversation_id 和 turn 文本不能为空")
        session = self.get_session(identity, session_id)
        if session.status != "ACTIVE":
            raise DomainError("INVALID_STATE", "Session 不是 ACTIVE 状态")
        deployment = self._require_active_deployment(identity, session.deployment_id)
        resolved_agent = self._resolve_session_agent(
            identity, session, deployment, conversation_id=conversation_id
        )
        if resolved_agent.workspace_profile is not None and conversation_id:
            if self.workspace_service is None:
                raise DomainError("WORKSPACE_PROVIDER_UNAVAILABLE", "当前服务没有 Workspace Provider")
            workspace = self.workspace_service.ensure_workspace(
                identity,
                conversation_id,
                workspace_profile_id=resolved_agent.workspace_profile.profile_id,
                workspace_profile_version=resolved_agent.snapshot.workspace_profile_version or 1,
            )
            session.workspace_ref = workspace.storage_ref
            resolved_agent = replace(
                resolved_agent,
                snapshot=replace(resolved_agent.snapshot, workspace_id=workspace.workspace_id),
            )
            if self.persistence is not None and hasattr(self.persistence, "save_session_workspace_ref"):
                self.persistence.save_session_workspace_ref(identity, session.session_id, workspace.storage_ref)
        snapshot_data = asdict(resolved_agent.snapshot)
        snapshot_data["runtime_options"] = resolved_agent.snapshot.runtime_options.to_mapping(
            include_none=True
        )
        request_payload = {
            "conversation_id": conversation_id,
            "session_id": session_id,
            "submitted_by_user_id": identity.user_id,
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "snapshot": snapshot_data,
        }
        canonical_request = json.dumps(
            request_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        run = RunRecord(
            run_id=self._new_id("run"),
            session_id=session.session_id,
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            submitted_by_user_id=identity.user_id,
            trace_id=session.trace_id,
            prompt_digest=hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            snapshot=self._pin_reasoning_policy(
                identity,
                resolved_agent.snapshot,
                self._reasoning_policy(identity),
            ),
            status=RuntimeStatus.QUEUED,
        )
        run.context_snapshot = self.context_assembler.assemble(
            run_id=run.run_id,
            trace_id=session.trace_id,
            agent_ref=f"{run.snapshot.employee_id}:v{run.snapshot.employee_version}",
            skill_refs=run.snapshot.skill_version_ids,
            recent_messages=(),
            memory_refs=(),
            tool_result_refs=(),
        )
        return run

    def queue_prepared_run(
        self, identity: IdentityContext, run: RunRecord, idempotency_key: str
    ) -> RunRecord:
        """Fake 模式的本地排队边界；MySQL 必须使用含 Message 的联合事务。"""

        if self.persistence is not None:
            raise DomainError(
                "INVALID_STATE",
                "持久化 Conversation turn 必须通过 Message/Run 联合事务提交",
            )
        if not idempotency_key.strip():
            raise DomainError("INVALID_ARGUMENT", "idempotency_key 不能为空")
        if (
            run.platform_id != identity.platform_id
            or run.tenant_id != identity.tenant_id
            or run.submitted_by_user_id != identity.user_id
            or run.status is not RuntimeStatus.QUEUED
        ):
            raise DomainError("AUTHORIZATION_DENIED", "Run 快照与当前身份不一致")
        key = (*self._scope(identity, run.session_id), idempotency_key)
        with self._serialize_local_submission(key):
            existing_id = self._idempotency.get(key)
            if existing_id is not None:
                existing = self._get_run(identity, existing_id)
                if existing.prompt_digest != run.prompt_digest:
                    raise DomainError("IDEMPOTENCY_CONFLICT", "幂等键对应的请求内容已改变")
                return existing
            self._runs[self._scope(identity, run.run_id)] = run
            self._idempotency[key] = run.run_id
            return run

    def prepare_orchestration_run(
        self,
        identity: IdentityContext,
        session_id: str,
        conversation_id: str,
        prompt: str,
        *,
        orchestration_id: str,
        task_id: str,
        attempt_no: int,
    ) -> RunRecord:
        """为团队 Task 创建固定成员 Session 的子 Run，并保留父子 Trace 关联。"""

        if not orchestration_id.strip() or not task_id.strip() or attempt_no < 1:
            raise DomainError("INVALID_ARGUMENT", "编排、任务和尝试标识不能为空")
        prepared = self.prepare_conversation_turn(identity, session_id, conversation_id, prompt)
        return replace(
            prepared,
            orchestration_id=orchestration_id,
            task_id=task_id,
            attempt_no=attempt_no,
        )

    def run_orchestration_task(
        self,
        identity: IdentityContext,
        session_id: str,
        conversation_id: str,
        prompt: str,
        *,
        orchestration_id: str,
        task_id: str,
        attempt_no: int,
        idempotency_key: str,
        on_run_submitted: Callable[[RunRecord, str, int], None] | None = None,
        worker_id: str | None = None,
    ) -> RunRecord:
        """在指定成员 Session 上执行团队子任务，并固定父编排/任务/Attempt Trace 引用。"""

        session = self.get_session(identity, session_id)
        run = self.prepare_orchestration_run(
            identity, session_id, conversation_id, prompt,
            orchestration_id=orchestration_id, task_id=task_id, attempt_no=attempt_no,
        )
        deployment = self._require_active_deployment(identity, session.deployment_id)
        resolved_agent = self._resolve_session_agent(identity, session, deployment)
        persistent_submission = self.persistence is not None and hasattr(self.persistence, "submit_run")
        if persistent_submission:
            existing, created = self.persistence.submit_run(identity, run, idempotency_key)
            if not created:
                return self._load_result(identity, existing)
            actual_worker_id = worker_id or f"team-runtime-{get_ident()}"
            fencing_token = self.persistence.acquire_lease(
                identity, run.run_id, actual_worker_id, lease_seconds=30
            )
            if fencing_token is None:
                return self.persistence.get_run(identity, run.run_id)
            if on_run_submitted is not None:
                on_run_submitted(run, actual_worker_id, fencing_token)
            stop_heartbeat = Event()
            heartbeat = Thread(
                target=self._maintain_direct_run_lease,
                args=(identity, run.run_id, actual_worker_id, fencing_token, stop_heartbeat),
                name="team-run-lease-heartbeat",
                daemon=True,
            )
            heartbeat.start()
            try:
                return self._execute_run(
                    identity, session, prompt, idempotency_key, run, resolved_agent,
                    persistent_submission=True, claimed_fencing_token=fencing_token,
                    worker_id=actual_worker_id,
                )
            finally:
                stop_heartbeat.set()
                heartbeat.join(timeout=2)
        if on_run_submitted is not None:
            on_run_submitted(run, worker_id or f"team-runtime-{get_ident()}", 0)
        return self._execute_run(
            identity, session, prompt, idempotency_key, run, resolved_agent,
            persistent_submission=False,
        )

    def _maintain_direct_run_lease(
        self, identity: IdentityContext, run_id: str, worker_id: str, fencing_token: int, stop: Event
    ) -> None:
        """同步 Runtime 在 API 执行线程运行时续租，避免模型调用超过基础租约后误标 UNKNOWN。"""

        if self.persistence is None or not hasattr(self.persistence, "heartbeat"):
            return
        while not stop.wait(timeout=10):
            try:
                renewed = self.persistence.heartbeat(
                    identity, run_id, fencing_token, worker_id=worker_id, lease_seconds=30
                )
            except Exception:  # noqa: BLE001 — 失败后不再伪报租约仍有效
                return
            if not renewed:
                return

    def _prepare_run(
        self,
        identity: IdentityContext,
        session: SessionRecord,
        prompt: str,
        idempotency_key: str | None,
        *,
        reasoning_prompt_private: bool = False,
    ) -> RunRecord | tuple[RunRecord, ResolvedAgent]:
        session_id = session.session_id
        digest_payload = {
            "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
            "employee_id": session.employee_id,
            "employee_version": session.employee_version,
            "execution_profile_id": session.execution_profile_id,
            "execution_profile_version": session.execution_profile_version,
            "model_route_id": session.model_route_id,
            "model_alias": session.model_alias,
            "runtime_config_version": session.runtime_config_version,
            "runtime_profile_source": session.runtime_profile_source,
            "runtime_model_route_source": session.runtime_model_route_source,
            "runtime_options": session.runtime_options.to_mapping(include_none=True),
            "reasoning_prompt_private": reasoning_prompt_private,
            "model_route_snapshot": (
                session.model_route_snapshot.to_snapshot_dict()
                if session.model_route_snapshot is not None
                else None
            ),
        }
        prompt_digest = hashlib.sha256(
            json.dumps(
                digest_payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        # 已提交请求按原摘要重放；只有新请求需要通过当前部署准入。
        previous = self._get_idempotent_run(identity, session_id, idempotency_key, prompt_digest)
        if previous is not None:
            return previous
        if session.status != "ACTIVE":
            raise DomainError("INVALID_STATE", "Session 不是 ACTIVE 状态")
        try:
            deployment = self._require_active_deployment(identity, session.deployment_id)
        except DomainError as error:
            if error.code != "DEPLOYMENT_DISABLED":
                raise
            # 首次查询与下线之间可能已有同键请求提交，拒绝前用新读取确认。
            previous = self._get_idempotent_run(identity, session_id, idempotency_key, prompt_digest)
            if previous is not None:
                return previous
            raise

        resolved_agent = self._resolve_session_agent(identity, session, deployment)
        snapshot = self._pin_reasoning_policy(
            identity,
            resolved_agent.snapshot,
            self._reasoning_policy(identity),
        )
        if reasoning_prompt_private:
            snapshot = replace(snapshot, reasoning_prompt_private=True)
        run = RunRecord(
            run_id=self._new_id("run"),
            session_id=session.session_id,
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            submitted_by_user_id=identity.user_id,
            trace_id=session.trace_id,
            prompt_digest=prompt_digest,
            snapshot=snapshot,
            status=RuntimeStatus.UNKNOWN,
        )
        run.context_snapshot = self.context_assembler.assemble(
            run_id=run.run_id,
            trace_id=session.trace_id,
            agent_ref=f"{snapshot.employee_id}:v{snapshot.employee_version}",
            skill_refs=snapshot.skill_version_ids,
            recent_messages=(),
            memory_refs=(),
            tool_result_refs=(),
        )
        return run, resolved_agent

    def _execute_run(
        self,
        identity: IdentityContext,
        session: SessionRecord,
        prompt: str,
        idempotency_key: str | None,
        run: RunRecord,
        resolved_agent: ResolvedAgent,
        *,
        persistent_submission: bool,
        claimed_fencing_token: int | None = None,
        worker_id: str | None = None,
        prepared_sandbox: PreparedSandboxExecution | None = None,
    ) -> RunRecord:
        session_id = session.session_id
        snapshot = run.snapshot
        context_snapshot = run.context_snapshot
        assert context_snapshot is not None
        persistent_key = idempotency_key or run.run_id
        fencing_token: int | None = None
        if persistent_submission:
            if claimed_fencing_token is not None:
                # 独立 Worker 已经原子 claim；同步入口仍自行提交并取得租约。
                fencing_token = claimed_fencing_token
            else:
                existing_run, created = self.persistence.submit_run(identity, run, persistent_key)
                if not created:
                    # 其他请求可能仍在执行，后续重放继续从仓储读取最新状态。
                    return self._load_result(identity, existing_run)
                fencing_token = self.persistence.acquire_lease(
                    identity,
                    run.run_id,
                    worker_id or generate_database_id(),
                    lease_seconds=30,
                )
                if fencing_token is None:
                    return self.persistence.get_run(identity, run.run_id)

        run_span = self._append_span(
            session.trace_id,
            run_id=run.run_id,
            span_type=SpanType.RUN,
            status="running",
            parent_span_id=session.span_id,
            attributes={"employee_version": snapshot.employee_version},
        )
        run.span_id = run_span.span_id
        if prepared_sandbox is not None:
            self._append_span(
                session.trace_id,
                run_id=run.run_id,
                span_type=SpanType.SANDBOX,
                status="reused" if prepared_sandbox.reused else "provisioned",
                parent_span_id=run.span_id,
                attributes={
                    "provider_kind": prepared_sandbox.instance.provider_kind,
                    "runtime_class": prepared_sandbox.instance.runtime_class,
                    "reuse_scope": snapshot.execution_isolation_policy.reuse_scope.value,
                    "sandbox_instance_id": prepared_sandbox.instance.sandbox_instance_id,
                    "sandbox_scope_hash": prepared_sandbox.instance.scope_key_hash,
                    "policy_fingerprint": prepared_sandbox.instance.policy_fingerprint,
                    "worker_id": worker_id,
                },
            )
        if snapshot.workspace_id is not None:
            self._append_span(
                session.trace_id,
                run_id=run.run_id,
                span_type=SpanType.WORKSPACE,
                status="ready",
                parent_span_id=run.span_id,
                attributes={
                    "workspace_profile_id": snapshot.workspace_profile_id,
                    "workspace_profile_version": snapshot.workspace_profile_version,
                    "operation_allowlist": list(snapshot.workspace_operations),
                },
            )
        file_package_by_skill = {
            package.skill_id: package for package in snapshot.skill_file_packages
        }
        for skill_id in snapshot.skill_version_ids:
            file_package = file_package_by_skill.get(skill_id)
            self._append_span(
                session.trace_id,
                run_id=run.run_id,
                span_type=SpanType.SKILL,
                status="selected",
                parent_span_id=run.span_id,
                attributes={
                    "skill_id": skill_id,
                    **(
                        {
                            "file_manifest_sha256": file_package.manifest_sha256,
                            "file_count": len(file_package.files),
                            "entry_path": file_package.entry_path,
                        }
                        if file_package is not None
                        else {}
                    ),
                },
            )
        self._append_span(
            session.trace_id,
            run_id=run.run_id,
            span_type=SpanType.CONTEXT,
            status="assembled",
            parent_span_id=run.span_id,
            attributes={
                "snapshot_id": context_snapshot.snapshot_id,
                "total_tokens": context_snapshot.total_tokens,
            },
        )

        def finish_runtime_error(status: RuntimeStatus, error_category: str) -> RunRecord:
            """Trace 记录稳定错误类别；UNKNOWN 必须隔离 Session 且不得重试。"""

            self._mark_reasoning_unavailable(identity, run.run_id)
            run.status = status
            run.error_category = error_category
            self._runs[self._scope(identity, run.run_id)] = run
            self._append_span(
                session.trace_id,
                run_id=run.run_id,
                span_type=SpanType.RUNTIME,
                status="failed" if status is RuntimeStatus.FAILED else "unknown",
                parent_span_id=run.span_id,
                attributes={
                    "engine": run.snapshot.engine_name or session.engine_name,
                    "error_category": error_category,
                    "runtime_config_version": run.snapshot.runtime_config_version,
                },
            )
            if fencing_token is None:
                return run
            spans = tuple(
                span
                for span in self._spans.get(run.trace_id, [])
                if span.run_id in {"", run.run_id}
            )
            if hasattr(self.persistence, "complete_run"):
                if self.persistence.complete_run(identity, run, fencing_token, spans, None):
                    return run
                return self.persistence.get_run(identity, run.run_id)
            if status is RuntimeStatus.UNKNOWN and hasattr(self.persistence, "mark_unknown"):
                self.persistence.mark_unknown(identity, run.run_id, fencing_token)
                return self.persistence.get_run(identity, run.run_id)
            if hasattr(self.persistence, "finish_run"):
                self.persistence.finish_run(identity, run, fencing_token)
            return run

        try:
            runtime = self._runtime_for_run(session, run)
            runtime_request = self._build_runtime_request(identity, session, run, prompt, resolved_agent)
        except DomainError as error:
            # Provider、能力、资源快照和 RuntimeRequest 均在模型 Turn 出站前校验。
            return finish_runtime_error(RuntimeStatus.FAILED, error.code)

        try:
            self._begin_reasoning_capture(identity, run)
        except Exception as error:  # noqa: BLE001 - optional debug index cannot fail a Run.
            _logger.warning("reasoning capture index unavailable: %s", type(error).__name__)

        workspace_lease = prepared_sandbox.workspace_lease if prepared_sandbox is not None else None
        if run.snapshot.workspace_id is not None and workspace_lease is None:
            if self.workspace_service is None or run.snapshot.conversation_id is None:
                return finish_runtime_error(RuntimeStatus.FAILED, "WORKSPACE_UNAVAILABLE")
            timeout = (
                run.snapshot.runtime_options.timeout_seconds
                or 300
            )
            try:
                workspace_lease = self.workspace_service.acquire_worker_lease(
                    identity,
                    run.snapshot.workspace_id,
                    conversation_id=run.snapshot.conversation_id,
                    run_id=run.run_id,
                    worker_id=worker_id or f"sync-{identity.user_id}",
                    ttl_seconds=min(max(timeout, 1), 3600),
                )
                runtime_request = replace(
                    runtime_request,
                    workspace_fencing_token=workspace_lease.lease_fencing_token,
                )
                self._append_span(
                    session.trace_id,
                    run_id=run.run_id,
                    span_type=SpanType.WORKSPACE,
                    status="mounted",
                    parent_span_id=run.span_id,
                    attributes={
                        "workspace_id": workspace_lease.workspace_id,
                        "fencing_token": workspace_lease.lease_fencing_token,
                        "manifest_revision": workspace_lease.manifest_revision,
                    },
                )
            except DomainError as error:
                return finish_runtime_error(RuntimeStatus.FAILED, error.code)

        if workspace_lease is not None and runtime_request.workspace_fencing_token is None:
            runtime_request = replace(
                runtime_request,
                workspace_fencing_token=workspace_lease.lease_fencing_token,
            )
        if prepared_sandbox is not None:
            runtime_request = replace(
                runtime_request,
                sandbox_ref=prepared_sandbox.handle.opaque_ref,
                sandbox_provider_kind=prepared_sandbox.handle.provider_kind,
                sandbox_instance_id=prepared_sandbox.handle.sandbox_instance_id,
                sandbox_execution_slot_ref=(
                    prepared_sandbox.execution_slot.opaque_ref
                    if prepared_sandbox.execution_slot is not None else None
                ),
                sandbox_execution_slot_fencing_token=(
                    prepared_sandbox.execution_slot.fencing_token
                    if prepared_sandbox.execution_slot is not None else None
                ),
                authorized_workspaces=prepared_sandbox.authorized_workspaces,
                metadata={
                    **runtime_request.metadata,
                    "sandbox_runtime_class": prepared_sandbox.instance.runtime_class,
                },
            )

        try:
            result = runtime.run(runtime_request)
            if (
                prepared_sandbox is not None
                and prepared_sandbox.launch_spec is not None
                and prepared_sandbox.launch_spec.workspace_root is not None
            ):
                provider_file_count = prepared_sandbox.provider.sync_workspace_out(
                    prepared_sandbox.handle, prepared_sandbox.launch_spec
                )
                self._append_span(
                    session.trace_id,
                    run_id=run.run_id,
                    span_type=SpanType.SANDBOX,
                    status="workspace_synced",
                    parent_span_id=run.span_id,
                    attributes={
                        "provider_kind": prepared_sandbox.instance.provider_kind,
                        "sandbox_instance_id": prepared_sandbox.instance.sandbox_instance_id,
                        "workspace_file_count": provider_file_count,
                    },
                )
            result = self._collect_workspace_outputs(
                identity, session, run, workspace_lease, worker_id, result
            ) or result
            if (
                prepared_sandbox is not None
                and self.workspace_artifact_collector is not None
                and len(prepared_sandbox.authorized_workspaces) > 1
            ):
                leases_by_workspace = {
                    lease.workspace_id: lease for lease in prepared_sandbox.workspace_leases
                }
                for access in prepared_sandbox.authorized_workspaces:
                    if access.workspace_id == run.snapshot.workspace_id:
                        continue
                    if not set(access.operations).intersection({"create", "edit"}):
                        continue
                    leased = leases_by_workspace.get(access.workspace_id)
                    if leased is None:
                        continue
                    try:
                        collection = self.workspace_artifact_collector.collect(
                            identity,
                            workspace_id=access.workspace_id,
                            conversation_id=access.conversation_id,
                            workspace_profile_id=access.workspace_profile_id,
                            workspace_profile_version=access.workspace_profile_version,
                            run_id=run.run_id,
                            worker_id=worker_id or leased.lease_worker_id or f"sync-{identity.user_id}",
                            fencing_token=leased.lease_fencing_token,
                            source_engine=run.snapshot.engine_name or session.engine_name,
                            publish_artifacts=False,
                        )
                    except DomainError as error:
                        safe_error_code = (
                            error.code
                            if 1 <= len(error.code) <= 64
                            and error.code.isascii()
                            and all(
                                character.isupper() or character.isdigit() or character == "_"
                                for character in error.code
                            )
                            else "UNCLASSIFIED"
                        )
                        _logger.warning(
                            "PER_USER 共享 Workspace 收集失败 run_id=%s error_code=%s",
                            run.run_id,
                            safe_error_code,
                        )
                        continue
                    except Exception as error:  # noqa: BLE001 — Runtime 已返回，旁路收集失败不改写结果
                        error_type = type(error).__name__
                        if not error_type.isascii() or not error_type.isidentifier():
                            error_type = "Exception"
                        _logger.warning(
                            "PER_USER 共享 Workspace 收集失败 run_id=%s error_type=%s",
                            run.run_id,
                            error_type,
                        )
                        continue
                    self._append_span(
                        session.trace_id,
                        run_id=run.run_id,
                        span_type=SpanType.WORKSPACE,
                        status="shared_workspace_collected",
                        parent_span_id=run.span_id,
                        attributes={
                            "workspace_id": access.workspace_id,
                            "fencing_token": leased.lease_fencing_token,
                            "manifest_revision": collection.manifest_revision,
                            "shared_per_user": True,
                            "failure_count": len(collection.failures),
                        },
                    )
        except DomainError as error:
            self._collect_workspace_outputs(identity, session, run, workspace_lease, worker_id, None)
            if error.code in {
                "ENGINE_CONFIGURATION_REQUIRED",
                "ENGINE_CAPABILITY_UNSUPPORTED",
                "ENGINE_MODEL_INCOMPATIBLE",
                "ENGINE_PROVIDER_UNAVAILABLE",
                "SANDBOX_RUNTIME_UNAVAILABLE",
                "SANDBOX_RUNTIME_CAPABILITY_UNSUPPORTED",
                "SANDBOX_STATE_UNKNOWN",
            }:
                # Adapter 以稳定类别明确报告的配置错误属于出站前拒绝。
                return finish_runtime_error(RuntimeStatus.FAILED, error.code)
            safe_error_code = (
                error.code
                if 1 <= len(error.code) <= 64
                and error.code.isascii()
                and all(character.isupper() or character.isdigit() or character == "_" for character in error.code)
                else "UNCLASSIFIED"
            )
            _logger.warning(
                "Run Runtime 返回不确定 DomainError run_id=%s error_code=%s",
                run.run_id,
                safe_error_code,
            )
            finish_runtime_error(RuntimeStatus.UNKNOWN, "RUNTIME_RESULT_UNKNOWN")
            raise
        except Exception as error:
            self._collect_workspace_outputs(identity, session, run, workspace_lease, worker_id, None)
            _logger.warning(
                "Run Runtime 返回不确定异常 run_id=%s error_type=%s",
                run.run_id,
                type(error).__name__,
            )
            finish_runtime_error(RuntimeStatus.UNKNOWN, "RUNTIME_RESULT_UNKNOWN")
            raise
        finally:
            defer_shared_lease_release = (
                prepared_sandbox is not None
                and prepared_sandbox.execution_slot is not None
            )
            workspace_leases_to_release = (
                ()
                if defer_shared_lease_release
                else (
                    prepared_sandbox.workspace_leases
                    if prepared_sandbox is not None and prepared_sandbox.workspace_leases
                    else ((workspace_lease,) if workspace_lease is not None else ())
                )
            )
            if workspace_leases_to_release and self.workspace_service is not None:
                try:
                    for leased in reversed(workspace_leases_to_release):
                        released_workspace = self.workspace_service.release_worker_lease_if_owned(
                            identity,
                            leased.workspace_id,
                            run_id=run.run_id,
                            worker_id=leased.lease_worker_id or worker_id or f"sync-{identity.user_id}",
                            fencing_token=leased.lease_fencing_token,
                        )
                        if released_workspace is not None:
                            self._append_span(
                                session.trace_id,
                                run_id=run.run_id,
                                span_type=SpanType.WORKSPACE,
                                status="released",
                                parent_span_id=run.span_id,
                                attributes={
                                    "workspace_id": released_workspace.workspace_id,
                                    "fencing_token": released_workspace.lease_fencing_token,
                                    "manifest_revision": released_workspace.manifest_revision,
                                    "shared_per_user": len(workspace_leases_to_release) > 1,
                                },
                            )
                except Exception as error:  # noqa: BLE001 - lease expiry recovery must stay observable
                    _logger.warning("释放 Workspace lease 失败: %s", type(error).__name__)
        if prepared_sandbox is not None:
            self._append_span(
                session.trace_id,
                run_id=run.run_id,
                span_type=SpanType.SANDBOX,
                status=result.status.value,
                parent_span_id=run.span_id,
                attributes={
                    "provider_kind": prepared_sandbox.instance.provider_kind,
                    "sandbox_instance_id": prepared_sandbox.instance.sandbox_instance_id,
                    "runtime_status": result.status.value,
                    "worker_id": worker_id,
                },
            )
        session.runtime_session_ref = result.runtime_session_ref
        run.status = result.status
        # 失败 Runtime 的 text 可能是供应商诊断正文；错误只走稳定类别和 Trace 白名单。
        run.result_text = (
            ""
            if result.status in {RuntimeStatus.FAILED, RuntimeStatus.UNKNOWN}
            else result.text
        )
        if self.object_store is not None and run.result_text:
            result_bytes = run.result_text.encode("utf-8")
            upload = self.object_store.create_upload_intent(
                UploadRequest(
                    platform_id=identity.platform_id,
                    tenant_id=identity.tenant_id,
                    filename=f"run-{run.run_id}.txt",
                    mime_type="text/plain; charset=utf-8",
                    size_bytes=len(result_bytes),
                    retention_policy="session",
                    expected_sha256=hashlib.sha256(result_bytes).hexdigest(),
                )
            )
            result_asset = self.object_store.complete_upload(upload.upload_id, result_bytes)
            run.result_ref = result_asset.object_ref
        run.runtime_reference = RuntimeReference(
            engine_name=str(getattr(runtime, "engine_name", session.engine_name or "runtime")),
            runtime_session_ref=result.runtime_session_ref,
            runtime_result_ref=result.runtime_result_ref,
            runtime_workspace_ref=result.runtime_workspace_ref,
        )
        tool_error_category = next(
            (
                str(event.payload["error_category"])
                for event in result.events
                if event.event_type == "tool_denied" and "error_category" in event.payload
            ),
            None,
        )
        run.error_category = (
            (result.failure.category if result.failure is not None else None)
            or tool_error_category
            or ("RUNTIME_EXECUTION_FAILED" if result.status is RuntimeStatus.FAILED else None)
        )
        for event in result.events:
            self._event_to_span(session.trace_id, run, event)
        engine_name = str(getattr(runtime, "engine_name", session.engine_name or "runtime"))
        model_snapshot = run.snapshot.model_route_snapshot
        model_attributes: dict[str, object] = {
            "engine": engine_name,
            "usage_source": result.usage.source,
        }
        if model_snapshot is not None:
            model_attributes.update(
                {
                    "model_alias": model_snapshot.route_alias,
                    "model": model_snapshot.model_id,
                    "provider": model_snapshot.provider_kind,
                    "model_route_id": model_snapshot.route_id,
                    "model_route_version": model_snapshot.route_version,
                    "connection_id": model_snapshot.connection_id,
                }
            )
        elif snapshot.model_alias is not None:
            model_attributes["model_alias"] = snapshot.model_alias
        elif engine_name == "fake":
            model_attributes["model_alias"] = "fake-model"
        if result.failure is not None:
            model_attributes.update(
                {
                    "error_category": result.failure.category,
                    **(
                        {"http_status": result.failure.http_status}
                        if result.failure.http_status is not None
                        else {}
                    ),
                    **(
                        {"provider_error_code": result.failure.provider_error_code}
                        if result.failure.provider_error_code is not None
                        else {}
                    ),
                    **(
                        {"provider_request_id": result.failure.provider_request_id}
                        if result.failure.provider_request_id is not None
                        else {}
                    ),
                }
            )
        elif run.error_category is not None:
            model_attributes["error_category"] = run.error_category
        self._append_span(
            session.trace_id,
            run_id=run.run_id,
            span_type=SpanType.MODEL,
            status="succeeded" if result.status is RuntimeStatus.SUCCEEDED else "failed",
            parent_span_id=run.span_id,
            attributes=model_attributes,
        )
        self._append_span(
            session.trace_id,
            run_id=run.run_id,
            span_type=SpanType.RESULT,
            status=result.status.value,
            parent_span_id=run.span_id,
            attributes={"result_digest": hashlib.sha256(run.result_text.encode()).hexdigest()},
        )
        self._usage[run.run_id] = result.usage

        if (
            persistent_submission
            and fencing_token is not None
            and result.status is RuntimeStatus.SUCCEEDED
        ):
            assistant_message = self._assistant_message_ref(identity, run)
            run_spans = tuple(
                span
                for span in self._spans.get(run.trace_id, [])
                if span.run_id == run.run_id
            )
            approval = self._create_approval_from_preview(
                identity,
                run,
                session,
                tuple(resolved_agent.tool_definitions),
                tuple(result.events),
                run_spans,
                result.usage,
                run.runtime_reference,
                run_fencing_token=fencing_token,
                result_ref=run.result_ref,
            )
            if approval is not None:
                self._spans[run.trace_id] = [
                    replace(
                        span,
                        status="awaiting_approval",
                        attributes={
                            **span.attributes,
                            "approval_ref": approval.approval_id,
                            "approval_state": approval.state.value,
                        },
                    )
                    if span.span_id == approval.tool_invocation_id
                    else span
                    for span in self._spans.get(run.trace_id, [])
                ]
                self._runs[self._scope(identity, run.run_id)] = run
                self._save_assistant_message_after_approval(
                    identity, run, assistant_message
                )
                self._persist_reasoning_best_effort(
                    identity,
                    run,
                    tuple(result.events),
                    forbidden_texts=self._reasoning_forbidden_texts(
                        run, prompt, resolved_agent, tuple(result.events)
                    ),
                )
                return run

        self._runs[self._scope(identity, run.run_id)] = run
        if persistent_submission and fencing_token is not None:
            run_spans = tuple(
                span
                for span in self._spans.get(run.trace_id, [])
                if span.run_id in {"", run.run_id}
            )
            assistant_message = self._assistant_message_ref(identity, run)
            try:
                if assistant_message is not None and hasattr(
                    self.persistence, "complete_run_with_assistant_message"
                ):
                    committed = self.persistence.complete_run_with_assistant_message(
                        identity,
                        run,
                        fencing_token,
                        run_spans,
                        result.usage,
                        assistant_message,
                    )
                elif hasattr(self.persistence, "complete_run"):
                    committed = self.persistence.complete_run(
                        identity, run, fencing_token, run_spans, result.usage
                    )
                else:
                    committed = self.persistence.finish_run(identity, run, fencing_token)
            except Exception:
                # Runtime 已返回结果但结果/Trace/Usage 事务失败；不能让 lease 到期后重跑旧 Run。
                run.status = RuntimeStatus.UNKNOWN
                run.error_category = "RUN_RESULT_PERSISTENCE_UNKNOWN"
                self._runs[self._scope(identity, run.run_id)] = run
                if hasattr(self.persistence, "mark_unknown"):
                    self.persistence.mark_unknown(identity, run.run_id, fencing_token)
                raise
            if not committed:
                persisted = self.persistence.get_run(identity, run.run_id)
                self._runs[self._scope(identity, run.run_id)] = persisted
                return persisted
            if hasattr(self.persistence, "save_session_runtime_refs"):
                self.persistence.save_session_runtime_refs(
                    identity,
                    session.session_id,
                    runtime_session_ref=result.runtime_session_ref,
                    runtime_result_ref=result.runtime_result_ref,
                    harness_home_ref=session.harness_home_ref,
                )
        elif self.persistence is not None and hasattr(self.persistence, "save_run"):
            if hasattr(self.persistence, "register_session") and hasattr(self.persistence, "acquire_lease"):
                lease = self.persistence.acquire_lease(identity, session.session_id)
                self.persistence.save_run(
                    identity,
                    session.session_id,
                    run.run_id,
                    lease.fencing_token,
                    {
                        "employee_version": snapshot.employee_version,
                        "execution_profile_id": snapshot.execution_profile_id,
                        "execution_profile_version": snapshot.execution_profile_version,
                        "model_route_id": snapshot.model_route_id,
                        "trace_id": run.trace_id,
                    },
                    {
                        "runtime_session_ref": result.runtime_session_ref,
                        "result_ref": result.runtime_result_ref,
                    },
                )
            else:
                self.persistence.save_run(identity, run, idempotency_key or run.run_id)
            if hasattr(self.persistence, "save_session_runtime_refs"):
                self.persistence.save_session_runtime_refs(
                    identity,
                    session.session_id,
                    runtime_session_ref=result.runtime_session_ref,
                    runtime_result_ref=result.runtime_result_ref,
                    harness_home_ref=session.harness_home_ref,
                )
        self._persist_reasoning_best_effort(
            identity,
            run,
            tuple(result.events),
            forbidden_texts=self._reasoning_forbidden_texts(
                run, prompt, resolved_agent, tuple(result.events)
            ),
        )
        if idempotency_key and persistent_submission:
            self._idempotency[(*self._scope(identity, session_id), idempotency_key)] = run.run_id
        return run

    def execute_claimed_run(
        self,
        identity: IdentityContext,
        run: RunRecord,
        session: SessionRecord,
        prompt: str,
        *,
        worker_id: str,
        fencing_token: int,
        prepared_sandbox: PreparedSandboxExecution | None = None,
    ) -> RunRecord:
        """执行 Worker 已经 claim 并转入 RUNNING 的固定 Run，不重新解析当前员工版本。"""

        if self.persistence is None or not hasattr(self.persistence, "complete_run"):
            raise DomainError("INVALID_STATE", "claimed Run 执行需要持久化租约仓储")
        if identity.auth_source != "worker":
            raise DomainError("AUTHORIZATION_DENIED", "claimed Run 只能由受信 Worker 执行")
        if (
            run.status is not RuntimeStatus.RUNNING
            or run.platform_id != identity.platform_id
            or run.tenant_id != identity.tenant_id
            or session.platform_id != identity.platform_id
            or session.tenant_id != identity.tenant_id
            or run.session_id != session.session_id
            or run.submitted_by_user_id is None
            or not worker_id.strip()
            or fencing_token < 1
        ):
            raise DomainError("INVALID_STATE", "claim、租户或 Run 状态与执行上下文不一致")
        if not prompt.strip():
            raise DomainError("INVALID_ARGUMENT", "Run 输入正文不能为空")

        def finish_before_runtime(status: RuntimeStatus, error_code: str | None) -> RunRecord:
            run.status = status
            run.error_category = error_code
            if self.persistence.complete_run(identity, run, fencing_token, (), None):
                return run
            return self.persistence.get_run(identity, run.run_id)

        def lose_claimed_lease() -> RunRecord:
            if hasattr(self.persistence, "mark_unknown"):
                self.persistence.mark_unknown(identity, run.run_id, fencing_token)
            return self.persistence.get_run(identity, run.run_id)

        def lease_is_current() -> bool:
            if not hasattr(self.persistence, "is_run_lease_current"):
                return True
            return self.persistence.is_run_lease_current(
                identity, run.run_id, worker_id, fencing_token
            )

        current = (
            self.persistence.get_run(identity, run.run_id)
            if hasattr(self.persistence, "get_run")
            else run
        )
        if current.status is RuntimeStatus.CANCELLING:
            return finish_before_runtime(RuntimeStatus.CANCELLED, "SUBMITTER_CANCELLED")
        if current.status is not RuntimeStatus.RUNNING:
            return current
        if (
            run.snapshot.execution_isolation_policy.mode is ExecutionIsolationMode.SANDBOX_REQUIRED
            and prepared_sandbox is None
            and not self._runtime_is_simulation(run.snapshot.engine_name or session.engine_name)
        ):
            return finish_before_runtime(RuntimeStatus.FAILED, "SANDBOX_PROVIDER_UNAVAILABLE")
        if not lease_is_current():
            return lose_claimed_lease()

        try:
            # Worker 使用已持久化的提交用户作为模型授权主体；其角色保持 Worker 权限集，避免伪造 API 角色。
            authorization_identity = IdentityContext(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                user_id=run.submitted_by_user_id,
                roles=identity.roles,
                scopes=identity.scopes,
                auth_source="worker",
            )
            resolved_agent = self.agent_resolver.resolve_snapshot(
                identity,
                run.snapshot,
                authorization_identity=authorization_identity,
            )
        except Exception as error:  # noqa: BLE001 — 固定资源解析失败发生在 Runtime 出站前
            error_code = error.code if isinstance(error, DomainError) else "RUN_PREPARATION_FAILED"
            return finish_before_runtime(RuntimeStatus.FAILED, error_code)
        current = (
            self.persistence.get_run(identity, run.run_id)
            if hasattr(self.persistence, "get_run")
            else run
        )
        if current.status is RuntimeStatus.CANCELLING:
            return finish_before_runtime(RuntimeStatus.CANCELLED, "SUBMITTER_CANCELLED")
        if current.status is not RuntimeStatus.RUNNING:
            return current
        if not lease_is_current():
            return lose_claimed_lease()
        if run.context_snapshot is None:
            run.context_snapshot = self.context_assembler.assemble(
                run_id=run.run_id,
                trace_id=run.trace_id,
                agent_ref=f"{run.snapshot.employee_id}:v{run.snapshot.employee_version}",
                skill_refs=run.snapshot.skill_version_ids,
                recent_messages=(),
                memory_refs=(),
                tool_result_refs=(),
            )
        if hasattr(self.persistence, "list_session_trace"):
            existing_spans = list(
                self.persistence.list_session_trace(identity, session.session_id)
            )
            self._spans[session.trace_id] = existing_spans
            if not any(span.span_type is SpanType.SESSION for span in existing_spans):
                if not session.span_id:
                    session.span_id = self._new_id("span")
                self._spans[session.trace_id].append(
                    TraceSpan(
                        span_id=session.span_id,
                        trace_id=session.trace_id,
                        parent_span_id=None,
                        run_id="",
                        span_type=SpanType.SESSION,
                        status="started",
                        sequence=len(existing_spans) + 1,
                        attributes={
                            "session_id": session.session_id,
                            "deployment_id": session.deployment_id,
                            "employee_version": session.employee_version,
                        },
                    )
                )
        self._runs[self._scope(identity, run.run_id)] = run
        self._sessions[self._scope(identity, session.session_id)] = session
        try:
            runtime = self._runtime_for_run(session, run)
        except DomainError as error:
            return finish_before_runtime(RuntimeStatus.FAILED, error.code)
        if session.runtime_session_ref is None:
            try:
                session.runtime_session_ref = runtime.create_session(
                    self._build_runtime_request(identity, session, run, prompt, resolved_agent)
                )
                if hasattr(self.persistence, "save_session_runtime_refs"):
                    self.persistence.save_session_runtime_refs(
                        identity,
                        session.session_id,
                        runtime_session_ref=session.runtime_session_ref,
                        runtime_result_ref=None,
                        harness_home_ref=session.harness_home_ref,
                    )
            except Exception as error:  # noqa: BLE001 — Session 建立失败时尚未调用 Run
                error_code = error.code if isinstance(error, DomainError) else "RUNTIME_SESSION_CREATE_FAILED"
                return finish_before_runtime(RuntimeStatus.FAILED, error_code)

        # 取消可能恰好发生在 Runtime Session 创建期间；出站前再次读取当前状态。
        current = (
            self.persistence.get_run(identity, run.run_id)
            if hasattr(self.persistence, "get_run")
            else run
        )
        if current.status is RuntimeStatus.CANCELLING:
            capabilities = getattr(runtime, "capabilities", None)
            cancel = getattr(runtime, "cancel", None)
            try:
                cancelled = bool(
                    getattr(capabilities, "cancellation", False)
                    and callable(cancel)
                    and cancel(session.runtime_session_ref)
                )
            except Exception:  # noqa: BLE001 — 不能证明 Runtime Session 已停止
                cancelled = False
            if cancelled:
                return finish_before_runtime(RuntimeStatus.CANCELLED, "SUBMITTER_CANCELLED")
            if hasattr(self.persistence, "mark_unknown"):
                self.persistence.mark_unknown(identity, run.run_id, fencing_token)
            return self.persistence.get_run(identity, run.run_id)
        if current.status is not RuntimeStatus.RUNNING:
            return current
        if not lease_is_current():
            return lose_claimed_lease()

        try:
            return self._execute_run(
                identity,
                session,
                prompt,
                None,
                run,
                resolved_agent,
                persistent_submission=True,
                claimed_fencing_token=fencing_token,
                worker_id=worker_id,
                prepared_sandbox=prepared_sandbox,
            )
        except Exception:  # noqa: BLE001 — Runtime 出站后不能推断远端无副作用
            self._mark_reasoning_unavailable(identity, run.run_id)
            return self.persistence.get_run(identity, run.run_id)

    def test_employee_version(
        self,
        identity: IdentityContext,
        employee_id: str,
        version: int,
        prompt: str,
    ) -> RuntimeResult:
        """对 DRAFT 版本执行一次不创建 Deployment/Session/Run/Trace 的管理员预览。"""

        if "admin" not in identity.roles:
            raise DomainError("AUTHORIZATION_DENIED", "只有租户管理员可以测试员工版本")
        if not prompt.strip():
            raise DomainError("INVALID_ARGUMENT", "测试 prompt 不能为空")
        employee = self.catalog.repository.get_employee(identity, employee_id)
        if employee.status is LifecycleStatus.ARCHIVED:
            raise DomainError("INVALID_STATE", "已归档员工不能测试版本")
        employee_version = self.catalog.repository.get_employee_version(identity, employee_id, version)
        if employee_version.status not in {LifecycleStatus.DRAFT, LifecycleStatus.PUBLISHED}:
            raise DomainError("INVALID_STATE", "当前员工版本状态不支持测试")
        preview_version = (
            employee_version
            if employee_version.status is LifecycleStatus.PUBLISHED
            else replace(employee_version, status=LifecycleStatus.PUBLISHED)
        )
        deployment = Deployment(
            deployment_id=generate_database_id(),
            tenant_id=identity.tenant_id,
            employee_id=employee_id,
            employee_version=preview_version,
        )
        # 版本预览不是正式 Session；用临时只读策略承载当前 Runtime，不写入任何默认或租户 Profile。
        preview_profile = ExecutionProfile(
            profile_id="draft-preview",
            tenant_id=identity.tenant_id,
            engine_name=str(getattr(self.runtime, "engine_name", "fake")),
        ).publish()
        resolved_agent = self.agent_resolver.resolve(
            identity,
            deployment,
            runtime_profile=preview_profile,
            runtime_model_route_id=None,
        )
        return self.runtime.run(
            RuntimeRequest(
                run_id=generate_database_id(),
                session_ref=None,
                prompt=prompt,
                skill_instructions=resolved_agent.skill_instructions,
                allowed_tools=resolved_agent.allowed_tools,
                system_prompt=resolved_agent.system_prompt,
                skill_file_packages=resolved_agent.skill_file_packages,
                metadata={"execution_mode": "draft_test"},
            )
        )

    def get_run(self, identity: IdentityContext, run_id: str) -> RunRecord:
        try:
            run = self._get_run(identity, run_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND" or self.persistence is None or not hasattr(self.persistence, "get_run"):
                raise
            run = self.persistence.get_run(identity, run_id)
        return self._load_result(identity, run)

    def get_personal_sandbox_usage(
        self, identity: IdentityContext, run_ids: tuple[str, ...] = ()
    ) -> dict[str, object]:
        """展示本人占用；对话定位须再次通过参与权限，不能由沙箱归属推导访问权。"""
        if self.sandbox_lease_service is None:
            raise DomainError("SANDBOX_PROVIDER_UNAVAILABLE", "沙箱租约服务未配置")
        if len(run_ids) > 100 or any(not value or len(value) > 128 for value in run_ids):
            raise DomainError("INVALID_ARGUMENT", "任务标识最多 100 个且不能为空")
        now = datetime.now(UTC)
        used, instances, blocked = self.sandbox_lease_service.repository.personal_usage(
            identity, run_ids=run_ids, now=now
        )
        lookup = self.conversation_repository or self.conversation_lookup
        items = []
        for instance in instances:
            conversation = None
            if lookup is not None and instance.get("conversation_id") and instance.get("employee_id"):
                try:
                    candidate = lookup.get_conversation(identity, str(instance["conversation_id"]))
                    mode = getattr(candidate.conversation_mode, "value", candidate.conversation_mode)
                    if mode == ConversationMode.SINGLE_AGENT.value:
                        conversation = {
                            "id": candidate.conversation_id,
                            "title": candidate.title,
                            "employee_id": instance["employee_id"],
                        }
                except DomainError as error:
                    if error.code not in {"RESOURCE_NOT_FOUND", "AUTHORIZATION_DENIED"}:
                        raise
            expires = instance.get("expires_at")
            items.append({
                "id": instance["id"],
                "scope_type": instance["scope_type"],
                "expires_at": expires.isoformat() if expires else None,
                "conversation": conversation,
            })
        expiries = [item["expires_at"] for item in instances if item.get("expires_at") is not None]
        next_expiry = min(expiries).isoformat() if expiries else None
        slot_repository = self.sandbox_lease_service.slot_repository
        active_slots = (
            slot_repository.personal_active_count(
                identity, owner_user_hash=sha256_scope_key(identity.tenant_id, identity.user_id),
            )
            if slot_repository is not None else 0
        )
        concurrency = self.get_personal_sandbox_concurrency(identity)
        slot_waiting_run_ids: list[str] = []
        get_run = getattr(self.persistence, "get_run", None)
        if callable(get_run):
            for run_id in run_ids:
                try:
                    candidate = get_run(identity, run_id)
                except DomainError as error:
                    if error.code in {"RESOURCE_NOT_FOUND", "AUTHORIZATION_DENIED"}:
                        continue
                    raise
                if (
                    candidate.status is RuntimeStatus.QUEUED
                    and candidate.submitted_by_user_id == identity.user_id
                    and candidate.error_category == "SANDBOX_SLOT_LIMIT_REACHED"
                ):
                    slot_waiting_run_ids.append(candidate.run_id)
        return {
            "used": used,
            "idle": items,
            "waiting": [{**item, "next_idle_expires_at": next_expiry} for item in blocked],
            "user_active_slots": active_slots,
            "user_slot_limit": concurrency["effective_limit"],
            "slot_waiting_run_ids": slot_waiting_run_ids,
        }

    def get_personal_sandbox_concurrency(self, identity: IdentityContext) -> dict[str, object]:
        """返回认证用户的并发偏好及 Provider 当前可安全开放的上限。"""
        if self.sandbox_lease_service is None:
            raise DomainError("SANDBOX_PROVIDER_UNAVAILABLE", "沙箱租约服务未配置")
        repository = self.sandbox_lease_service.repository
        preferred = int(repository.get_concurrency_preference(identity))
        supported = False
        provider_limit: int | None = None
        if self.sandbox_provider_registry is not None:
            for option in self.sandbox_provider_registry.options():
                capabilities = option.availability.capabilities
                if (
                    option.availability.state.value == "available"
                    and capabilities.concurrent_isolated_execution
                    and capabilities.persistent_runtime_session_home
                    and capabilities.concurrent_workspace_access
                    and capabilities.per_run_model_egress
                    and capabilities.max_concurrent_slots > 1
                ):
                    supported = True
                    provider_limit = min(
                        provider_limit or capabilities.max_concurrent_slots,
                        capabilities.max_concurrent_slots,
                    )
        effective = min(preferred, provider_limit or 1) if supported else 1
        return {
            "max_concurrent_runs_per_user": preferred,
            "effective_limit": effective,
            "provider_concurrency_enabled": supported,
        }

    def set_personal_sandbox_concurrency(
        self, identity: IdentityContext, requested: int
    ) -> dict[str, object]:
        """未验收 Provider 时拒绝大于 1，避免保存看似生效的危险偏好。"""
        if not 1 <= requested <= 10:
            raise DomainError("INVALID_ARGUMENT", "个人并发上限必须在 1 至 10 之间")
        current = self.get_personal_sandbox_concurrency(identity)
        if requested > 1 and not current["provider_concurrency_enabled"]:
            raise DomainError(
                "SANDBOX_CONCURRENCY_UNAVAILABLE",
                "当前 Sandbox Provider 尚未通过逐 Run 并发隔离验收",
            )
        if self.sandbox_lease_service is None:
            raise DomainError("SANDBOX_PROVIDER_UNAVAILABLE", "沙箱租约服务未配置")
        repository = self.sandbox_lease_service.repository
        repository.set_concurrency_preference(identity, requested)
        return self.get_personal_sandbox_concurrency(identity)

    def stop_personal_idle_sandbox(self, identity: IdentityContext, sandbox_instance_id: str) -> dict[str, str]:
        """原子占有本人空闲实例，确认 Provider 销毁后才释放额度。"""
        if self.sandbox_lease_service is None or self.sandbox_provider_registry is None:
            raise DomainError("SANDBOX_PROVIDER_UNAVAILABLE", "沙箱回收服务未配置")
        owner = sha256_scope_key(identity.tenant_id, identity.user_id)
        instance = self.sandbox_lease_service.repository.claim_idle_for_stop(
            identity, sandbox_instance_id, owner
        )
        if not instance.provider_ref:
            raise DomainError("SANDBOX_STATE_UNKNOWN", "沙箱引用缺失，实例保留待回收")
        provider = self.sandbox_provider_registry.get(instance.provider_kind)
        if provider is None:
            raise DomainError("SANDBOX_PROVIDER_UNAVAILABLE", "沙箱 Provider 不可用，实例保留待回收")
        handle = SandboxHandle(instance.provider_kind, instance.provider_ref, instance.sandbox_instance_id)
        try:
            if provider.inspect(handle) is not SandboxProviderState.STOPPED:
                provider.stop(handle)
            if provider.inspect(handle) is not SandboxProviderState.STOPPED:
                raise DomainError("SANDBOX_STATE_UNKNOWN", "Provider 未确认沙箱已停止")
            provider.destroy(handle)
            stopped = self.sandbox_lease_service.mark_stopped(identity, instance)
        except DomainError:
            raise
        except Exception as error:  # 未确认销毁前保持 STOPPING 并占额度
            raise DomainError("SANDBOX_RECLAIM_FAILED", "沙箱回收未确认，后台将重试") from error
        self._record_sandbox_audit(
            identity, None, "SANDBOX_INSTANCE_RECLAIMED",
            resource_type="sandbox_instance", resource_id=stopped.sandbox_instance_id,
            policy_version=stopped.policy_version, provider_kind=stopped.provider_kind,
            sandbox_status=stopped.status.value, reclaim_reason="OWNER_REQUESTED",
        )
        return {"sandbox_instance_id": stopped.sandbox_instance_id, "status": stopped.status.value}

    def get_personal_run_activity(self, identity: IdentityContext, run_id: str) -> dict[str, str]:
        """只向提交者返回单员工任务状态，避免为轮询读取结果正文。"""

        try:
            run = self._get_run(identity, run_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND" or self.persistence is None or not hasattr(self.persistence, "get_run"):
                raise
            run = self.persistence.get_run(identity, run_id)
        if (
            run.submitted_by_user_id != identity.user_id
            or run.orchestration_id is not None
            or run.task_id is not None
        ):
            raise DomainError("RESOURCE_NOT_FOUND", "任务不存在")
        conversation_lookup = self.conversation_lookup or self.conversation_repository
        if run.snapshot.conversation_id and conversation_lookup is not None:
            conversation = conversation_lookup.get_conversation(identity, run.snapshot.conversation_id)
            mode = getattr(conversation.conversation_mode, "value", conversation.conversation_mode)
            if mode != ConversationMode.SINGLE_AGENT.value:
                raise DomainError("RESOURCE_NOT_FOUND", "任务不存在")
        return {"id": run.run_id, "status": run.status.value}

    def list_queued_runs(
        self,
        identity: IdentityContext,
        *,
        limit: int = 20,
        cursor: str | None = None,
        active: bool = False,
        group: str | None = None,
    ) -> QueuedRunPage:
        """返回本人单员工队列或活动任务；游标绑定身份和查询分组。"""

        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise DomainError("INVALID_ARGUMENT", "limit 必须在 1 到 100 之间")
        scope_hash = self._queued_runs_scope_hash(identity)
        if active:
            scope_hash = hashlib.sha256(f"{scope_hash}:active:{group}".encode()).hexdigest()
        decoded_cursor = self._decode_queued_runs_cursor(cursor, scope_hash) if cursor else None
        repository_query = getattr(self.persistence, "list_queued_runs", None)
        if callable(repository_query):
            rows, total = repository_query(
                identity,
                limit=limit + 1,
                cursor=decoded_cursor,
                **({"active": True, "group": group} if active else {}),
            )
        else:
            rows, total = self._list_memory_queued_runs(
                identity,
                limit=limit + 1,
                cursor=decoded_cursor,
                active=active,
                group=group,
            )

        has_more = len(rows) > limit
        items = tuple(rows[:limit])
        next_cursor = (
            self._encode_queued_runs_cursor(items[-1], scope_hash)
            if has_more and items
            else None
        )
        return QueuedRunPage(items, next_cursor, total)

    def _list_memory_queued_runs(
        self,
        identity: IdentityContext,
        *,
        limit: int,
        cursor: tuple[datetime, str] | None,
        active: bool = False,
        group: str | None = None,
    ) -> tuple[tuple[QueuedRunSummary, ...], int]:
        """为 Fake/内存模式提供与持久仓储相同的提交者和状态过滤。"""

        summaries: list[QueuedRunSummary] = []
        conversation_lookup = self.conversation_lookup or self.conversation_repository
        for run in self._runs.values():
            if (
                run.platform_id != identity.platform_id
                or run.tenant_id != identity.tenant_id
                or run.submitted_by_user_id != identity.user_id
                or run.status not in (
                    {RuntimeStatus.QUEUED, RuntimeStatus.STARTING, RuntimeStatus.RUNNING, RuntimeStatus.CANCELLING}
                    if active else {RuntimeStatus.QUEUED}
                )
                or (active and group == "running" and run.status is RuntimeStatus.QUEUED)
                or (active and group == "queued" and run.status is not RuntimeStatus.QUEUED)
                or run.orchestration_id is not None
                or run.task_id is not None
            ):
                continue
            conversation_id = run.snapshot.conversation_id
            conversation_title = None
            conversation = None
            if conversation_id is None and conversation_lookup is not None:
                for candidate in conversation_lookup.list_participant_conversations(identity):
                    bindings = conversation_lookup.list_bindings(
                        identity, candidate.conversation_id
                    )
                    if any(
                        binding.session_id == run.session_id
                        and binding.status == "ACTIVE"
                        and binding.team_member_id is None
                        for binding in bindings
                    ):
                        conversation_id = candidate.conversation_id
                        conversation = candidate
                        break
            if conversation_id is not None and conversation_lookup is not None:
                if conversation is None:
                    try:
                        conversation = conversation_lookup.get_conversation(identity, conversation_id)
                    except DomainError as error:
                        if error.code == "RESOURCE_NOT_FOUND":
                            continue
                        raise
                mode = getattr(conversation.conversation_mode, "value", conversation.conversation_mode)
                if mode != ConversationMode.SINGLE_AGENT.value:
                    continue
                conversation_title = conversation.title
            try:
                employee_name = self.catalog.repository.get_employee(
                    identity, run.snapshot.employee_id
                ).name
            except DomainError as error:
                if error.code != "RESOURCE_NOT_FOUND":
                    raise
                employee_name = "数字员工"
            summaries.append(
                QueuedRunSummary(
                    run_id=run.run_id,
                    session_id=run.session_id,
                    employee_id=run.snapshot.employee_id,
                    employee_name=employee_name,
                    conversation_id=conversation_id,
                    conversation_title=conversation_title,
                    created_at=self._queued_runs_as_utc(run.created_at),
                    status=run.status.value.upper(),
                    requires_sandbox=(
                        run.snapshot.execution_isolation_policy.mode is ExecutionIsolationMode.SANDBOX_REQUIRED
                    ),
                    queued_wait_reason=(run.error_category if run.status.value == "QUEUED" else None),
                )
            )
        summaries.sort(key=lambda item: (item.created_at, item.run_id))
        total = len(summaries)
        if cursor is not None:
            summaries = [
                item
                for item in summaries
                if (item.created_at, item.run_id) > cursor
            ]
        return tuple(summaries[:limit]), total

    @staticmethod
    def _queued_runs_as_utc(value: datetime) -> datetime:
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @staticmethod
    def _queued_runs_scope_hash(identity: IdentityContext) -> str:
        stable_scope = f"{identity.platform_id}\x00{identity.tenant_id}\x00{identity.user_id}"
        return hashlib.sha256(stable_scope.encode("utf-8")).hexdigest()

    @classmethod
    def _encode_queued_runs_cursor(
        cls,
        item: QueuedRunSummary,
        scope_hash: str,
    ) -> str:
        payload = json.dumps(
            {
                "created_at": cls._queued_runs_as_utc(item.created_at).isoformat(),
                "run_id": item.run_id,
                "scope_hash": scope_hash,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")

    @classmethod
    def _decode_queued_runs_cursor(
        cls,
        cursor: str,
        expected_scope_hash: str,
    ) -> tuple[datetime, str]:
        try:
            if not isinstance(cursor, str) or not cursor or len(cursor) > 2048:
                raise ValueError("cursor length")
            padding = "=" * ((4 - len(cursor) % 4) % 4)
            payload = base64.b64decode(cursor + padding, altchars=b"-_", validate=True)
            value = json.loads(payload.decode("utf-8"))
            created_at = datetime.fromisoformat(str(value["created_at"]))
            run_id = value["run_id"]
            if (
                set(value) != {"created_at", "run_id", "scope_hash"}
                or created_at.tzinfo is None
                or not isinstance(run_id, str)
                or not run_id.strip()
                or value["scope_hash"] != expected_scope_hash
            ):
                raise ValueError("cursor scope or values")
        except (ValueError, TypeError, KeyError, UnicodeDecodeError, json.JSONDecodeError, binascii.Error) as error:
            raise DomainError("INVALID_CURSOR", "排队任务游标无效") from error
        return cls._queued_runs_as_utc(created_at), run_id

    def request_run_cancellation(
        self, identity: IdentityContext, run_id: str
    ) -> RunRecord:
        """仅 Run 提交者能请求取消；已 claim 的 Run 由 Worker 处理 Runtime 取消。"""

        run = self.get_run(identity, run_id)
        if run.submitted_by_user_id is None or run.submitted_by_user_id != identity.user_id:
            raise DomainError("AUTHORIZATION_DENIED", "只有 Run 提交者可以请求取消")
        if self.persistence is not None and hasattr(
            self.persistence, "request_run_cancellation"
        ):
            state = self.persistence.request_run_cancellation(identity, run_id)
            run.status = RuntimeStatus(state.lower())
        elif run.status is RuntimeStatus.QUEUED:
            run.status = RuntimeStatus.CANCELLED
            run.error_category = "SUBMITTER_CANCELLED"
        else:
            raise DomainError(
                "INVALID_STATE",
                "Fake Runtime 不支持取消已经开始的同步 Run",
            )
        self._runs[self._scope(identity, run_id)] = run
        return self._load_result(identity, run)

    def _load_result(self, identity: IdentityContext, run: RunRecord) -> RunRecord:
        """通過租户授权对象仓储恢复 Run 正文，数据库只保留引用和摘要。"""

        if run.result_ref is not None and self.object_store is not None:
            try:
                run.result_text = self.object_store.read(
                    run.result_ref, identity.platform_id, identity.tenant_id
                ).decode("utf-8")
            except (PermissionError, UnicodeDecodeError) as error:
                raise DomainError("RESOURCE_NOT_FOUND", "Run 结果不存在") from error
        return run

    def get_session(self, identity: IdentityContext, session_id: str) -> SessionRecord:
        if self.persistence is not None and hasattr(self.persistence, "get_session"):
            session = self.persistence.get_session(identity, session_id)
            self._sessions[self._scope(identity, session_id)] = session
            return session
        try:
            return self._get_session(identity, session_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND" or self.persistence is None or not hasattr(self.persistence, "get_session"):
                raise
            return self.persistence.get_session(identity, session_id)

    def get_trace(self, identity: IdentityContext, run_id: str) -> RunTimeline:
        try:
            run = self._get_run(identity, run_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND" or self.persistence is None or not hasattr(self.persistence, "get_trace"):
                raise
            timeline = self.persistence.get_trace(identity, run_id)
            self._load_result(identity, timeline.run)
            return timeline
        spans = tuple(
            span
            for span in self._spans.get(run.trace_id, [])
            if span.run_id in {"", run.run_id}
        )
        usage = self._usage.get(run_id)
        if usage is None:
            usage = UsageRecord(0, 0, 0, source="UNAVAILABLE")
        return RunTimeline(
            run=run,
            spans=spans,
            usage=usage,
            runtime_reference=run.runtime_reference,
        )

    def get_reasoning_policy(self, identity: IdentityContext) -> ReasoningPolicy:
        """返回当前租户策略摘要；正文策略不包含任何对象内容。"""

        return self.reasoning_policy_service.get(identity)

    def update_reasoning_policy(
        self, identity: IdentityContext, policy: ReasoningPolicy
    ) -> ReasoningPolicy:
        return self.reasoning_policy_service.update(identity, policy)

    def get_reasoning_payload(self, identity: IdentityContext, run_id: str) -> ReasoningPayloadIndex:
        """读取租户范围的思考链索引，不自动把正文混入 Trace。"""
        try:
            return self.reasoning_payload_repository.get_payload(identity, run_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND":
                raise
            run = self.get_run(identity, run_id)
            policy = run.snapshot.reasoning_policy
            if not policy.enabled:
                status = ReasoningPayloadStatus.DISABLED
            elif run.status in {
                RuntimeStatus.QUEUED,
                RuntimeStatus.STARTING,
                RuntimeStatus.RUNNING,
                RuntimeStatus.AWAITING_APPROVAL,
            }:
                status = ReasoningPayloadStatus.CAPTURING
            else:
                status = ReasoningPayloadStatus.UNAVAILABLE
            now = datetime.now(UTC)
            return ReasoningPayloadIndex(
                platform_id=identity.platform_id,
                tenant_id=identity.tenant_id,
                payload_id=generate_database_id(),
                run_id=run_id,
                object_ref=None,
                content_sha256=None,
                size_bytes=0,
                encryption_key_version=None,
                redaction_version=policy.redaction_version,
                status=status,
                retention_expires_at=policy.expires_at(now=now) if policy.enabled else None,
                created_at=now,
                orchestration_id=run.orchestration_id,
                task_id=run.task_id,
            )

    def read_reasoning_document(
        self, identity: IdentityContext, run_id: str
    ) -> tuple[ReasoningPayloadIndex, dict[str, object] | None]:
        payload = self.get_reasoning_payload(identity, run_id)
        if payload.object_ref is None or payload.status in {
            ReasoningPayloadStatus.DISABLED,
            ReasoningPayloadStatus.UNAVAILABLE,
            ReasoningPayloadStatus.EXPIRED,
            ReasoningPayloadStatus.DELETED,
        }:
            return payload, None
        if self.reasoning_raw_store is None:
            return replace(payload, status=ReasoningPayloadStatus.UNAVAILABLE), None
        try:
            body = self.reasoning_raw_store.read(identity, payload.object_ref)
            value = json.loads(body.decode("utf-8"))
        except (DomainError, UnicodeDecodeError, json.JSONDecodeError):
            return replace(payload, status=ReasoningPayloadStatus.UNAVAILABLE), None
        return payload, value if isinstance(value, dict) else None

    def delete_reasoning_payload(self, identity: IdentityContext, run_id: str) -> ReasoningPayloadIndex:
        now = datetime.now(UTC)
        try:
            self.reasoning_payload_repository.get_payload(identity, run_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND":
                raise
            # 队列 Run 可能尚未创建 CAPTURING 索引；持久化墓碑避免后续 Worker 重新生成正文。
            synthetic = self.get_reasoning_payload(identity, run_id)
            tombstone = replace(
                synthetic,
                object_ref=None,
                content_sha256=None,
                size_bytes=0,
                encryption_key_version=None,
                status=ReasoningPayloadStatus.DELETED,
                deleted_at=now,
            )
            payload = self.reasoning_payload_repository.insert_payload(tombstone)
            if payload.status is not ReasoningPayloadStatus.DELETED:
                if not self.reasoning_payload_repository.update_status(
                    identity,
                    run_id,
                    ReasoningPayloadStatus.DELETED,
                    deleted_at=now,
                ):
                    raise DomainError("INVALID_STATE", "思考链删除状态未能持久化")
                payload = self.reasoning_payload_repository.get_payload(identity, run_id)
        else:
            if not self.reasoning_payload_repository.update_status(
                identity,
                run_id,
                ReasoningPayloadStatus.DELETED,
                deleted_at=now,
            ):
                raise DomainError("INVALID_STATE", "思考链删除状态未能持久化")
            payload = self.reasoning_payload_repository.get_payload(identity, run_id)
        if payload.object_ref is not None:
            if self.reasoning_raw_store is None:
                raise DomainError("OBJECT_STORE_UNAVAILABLE", "思考链对象存储不可用，删除任务已保留等待重试")
            self.reasoning_raw_store.delete(identity, payload.object_ref)
            self.reasoning_payload_repository.clear_object_ref(identity, run_id)
            payload = self.reasoning_payload_repository.get_payload(identity, run_id)
        return payload

    def get_session_trace(self, identity: IdentityContext, session_id: str) -> tuple[TraceSpan, ...]:
        try:
            session = self._get_session(identity, session_id)
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND" or self.persistence is None or not hasattr(self.persistence, "list_session_trace"):
                raise
            return self.persistence.list_session_trace(identity, session_id)
        return tuple(self._spans.get(session.trace_id, []))
