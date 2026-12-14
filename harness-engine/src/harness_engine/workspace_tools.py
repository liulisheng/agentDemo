"""只在可信 MCP 子进程内访问 RunSnapshot 授权的 Conversation 工作区。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
import threading
import time
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from .tools import ToolDefinition, ToolExecutionError


class WorkspaceToolError(ToolExecutionError):
    """对外只返回稳定工作区错误，不携带 OS 错误中的路径或正文。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


_WORKSPACE_ACCESS_LOCAL = threading.local()
_WORKSPACE_ID_PATTERN = re.compile(r"^[a-z2-7]{26}$")


def _authorized_workspace_map() -> dict[str, dict[str, Any]]:
    """读取固定 RunSnapshot 派生的沙箱内访问映射，拒绝任意宿主目录。"""

    raw = os.environ.get("AGENT_PLATFORM_WORKSPACE_ACCESS_JSON", "")
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as error:
        raise PermissionError("工作区共享授权清单无效") from error
    if not isinstance(values, list) or len(values) > 256:
        raise PermissionError("工作区共享授权清单无效")
    result: dict[str, dict[str, Any]] = {}
    for item in values:
        if not isinstance(item, dict):
            raise PermissionError("工作区共享授权项无效")
        workspace_id = item.get("workspace_id")
        if not isinstance(workspace_id, str) or _WORKSPACE_ID_PATTERN.fullmatch(workspace_id) is None:
            raise PermissionError("工作区共享授权 ID 无效")
        root = Path(str(item.get("root", "")))
        lease_file = Path(str(item.get("lease_file", "")))
        trash_root = Path(str(item.get("trash_root", "")))
        if (
            not root.is_absolute()
            or root != Path("/workspace") / workspace_id
            or lease_file != Path("/workspace/.leases") / f"{workspace_id}.json"
            or trash_root != Path("/workspace/.deleted") / workspace_id
        ):
            raise PermissionError("工作区共享授权路径越界")
        operations = item.get("operations")
        extensions = item.get("allowed_extensions")
        if (
            not isinstance(operations, list)
            or any(value not in {"read", "create", "edit", "delete"} for value in operations)
            or not isinstance(extensions, list)
            or any(not isinstance(value, str) or not value.startswith(".") for value in extensions)
            or workspace_id in result
        ):
            raise PermissionError("工作区共享授权策略无效")
        for field_name in ("max_file_bytes", "max_files", "max_total_bytes", "fencing_token"):
            field_value = item.get(field_name)
            if isinstance(field_value, bool) or not isinstance(field_value, int) or field_value < 1:
                raise PermissionError("工作区共享授权配额或 fencing token 无效")
        if not isinstance(item.get("lease_expires_at"), (int, float)):
            raise PermissionError("工作区共享授权租约无效")
        result[workspace_id] = item
    return result


def _set_access_for_path(arguments: dict[str, Any]) -> dict[str, Any] | None:
    """将 `<workspace_id>/<relative-path>` 路径切换到一个已授权目录上下文。"""

    _WORKSPACE_ACCESS_LOCAL.current = None
    path_text = arguments.get("path")
    access_map = _authorized_workspace_map()
    if not access_map or not isinstance(path_text, str):
        return None
    normalized = normalize_relative_path(path_text)
    parts = PurePosixPath(normalized).parts
    first = parts[0] if parts else ""
    if _WORKSPACE_ID_PATTERN.fullmatch(first) is None:
        return None
    access = access_map.get(first)
    if access is None or len(parts) < 2:
        raise PermissionError("路径指向未授权或不完整的 Conversation Workspace")
    root = Path(access["root"])
    if root.is_symlink() or not root.is_dir() or root.resolve(strict=True) != root:
        raise PermissionError("共享 Workspace 根目录无效")
    _WORKSPACE_ACCESS_LOCAL.current = access
    routed = dict(arguments)
    routed["path"] = PurePosixPath(*parts[1:]).as_posix()
    return routed


