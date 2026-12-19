"""MySQL Conversation Workspace 仓储，所有读写均固定在平台和租户复合范围。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import (
    ConversationWorkspace,
    ConversationWorkspaceStatus,
    WorkspaceFileEntry,
    WorkspaceFileState,
    normalize_workspace_path,
)
from agent_platform.ports.workspace_repository import ConversationWorkspaceRepository


def _utc(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


class MySqlConversationWorkspaceRepository(ConversationWorkspaceRepository):
    """事务化持久化工作区租约与文件清单，不保存文件正文。"""

    _WORKSPACE_COLUMNS = (
        "workspace_id,platform_id,tenant_id,conversation_id,workspace_profile_id,workspace_profile_version,"
        "mode,retention_policy,storage_ref,manifest_sha256,manifest_revision,quota_bytes,quota_files,used_bytes,"
        "status,lease_run_id,lease_worker_id,lease_fencing_token,lease_expires_at,expires_at,created_at,updated_at"
    )
    _FILE_COLUMNS = (
        "file_id,workspace_id,relative_path,mime_type,size_bytes,content_sha256,artifact_id,source_run_id,"
        "file_state,deleted_at,delete_expires_at,updated_at"
    )

    def __init__(self, connection_factory) -> None:
        self._connection_factory = connection_factory
        self._slot_repository = None

    def set_execution_slot_repository(self, repository) -> None:
        """绑定 slot 仓储，以验证同一 PER_USER SandboxInstance 的 sibling Workspace 访问。"""
        self._slot_repository = repository

    @contextmanager
    def _transaction(self) -> Iterator[tuple[Any, Any]]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            connection.start_transaction()
            yield connection, cursor
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
            connection.close()

    @contextmanager
    def _reader(self) -> Iterator[tuple[Any, Any]]:
        connection = self._connection_factory()
        cursor = connection.cursor()
        try:
            yield connection, cursor
        finally:
            cursor.close()
            connection.close()

    @staticmethod
    def _not_found(resource: str) -> DomainError:
        return DomainError("RESOURCE_NOT_FOUND", "资源不存在", {"resource": resource})

    @staticmethod
    def _scope(identity: IdentityContext) -> tuple[str, str]:
        return identity.platform_id, identity.tenant_id

    def create_workspace(self, identity: IdentityContext, value: ConversationWorkspace) -> None:
        if (value.platform_id, value.tenant_id) != self._scope(identity):
            raise DomainError("AUTHORIZATION_DENIED", "工作区不属于当前租户")
        with self._transaction() as (_, cursor):
            cursor.execute(
                "INSERT INTO conversation_workspaces "
                "(platform_id,tenant_id,workspace_id,conversation_id,workspace_profile_id,workspace_profile_version,"
                "mode,retention_policy,storage_ref,manifest_sha256,manifest_revision,quota_bytes,quota_files,used_bytes,"
                "status,lease_fencing_token,expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON DUPLICATE KEY UPDATE workspace_id=workspace_id",
                (
                    identity.platform_id, identity.tenant_id, value.workspace_id, value.conversation_id,
                    value.workspace_profile_id, value.workspace_profile_version, value.mode,
                    value.retention_policy, value.storage_ref, value.manifest_sha256, value.manifest_revision,
                    value.quota_bytes, value.quota_files, value.used_bytes, value.status.value,
                    value.lease_fencing_token, value.expires_at,
                ),
            )

    def get_workspace(self, identity: IdentityContext, workspace_id: str) -> ConversationWorkspace:
        with self._reader() as (_, cursor):
            cursor.execute(
                f"SELECT {self._WORKSPACE_COLUMNS} FROM conversation_workspaces "
                "WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s",
                (*self._scope(identity), workspace_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise self._not_found("workspace")
        return self._workspace_from_row(row)

    def get_workspace_for_conversation(
        self, identity: IdentityContext, conversation_id: str
    ) -> ConversationWorkspace | None:
        with self._reader() as (_, cursor):
            cursor.execute(
                f"SELECT {self._WORKSPACE_COLUMNS} FROM conversation_workspaces "
                "WHERE platform_id=%s AND tenant_id=%s AND conversation_id=%s",
                (*self._scope(identity), conversation_id),
            )
            row = cursor.fetchone()
        return self._workspace_from_row(row) if row is not None else None

    def list_workspaces_for_conversations(
        self, identity: IdentityContext, conversation_ids: tuple[str, ...]
    ) -> tuple[ConversationWorkspace, ...]:
        """仅批量读取同租户授权 Conversation 的工作区，不接受 workspace id 列表。"""

        conversations = tuple(sorted(set(conversation_ids)))
        if not conversations:
            return ()
        placeholders = ",".join("%s" for _ in conversations)
        with self._reader() as (_, cursor):
            cursor.execute(
                f"SELECT {self._WORKSPACE_COLUMNS} FROM conversation_workspaces "
                f"WHERE platform_id=%s AND tenant_id=%s AND conversation_id IN ({placeholders}) "
                "ORDER BY workspace_id",
                (*self._scope(identity), *conversations),
            )
            rows = cursor.fetchall()
        return tuple(self._workspace_from_row(row) for row in rows)

    def acquire_lease(
        self, identity: IdentityContext, workspace_id: str, *, run_id: str, worker_id: str,
        fencing_token: int, expires_at: datetime,
    ) -> ConversationWorkspace:
        now = datetime.now(UTC)
        with self._transaction() as (_, cursor):
            workspace = self._select_workspace_for_update(cursor, identity, workspace_id)
            self._assert_new_lease(workspace, run_id, worker_id, fencing_token, now)
            cursor.execute(
                "UPDATE conversation_workspaces SET status='LEASED',lease_run_id=%s,lease_worker_id=%s,"
                "lease_fencing_token=%s,lease_expires_at=%s WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s",
                (run_id, worker_id, fencing_token, expires_at, *self._scope(identity), workspace_id),
            )
        return self.get_workspace(identity, workspace_id)

    def release_lease(
        self, identity: IdentityContext, workspace_id: str, *, run_id: str, worker_id: str,
        fencing_token: int,
    ) -> ConversationWorkspace:
        now = datetime.now(UTC)
        with self._transaction() as (_, cursor):
            workspace = self._select_workspace_for_update(cursor, identity, workspace_id)
            self._assert_lease(workspace, run_id, worker_id, fencing_token, now)
            cursor.execute(
                "UPDATE conversation_workspaces SET status='READY',lease_run_id=NULL,lease_worker_id=NULL,"
                "lease_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s",
                (*self._scope(identity), workspace_id),
            )
        return self.get_workspace(identity, workspace_id)

    def release_superseded_run_leases(
        self, identity: IdentityContext, run_id: str, current_worker_id: str,
    ) -> int:
        """Run 尚未启动且已被新 Worker 领取时，清除同 Run 旧 Worker 的预启动锁。"""
        with self._transaction() as (_, cursor):
            cursor.execute(
                "SELECT workspace_id FROM conversation_workspaces WHERE platform_id=%s AND tenant_id=%s "
                "AND status='LEASED' AND lease_run_id=%s AND lease_worker_id<>%s FOR UPDATE",
                (*self._scope(identity), run_id, current_worker_id),
            )
            rows = cursor.fetchall()
            for (workspace_id,) in rows:
                cursor.execute(
                    "UPDATE conversation_workspaces SET status='READY',lease_run_id=NULL,"
                    "lease_worker_id=NULL,lease_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s "
                    "AND workspace_id=%s AND status='LEASED' AND lease_run_id=%s AND lease_worker_id<>%s",
                    (*self._scope(identity), workspace_id, run_id, current_worker_id),
                )
            return len(rows)

    def extend_lease(
        self, identity: IdentityContext, workspace_id: str, *, run_id: str,
        worker_id: str, fencing_token: int, expires_at: datetime,
    ) -> ConversationWorkspace:
        """保留原 Run/fencing 所有者，仅延长共享 Workspace 的租期。"""
        now = datetime.now(UTC)
        with self._transaction() as (_, cursor):
            workspace = self._select_workspace_for_update(cursor, identity, workspace_id)
            self._assert_lease(workspace, run_id, worker_id, fencing_token, now)
            cursor.execute(
                "UPDATE conversation_workspaces SET lease_expires_at=GREATEST(lease_expires_at,%s) "
                "WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s AND status='LEASED' "
                "AND lease_run_id=%s AND lease_worker_id=%s AND lease_fencing_token=%s",
                (expires_at, *self._scope(identity), workspace_id, run_id, worker_id, fencing_token),
            )
        return self.get_workspace(identity, workspace_id)

    def list_files(
        self, identity: IdentityContext, workspace_id: str, *, include_deleted: bool = False
    ) -> tuple[WorkspaceFileEntry, ...]:
        with self._reader() as (_, cursor):
            query = f"SELECT {self._FILE_COLUMNS} FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s"
            if not include_deleted:
                query += " AND file_state='ACTIVE'"
            cursor.execute(query + " ORDER BY relative_path,file_id", (*self._scope(identity), workspace_id))
            rows = cursor.fetchall()
        return tuple(self._file_from_row(row) for row in rows)

    def upsert_file(
        self, identity: IdentityContext, workspace_id: str, value: WorkspaceFileEntry, *,
        expected_revision: int, run_id: str, worker_id: str, fencing_token: int,
    ) -> ConversationWorkspace:
        path = normalize_workspace_path(value.relative_path)
        path_hash = hashlib.sha256(path.encode("utf-8")).hexdigest()
        now = datetime.now(UTC)
        with self._transaction() as (_, cursor):
            workspace = self._select_workspace_for_update(cursor, identity, workspace_id)
            shared_access = self._assert_workspace_run_access(
                cursor, identity, workspace, run_id, worker_id, fencing_token, now,
            )
            self._assert_revision(workspace, expected_revision, allow_shared_sibling=shared_access)
            cursor.execute(
                "SELECT file_id,size_bytes FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s "
                "AND workspace_id=%s AND active_path_sha256=%s FOR UPDATE",
                (*self._scope(identity), workspace_id, path_hash),
            )
            existing = cursor.fetchone()
            file_id = str(existing[0]) if existing is not None else value.file_id
            cursor.execute(
                "INSERT INTO conversation_workspace_files (platform_id,tenant_id,workspace_id,file_id,relative_path,"
                "active_path_sha256,mime_type,size_bytes,content_sha256,artifact_id,source_run_id,file_state) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ACTIVE') "
                "ON DUPLICATE KEY UPDATE relative_path=VALUES(relative_path),active_path_sha256=VALUES(active_path_sha256),"
                "mime_type=VALUES(mime_type),size_bytes=VALUES(size_bytes),content_sha256=VALUES(content_sha256),"
                "artifact_id=VALUES(artifact_id),source_run_id=VALUES(source_run_id),file_state='ACTIVE',deleted_at=NULL,delete_expires_at=NULL",
                (*self._scope(identity), workspace_id, file_id, path, path_hash, value.mime_type, value.size_bytes,
                 value.content_sha256, value.artifact_id, value.source_run_id),
            )
            files = self._list_files_in_transaction(cursor, identity, workspace_id, include_deleted=False)
            self._check_quota(workspace, files)
            self._update_manifest(cursor, identity, workspace, files)
        return self.get_workspace(identity, workspace_id)

    def tombstone_file(
        self, identity: IdentityContext, workspace_id: str, relative_path: str, *, expected_revision: int,
        run_id: str, worker_id: str, fencing_token: int, expires_at: datetime, now: datetime,
    ) -> tuple[WorkspaceFileEntry, ConversationWorkspace]:
        path = normalize_workspace_path(relative_path)
        path_hash = hashlib.sha256(path.encode("utf-8")).hexdigest()
        with self._transaction() as (_, cursor):
            workspace = self._select_workspace_for_update(cursor, identity, workspace_id)
            shared_access = self._assert_workspace_run_access(
                cursor, identity, workspace, run_id, worker_id, fencing_token, now,
            )
            self._assert_revision(workspace, expected_revision, allow_shared_sibling=shared_access)
            cursor.execute(
                f"SELECT {self._FILE_COLUMNS} FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s "
                "AND workspace_id=%s AND active_path_sha256=%s AND file_state='ACTIVE' FOR UPDATE",
                (*self._scope(identity), workspace_id, path_hash),
            )
            row = cursor.fetchone()
            if row is None:
                raise self._not_found("workspace_file")
            cursor.execute(
                "UPDATE conversation_workspace_files SET active_path_sha256=NULL,file_state='TOMBSTONED',"
                "deleted_at=%s,delete_expires_at=%s WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s AND file_id=%s",
                (now, expires_at, *self._scope(identity), workspace_id, str(row[0])),
            )
            files = self._list_files_in_transaction(cursor, identity, workspace_id, include_deleted=True)
            self._update_manifest(cursor, identity, workspace, files)
            tombstone = self._file_from_row(tuple(row[:8]) + ("TOMBSTONED", now, expires_at, now))
        return tombstone, self.get_workspace(identity, workspace_id)

    def restore_file(
        self, identity: IdentityContext, workspace_id: str, relative_path: str, *, expected_revision: int,
        run_id: str, worker_id: str, fencing_token: int, now: datetime,
    ) -> tuple[WorkspaceFileEntry, ConversationWorkspace]:
        path = normalize_workspace_path(relative_path)
        path_hash = hashlib.sha256(path.encode("utf-8")).hexdigest()
        with self._transaction() as (_, cursor):
            workspace = self._select_workspace_for_update(cursor, identity, workspace_id)
            shared_access = self._assert_workspace_run_access(
                cursor, identity, workspace, run_id, worker_id, fencing_token, now,
            )
            self._assert_revision(workspace, expected_revision, allow_shared_sibling=shared_access)
            cursor.execute(
                f"SELECT {self._FILE_COLUMNS} FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s "
                "AND workspace_id=%s AND relative_path=%s AND file_state='TOMBSTONED' FOR UPDATE",
                (*self._scope(identity), workspace_id, path),
            )
            row = cursor.fetchone()
            expiry = _utc(row[10]) if row is not None else None
            if row is None or expiry is None or expiry <= now:
                raise DomainError("WORKSPACE_FILE_EXPIRED", "文件已不在可恢复期限内")
            cursor.execute(
                "SELECT file_id FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s "
                "AND workspace_id=%s AND active_path_sha256=%s FOR UPDATE",
                (*self._scope(identity), workspace_id, path_hash),
            )
            if cursor.fetchone() is not None:
                raise DomainError("WORKSPACE_FILE_NAME_CONFLICT", "恢复路径已被其他文件占用")
            cursor.execute(
                "UPDATE conversation_workspace_files SET active_path_sha256=%s,file_state='ACTIVE',"
                "deleted_at=NULL,delete_expires_at=NULL WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s AND file_id=%s",
                (path_hash, *self._scope(identity), workspace_id, str(row[0])),
            )
            files = self._list_files_in_transaction(cursor, identity, workspace_id, include_deleted=False)
            self._check_quota(workspace, files)
            self._update_manifest(cursor, identity, workspace, files)
            restored = self._file_from_row(tuple(row[:8]) + ("ACTIVE", None, None, row[11]))
        return restored, self.get_workspace(identity, workspace_id)

    def expire_tombstones(
        self, identity: IdentityContext, workspace_id: str, *, now: datetime
    ) -> tuple[WorkspaceFileEntry, ...]:
        with self._transaction() as (_, cursor):
            self._select_workspace_for_update(cursor, identity, workspace_id)
            cursor.execute(
                f"SELECT {self._FILE_COLUMNS} FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s "
                "AND workspace_id=%s AND file_state='TOMBSTONED' AND delete_expires_at<=%s FOR UPDATE",
                (*self._scope(identity), workspace_id, now),
            )
            rows = cursor.fetchall()
            if rows:
                ids = [str(row[0]) for row in rows]
                placeholders = ",".join(["%s"] * len(ids))
                cursor.execute(
                    "UPDATE conversation_workspace_files SET file_state='GC_PENDING' WHERE platform_id=%s AND tenant_id=%s "
                    f"AND workspace_id=%s AND file_id IN ({placeholders})",
                    (*self._scope(identity), workspace_id, *ids),
                )
        return tuple(self._file_from_row(tuple(row[:8]) + ("GC_PENDING", row[9], row[10], row[11])) for row in rows)

    def _select_workspace_for_update(self, cursor, identity, workspace_id) -> ConversationWorkspace:
        cursor.execute(
            f"SELECT {self._WORKSPACE_COLUMNS} FROM conversation_workspaces "
            "WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s FOR UPDATE",
            (*self._scope(identity), workspace_id),
        )
        row = cursor.fetchone()
        if row is None:
            raise self._not_found("workspace")
        return self._workspace_from_row(row)

    @staticmethod
    def _assert_revision(
        workspace: ConversationWorkspace, expected_revision: int, *, allow_shared_sibling: bool = False,
    ) -> None:
        if workspace.manifest_revision != expected_revision and not allow_shared_sibling:
            raise DomainError("WORKSPACE_REVISION_CONFLICT", "工作区文件清单已变化，请重新读取")

    @staticmethod
    def _assert_new_lease(workspace, run_id, worker_id, fencing_token, now) -> None:
        if (
            workspace.status is ConversationWorkspaceStatus.LEASED
            and workspace.lease_expires_at is not None
            and workspace.lease_expires_at > now
            and (workspace.lease_run_id, workspace.lease_worker_id) != (run_id, worker_id)
        ):
            raise DomainError("WORKSPACE_LEASE_HELD", "工作区正由其他 Run 使用")
        if fencing_token <= workspace.lease_fencing_token:
            raise DomainError("WORKSPACE_STALE_FENCE", "工作区租约 fencing token 已过期")

    def _assert_lease(self, workspace, run_id, worker_id, fencing_token, now) -> None:
        if (
            workspace.status is not ConversationWorkspaceStatus.LEASED
            or workspace.lease_run_id != run_id
            or workspace.lease_worker_id != worker_id
            or workspace.lease_fencing_token != fencing_token
            or workspace.lease_expires_at is None
            or workspace.lease_expires_at <= now
        ):
            raise DomainError("WORKSPACE_STALE_FENCE", "工作区租约或 fencing token 已失效")

    def _assert_workspace_run_access(
        self, cursor, identity, workspace, run_id, worker_id, fencing_token, now,
    ) -> bool:
        """允许同一 PER_USER 宿主的已授权 sibling slot 使用共享 Workspace lease。"""
        if (workspace.lease_run_id, workspace.lease_worker_id) == (run_id, worker_id):
            self._assert_lease(workspace, run_id, worker_id, fencing_token, now)
            return False
        if (
            workspace.status is ConversationWorkspaceStatus.LEASED
            and workspace.lease_run_id is not None
            and workspace.lease_worker_id is not None
            and workspace.lease_fencing_token == fencing_token
            and workspace.lease_expires_at is not None
            and workspace.lease_expires_at > now
            and self._slot_repository is not None
            and self._slot_repository.shared_workspace_lease_allows(
                identity,
                workspace_id=workspace.workspace_id,
                owner_run_id=workspace.lease_run_id,
                owner_worker_id=workspace.lease_worker_id,
                sibling_run_id=run_id,
                sibling_worker_id=worker_id,
            )
        ):
            return True
        self._assert_lease(workspace, run_id, worker_id, fencing_token, now)
        return False

    def _list_files_in_transaction(self, cursor, identity, workspace_id, *, include_deleted):
        query = f"SELECT {self._FILE_COLUMNS} FROM conversation_workspace_files WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s"
        if not include_deleted:
            query += " AND file_state='ACTIVE'"
        cursor.execute(query + " ORDER BY relative_path,file_id", (*self._scope(identity), workspace_id))
        return [self._file_from_row(row) for row in cursor.fetchall()]

    @staticmethod
    def _manifest_hash(files):
        rows = [
            (item.relative_path, item.content_sha256, item.size_bytes, item.state.value)
            for item in sorted(files, key=lambda row: (row.relative_path, row.file_id))
            if item.state is not WorkspaceFileState.DELETED
        ]
        data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(data).hexdigest()

    def _check_quota(self, workspace, files):
        active = [item for item in files if item.state is WorkspaceFileState.ACTIVE]
        used = sum(item.size_bytes for item in active)
        if used > workspace.quota_bytes or len(active) > workspace.quota_files:
            raise DomainError("WORKSPACE_QUOTA_EXCEEDED", "文件超出工作区配额")
        return active, used

    def _update_manifest(self, cursor, identity, workspace, files):
        _, used = self._check_quota(workspace, files)
        digest = self._manifest_hash(files)
        cursor.execute(
            "UPDATE conversation_workspaces SET manifest_sha256=%s,manifest_revision=manifest_revision+1,used_bytes=%s "
            "WHERE platform_id=%s AND tenant_id=%s AND workspace_id=%s AND manifest_revision=%s",
            (digest, used, *self._scope(identity), workspace.workspace_id, workspace.manifest_revision),
        )
        if cursor.rowcount != 1:
            raise DomainError("WORKSPACE_REVISION_CONFLICT", "工作区文件清单已变化，请重新读取")

    @staticmethod
    def _workspace_from_row(row) -> ConversationWorkspace:
        return ConversationWorkspace(
            workspace_id=str(row[0]), platform_id=str(row[1]), tenant_id=str(row[2]), conversation_id=str(row[3]),
            workspace_profile_id=str(row[4]), workspace_profile_version=int(row[5]), mode=str(row[6]),
            retention_policy=str(row[7]), storage_ref=str(row[8]), manifest_sha256=str(row[9]),
            manifest_revision=int(row[10]), quota_bytes=int(row[11]), quota_files=int(row[12]), used_bytes=int(row[13]),
            status=str(row[14]), lease_run_id=str(row[15]) if row[15] is not None else None,
            lease_worker_id=str(row[16]) if row[16] is not None else None, lease_fencing_token=int(row[17]),
            lease_expires_at=_utc(row[18]), expires_at=_utc(row[19]),
            created_at=_utc(row[20]), updated_at=_utc(row[21]),
        )

    @staticmethod
    def _file_from_row(row) -> WorkspaceFileEntry:
        return WorkspaceFileEntry(
            file_id=str(row[0]), workspace_id=str(row[1]), relative_path=str(row[2]), mime_type=str(row[3]),
            size_bytes=int(row[4]), content_sha256=str(row[5]),
            artifact_id=str(row[6]) if row[6] is not None else None,
            source_run_id=str(row[7]) if row[7] is not None else None,
            state=str(row[8]), deleted_at=_utc(row[9]), delete_expires_at=_utc(row[10]), updated_at=_utc(row[11]),
        )
