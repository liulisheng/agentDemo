"""Conversation 工作区和可恢复文件清单的租户领域模型。"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import PurePosixPath

from agent_platform.domain.common import _require_text, generate_database_id


class ConversationWorkspaceStatus(StrEnum):
    INIT = "INIT"
    READY = "READY"
    LEASED = "LEASED"
    FAILED = "FAILED"
    DELETING = "DELETING"
    DELETED = "DELETED"


class WorkspaceFileState(StrEnum):
    ACTIVE = "ACTIVE"
    TOMBSTONED = "TOMBSTONED"
    GC_PENDING = "GC_PENDING"
    DELETED = "DELETED"


def normalize_workspace_path(value: str) -> str:
    """只接受 NFC 规范的工作区相对路径，拒绝路径穿越和宿主路径。"""

    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise ValueError("工作区路径格式无效")
    normalized = unicodedata.normalize("NFC", value)
    path = PurePosixPath(normalized)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("工作区路径必须是无穿越的相对路径")
    if len(normalized.encode("utf-8")) > 512:
        raise ValueError("工作区相对路径超过 512 字节")
    return path.as_posix()


@dataclass(frozen=True, slots=True)
class ConversationWorkspace:
    """一个租户 Conversation 的持久工作区绑定和 fencing 租约。"""

    workspace_id: str
    platform_id: str
    tenant_id: str
    conversation_id: str
    workspace_profile_id: str
    workspace_profile_version: int
    mode: str
    retention_policy: str
    storage_ref: str
    quota_bytes: int
    quota_files: int
    manifest_sha256: str = "0" * 64
    manifest_revision: int = 0
    used_bytes: int = 0
    status: ConversationWorkspaceStatus | str = ConversationWorkspaceStatus.READY
    lease_run_id: str | None = None
    lease_worker_id: str | None = None
    lease_fencing_token: int = 0
    lease_expires_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def new(
        cls,
        *,
        platform_id: str,
        tenant_id: str,
        conversation_id: str,
        profile_id: str,
        profile_version: int,
        mode: str,
        retention_policy: str,
        storage_ref: str,
        quota_bytes: int,
        quota_files: int,
        expires_at: datetime | None = None,
    ) -> ConversationWorkspace:
        return cls(
            generate_database_id(), platform_id, tenant_id, conversation_id, profile_id,
            profile_version, mode, retention_policy, storage_ref, quota_bytes, quota_files,
            expires_at=expires_at,
        )

    def __post_init__(self) -> None:
        for name in ("workspace_id", "platform_id", "tenant_id", "conversation_id", "workspace_profile_id", "storage_ref"):
            _require_text(getattr(self, name), name)
        if self.workspace_profile_version < 1 or self.quota_bytes < 1 or self.quota_files < 1:
            raise ValueError("工作区版本和配额必须为正数")
        if self.mode not in {"ephemeral", "persistent"}:
            raise ValueError("工作区模式必须为 ephemeral 或 persistent")
        if self.retention_policy not in {"session", "conversation"}:
            raise ValueError("工作区保留策略无效")
        if self.manifest_revision < 0 or self.lease_fencing_token < 0:
            raise ValueError("工作区修订号不能为负数")
        if not self.manifest_sha256 or len(self.manifest_sha256) != 64:
            raise ValueError("manifest_sha256 必须是 SHA-256")
        object.__setattr__(self, "status", ConversationWorkspaceStatus(self.status))
        if self.status is ConversationWorkspaceStatus.LEASED and (
            not self.lease_run_id or not self.lease_worker_id or self.lease_expires_at is None
        ):
            raise ValueError("LEASED 工作区必须绑定 Run、Worker 和租约到期时间")


@dataclass(frozen=True, slots=True)
class WorkspaceFileEntry:
    """工作区相对路径、收集版本和可恢复软删除状态。"""

    file_id: str
    workspace_id: str
    relative_path: str
    mime_type: str
    size_bytes: int
    content_sha256: str
    artifact_id: str | None = None
    source_run_id: str | None = None
    state: WorkspaceFileState | str = WorkspaceFileState.ACTIVE
    deleted_at: datetime | None = None
    delete_expires_at: datetime | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def new(
        cls,
        workspace_id: str,
        relative_path: str,
        mime_type: str,
        size_bytes: int,
        content_sha256: str,
        *,
        artifact_id: str | None = None,
        source_run_id: str | None = None,
    ) -> WorkspaceFileEntry:
        return cls(generate_database_id(), workspace_id, relative_path, mime_type, size_bytes,
                   content_sha256, artifact_id, source_run_id)

    def __post_init__(self) -> None:
        for name in ("file_id", "workspace_id", "mime_type"):
            _require_text(getattr(self, name), name)
        object.__setattr__(self, "relative_path", normalize_workspace_path(self.relative_path))
        if self.size_bytes < 0:
            raise ValueError("文件大小不能为负数")
        digest = self.content_sha256.lower()
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("content_sha256 必须是 SHA-256")
        object.__setattr__(self, "content_sha256", digest)
        object.__setattr__(self, "state", WorkspaceFileState(self.state))