def _access_context() -> dict[str, Any] | None:
    return getattr(_WORKSPACE_ACCESS_LOCAL, "current", None)


def _guarded(handler):
    """把本机异常折叠成稳定错误类别，阻止宿主路径进入 MCP 文本结果。"""

    def invoke(arguments: dict[str, Any]):
        try:
            routed = _set_access_for_path(arguments)
            result = handler(routed if routed is not None else arguments)
            access = _access_context()
            if access is not None and isinstance(result, dict) and isinstance(result.get("path"), str):
                result = {
                    **result,
                    "path": f"{access['workspace_id']}/{result['path']}",
                    "workspace_id": access["workspace_id"],
                    "conversation_title": access.get("conversation_title", ""),
                }
            return result
        except WorkspaceToolError:
            raise
        except FileNotFoundError as error:
            raise WorkspaceToolError("WORKSPACE_FILE_NOT_FOUND", "工作区文件不存在") from error
        except FileExistsError as error:
            raise WorkspaceToolError("WORKSPACE_FILE_CONFLICT", "工作区目标路径已存在") from error
        except PermissionError as error:
            raise WorkspaceToolError("WORKSPACE_ACCESS_DENIED", "工作区策略拒绝此操作") from error
        except ValueError as error:
            if "大小上限" in str(error) or "容量" in str(error) or "数量" in str(error):
                raise WorkspaceToolError("WORKSPACE_QUOTA_EXCEEDED", "工作区文件配额已达到上限") from error
            raise WorkspaceToolError("WORKSPACE_ARGUMENT_INVALID", "工作区文件参数无效") from error
        except OSError as error:
            raise WorkspaceToolError("WORKSPACE_IO_ERROR", "工作区文件操作失败") from error
        finally:
            _WORKSPACE_ACCESS_LOCAL.current = None

    return invoke


def normalize_relative_path(value: str) -> str:
    """规范化模型路径并拒绝绝对路径、穿越、反斜线和 NUL。"""

    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise ValueError("只允许工作区内的相对路径")
    normalized = unicodedata.normalize("NFC", value)
    path = PurePosixPath(normalized)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("只允许工作区内的相对路径")
    if len(normalized.encode("utf-8")) > 512:
        raise ValueError("相对路径超过 512 字节")
    return path.as_posix()


def _workspace_root() -> Path:
    access = _access_context()
    if access is not None:
        root = Path(access["root"]).resolve(strict=True)
        if not root.is_dir() or root.is_symlink():
            raise PermissionError("共享 Conversation Workspace 不可用")
        return root
    configured = os.environ.get("AGENT_PLATFORM_WORKSPACE_ROOT", "")
    if not configured or not Path(configured).is_absolute():
        raise PermissionError("当前 Run 没有文件工作区")
    root = Path(configured).resolve(strict=True)
    if not root.is_dir():
        raise PermissionError("当前 Run 的工作区不可用")
    return root


