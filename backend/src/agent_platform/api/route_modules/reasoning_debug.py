"""思考链策略、Run 思考链和团队子 Run 调试 API。"""

from __future__ import annotations

from fastapi import APIRouter

from agent_platform.api.schemas import ReasoningPolicyUpdateRequest
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversations import ConversationService
from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import (
    ReasoningPayloadStatus,
    ReasoningPolicy,
    ReasoningView,
)

from .common import ControlPlane, Conversations, Identity, Orchestrations, _check_tenant

router = APIRouter()


def _is_admin(identity: IdentityContext) -> bool:
    return bool({"owner", "admin"}.intersection(identity.roles))


def _policy_response(identity: IdentityContext, service: ControlPlaneService) -> dict[str, object]:
    policy = service.get_reasoning_policy(identity)
    store = service.reasoning_raw_store
    object_store = getattr(store, "object_store", None) if store is not None else None
    return {
        "enabled": policy.enabled,
        "retention_days": policy.retention_days,
        "max_bytes": policy.max_bytes,
        "redaction_version": policy.redaction_version,
        "encryption_enabled": bool(getattr(object_store, "encryption_enabled", False)),
        "can_view_reasoning": True,
        "can_manage_reasoning": _is_admin(identity),
    }


def _ensure_participant(
    identity: IdentityContext,
    run_id: str,
    service: ControlPlaneService,
    conversations: ConversationService,
) -> None:
    """通过 Run 对应 Conversation 的 participant 校验普通用户读取范围。"""

    run = service.get_run(identity, run_id)
    if run.submitted_by_user_id == identity.user_id:
        return
    repository = service.conversation_repository
    if repository is None:
        raise DomainError("RESOURCE_NOT_FOUND", "资源不存在")
    conversation_id = repository.get_conversation_id_for_run(identity, run_id)
    conversations.get_conversation(identity, conversation_id)


def _reasoning_response(
    identity: IdentityContext,
    run_id: str,
    service: ControlPlaneService,
    conversations: ConversationService,
) -> dict[str, object]:
    view = ReasoningView.ADMIN_DEBUG if _is_admin(identity) else ReasoningView.USER_SAFE
    if not _is_admin(identity):
        _ensure_participant(identity, run_id, service, conversations)
    payload, document = service.read_reasoning_document(identity, run_id)
    segments = document.get("segments", []) if document else []
    return {
        "run_id": run_id,
        "payload_id": payload.payload_id,
        "status": payload.status.value,
        "view": view.value,
        "engine_name": service.get_run(identity, run_id).snapshot.engine_name,
        "redaction_version": payload.redaction_version,
        "size_bytes": payload.size_bytes,
        "truncated": payload.status is ReasoningPayloadStatus.TRUNCATED,
        "retention_expires_at": payload.retention_expires_at.isoformat()
        if payload.retention_expires_at is not None
        else None,
        "content": segments if isinstance(segments, list) else [],
    }


@router.get("/runtime-debug/reasoning-policy")
def get_reasoning_policy(identity: Identity, service: ControlPlane) -> dict[str, object]:
    return _policy_response(identity, service)


@router.put("/runtime-debug/reasoning-policy")
def update_reasoning_policy(
    request: ReasoningPolicyUpdateRequest,
    identity: Identity,
    service: ControlPlane,
) -> dict[str, object]:
    _check_tenant(identity, request)
    policy = ReasoningPolicy(
        enabled=request.enabled,
        retention_days=request.retention_days,
        max_bytes=request.max_bytes,
        redaction_version=request.redaction_version,
    )
    service.update_reasoning_policy(identity, policy)
    return _policy_response(identity, service)


@router.get("/runs/{run_id}/reasoning")
def get_run_reasoning(
    run_id: str,
    identity: Identity,
    service: ControlPlane,
    conversations: Conversations,
) -> dict[str, object]:
    return _reasoning_response(identity, run_id, service, conversations)


@router.delete("/runs/{run_id}/reasoning")
def delete_run_reasoning(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    if not _is_admin(identity):
        raise DomainError("FORBIDDEN", "需要租户管理员权限")
    service.delete_reasoning_payload(identity, run_id)
    return {"run_id": run_id, "status": ReasoningPayloadStatus.DELETED.value}


@router.get("/orchestrations/{orchestration_id}/reasoning")
def get_orchestration_reasoning(
    orchestration_id: str,
    identity: Identity,
    control_plane: ControlPlane,
    conversations: Conversations,
    orchestrations: Orchestrations,
) -> dict[str, object]:
    orchestration = orchestrations.get(identity, orchestration_id)
    items: list[dict[str, object]] = []
    for task in orchestrations.repository.list_tasks(identity, orchestration_id, limit=100).items:
        attempts = orchestrations.repository.list_attempts(identity, task.task_id)
        latest = attempts[-1] if attempts else None
        if latest is None or latest.run_id is None:
            continue
        payload = control_plane.get_reasoning_payload(identity, latest.run_id)
        items.append(
            {
                "run_id": latest.run_id,
                "task_id": task.task_id,
                "role": task.preferred_member_id or "MEMBER",
                "member_name": task.title,
                "reasoning_status": payload.status.value,
            }
        )
    return {
        "orchestration_id": orchestration.orchestration_id,
        "conversation_id": orchestration.conversation_id,
        "items": items,
    }
