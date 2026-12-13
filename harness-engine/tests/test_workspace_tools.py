from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from harness_engine.mcp_server import McpToolServer
from harness_engine.tools import ToolExecutionError, ToolRegistry, build_tool_registry
from harness_engine.workspace_tools import (
    normalize_relative_path,
    workspace_create_tool_definition,
    workspace_delete_tool_definition,
    workspace_edit_tool_definition,
    workspace_read_tool_definition,
    workspace_restore_tool_definition,
)


def _registry(enabled: tuple[str, ...]) -> ToolRegistry:
    registry = ToolRegistry(enabled)
    definitions = {
        "workspace_read": workspace_read_tool_definition,
        "workspace_create": workspace_create_tool_definition,
        "workspace_edit": workspace_edit_tool_definition,
        "workspace_delete": workspace_delete_tool_definition,
        "workspace_restore": workspace_restore_tool_definition,
    }
    for name in enabled:
        registry.register(definitions[name]())
    return registry


def _lease(tmp_path: Path, monkeypatch, *, token: int = 1, ttl: int = 60) -> None:
    workspace_id = "abcdefghijklmnopqrstuvwxyz"
    lease_file = tmp_path.parent / f"{tmp_path.name}-lease.json"
    lease_file.write_text(json.dumps({
        "workspace_id": workspace_id,
        "fencing_token": token,
        "active": True,
        "expires_at": time.time() + ttl,
    }))
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ID", workspace_id)
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_FENCING_TOKEN", "1")
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_LEASE_FILE", str(lease_file))


