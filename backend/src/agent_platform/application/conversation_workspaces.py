"""为单员工 Conversation 提供固定策略、隔离租约和文件清单操作。"""

from __future__ import annotations

import hashlib
import mimetypes
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from agent_platform.domain.common import DomainError
from agent_platform.domain.conversations import ConversationMode
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import (
    ConversationWorkspace,
    WorkspaceFileEntry,
    normalize_workspace_path,
)
from agent_platform.ports.conversation_repository import ConversationRepository
from agent_platform.ports.workspace_repository import ConversationWorkspaceRepository
from agent_platform.ports.workspaces import WorkspaceMode, WorkspaceProfile


@dataclass(frozen=True, slots=True)
class AuthorizedParticipantWorkspace:
    """当前用户参与者权限确认后的 Conversation Workspace 访问记录。"""

    workspace: ConversationWorkspace
    conversation_title: str
    profile: WorkspaceProfile
    root: Path = field(repr=False)


class ConversationWorkspaceService:
    """校验租户/参与者和 Run 租约后维护工作区策略与文件状态。"""

    def __init__(
        self,
        repository: ConversationWorkspaceRepository,
        conversations: ConversationRepository,
        profile_lookup: Callable[[IdentityContext, str, int], WorkspaceProfile],
        *,
        clock: Callable[[], datetime] | None = None,
        storage_provider=None,
        execution_slot_repository=None,
    ) -> None:
        self._repository = repository
        self._conversations = conversations
        self._profile_lookup = profile_lookup
        self._clock = clock or (lambda: datetime.now(UTC))
        self._storage_provider = storage_provider
        self._slot_repository = execution_slot_repository
        configure_slots = getattr(repository, "set_execution_slot_repository", None)
        if callable(configure_slots) and execution_slot_repository is not None:
            configure_slots(execution_slot_repository)

    def configure_execution_slot_repository(self, repository) -> None:
        """绑定逐 Run slot fence，用于校验 PER_USER sibling Workspace 文件访问。"""
        self._slot_repository = repository
        configure_slots = getattr(self._repository, "set_execution_slot_repository", None)
        if callable(configure_slots):
            configure_slots(repository)

    def list_authorized_participant_workspaces(
        self, identity: IdentityContext
    ) -> tuple[AuthorizedParticipantWorkspace, ...]:
        """按当前用户 participant 行列出可读工作区，并再次验证每个 Conversation。"""

        conversations = self._conversations.list_participant_conversations(identity)
        if not conversations:
            return ()
        conversation_by_id = {item.conversation_id: item for item in conversations}
        workspaces = self._repository.list_workspaces_for_conversations(
            identity,
            tuple(sorted(conversation_by_id)),
        )
        now = self._clock()
        result: list[AuthorizedParticipantWorkspace] = []
        for workspace in workspaces:
            conversation = conversation_by_id.get(workspace.conversation_id)
            if conversation is None or conversation.status == "DELETED":
                continue
            # DB 查询按 participant 过滤；再做逐对象读取，防止替换后的仓储漏掉授权边界。
            self._conversations.get_conversation(identity, workspace.conversation_id)
            if workspace.status.value in {"DELETING", "DELETED", "FAILED", "INIT"}:
                continue
            if workspace.expires_at is not None and workspace.expires_at <= now:
                continue
            profile = self._profile_lookup(
                identity,
                workspace.workspace_profile_id,
                version=workspace.workspace_profile_version,
            )
            self._validate_profile(profile)
            if not profile.files:
                continue
            if self._storage_provider is None:
                raise DomainError("WORKSPACE_PROVIDER_UNAVAILABLE", "未配置工作区存储 Provider")
            root = self._storage_provider.root_for_id(
                identity.platform_id,
                identity.tenant_id,
                workspace.workspace_id,
            )
            result.append(
                AuthorizedParticipantWorkspace(
                    workspace=workspace,
                    conversation_title=conversation.title,
                    profile=profile,
                    root=root,
                )
            )
        return tuple(sorted(result, key=lambda item: item.workspace.workspace_id))

    def ensure_workspace(
        self,
        identity: IdentityContext,
        conversation_id: str,
        *,
        workspace_profile_id: str,
        workspace_profile_version: int,
        storage_ref: str | None = None,
    ) -> ConversationWorkspace:
        conversation = self._conversations.get_conversation(identity, conversation_id)
        if conversation.conversation_mode is not ConversationMode.SINGLE_AGENT:
            raise DomainError("WORKSPACE_MODE_UNSUPPORTED", "本期只支持单员工 Conversation 工作区")
        profile = self._profile_lookup(
            identity, workspace_profile_id, version=workspace_profile_version
        )
        self._validate_profile(profile)
        existing = self._repository.get_workspace_for_conversation(identity, conversation_id)
        if existing is not None:
            if (
                existing.workspace_profile_id != workspace_profile_id
                or existing.workspace_profile_version != workspace_profile_version
            ):
                raise DomainError("WORKSPACE_POLICY_CONFLICT", "既有 Conversation 工作区策略已固定；请创建新会话")
            return existing
        retention = "conversation" if profile.persistent or profile.mode is WorkspaceMode.PERSISTENT else "session"
        expires_at = None if retention == "conversation" else self._clock() + timedelta(hours=24)
        workspace = ConversationWorkspace.new(
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            conversation_id=conversation_id,
            profile_id=workspace_profile_id,
            profile_version=workspace_profile_version,
            mode="persistent" if retention == "conversation" else "ephemeral",
            retention_policy=retention,
            storage_ref=storage_ref or "workspace:pending",
            quota_bytes=profile.max_total_bytes,
            quota_files=profile.max_files,
            expires_at=expires_at,
        )
        if self._storage_provider is not None:
            storage_ref = self._storage_provider.create(workspace)
            workspace = replace(workspace, storage_ref=storage_ref)
        elif storage_ref is None:
            raise DomainError("WORKSPACE_PROVIDER_UNAVAILABLE", "未配置工作区存储 Provider")
        self._repository.create_workspace(identity, workspace)
        # 并发创建时仓储保持唯一约束，再读回赢得创建的固定版本。
        resolved = self._repository.get_workspace_for_conversation(identity, conversation_id) or workspace
        if (
            resolved.workspace_profile_id != workspace_profile_id
            or resolved.workspace_profile_version != workspace_profile_version
        ):
            if self._storage_provider is not None and resolved.workspace_id != workspace.workspace_id:
                discard = getattr(self._storage_provider, "discard_unreferenced", None)
                if callable(discard):
                    discard(workspace)
            raise DomainError("WORKSPACE_POLICY_CONFLICT", "并发创建已固定其他工作区策略")
        if resolved.workspace_id != workspace.workspace_id and self._storage_provider is not None:
            discard = getattr(self._storage_provider, "discard_unreferenced", None)
            if callable(discard):
                discard(workspace)
        return resolved

    def acquire_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        ttl_seconds: int,
    ) -> ConversationWorkspace:
        if ttl_seconds < 1 or ttl_seconds > 3600:
            raise DomainError("WORKSPACE_LEASE_INVALID", "工作区租约时长无效")
        workspace = self._repository.get_workspace(identity, workspace_id)
        # 每次获取租约都重新验证 Conversation 参与权，不能只信任 opaque ref。
        self._conversations.get_conversation(identity, workspace.conversation_id)
        return self._repository.acquire_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expires_at=self._clock() + timedelta(seconds=ttl_seconds),
        )

    def release_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        return self._repository.release_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )

    def release_superseded_run_leases(
        self, identity: IdentityContext, run_id: str, current_worker_id: str,
    ) -> int:
        """仅供已重新领取且尚未启动 Runtime 的 Run 清理旧 Worker 预留。"""
        release_stale = getattr(self._repository, "release_superseded_run_leases", None)
        if not callable(release_stale):
            return 0
        return int(release_stale(identity, run_id, current_worker_id))

    def acquire_worker_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        conversation_id: str,
        run_id: str,
        worker_id: str,
        ttl_seconds: int,
    ) -> ConversationWorkspace:
        """为 ControlPlane 已授权的 Run 分配单调递增 Workspace fencing token。"""
        if ttl_seconds < 1 or ttl_seconds > 3600:
            raise DomainError("WORKSPACE_LEASE_INVALID", "工作区租约时长无效")
        leased = None
        for attempt in range(3):
            workspace = self._repository.get_workspace(identity, workspace_id)
            if workspace.conversation_id != conversation_id:
                raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
            token = workspace.lease_fencing_token + 1
            try:
                leased = self._repository.acquire_lease(
                    identity,
                    workspace_id,
                    run_id=run_id,
                    worker_id=worker_id,
                    fencing_token=token,
                    expires_at=self._clock() + timedelta(seconds=ttl_seconds),
                )
                break
            except DomainError as error:
                # 多 Worker 同时读取 token 后，胜者可能先获取再释放租约；重读一次最新 token，
                # 避免把已释放 Workspace 的合法新 Run 永久报为 stale fence。
                if error.code != "WORKSPACE_STALE_FENCE" or attempt == 2:
                    raise
        if leased is None:
            raise DomainError("WORKSPACE_STALE_FENCE", "工作区租约 fencing token 已过期")
        if self._storage_provider is not None:
            try:
                self._storage_provider.write_lease_state(leased)
            except Exception as error:
                self._repository.release_lease(
                    identity, workspace_id, run_id=run_id, worker_id=worker_id,
                    fencing_token=leased.lease_fencing_token,
                )
                raise DomainError("WORKSPACE_UNAVAILABLE", "工作区租约未能同步到执行环境") from error
        return leased

    def get_workspace(self, identity: IdentityContext, workspace_id: str) -> ConversationWorkspace:
        """按当前平台/租户身份读取已有工作区租约状态。"""
        return self._repository.get_workspace(identity, workspace_id)

    def extend_shared_worker_lease(
        self, identity: IdentityContext, workspace_id: str, *, owner_run_id: str,
        owner_worker_id: str, fencing_token: int, ttl_seconds: int,
    ) -> ConversationWorkspace:
        """PER_USER 同一 slot 宿主中的 sibling Run 续长原工作区 lease。"""
        if ttl_seconds < 1 or ttl_seconds > 3600:
            raise DomainError("WORKSPACE_LEASE_INVALID", "工作区租约时长无效")
        extended = self._repository.extend_lease(
            identity, workspace_id, run_id=owner_run_id, worker_id=owner_worker_id,
            fencing_token=fencing_token, expires_at=self._clock() + timedelta(seconds=ttl_seconds),
        )
        if self._storage_provider is not None:
            self._storage_provider.write_lease_state(extended)
        return extended

    def release_worker_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        released = self._repository.release_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )
        if self._storage_provider is not None:
            self._storage_provider.write_lease_state(released)
        return released

    def release_worker_lease_if_owned(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace | None:
        """幂等释放本 Run 仍持有的 fencing lease；迟到清理不能释放新 Run 的租约。"""

        try:
            workspace = self._repository.get_workspace(identity, workspace_id)
        except DomainError as error:
            if error.code == "RESOURCE_NOT_FOUND":
                return None
            raise
        if (
            workspace.status.value != "LEASED"
            or workspace.lease_run_id != run_id
            or workspace.lease_worker_id != worker_id
            or workspace.lease_fencing_token != fencing_token
        ):
            return None
        released = self._repository.release_lease(
            identity,
            workspace_id,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )
        if self._storage_provider is not None:
            self._storage_provider.write_lease_state(released)
        return released

    def validate_run_workspace(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        conversation_id: str,
        workspace_profile_id: str,
        workspace_profile_version: int,
    ) -> ConversationWorkspace:
        """Worker 装配 Runtime 前校验 RunSnapshot 固定的租户、Conversation 和 Profile 引用。"""

        workspace = self._repository.get_workspace(identity, workspace_id)
        if (
            workspace.conversation_id != conversation_id
            or workspace.workspace_profile_id != workspace_profile_id
            or workspace.workspace_profile_version != workspace_profile_version
        ):
            raise DomainError("WORKSPACE_SNAPSHOT_MISMATCH", "RunSnapshot 与 Conversation 工作区不一致")
        return workspace

    def list_files(
        self, identity: IdentityContext, conversation_id: str, *, include_deleted: bool = False
    ) -> tuple[WorkspaceFileEntry, ...]:
        self._conversations.get_conversation(identity, conversation_id)
        workspace = self._repository.get_workspace_for_conversation(identity, conversation_id)
        if workspace is None:
            return ()
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if "read" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略未授权读取文件")
        if include_deleted and "delete" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略未授权查看删除区")
        return self._repository.list_files(identity, workspace.workspace_id, include_deleted=include_deleted)

    def get_context(
        self, identity: IdentityContext, conversation_id: str
    ) -> tuple[ConversationWorkspace | None, WorkspaceProfile | None]:
        """读取当前参与者可见的 Workspace/Profile 状态，不返回宿主路径。"""

        self._conversations.get_conversation(identity, conversation_id)
        workspace = self._repository.get_workspace_for_conversation(identity, conversation_id)
        if workspace is None:
            return None, None
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        return workspace, profile

    def root_for_worker(self, identity: IdentityContext, workspace_id: str) -> Path:
        """仅受信 Worker 沙箱装配侧读取租户范围的目录，API 不序列化绝对路径。"""
        workspace = self._repository.get_workspace(identity, workspace_id)
        if self._storage_provider is None:
            raise DomainError("WORKSPACE_UNAVAILABLE", "当前工作区没有文件存储 Provider")
        root_for = getattr(self._storage_provider, "root_for", None)
        if not callable(root_for):
            raise DomainError("WORKSPACE_UNAVAILABLE", "当前存储 Provider 不支持沙箱目录挂载")
        return Path(root_for(workspace))

    def list_files_for_run(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        include_deleted: bool = False,
    ) -> tuple[WorkspaceFileEntry, ...]:
        """Worker Collector 在有效 fencing lease 内读取清单，不授予用户额外 read Tool。"""

        workspace = self._repository.get_workspace(identity, workspace_id)
        now = self._clock()
        active_lease = (
            workspace.status.value == "LEASED"
            and workspace.lease_run_id is not None
            and workspace.lease_worker_id is not None
            and workspace.lease_fencing_token == fencing_token
            and workspace.lease_expires_at is not None
            and workspace.lease_expires_at > now
        )
        same_run = (
            workspace.lease_run_id == run_id
            and workspace.lease_worker_id == worker_id
        )
        shared_sibling = bool(
            active_lease
            and not same_run
            and self._slot_repository is not None
            and self._slot_repository.shared_workspace_lease_allows(
                identity,
                workspace_id=workspace_id,
                owner_run_id=workspace.lease_run_id or "",
                owner_worker_id=workspace.lease_worker_id or "",
                sibling_run_id=run_id,
                sibling_worker_id=worker_id,
            )
        )
        if not active_lease or (not same_run and not shared_sibling):
            raise DomainError("WORKSPACE_STALE_FENCE", "Workspace Collector 租约或 fencing token 已失效")
        return self._repository.list_files(identity, workspace_id, include_deleted=include_deleted)

    def record_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        relative_path: str,
        content: bytes,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
        artifact_id: str | None = None,
        mime_type: str | None = None,
    ) -> ConversationWorkspace:
        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        path = normalize_workspace_path(relative_path)
        suffix = ("." + path.rsplit(".", 1)[-1].casefold()) if "." in path.rsplit("/", 1)[-1] else ""
        if suffix not in profile.allowed_extensions:
            raise DomainError("WORKSPACE_FILE_TYPE_DENIED", "此文件类型不在工作区允许范围内")
        if len(content) > profile.max_file_bytes:
            raise DomainError("WORKSPACE_QUOTA_EXCEEDED", "单文件超过工作区大小上限")
        existing = next(
            (item for item in self._repository.list_files(identity, workspace_id)
             if item.relative_path == path),
            None,
        )
        operation = "edit" if existing is not None else "create"
        if operation not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略未授权此文件操作")
        detected_mime = mime_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        file_entry = WorkspaceFileEntry(
            file_id=existing.file_id if existing is not None else WorkspaceFileEntry.new(
                workspace_id, path, detected_mime, len(content), hashlib.sha256(content).hexdigest(),
                artifact_id=artifact_id, source_run_id=run_id,
            ).file_id,
            workspace_id=workspace_id,
            relative_path=path,
            mime_type=detected_mime,
            size_bytes=len(content),
            content_sha256=hashlib.sha256(content).hexdigest(),
            artifact_id=artifact_id,
            source_run_id=run_id,
        )
        return self._repository.upsert_file(
            identity, workspace_id, file_entry,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
        )

    def delete_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
        confirmed: bool,
    ) -> WorkspaceFileEntry:
        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if "delete" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "删除工作区文件的权限未启用")
        if not confirmed:
            raise DomainError("WORKSPACE_DELETE_CONFIRMATION_REQUIRED", "删除前必须确认具体文件")
        now = self._clock()
        entry, _ = self._repository.tombstone_file(
            identity, workspace_id, relative_path,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expires_at=now + timedelta(days=profile.delete_recovery_days),
            now=now,
        )
        return entry

    def record_tool_deletion(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
        deleted_at: datetime,
        delete_expires_at: datetime,
    ) -> WorkspaceFileEntry:
        """把已由受限 Workspace Tool 软删除的文件同步为数据库 tombstone。"""

        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if "delete" not in (profile.file_operations or ()):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "删除工作区文件的权限未启用")
        entry, _ = self._repository.tombstone_file(
            identity,
            workspace_id,
            relative_path,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            expires_at=delete_expires_at,
            now=deleted_at,
        )
        return entry

    def restore_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expected_revision: int,
    ) -> WorkspaceFileEntry:
        workspace = self._repository.get_workspace(identity, workspace_id)
        if identity.auth_source != "worker":
            self._conversations.get_conversation(identity, workspace.conversation_id)
        profile = self._profile_lookup(
            identity, workspace.workspace_profile_id, version=workspace.workspace_profile_version
        )
        if not ({"create", "edit"} & set(profile.file_operations or ())):
            raise DomainError("WORKSPACE_OPERATION_DENIED", "工作区策略不允许恢复文件")
        entry, _ = self._repository.restore_file(
            identity, workspace_id, relative_path,
            expected_revision=expected_revision,
            run_id=run_id,
            worker_id=worker_id,
            fencing_token=fencing_token,
            now=self._clock(),
        )
        return entry

    @staticmethod
    def _validate_profile(profile: WorkspaceProfile) -> None:
        if not profile.files or not profile.file_operations:
            raise DomainError("WORKSPACE_POLICY_DISABLED", "工作区文件能力未启用")
        if WorkspaceMode(profile.mode) is WorkspaceMode.NO_FILES:
            raise DomainError("WORKSPACE_POLICY_INVALID", "no-files 策略不能绑定文件工作区")