def _allowed_operations() -> frozenset[str]:
    access = _access_context()
    if access is not None:
        return frozenset(access["operations"])
    return frozenset(
        item.strip().lower()
        for item in os.environ.get("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "").split(",")
        if item.strip()
    )


def _allowed_extensions() -> frozenset[str]:
    access = _access_context()
    if access is not None:
        return frozenset(item.lower() for item in access["allowed_extensions"])
    raw = os.environ.get("AGENT_PLATFORM_WORKSPACE_EXTENSIONS", '[".txt",".md",".csv",".json"]')
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as error:
        raise PermissionError("工作区文件策略无效") from error
    if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
        raise PermissionError("工作区文件策略无效")
    return frozenset(item.lower() for item in values)


def _max_bytes() -> int:
    access = _access_context()
    if access is not None:
        return int(access["max_file_bytes"])
    try:
        value = int(os.environ.get("AGENT_PLATFORM_WORKSPACE_MAX_FILE_BYTES", str(10 * 1024 * 1024)))
    except ValueError as error:
        raise PermissionError("工作区大小策略无效") from error
    if value < 1:
        raise PermissionError("工作区大小策略无效")
    return value


def _positive_limit(environment_name: str, default: int) -> int:
    access = _access_context()
    if access is not None:
        field_name = {
            "AGENT_PLATFORM_WORKSPACE_MAX_FILES": "max_files",
            "AGENT_PLATFORM_WORKSPACE_MAX_TOTAL_BYTES": "max_total_bytes",
        }.get(environment_name)
        if field_name is not None:
            return int(access[field_name])
    try:
        value = int(os.environ.get(environment_name, str(default)))
    except ValueError as error:
        raise PermissionError("工作区配额策略无效") from error
    if value < 1:
        raise PermissionError("工作区配额策略无效")
    return value


def _workspace_usage(root: Path) -> tuple[int, int]:
    total = 0
    count = 0
    for candidate in root.rglob("*"):
        mode = candidate.lstat().st_mode
        if stat.S_ISLNK(mode):
            raise PermissionError("工作区存在不允许的符号链接")
        if stat.S_ISREG(mode):
            total += candidate.stat().st_size
            count += 1
        elif not stat.S_ISDIR(mode):
            raise PermissionError("工作区包含不支持的特殊文件")
    return total, count


def _delete_recovery_days() -> int:
    access = _access_context()
    if access is not None:
        return int(access.get("delete_recovery_days", 7))
    try:
        days = int(os.environ.get("AGENT_PLATFORM_WORKSPACE_DELETE_RECOVERY_DAYS", "7"))
    except ValueError as error:
        raise PermissionError("工作区恢复策略无效") from error
    if not 1 <= days <= 30:
        raise PermissionError("工作区恢复策略无效")
    return days


def _trash_root() -> Path:
    access = _access_context()
    if access is not None:
        trash = Path(access["trash_root"])
        trash.mkdir(parents=True, exist_ok=True, mode=0o700)
        if trash.is_symlink() or not trash.is_dir() or trash.resolve(strict=True) != trash:
            raise PermissionError("共享 Workspace 删除区无效")
        return trash
    configured = os.environ.get("AGENT_PLATFORM_WORKSPACE_TRASH_ROOT", "")
    if not configured or not Path(configured).is_absolute():
        raise PermissionError("当前 Run 没有可恢复删除区")
    trash = Path(configured).resolve()
    workspace = _workspace_root()
    if trash == workspace or workspace in trash.parents:
        raise PermissionError("删除区必须位于当前工作区之外")
    trash.mkdir(parents=True, exist_ok=True, mode=0o700)
    if stat.S_ISLNK(trash.lstat().st_mode):
        raise PermissionError("删除区不能是符号链接")
    return trash


def _path(path_text: str, *, create_parents: bool = False) -> tuple[Path, Path]:
    """逐段检查链接并确认最终路径仍在当前授权根目录下。"""

    root = _workspace_root()
    relative = normalize_relative_path(path_text)
    candidate = root
    parts = PurePosixPath(relative).parts
    for index, part in enumerate(parts):
        candidate = candidate / part
        try:
            mode = candidate.lstat().st_mode
        except FileNotFoundError:
            if create_parents and index < len(parts) - 1:
                candidate.mkdir(mode=0o700)
                mode = candidate.lstat().st_mode
            else:
                continue
        if stat.S_ISLNK(mode):
            raise PermissionError("工作区文件路径不能包含符号链接")
        if index < len(parts) - 1 and not stat.S_ISDIR(mode):
            raise PermissionError("工作区路径的父项必须是普通目录")
    if root not in candidate.parents:
        raise PermissionError("工作区路径越界")
    return root, candidate


def _require_operation(operation: str) -> None:
    _require_current_lease()
    if operation not in _allowed_operations():
        raise PermissionError("员工没有此工作区文件操作权限")


def _require_current_lease() -> None:
    """每次文件操作都校验共享卷中的当前 fencing token，拒绝过期 Worker。"""

    access = _access_context()
    lease_file = (
        str(access["lease_file"])
        if access is not None
        else os.environ.get("AGENT_PLATFORM_WORKSPACE_LEASE_FILE", "")
    )
    expected_workspace = (
        str(access["workspace_id"])
        if access is not None
        else os.environ.get("AGENT_PLATFORM_WORKSPACE_ID", "")
    )
    try:
        expected_token = int(
            access["fencing_token"]
            if access is not None
            else os.environ.get("AGENT_PLATFORM_WORKSPACE_FENCING_TOKEN", "0")
        )
        lease = json.loads(Path(lease_file).read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise PermissionError("当前工作区租约不可验证") from error
    if (
        not expected_workspace
        or lease.get("workspace_id") != expected_workspace
        or lease.get("fencing_token") != expected_token
        or lease.get("active") is not True
        or not isinstance(lease.get("expires_at"), (int, float))
        or float(lease["expires_at"]) <= time.time()
    ):
        raise PermissionError("工作区 fencing token 已过期或已被新的 Worker 接管")


def _require_extension(path: Path) -> None:
    if path.suffix.lower() not in _allowed_extensions():
        raise PermissionError("此文件类型不在工作区允许范围内")


def _regular_file(path: Path, *, must_exist: bool) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        if must_exist:
            raise FileNotFoundError("工作区文件不存在")
        return
    if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
        raise PermissionError("只允许读取或修改普通文件")


def _write_atomic(path: Path, content: bytes, *, create_only: bool) -> None:
    if len(content) > _max_bytes():
        raise ValueError("单文件超过工作区大小上限")
    _regular_file(path, must_exist=False)
    if create_only and path.exists():
        raise FileExistsError("文件已存在；请先读取后再编辑")
    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".workspace-write-", delete=False) as stream:
            temporary_name = stream.name
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        _require_current_lease()
        if create_only:
            # 硬链接提供原子 create-only 语义，不让竞争 Run 覆盖已存在文件。
            os.link(temporary_name, path, follow_symlinks=False)
            os.unlink(temporary_name)
            temporary_name = None
        else:
            _regular_file(path, must_exist=False)
            os.replace(temporary_name, path)
            temporary_name = None
    finally:
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass


def workspace_read_tool_definition() -> ToolDefinition:
    def read(arguments: dict[str, Any]) -> dict[str, object]:
        _require_operation("read")
        _, path = _path(str(arguments["path"]))
        _regular_file(path, must_exist=True)
        size = path.stat().st_size
        if size > _max_bytes():
            raise ValueError("文件超过工作区读取大小上限")
        data = path.read_bytes()
        return {"path": normalize_relative_path(str(arguments["path"])), "content": data.decode("utf-8"), "size_bytes": len(data)}

    return ToolDefinition(
        "workspace_read", "读取当前会话工作区中的 UTF-8 文件。只能使用相对路径。",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
        _guarded(read), plugin_name="workspace",
    )


def workspace_create_tool_definition() -> ToolDefinition:
    def create(arguments: dict[str, Any]) -> dict[str, object]:
        _require_operation("create")
        relative = normalize_relative_path(str(arguments["path"]))
        _, path = _path(relative, create_parents=True)
        _require_extension(path)
        content = str(arguments["content"]).encode("utf-8")
        root = _workspace_root()
        used_bytes, file_count = _workspace_usage(root)
        if file_count + 1 > _positive_limit("AGENT_PLATFORM_WORKSPACE_MAX_FILES", 100):
            raise ValueError("工作区文件数量超过上限")
        if used_bytes + len(content) > _positive_limit("AGENT_PLATFORM_WORKSPACE_MAX_TOTAL_BYTES", 100 * 1024 * 1024):
            raise ValueError("工作区总容量超过上限")
        _write_atomic(path, content, create_only=True)
        return {"path": relative, "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(), "status": "CREATED"}

    return ToolDefinition(
        "workspace_create", "在当前会话工作区创建新文件；不会覆盖同名文件。只能使用相对路径。",
        {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"], "additionalProperties": False},
        _guarded(create), plugin_name="workspace",
    )


def workspace_edit_tool_definition() -> ToolDefinition:
    def edit(arguments: dict[str, Any]) -> dict[str, object]:
        _require_operation("edit")
        relative = normalize_relative_path(str(arguments["path"]))
        _, path = _path(relative)
        _require_extension(path)
        _regular_file(path, must_exist=True)
        current = path.read_bytes()
        if len(current) > _max_bytes():
            raise ValueError("文件超过工作区编辑大小上限")
        text = current.decode("utf-8")
        old_text = str(arguments["old_text"])
        if not old_text or old_text not in text:
            raise ValueError("要替换的文本不存在")
        replace_all = bool(arguments.get("replace_all", False))
        count = text.count(old_text)
        if count != 1 and not replace_all:
            raise ValueError("匹配内容不唯一，请读取文件并提供更精确片段")
        updated = text.replace(old_text, str(arguments["new_text"]))
        data = updated.encode("utf-8")
        used_bytes, _ = _workspace_usage(_workspace_root())
        if used_bytes - len(current) + len(data) > _positive_limit("AGENT_PLATFORM_WORKSPACE_MAX_TOTAL_BYTES", 100 * 1024 * 1024):
            raise ValueError("工作区总容量超过上限")
        _write_atomic(path, data, create_only=False)
        return {"path": relative, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "replacements": count if replace_all else 1, "status": "EDITED"}

    return ToolDefinition(
        "workspace_edit", "在当前会话工作区对已读取的 UTF-8 文件执行精确文本替换。只能使用相对路径。",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"}, "old_text": {"type": "string"},
                "new_text": {"type": "string"}, "replace_all": {"type": "boolean"},
            },
            "required": ["path", "old_text", "new_text"], "additionalProperties": False,
        },
        _guarded(edit), plugin_name="workspace",
    )


def workspace_delete_tool_definition() -> ToolDefinition:
    def delete(arguments: dict[str, Any]) -> dict[str, object]:
        _require_operation("delete")
        relative = normalize_relative_path(str(arguments["path"]))
        _, path = _path(relative)
        _regular_file(path, must_exist=True)
        data = path.read_bytes()
        deleted_id = secrets.token_hex(16)
        trash_root = _trash_root()
        payload_path = trash_root / f"{deleted_id}.data"
        metadata_path = trash_root / f"{deleted_id}.json"
        deleted_at = datetime.now(UTC)
        expires_at = deleted_at + timedelta(days=_delete_recovery_days())
        metadata = {
            "workspace_id": os.environ.get("AGENT_PLATFORM_WORKSPACE_ID"),
            "deleted_id": deleted_id,
            "relative_path": relative,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "deleted_at": deleted_at.timestamp(),
            "expires_at": expires_at.timestamp(),
        }
        temporary = trash_root / f".{deleted_id}.tmp"
        _require_current_lease()
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                os.chmod(temporary, 0o600)
                json.dump(metadata, stream, ensure_ascii=False, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.link(path, payload_path, follow_symlinks=False)
            os.replace(temporary, metadata_path)
            _require_current_lease()
            os.unlink(path)
        except Exception:
            for created in (temporary, metadata_path, payload_path):
                try:
                    created.unlink()
                except FileNotFoundError:
                    pass
            raise
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        return {"path": relative, "size_bytes": len(data), "expires_at": expires_at.isoformat(), "status": "TOMBSTONED"}

    return ToolDefinition(
        "workspace_delete", "删除当前会话工作区文件。只有用户在本轮明确要求删除该文件时调用；文件进入 7 天可恢复删除区。",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
        _guarded(delete), plugin_name="workspace",
    )


def workspace_restore_tool_definition() -> ToolDefinition:
    def restore(arguments: dict[str, Any]) -> dict[str, object]:
        _require_operation("delete")
        relative = normalize_relative_path(str(arguments["path"]))
        root = _workspace_root()
        trash_root = _trash_root()
        for metadata_path in sorted(trash_root.glob("*.json")):
            if stat.S_ISLNK(metadata_path.lstat().st_mode) or not stat.S_ISREG(metadata_path.lstat().st_mode):
                continue
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if metadata.get("workspace_id") != os.environ.get("AGENT_PLATFORM_WORKSPACE_ID"):
                continue
            if metadata.get("relative_path") != relative:
                continue
            if not isinstance(metadata.get("expires_at"), (int, float)) or float(metadata["expires_at"]) <= time.time():
                continue
            destination = root
            for part in PurePosixPath(relative).parts[:-1]:
                destination = destination / part
                if not destination.exists():
                    destination.mkdir(mode=0o700)
                if stat.S_ISLNK(destination.lstat().st_mode) or not stat.S_ISDIR(destination.lstat().st_mode):
                    raise PermissionError("恢复路径父项不是安全目录")
            destination = root.joinpath(*PurePosixPath(relative).parts)
            if destination.exists() or destination.is_symlink():
                raise FileExistsError("恢复路径已被其他文件占用")
            payload_path = trash_root / f"{metadata['deleted_id']}.data"
            if stat.S_ISLNK(payload_path.lstat().st_mode) or not stat.S_ISREG(payload_path.lstat().st_mode):
                raise PermissionError("删除区文件状态无效")
            if payload_path.stat().st_size > _max_bytes():
                raise ValueError("恢复文件超过当前工作区大小上限")
            used_bytes, file_count = _workspace_usage(root)
            data_size = payload_path.stat().st_size
            if file_count + 1 > _positive_limit("AGENT_PLATFORM_WORKSPACE_MAX_FILES", 100):
                raise ValueError("工作区文件数量超过上限")
            if used_bytes + data_size > _positive_limit("AGENT_PLATFORM_WORKSPACE_MAX_TOTAL_BYTES", 100 * 1024 * 1024):
                raise ValueError("工作区总容量超过上限")
            _require_current_lease()
            os.link(payload_path, destination, follow_symlinks=False)
            os.unlink(payload_path)
            metadata_path.unlink()
            return {"path": relative, "status": "RESTORED"}
        raise FileNotFoundError("当前工作区没有可恢复的该文件")

    return ToolDefinition(
        "workspace_restore", "恢复当前会话删除区中 7 天内的文件；路径冲突时拒绝覆盖。",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False},
        _guarded(restore), plugin_name="workspace",
    )


def workspace_list_tool_definition() -> ToolDefinition:
    """列出 RunSnapshot 明确授权的用户工作区，路径只返回 opaque workspace id。"""

    def list_workspaces(_arguments: dict[str, Any]) -> dict[str, object]:
        accesses = _authorized_workspace_map()
        # 多工作区模式暂不提供 delete/restore：删除区不会跨 Provider 回收，
        # 因此不能把不可持久化的恢复能力暴露为可用操作。
        shared_mode = len(accesses) > 1
        values = []
        for workspace_id, access in sorted(accesses.items()):
            operations = set(access["operations"])
            if shared_mode:
                operations.discard("delete")
            values.append(
                {
                    "workspace_id": workspace_id,
                    "conversation_title": str(access.get("conversation_title", "")),
                    "operations": sorted(operations),
                }
            )
        return {"workspaces": values}

    return ToolDefinition(
        "workspace_list",
        "列出本次 Run 获准共享的用户 Conversation 工作区。读取或编辑指定对话时，把 workspace_id 作为相对路径第一段；各目录仍独立并按各自权限执行。",
        {"type": "object", "properties": {}, "additionalProperties": False},
        _guarded(list_workspaces),
        plugin_name="workspace",
    )
