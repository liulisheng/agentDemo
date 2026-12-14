"""Fake Conversation Workspace 仓储，执行租户、租约和清单并发约束。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime
from threading import RLock

from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import (
    ConversationWorkspace,
    ConversationWorkspaceStatus,
    WorkspaceFileEntry,
    WorkspaceFileState,
    normalize_workspace_path,
)


class InMemoryConversationWorkspaceRepository:
    """Fake 模式内存仓储；不保存文件字节，也不向客户端暴露存储路径。"""

    def __init__(self) -> None:
        self._lock = RLock()
        self._workspaces: dict[tuple[str, str, str], ConversationWorkspace] = {}
        self._conversation_index: dict[tuple[str, str, str], str] = {}
        self._files: dict[tuple[str, str, str, str], WorkspaceFileEntry] = {}

    @staticmethod
    def _scope(identity: IdentityContext, workspace_id: str) -> tuple[str, str, str]:
        return identity.platform_id, identity.tenant_id, workspace_id

    @staticmethod
    def _require_scope(identity: IdentityContext, value: ConversationWorkspace) -> None:
        if (value.platform_id, value.tenant_id) != (identity.platform_id, identity.tenant_id):
            raise DomainError("AUTHORIZATION_DENIED", "工作区不属于当前租户")

    @staticmethod
    def _manifest_hash(files: list[WorkspaceFileEntry]) -> str:
        rows = [
            (item.relative_path, item.content_sha256, item.size_bytes, item.state.value)
            for item in sorted(files, key=lambda row: (row.relative_path, row.file_id))
            if item.state is not WorkspaceFileState.DELETED
        ]
        encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def create_workspace(self, identity: IdentityContext, value: ConversationWorkspace) -> None:
        self._require_scope(identity, value)
        key = self._scope(identity, value.workspace_id)
        conversation_key = (identity.platform_id, identity.tenant_id, value.conversation_id)
        with self._lock:
            current_id = self._conversation_index.get(conversation_key)
            if current_id is not None:
                current = self._workspaces[(identity.platform_id, identity.tenant_id, current_id)]
                if current.workspace_profile_id != value.workspace_profile_id or current.workspace_profile_version != value.workspace_profile_version:
                    raise DomainError("WORKSPACE_POLICY_CONFLICT", "Conversation 已固定其他工作区策略")
                return
            self._workspaces[key] = value
            self._conversation_index[conversation_key] = value.workspace_id

    def get_workspace(self, identity: IdentityContext, workspace_id: str) -> ConversationWorkspace:
        with self._lock:
            value = self._workspaces.get(self._scope(identity, workspace_id))
        if value is None:
            raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
        return value

    def get_workspace_for_conversation(
        self, identity: IdentityContext, conversation_id: str
    ) -> ConversationWorkspace | None:
        key = (identity.platform_id, identity.tenant_id, conversation_id)
        with self._lock:
            workspace_id = self._conversation_index.get(key)
            if workspace_id is None:
                return None
            return self._workspaces[(identity.platform_id, identity.tenant_id, workspace_id)]

    def list_workspaces_for_conversations(
        self, identity: IdentityContext, conversation_ids: tuple[str, ...]
    ) -> tuple[ConversationWorkspace, ...]:
        """返回 tenant scope 候选；应用服务还要按当前 user 参与权过滤。"""

        wanted = set(conversation_ids)
        with self._lock:
            values = tuple(
                workspace
                for workspace in self._workspaces.values()
                if (workspace.platform_id, workspace.tenant_id)
                == (identity.platform_id, identity.tenant_id)
                and workspace.conversation_id in wanted
            )
        return tuple(sorted(values, key=lambda item: item.workspace_id))

    def acquire_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expires_at: datetime,
    ) -> ConversationWorkspace:
        now = datetime.now(UTC)
        with self._lock:
            key = self._scope(identity, workspace_id)
            value = self._workspaces.get(key)
            if value is None or value.status in {ConversationWorkspaceStatus.DELETING, ConversationWorkspaceStatus.DELETED}:
                raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
            if fencing_token <= value.lease_fencing_token:
                raise DomainError("WORKSPACE_STALE_FENCE", "工作区租约 fencing token 已过期")
            if (
                value.status is ConversationWorkspaceStatus.LEASED
                and value.lease_expires_at is not None
                and value.lease_expires_at > now
                and (value.lease_run_id, value.lease_worker_id) != (run_id, worker_id)
            ):
                raise DomainError("WORKSPACE_LEASE_HELD", "工作区正由其他 Run 使用")
            leased = replace(
                value,
                status=ConversationWorkspaceStatus.LEASED,
                lease_run_id=run_id,
                lease_worker_id=worker_id,
                lease_fencing_token=fencing_token,
                lease_expires_at=expires_at,
                updated_at=now,
            )
            self._workspaces[key] = leased
            return leased

    def release_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        with self._lock:
            key = self._scope(identity, workspace_id)
            value = self._workspaces.get(key)
            if value is None:
                raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
            self._assert_lease(value, run_id, worker_id, fencing_token, datetime.now(UTC))
            released = replace(
                value,
                status=ConversationWorkspaceStatus.READY,
                lease_run_id=None,
                lease_worker_id=None,
                lease_expires_at=None,
                updated_at=datetime.now(UTC),
            )
            self._workspaces[key] = released
            return released

    def list_files(
        self, identity: IdentityContext, workspace_id: str, *, include_deleted: bool = False
    ) -> tuple[WorkspaceFileEntry, ...]:
        self.get_workspace(identity, workspace_id)
        with self._lock:
            result = [
                value for (platform_id, tenant_id, current_workspace, _), value in self._files.items()
                if (platform_id, tenant_id, current_workspace) == self._scope(identity, workspace_id)
                and (include_deleted or value.state is WorkspaceFileState.ACTIVE)
            ]
        return tuple(sorted(result, key=lambda item: item.relative_path))

    def upsert_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        value: WorkspaceFileEntry,
        *,
        expected_revision: int,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        if value.workspace_id != workspace_id or value.state is not WorkspaceFileState.ACTIVE:
            raise DomainError("WORKSPACE_FILE_INVALID", "工作区文件清单项无效")
        normalized = normalize_workspace_path(value.relative_path)
        with self._lock:
            key = self._scope(identity, workspace_id)
            workspace = self._workspaces.get(key)
            if workspace is None:
                raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
            self._assert_revision(workspace, expected_revision)
            self._assert_lease(workspace, run_id, worker_id, fencing_token, datetime.now(UTC))
            file_key = (*key, value.file_id)
            existing = next(
                (item for (p, t, w, _), item in self._files.items()
                 if (p, t, w) == key and item.state is WorkspaceFileState.ACTIVE and item.relative_path == normalized),
                None,
            )
            if existing is not None and existing.file_id != value.file_id:
                file_key = (*key, existing.file_id)
            proposed_files = [
                item for (p, t, w, _), item in self._files.items()
                if (p, t, w) == key and item.file_id != file_key[3] and item.state is WorkspaceFileState.ACTIVE
            ] + [replace(value, relative_path=normalized)]
            used_bytes = sum(item.size_bytes for item in proposed_files)
            if used_bytes > workspace.quota_bytes or len(proposed_files) > workspace.quota_files:
                raise DomainError("WORKSPACE_QUOTA_EXCEEDED", "文件超出工作区配额")
            new_manifest = self._manifest_hash(proposed_files)
            self._files[file_key] = replace(value, relative_path=normalized)
            updated = replace(
                workspace,
                used_bytes=used_bytes,
                manifest_sha256=new_manifest,
                manifest_revision=workspace.manifest_revision + 1,
                updated_at=datetime.now(UTC),
            )
            self._workspaces[key] = updated
            return updated

    def tombstone_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        expected_revision: int,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expires_at: datetime,
        now: datetime,
    ) -> tuple[WorkspaceFileEntry, ConversationWorkspace]:
        normalized = normalize_workspace_path(relative_path)
        with self._lock:
            key = self._scope(identity, workspace_id)
            workspace = self._workspaces.get(key)
            if workspace is None:
                raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
            self._assert_revision(workspace, expected_revision)
            self._assert_lease(workspace, run_id, worker_id, fencing_token, now)
            file_key, entry = self._find_active_file(key, normalized)
            tombstone = replace(
                entry,
                state=WorkspaceFileState.TOMBSTONED,
                deleted_at=now,
                delete_expires_at=expires_at,
                updated_at=now,
            )
            self._files[file_key] = tombstone
            remaining = [
                item for (p, t, w, _), item in self._files.items()
                if (p, t, w) == key and item.state is WorkspaceFileState.ACTIVE
            ]
            updated = replace(
                workspace,
                used_bytes=sum(item.size_bytes for item in remaining),
                manifest_sha256=self._manifest_hash(remaining + [tombstone]),
                manifest_revision=workspace.manifest_revision + 1,
                updated_at=now,
            )
            self._workspaces[key] = updated
            return tombstone, updated

    def restore_file(
        self,
        identity: IdentityContext,
        workspace_id: str,
        relative_path: str,
        *,
        expected_revision: int,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        now: datetime,
    ) -> tuple[WorkspaceFileEntry, ConversationWorkspace]:
        normalized = normalize_workspace_path(relative_path)
        with self._lock:
            key = self._scope(identity, workspace_id)
            workspace = self._workspaces.get(key)
            if workspace is None:
                raise DomainError("RESOURCE_NOT_FOUND", "工作区不存在", {"resource": "workspace"})
            self._assert_revision(workspace, expected_revision)
            self._assert_lease(workspace, run_id, worker_id, fencing_token, now)
            tombstone = next(
                (
                    (file_key, item) for file_key, item in self._files.items()
                    if file_key[:3] == key and item.relative_path == normalized
                    and item.state is WorkspaceFileState.TOMBSTONED
                ),
                None,
            )
            if tombstone is None or tombstone[1].delete_expires_at is None or tombstone[1].delete_expires_at <= now:
                raise DomainError("WORKSPACE_FILE_EXPIRED", "文件已不在可恢复期限内")
            if any(
                file_key[:3] == key and item.state is WorkspaceFileState.ACTIVE and item.relative_path == normalized
                for file_key, item in self._files.items()
            ):
                raise DomainError("WORKSPACE_FILE_NAME_CONFLICT", "恢复路径已被其他文件占用")
            active_files = [
                item for file_key, item in self._files.items()
                if file_key[:3] == key and item.state is WorkspaceFileState.ACTIVE
            ]
            restored = replace(
                tombstone[1],
                state=WorkspaceFileState.ACTIVE,
                deleted_at=None,
                delete_expires_at=None,
                updated_at=now,
            )
            active_files.append(restored)
            used_bytes = sum(item.size_bytes for item in active_files)
            if used_bytes > workspace.quota_bytes or len(active_files) > workspace.quota_files:
                raise DomainError("WORKSPACE_QUOTA_EXCEEDED", "恢复文件会超过工作区配额")
            self._files[tombstone[0]] = restored
            updated = replace(
                workspace,
                used_bytes=used_bytes,
                manifest_sha256=self._manifest_hash(active_files),
                manifest_revision=workspace.manifest_revision + 1,
                updated_at=now,
            )
            self._workspaces[key] = updated
            return restored, updated

    def expire_tombstones(
        self, identity: IdentityContext, workspace_id: str, *, now: datetime
    ) -> tuple[WorkspaceFileEntry, ...]:
        key = self._scope(identity, workspace_id)
        self.get_workspace(identity, workspace_id)
        with self._lock:
            expired = []
            for file_key, entry in tuple(self._files.items()):
                if (
                    file_key[:3] == key
                    and entry.state is WorkspaceFileState.TOMBSTONED
                    and entry.delete_expires_at is not None
                    and entry.delete_expires_at <= now
                ):
                    updated = replace(entry, state=WorkspaceFileState.GC_PENDING, updated_at=now)
                    self._files[file_key] = updated
                    expired.append(updated)
            return tuple(expired)

    @staticmethod
    def _assert_revision(workspace: ConversationWorkspace, expected_revision: int) -> None:
        if workspace.manifest_revision != expected_revision:
            raise DomainError("WORKSPACE_REVISION_CONFLICT", "工作区文件清单已变化，请重新读取")

    @staticmethod
    def _assert_lease(
        workspace: ConversationWorkspace,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        now: datetime,
    ) -> None:
        if (
            workspace.status is not ConversationWorkspaceStatus.LEASED
            or workspace.lease_run_id != run_id
            or workspace.lease_worker_id != worker_id
            or workspace.lease_fencing_token != fencing_token
            or workspace.lease_expires_at is None
            or workspace.lease_expires_at <= now
        ):
            raise DomainError("WORKSPACE_STALE_FENCE", "工作区租约或 fencing token 已失效")

    def _find_active_file(
        self, key: tuple[str, str, str], relative_path: str
    ) -> tuple[tuple[str, str, str, str], WorkspaceFileEntry]:
        for file_key, entry in self._files.items():
            if file_key[:3] == key and entry.relative_path == relative_path and entry.state is WorkspaceFileState.ACTIVE:
                return file_key, entry
        raise DomainError("RESOURCE_NOT_FOUND", "工作区文件不存在", {"resource": "workspace_file"})
