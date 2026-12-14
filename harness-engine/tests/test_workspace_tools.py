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
    workspace_list_tool_definition,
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
    registry = build_tool_registry(("workspace_read", "workspace_create", "workspace_list"))
    assert [tool.name for tool in registry.list_tools()] == [
        "workspace_create", "workspace_list", "workspace_read"
    ]
    assert registry.allowlist == ("workspace_create", "workspace_list", "workspace_read")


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


def test_per_user_workspace_tools_scope_each_conversation_by_id_and_policy(tmp_path: Path, monkeypatch) -> None:
    workspace_a = "a" * 26
    workspace_b = "b" * 26
    workspace_other_user = "c" * 26
    roots = {workspace_id: tmp_path / workspace_id for workspace_id in (workspace_a, workspace_b)}
    accesses = []
    for workspace_id, root in roots.items():
        root.mkdir()
        lease_file = tmp_path / ".leases" / f"{workspace_id}.json"
        lease_file.parent.mkdir(exist_ok=True)
        lease_file.write_text(json.dumps({
            "workspace_id": workspace_id,
            "fencing_token": 7,
            "active": True,
            "expires_at": time.time() + 120,
        }))
        accesses.append({
            "workspace_id": workspace_id,
            "conversation_title": "对话甲" if workspace_id == workspace_a else "对话乙",
            "root": f"/workspace/{workspace_id}",
            "lease_file": f"/workspace/.leases/{workspace_id}.json",
            "trash_root": f"/workspace/.deleted/{workspace_id}",
            "operations": (
                ["read", "create", "edit", "delete"]
                if workspace_id == workspace_a
                else ["read", "create", "delete"]
            ),
            "allowed_extensions": [".md"],
            "max_file_bytes": 100,
            "max_files": 2,
            "max_total_bytes": 150,
            "fencing_token": 7,
            "lease_expires_at": time.time() + 120,
        })
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ID", workspace_a)
    # `_authorized_workspace_map` 只接受容器固定布局，运行时用 /workspace；测试通过 Path 映射替换。
    from harness_engine import workspace_tools

    original_map = workspace_tools._authorized_workspace_map

    def mapped_accesses():
        values = original_map()
        for workspace_id, access in values.items():
            access["root"] = str(roots[workspace_id])
            access["lease_file"] = str(tmp_path / ".leases" / f"{workspace_id}.json")
            access["trash_root"] = str(tmp_path / ".deleted" / workspace_id)
        return values

    monkeypatch.setattr(workspace_tools, "_authorized_workspace_map", mapped_accesses)
    monkeypatch.setenv("AGENT_PLATFORM_WORKSPACE_ACCESS_JSON", json.dumps([
        {**access, "root": f"/workspace/{access['workspace_id']}",
         "lease_file": f"/workspace/.leases/{access['workspace_id']}.json",
         "trash_root": f"/workspace/.deleted/{access['workspace_id']}"}
        for access in accesses
    ]))
    registry = ToolRegistry((
        "workspace_list", "workspace_read", "workspace_create", "workspace_edit"
    ))
    for definition in (
        workspace_list_tool_definition(),
        workspace_read_tool_definition(),
        workspace_create_tool_definition(),
        workspace_edit_tool_definition(),
    ):
        registry.register(definition)

    listed = registry.invoke("workspace_list", {})["workspaces"]
    assert {item["workspace_id"] for item in listed} == {workspace_a, workspace_b}
    assert all("delete" not in item["operations"] for item in listed)
    registry.invoke("workspace_create", {"path": f"{workspace_a}/notes.md", "content": "own"})
    assert registry.invoke("workspace_create", {
        "path": f"{workspace_b}/notes.md", "content": "shared conversation"
    })["workspace_id"] == workspace_b
    registry.invoke("workspace_create", {"path": f"{workspace_b}/second.md", "content": "second"})
    assert (roots[workspace_b] / "notes.md").read_text() == "shared conversation"
    assert registry.invoke("workspace_read", {"path": f"{workspace_b}/notes.md"})["content"] == "shared conversation"
    assert registry.invoke("workspace_edit", {
        "path": f"{workspace_a}/notes.md", "old_text": "own", "new_text": "updated"
    })["status"] == "EDITED"
    assert (roots[workspace_a] / "notes.md").read_text() == "updated"
    with pytest.raises(ToolExecutionError) as per_workspace_denied:
        registry.invoke("workspace_edit", {
            "path": f"{workspace_b}/notes.md", "old_text": "shared", "new_text": "changed"
        })
    assert per_workspace_denied.value.code == "WORKSPACE_ACCESS_DENIED"

    with pytest.raises(ToolExecutionError) as unauthorized:
        registry.invoke("workspace_read", {"path": f"{workspace_other_user}/private.md"})
    assert unauthorized.value.code == "WORKSPACE_ACCESS_DENIED"
    with pytest.raises(ToolExecutionError) as quota:
        registry.invoke("workspace_create", {"path": f"{workspace_b}/too-many.md", "content": "x"})
    assert quota.value.code == "WORKSPACE_QUOTA_EXCEEDED"

    lease = json.loads((tmp_path / ".leases" / f"{workspace_b}.json").read_text())
    lease["fencing_token"] = 8
    (tmp_path / ".leases" / f"{workspace_b}.json").write_text(json.dumps(lease))
    with pytest.raises(ToolExecutionError) as stale:
        registry.invoke("workspace_create", {"path": f"{workspace_b}/stale.md", "content": "x"})
    assert stale.value.code == "WORKSPACE_ACCESS_DENIED"
