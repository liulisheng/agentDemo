"""沙箱内 Conversation Workspace 视图，只解析本次授权的内存目录。"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

_WORKSPACE_ID = re.compile(r"^[a-z2-7]{26}$")


class SandboxWorkspaceProvider:
    """把容器 `/workspace/<opaque-id>` 映射为本次 Runtime 唯一可写 Workspace。"""

    def __init__(self, root: str | Path = "/workspace") -> None:
        self._root = Path(root).resolve()

    def root_for_id(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        """校验 opaque Workspace id 后返回从平台同步进容器的独立目录。"""

        if not platform_id.strip() or not tenant_id.strip() or not _WORKSPACE_ID.fullmatch(workspace_id):
            raise PermissionError("sandbox Workspace scope is invalid")
        target = self._root / workspace_id
        target.lstat()
        if not target.is_dir() or target.is_symlink() or target.resolve() != target:
            raise PermissionError("sandbox Workspace root is not a canonical directory")
        return target

    def lease_file_for(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        """定位沙箱私有的短租约文件；平台身份必须已由 RuntimeRequest 固定。"""

        if not platform_id.strip() or not tenant_id.strip() or not _WORKSPACE_ID.fullmatch(workspace_id):
            raise PermissionError("sandbox Workspace scope is invalid")
        directory = self._root / ".leases"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return directory / f"{workspace_id}.json"

    def trash_root_for(self, platform_id: str, tenant_id: str, workspace_id: str) -> Path:
        """返回当前 Workspace 自己的临时删除区，不跨目录解析用户路径。"""

        if not platform_id.strip() or not tenant_id.strip() or not _WORKSPACE_ID.fullmatch(workspace_id):
            raise PermissionError("sandbox Workspace scope is invalid")
        directory = self._root / ".deleted" / workspace_id
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return directory

    def prepare_lease(
        self, platform_id: str, tenant_id: str, workspace_id: str, fencing_token: int, *, expires_at: datetime
    ) -> None:
        """原子写入本次 Runtime 的 fencing 状态，供容器内文件操作逐次检查。"""

        if fencing_token < 1 or expires_at.tzinfo is None:
            raise ValueError("sandbox Workspace lease is invalid")
        target = self.lease_file_for(platform_id, tenant_id, workspace_id)
        payload = {
            "workspace_id": workspace_id,
            "fencing_token": fencing_token,
            "active": True,
            "expires_at": expires_at.astimezone(UTC).timestamp(),
        }
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".lease-", delete=False) as stream:
                temp_path = Path(stream.name)
                stream.write(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            temp_path.chmod(0o600)
            temp_path.replace(target)
            temp_path = None
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def retain_authorized_workspaces(self, workspace_ids: set[str]) -> None:
        """复用 Sandbox 前清除不再属于当前授权集合的 Conversation 子目录。"""

        if any(not _WORKSPACE_ID.fullmatch(item) for item in workspace_ids):
            raise ValueError("sandbox Workspace allowlist contains an invalid id")
        for child in self._root.iterdir():
            if child.name == ".leases":
                self._remove_unlisted_children(child, workspace_ids, suffix=".json")
            elif child.name == ".deleted":
                self._remove_unlisted_children(child, workspace_ids)
            elif child.name not in workspace_ids:
                self._remove_path(child)

    @classmethod
    def _remove_unlisted_children(
        cls, parent: Path, workspace_ids: set[str], *, suffix: str | None = None
    ) -> None:
        if parent.is_symlink() or not parent.is_dir():
            cls._remove_path(parent)
            return
        for child in parent.iterdir():
            name = child.name.removesuffix(suffix) if suffix else child.name
            if name not in workspace_ids:
                cls._remove_path(child)

    @staticmethod
    def _remove_path(path: Path) -> None:
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
        else:
            shutil.rmtree(path)
