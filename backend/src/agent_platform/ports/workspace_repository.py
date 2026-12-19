"""Conversation Workspace 和文件清单的租户持久化端口。"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import ConversationWorkspace, WorkspaceFileEntry


class ConversationWorkspaceRepository(Protocol):
    """保存工作区租约和文件 manifest；文件字节由受控 Provider 管理。"""

    def create_workspace(self, identity: IdentityContext, value: ConversationWorkspace) -> None: ...

    def get_workspace(self, identity: IdentityContext, workspace_id: str) -> ConversationWorkspace: ...

    def get_workspace_for_conversation(
        self, identity: IdentityContext, conversation_id: str
    ) -> ConversationWorkspace | None: ...

    def list_workspaces_for_conversations(
        self, identity: IdentityContext, conversation_ids: tuple[str, ...]
    ) -> tuple[ConversationWorkspace, ...]: ...

    def acquire_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        expires_at: datetime,
    ) -> ConversationWorkspace: ...

    def release_lease(
        self,
        identity: IdentityContext,
        workspace_id: str,
        *,
        run_id: str,
        worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace: ...

    def extend_lease(
        self, identity: IdentityContext, workspace_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, expires_at: datetime,
    ) -> ConversationWorkspace: ...

    def list_files(
        self, identity: IdentityContext, workspace_id: str, *, include_deleted: bool = False
    ) -> tuple[WorkspaceFileEntry, ...]: ...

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
    ) -> ConversationWorkspace: ...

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
    ) -> tuple[WorkspaceFileEntry, ConversationWorkspace]: ...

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
    ) -> tuple[WorkspaceFileEntry, ConversationWorkspace]: ...

    def expire_tombstones(
        self, identity: IdentityContext, workspace_id: str, *, now: datetime
    ) -> tuple[WorkspaceFileEntry, ...]: ...