def test_workspace_tools_create_read_and_edit_only_relative_files(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ROOT", str(tmp_path))
    _lease(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "read,create,edit")
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_EXTENSIONS", '[".txt"]')
    registry = _registry(("workspace_read", "workspace_create", "workspace_edit"))

    created = registry.invoke("workspace_create", {"path": "notes/hello.txt", "content": "hello world"})
    assert created["status"] == "CREATED"
    assert str(tmp_path) not in json.dumps(created)
    assert (tmp_path / "notes" / "hello.txt").read_text() == "hello world"
    read = registry.invoke("workspace_read", {"path": "notes/hello.txt"})
    assert read["content"] == "hello world"
    edited = registry.invoke(
        "workspace_edit",
        {"path": "notes/hello.txt", "old_text": "world", "new_text": "workspace"},
    )
    assert edited["status"] == "EDITED"
    assert (tmp_path / "notes" / "hello.txt").read_text() == "hello workspace"
    with pytest.raises(ToolExecutionError) as error:
        registry.invoke("workspace_create", {"path": "notes/hello.txt", "content": "overwrite"})
    assert isinstance(error.value.__cause__, FileExistsError)


@pytest.mark.parametrize("path", ["/etc/passwd", "../secret.txt", "a/../../secret.txt", "a\\secret.txt", "a\x00b.txt"])
def test_workspace_paths_reject_absolute_parent_backslash_and_nul(path: str) -> None:
    with pytest.raises(ValueError):
        normalize_relative_path(path)


def test_workspace_tools_reject_symlinks_special_files_disallowed_types_and_oversize(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ROOT", str(tmp_path))
    _lease(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "read,create,edit")
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_EXTENSIONS", '[".txt"]')
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_MAX_FILE_BYTES", "4")
    outside = tmp_path.parent / "outside-workspace.txt"
    outside.write_text("secret")
    (tmp_path / "link.txt").symlink_to(outside)
    registry = _registry(("workspace_read", "workspace_create"))
    with pytest.raises(ToolExecutionError) as symlink_error:
        registry.invoke("workspace_read", {"path": "link.txt"})
    assert symlink_error.value.code == "WORKSPACE_ACCESS_DENIED"
    assert "符号链接" in str(symlink_error.value.__cause__)
    assert str(tmp_path) not in str(symlink_error.value)
    (tmp_path / "link.txt").unlink()
    with pytest.raises(ToolExecutionError) as extension_error:
        registry.invoke("workspace_create", {"path": "bad.json", "content": "{}"})
    assert "文件类型" in str(extension_error.value.__cause__)
    with pytest.raises(ToolExecutionError) as size_error:
        registry.invoke("workspace_create", {"path": "big.txt", "content": "12345"})
    assert "大小上限" in str(size_error.value.__cause__)
    fifo = tmp_path / "pipe.txt"
    os.mkfifo(fifo)
    with pytest.raises(ToolExecutionError) as special_error:
        registry.invoke("workspace_read", {"path": "pipe.txt"})
    assert "普通文件" in str(special_error.value.__cause__)


def test_workspace_delete_is_scoped_and_restorable_for_seven_days(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ROOT", str(tmp_path))
    _lease(tmp_path, monkeypatch)
    trash_root = tmp_path.parent / "workspace-trash"
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_TRASH_ROOT", str(trash_root))
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "read,delete")
    path = tmp_path / "keep.txt"
    path.write_text("keep")
    registry = _registry(("workspace_delete", "workspace_restore"))
    deleted = registry.invoke("workspace_delete", {"path": "keep.txt"})
    assert deleted["status"] == "TOMBSTONED"
    expiry = datetime.fromisoformat(str(deleted["expires_at"]))
    assert timedelta(days=6, hours=23) < expiry - datetime.now(UTC) <= timedelta(days=7)
    assert not path.exists()
    assert list(trash_root.glob("*.data"))
    restored = registry.invoke("workspace_restore", {"path": "keep.txt"})
    assert restored["status"] == "RESTORED"
    assert path.read_text() == "keep"
    registry.invoke("workspace_delete", {"path": "keep.txt"})
    metadata_path = next(trash_root.glob("*.json"))
    metadata = json.loads(metadata_path.read_text())
    metadata["expires_at"] = time.time() - 1
    metadata_path.write_text(json.dumps(metadata))
    with pytest.raises(ToolExecutionError) as no_restore:
        registry.invoke("workspace_restore", {"path": "keep.txt"})
    assert "恢复" in str(no_restore.value.__cause__)
    assert not path.exists()
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "read")
    with pytest.raises(ToolExecutionError) as denied:
        registry.invoke("workspace_delete", {"path": "keep.txt"})
    assert "操作权限" in str(denied.value.__cause__)


def test_workspace_tools_are_discovered_only_when_named_in_the_mcp_allowlist() -> None:
    registry = build_tool_registry(("workspace_read", "workspace_create"))
    assert [tool.name for tool in registry.list_tools()] == ["workspace_create", "workspace_read"]
    assert registry.allowlist == ("workspace_create", "workspace_read")


def test_official_mcp_server_surface_lists_only_workspace_allowlist(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ROOT", str(tmp_path))
    _lease(tmp_path, monkeypatch)
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "read,create")
    server = McpToolServer(_registry(("workspace_read", "workspace_create")), "workspace-files")
    tools = server.list_tools()
    assert {item["name"] for item in tools} == {"workspace_read", "workspace_create"}
    assert server.call_tool("workspace_create", {"path": "deliverable.txt", "content": "done"})["status"] == "CREATED"
    assert (tmp_path / "deliverable.txt").read_text() == "done"


def test_workspace_tools_reject_stale_or_expired_fencing_tokens(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ROOT", str(tmp_path))
    _lease(tmp_path, monkeypatch, token=2)
    # This Run still holds token 1, while the shared lease file now belongs to token 2.
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_FENCING_TOKEN", "1")
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_OPERATIONS", "create")
    registry = _registry(("workspace_create",))
    with pytest.raises(ToolExecutionError) as stale:
        registry.invoke("workspace_create", {"path": "stale.txt", "content": "old"})
    assert "fencing token" in str(stale.value.__cause__)

    _lease(tmp_path, monkeypatch, token=1, ttl=-1)
    with pytest.raises(ToolExecutionError) as expired:
        registry.invoke("workspace_create", {"path": "expired.txt", "content": "old"})
    assert "token 已过期" in str(expired.value.__cause__)
