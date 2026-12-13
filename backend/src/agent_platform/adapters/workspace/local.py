"""持久化本地 Workspace Provider；只向受信 Worker 返回工作区目录。"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path

from agent_platform.domain.workspaces import ConversationWorkspace
from agent_platform.ports.workspaces import WorkspaceProfile

_OPAQUE_ID = re.compile(r"^[a-z2-7]{26}$")


@dataclass(frozen=True, slots=True)
class WorkspaceFileSnapshot:
    """Worker 扫描到的单个稳定文本文件内容和摘要。"""

    relative_path: str
    mime_type: str
    content: bytes = field(repr=False)
    content_sha256: str


class LocalWorkspaceProvider:
    """把工作区保存到共享 Worker 数据卷，模型工具只收到其专属根目录。"""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).expanduser().resolve()
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._root.chmod(0o700)

    @staticmethod
    def _tenant_component(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]

    def create(self, workspace: ConversationWorkspace) -> str:
        """创建或幂等恢复一个工作区目录，返回不含宿主路径的引用。"""

        path = self._path_for(workspace.platform_id, workspace.tenant_id, workspace.workspace_id)
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.chmod(0o700)
        self.write_lease_state(workspace)
        return f"workspace:{workspace.workspace_id}"

    def root_for(self, workspace: ConversationWorkspace) -> Path:
        """验证租户和数据库引用后向受信 Runtime 工厂提供真实目录。"""

        if workspace.storage_ref != f"workspace:{workspace.workspace_id}":
            raise PermissionError("workspace storage reference mismatch")
        return self.root_for_id(workspace.platform_id, workspace.tenant_id, workspace.workspace_id)

    def root_for_id(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        """按受信 RuntimeRequest 中的租户和工作区标识定位挂载目录。"""

        path = self._path_for(platform_id, tenant_id, workspace_id)
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError as error:
            raise FileNotFoundError("workspace directory is missing") from error
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise PermissionError("workspace root must be a real directory")
        if path.resolve() != path:
            raise PermissionError("workspace root resolved outside its canonical location")
        return path

    def trash_path(self, workspace: ConversationWorkspace, file_id: str) -> Path:
        """返回只供受信 Provider 使用的可恢复删除对象路径。"""

        if not _OPAQUE_ID.fullmatch(file_id):
            raise ValueError("file_id is invalid")
        self.root_for(workspace)
        tenant_root = self._tenant_root(workspace.platform_id, workspace.tenant_id)
        trash_root = tenant_root / ".deleted" / workspace.workspace_id
        trash_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if stat.S_ISLNK(trash_root.lstat().st_mode):
            raise PermissionError("workspace trash root cannot be a symlink")
        return trash_root / file_id

    def lease_file_for(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        """返回模型不可见的共享卷 fencing 状态文件路径。"""

        if not _OPAQUE_ID.fullmatch(workspace_id):
            raise ValueError("workspace_id is invalid")
        tenant_root = self._tenant_root(platform_id, tenant_id)
        lease_root = tenant_root / ".leases"
        lease_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if stat.S_ISLNK(lease_root.lstat().st_mode):
            raise PermissionError("workspace lease root cannot be a symlink")
        return lease_root / f"{workspace_id}.json"

    def trash_root_for(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        """返回模型文件工具之外的会话删除区目录。"""

        if not _OPAQUE_ID.fullmatch(workspace_id):
            raise ValueError("workspace_id is invalid")
        tenant_root = self._tenant_root(platform_id, tenant_id)
        trash_root = tenant_root / ".deleted" / workspace_id
        trash_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        for parent in (tenant_root / ".deleted", trash_root):
            if stat.S_ISLNK(parent.lstat().st_mode):
                raise PermissionError("workspace trash root cannot be a symlink")
        return trash_root

    def scan_files(self, workspace: ConversationWorkspace, profile: WorkspaceProfile) -> tuple[WorkspaceFileSnapshot, ...]:
        """扫描受限工作区中的允许文件；拒绝链接、特殊文件、超限和读时变化。"""

        root = self.root_for(workspace)
        snapshots: list[WorkspaceFileSnapshot] = []
        total_bytes = 0
        for parent, directories, filenames in os.walk(root, followlinks=False):
            parent_path = Path(parent)
            safe_directories = []
            for name in directories:
                candidate = parent_path / name
                mode = candidate.lstat().st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                    raise PermissionError("工作区包含链接或特殊目录")
                safe_directories.append(name)
            directories[:] = safe_directories
            for name in filenames:
                candidate = parent_path / name
                mode = candidate.lstat().st_mode
                if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
                    raise PermissionError("工作区包含链接或特殊文件")
                relative = candidate.relative_to(root).as_posix()
                if name.startswith(".workspace-write-"):
                    continue
                if candidate.suffix.lower() not in profile.allowed_extensions:
                    continue
                before = candidate.stat()
                if before.st_size > profile.max_file_bytes:
                    raise ValueError("工作区文件超过单文件上限")
                content = candidate.read_bytes()
                after = candidate.stat()
                if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                    after.st_size, after.st_mtime_ns, after.st_ino
                ) or len(content) != after.st_size:
                    raise RuntimeError("WORKSPACE_FILE_CHANGED_DURING_COLLECTION")
                total_bytes += len(content)
                if total_bytes > profile.max_total_bytes or len(snapshots) + 1 > profile.max_files:
                    raise ValueError("工作区超过文件数量或总容量上限")
                snapshots.append(
                    WorkspaceFileSnapshot(
                        relative,
                        mimetypes.guess_type(relative)[0] or "text/plain",
                        content,
                        hashlib.sha256(content).hexdigest(),
                    )
                )
        return tuple(sorted(snapshots, key=lambda item: item.relative_path))

    def list_deleted_files(self, workspace: ConversationWorkspace) -> tuple[dict[str, object], ...]:
        """读取工作区私有删除区索引；不返回宿主路径或文件正文。"""

        trash_root = self.trash_root_for(workspace.platform_id, workspace.tenant_id, workspace.workspace_id)
        result: list[dict[str, object]] = []
        for metadata_path in sorted(trash_root.glob("*.json")):
            if stat.S_ISLNK(metadata_path.lstat().st_mode) or not stat.S_ISREG(metadata_path.lstat().st_mode):
                continue
            try:
                value = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if value.get("workspace_id") == workspace.workspace_id:
                result.append(value)
        return tuple(result)

    def write_lease_state(self, workspace: ConversationWorkspace) -> Path:
        """将 Worker 当前 fencing token 原子发布到共享卷，供每次 Tool 调用校验。"""

        target = self.lease_file_for(workspace.platform_id, workspace.tenant_id, workspace.workspace_id)
        active = workspace.status.value == "LEASED" and workspace.lease_expires_at is not None
        payload = {
            "workspace_id": workspace.workspace_id,
            "fencing_token": workspace.lease_fencing_token,
            "active": active,
            "expires_at": workspace.lease_expires_at.astimezone(UTC).timestamp() if active else 0,
        }
        temporary_name = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".lease-", delete=False) as stream:
                temporary_name = stream.name
                stream.write(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
                stream.flush()
                stream.seek(0)
                stream_name = stream.name
            Path(stream_name).chmod(0o600)
            Path(temporary_name).replace(target)
            temporary_name = None
        finally:
            if temporary_name is not None:
                try:
                    Path(temporary_name).unlink()
                except FileNotFoundError:
                    pass
        return target

    def release(self, workspace: ConversationWorkspace) -> None:
        """仅在平台完成 Artifact 收集和保留期校验后释放 Ephemeral 数据。"""

        if workspace.retention_policy == "conversation":
            return
        path = self._path_for(workspace.platform_id, workspace.tenant_id, workspace.workspace_id)
        if path.exists() and not stat.S_ISLNK(path.lstat().st_mode):
            shutil.rmtree(path)

    def discard_unreferenced(self, workspace: ConversationWorkspace) -> None:
        """回收并发 ensure 未赢得唯一 Conversation 绑定的空 Provider 目录。"""

        path = self._path_for(workspace.platform_id, workspace.tenant_id, workspace.workspace_id)
        if path.exists() and not stat.S_ISLNK(path.lstat().st_mode):
            shutil.rmtree(path)

    def _tenant_root(self, platform_id: str, tenant_id: str) -> Path:
        platform = self._tenant_component(platform_id)
        tenant = self._tenant_component(tenant_id)
        path = self._root / platform / tenant
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        for parent in (self._root, self._root / platform, path):
            if stat.S_ISLNK(parent.lstat().st_mode):
                raise PermissionError("workspace storage roots cannot be symlinks")
        return path

    def _path_for(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        if not _OPAQUE_ID.fullmatch(workspace_id):
            raise ValueError("workspace_id is invalid")
        return self._tenant_root(platform_id, tenant_id) / workspace_id
