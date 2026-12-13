"""单员工 Conversation 工作区和文件/Artifact 查询 API。"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime

from fastapi import APIRouter, Query

from agent_platform.domain.artifacts import ArtifactVisibility

from .common import Artifacts, ConversationWorkspaces, Conversations, Identity

router = APIRouter()


def _encode_cursor(value: tuple[datetime, str]) -> str:
    payload = json.dumps([value[0].isoformat(), value[1]], separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(value: str | None) -> tuple[datetime, str] | None:
    if value is None:
        return None
    try:
        padded = value + "=" * ((4 - len(value) % 4) % 4)
        parsed = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        if not isinstance(parsed, list) or len(parsed) != 2:
            raise ValueError
        return datetime.fromisoformat(str(parsed[0])), str(parsed[1])
    except (ValueError, TypeError, json.JSONDecodeError, binascii.Error) as error:
        from agent_platform.domain.common import DomainError

        raise DomainError("INVALID_ARGUMENT", "Artifact 分页游标无效") from error


@router.get("/conversations/{conversation_id}/workspace")
def get_conversation_workspace(
    conversation_id: str,
    identity: Identity,
    workspaces: ConversationWorkspaces,
) -> dict[str, object]:
    """返回参与者有权查看的工作区摘要，不泄露宿主路径或 storage_ref。"""

    workspace, profile = workspaces.get_context(identity, conversation_id)
    if workspace is None or profile is None:
        return {
            "conversation_id": conversation_id,
            "enabled": False,
            "workspace_status": "UNAVAILABLE",
            "items": [],
        }
    return {
        "conversation_id": conversation_id,
        "enabled": profile.files,
        "workspace_id": workspace.workspace_id,
        "workspace_profile_id": workspace.workspace_profile_id,
        "workspace_profile_version": workspace.workspace_profile_version,
        "mode": workspace.mode,
        "retention_policy": workspace.retention_policy,
        "status": workspace.status.value,
        "manifest_revision": workspace.manifest_revision,
        "manifest_sha256": workspace.manifest_sha256,
        "quota_bytes": workspace.quota_bytes,
        "used_bytes": workspace.used_bytes,
        "quota_files": workspace.quota_files,
        "file_operations": list(profile.file_operations or ()),
        "allowed_extensions": list(profile.allowed_extensions),
        "max_file_bytes": profile.max_file_bytes,
        "delete_recovery_days": profile.delete_recovery_days,
        "items": [],
    }


@router.get("/conversations/{conversation_id}/workspace/files")
def list_conversation_workspace_files(
    conversation_id: str,
    identity: Identity,
    workspaces: ConversationWorkspaces,
    include_deleted: bool = False,
) -> dict[str, object]:
    """按当前租户和 Conversation 参与权读取文件清单；Viewer 永远只看活动文件。"""

    workspace, profile = workspaces.get_context(identity, conversation_id)
    if workspace is None or profile is None:
        return {"conversation_id": conversation_id, "workspace_status": "UNAVAILABLE", "items": []}
    show_deleted = include_deleted and "delete" in (profile.file_operations or ())
    files = workspaces.list_files(identity, conversation_id, include_deleted=show_deleted)
    items = []
    for item in files:
        items.append(
            {
                "file_id": item.file_id,
                "relative_path": item.relative_path,
                "filename": item.relative_path.rsplit("/", 1)[-1],
                "mime_type": item.mime_type,
                "size_bytes": item.size_bytes,
                "content_sha256": item.content_sha256,
                "artifact_id": item.artifact_id,
                "source_run_id": item.source_run_id,
                "state": item.state.value,
                "deleted_at": item.deleted_at,
                "delete_expires_at": item.delete_expires_at,
            }
        )
    return {
        "conversation_id": conversation_id,
        "workspace_id": workspace.workspace_id,
        "manifest_revision": workspace.manifest_revision,
        "items": items,
    }


@router.get("/conversations/{conversation_id}/artifacts")
def list_conversation_artifacts(
    conversation_id: str,
    identity: Identity,
    conversations: Conversations,
    artifacts: Artifacts,
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=100),
) -> dict[str, object]:
    """按 Conversation participant 和游标返回产出物，不包含内部 Artifact。"""

    conversations.get_conversation(identity, conversation_id)
    values = artifacts.list_conversation_artifacts(
        identity, conversation_id, cursor=_decode_cursor(cursor), limit=limit + 1
    )
    page = values[:limit]
    return {
        "conversation_id": conversation_id,
        "items": [
            {
                "artifact_id": item.artifact_id,
                "filename": item.filename,
                "mime_type": item.mime_type,
                "size_bytes": item.size_bytes,
                "content_sha256": item.content_sha256,
                "run_id": item.run_id,
                "status": item.status.value,
                "visibility": item.visibility.value,
                "created_at": item.created_at,
            }
            for item in page
            if item.visibility is not ArtifactVisibility.INTERNAL
        ],
        "next_cursor": (
            _encode_cursor((page[-1].created_at, page[-1].artifact_id))
            if len(values) > limit and page
            else None
        ),
    }
