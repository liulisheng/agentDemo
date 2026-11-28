"""思考链策略、Run 思考链和团队子 Run 调试 API。"""

from __future__ import annotations

from fastapi import APIRouter, Response

from agent_platform.api.schemas import ReasoningPolicyUpdateRequest
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversations import ConversationService
from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.reasoning_debug import (
    ReasoningPayloadStatus,
    ReasoningPolicy,
    ReasoningRedactor,
    ReasoningSegment,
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


def _record_reasoning_audit(
    identity: IdentityContext,
    service: ControlPlaneService,
    event_type: str,
    *,
    resource_type: str,
    resource_id: str,
    payload: dict[str, object],
) -> None:
    recorder = getattr(service.catalog, "record_reasoning_debug_event", None)
    if callable(recorder):
        recorder(
            identity,
            event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            payload=payload,
        )


def _ensure_participant(
    identity: IdentityContext,
    run_id: str,
    service: ControlPlaneService,
    conversations: ConversationService,
    orchestrations=None,
) -> None:
    """通过 Run 对应 Conversation 的 participant 校验普通用户读取范围。"""

    run = service.get_run(identity, run_id)
    if run.orchestration_id is not None:
        if orchestrations is None:
            raise DomainError("RESOURCE_NOT_FOUND", "资源不存在")
        orchestration = orchestrations.get(identity, run.orchestration_id)
        conversations.get_conversation(identity, orchestration.conversation_id)
        return
    conversation_id = conversations.get_conversation_id_for_run(identity, run_id)
    conversations.get_conversation(identity, conversation_id)


def _reasoning_response(
    identity: IdentityContext,
    run_id: str,
    service: ControlPlaneService,
    conversations: ConversationService,
    orchestrations=None,
) -> dict[str, object]:
    view = ReasoningView.ADMIN_DEBUG if _is_admin(identity) else ReasoningView.USER_SAFE
    if not _is_admin(identity):
        _ensure_participant(identity, run_id, service, conversations, orchestrations)
    payload, document = service.read_reasoning_document(identity, run_id)
    selected_view = document.get("admin_debug", {}) if document else {}
    segments = selected_view.get("segments", []) if isinstance(selected_view, dict) else []
    if isinstance(selected_view, dict) and view is ReasoningView.USER_SAFE:
        raw_segments = selected_view.get("segments", [])
        if isinstance(raw_segments, list):
            typed_segments = tuple(
                ReasoningSegment(
                    sequence=int(item.get("sequence", index + 1)),
                    event_type=str(item.get("event_type", "reasoning/message")),
                    text=str(item.get("text", "")),
                    created_at=str(item["created_at"]) if item.get("created_at") else None,
                )
                for index, item in enumerate(raw_segments)
                if isinstance(item, dict)
            )
            segments = [
                {
                    "sequence": segment.sequence,
                    "event_type": segment.event_type,
                    "text": segment.text,
                    "created_at": segment.created_at,
                }
                for segment in ReasoningRedactor.redact(view, typed_segments)
            ]
    return {
        "run_id": run_id,
        "payload_id": payload.payload_id,
        "status": payload.status.value,
        "view": view.value,
        "engine_name": service.get_run(identity, run_id).snapshot.engine_name,
        "redaction_version": payload.redaction_version,
        "size_bytes": payload.size_bytes,
        "truncated": bool(selected_view.get("truncated", payload.status is ReasoningPayloadStatus.TRUNCATED))
        if isinstance(selected_view, dict)
        else payload.status is ReasoningPayloadStatus.TRUNCATED,
        "retention_expires_at": payload.retention_expires_at.isoformat()
        if payload.retention_expires_at is not None
        else None,
        "content": segments if isinstance(segments, list) else [],
    }


@router.get("/runtime-debug/reasoning-policy")
def get_reasoning_policy(identity: Identity, service: ControlPlane) -> dict[str, object]:
    """返回当前租户的思考链保存策略和服务端管理权限。"""

    return _policy_response(identity, service)


@router.put("/runtime-debug/reasoning-policy")
def update_reasoning_policy(
    request: ReasoningPolicyUpdateRequest,
    identity: Identity,
    service: ControlPlane,
) -> dict[str, object]:
    """仅允许租户管理员调整后续 Run 的加密思考链保留策略。"""

    _check_tenant(identity, request)
    policy = ReasoningPolicy(
        enabled=request.enabled,
        retention_days=request.retention_days,
        max_bytes=request.max_bytes,
        redaction_version=request.redaction_version,
    )
    service.update_reasoning_policy(identity, policy)
    _record_reasoning_audit(
        identity,
        service,
        "REASONING_POLICY_UPDATED",
        resource_type="reasoning_policy",
        resource_id=identity.tenant_id,
        payload={
            "enabled": policy.enabled,
            "retention_days": policy.retention_days,
            "max_bytes": policy.max_bytes,
            "redaction_version": policy.redaction_version,
            "outcome": "SUCCESS",
        },
    )
    return _policy_response(identity, service)


@router.get("/runs/{run_id}/reasoning")
def get_run_reasoning(
    run_id: str,
    identity: Identity,
    service: ControlPlane,
    conversations: Conversations,
    orchestrations: Orchestrations,
    response: Response,
) -> dict[str, object]:
    """按 Conversation participant 或租户管理员权限读取单个 Run 思考链。"""

    response.headers["Cache-Control"] = "no-store"
    result = _reasoning_response(identity, run_id, service, conversations, orchestrations)
    _record_reasoning_audit(
        identity,
        service,
        "REASONING_PAYLOAD_READ",
        resource_type="run_reasoning",
        resource_id=run_id,
        payload={
            "run_id": run_id,
            "payload_id": str(result["payload_id"]),
            "view": str(result["view"]),
            "reasoning_status": str(result["status"]),
            "redaction_version": str(result["redaction_version"]),
            "size_bytes": int(result["size_bytes"]),
            "outcome": "SUCCESS",
        },
    )
    return result


@router.delete("/runs/{run_id}/reasoning")
def delete_run_reasoning(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    """管理员提前撤销思考链读取并请求删除对应加密对象。"""

    if not _is_admin(identity):
        raise DomainError("FORBIDDEN", "需要租户管理员权限")
    payload = service.get_reasoning_payload(identity, run_id)
    service.delete_reasoning_payload(identity, run_id)
    _record_reasoning_audit(
        identity,
        service,
        "REASONING_PAYLOAD_DELETED",
        resource_type="run_reasoning",
        resource_id=run_id,
        payload={
            "run_id": run_id,
            "payload_id": payload.payload_id,
            "reasoning_status": ReasoningPayloadStatus.DELETED.value,
            "outcome": "SUCCESS",
        },
    )
    return {"run_id": run_id, "status": ReasoningPayloadStatus.DELETED.value}


@router.get("/orchestrations/{orchestration_id}/reasoning")
def get_orchestration_reasoning(
    orchestration_id: str,
    identity: Identity,
    control_plane: ControlPlane,
    conversations: Conversations,
    orchestrations: Orchestrations,
) -> dict[str, object]:
    """按 Router、成员和 Finalizer 子 Run 返回授权范围内的思考链状态摘要。"""

    orchestration = orchestrations.get(identity, orchestration_id)
    if not _is_admin(identity):
        conversations.get_conversation(identity, orchestration.conversation_id)
    team_version = orchestrations.teams.get(identity, orchestration.team_id, orchestration.team_version)
    members = {member.member_id: member for member in team_version.members}
    items: list[dict[str, object]] = []
    events = orchestrations.repository.list_events(identity, orchestration_id)
    router_run_id = next(
        (
            str(event.payload.get("router_run_id"))
            for event in reversed(events)
            if event.payload.get("router_run_id")
        ),
        None,
    )
    if router_run_id:
        router = members.get(team_version.router_member_id or "")
        try:
            router_payload = control_plane.get_reasoning_payload(identity, router_run_id)
            router_status = router_payload.status.value
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND":
                raise
            router_status = ReasoningPayloadStatus.UNAVAILABLE.value
        items.append(
            {
                "run_id": router_run_id,
                "task_id": None,
                "role": "ROUTER",
                "member_id": router.member_id if router else None,
                "member_name": router.employee_id if router else "Router Agent",
                "reasoning_status": router_status,
            }
        )
    for task in orchestrations.repository.list_tasks(identity, orchestration_id, limit=100).items:
        attempts = orchestrations.repository.list_attempts(identity, task.task_id)
        latest = attempts[-1] if attempts else None
        if latest is None or latest.run_id is None:
            continue
        member = members.get(task.assigned_member_id or task.preferred_member_id or "")
        try:
            payload = control_plane.get_reasoning_payload(identity, latest.run_id)
            reasoning_status = payload.status.value
        except DomainError as error:
            if error.code != "RESOURCE_NOT_FOUND":
                raise
            reasoning_status = ReasoningPayloadStatus.UNAVAILABLE.value
        items.append(
            {
                "run_id": latest.run_id,
                "task_id": task.task_id,
                "role": member.role.value if member is not None else "MEMBER",
                "member_id": member.member_id if member else None,
                "member_name": member.employee_id if member else task.title,
                "task_title": task.title,
                "reasoning_status": reasoning_status,
            }
        )
    result = {
        "orchestration_id": orchestration.orchestration_id,
        "conversation_id": orchestration.conversation_id,
        "items": items,
    }
    _record_reasoning_audit(
        identity,
        control_plane,
        "REASONING_PAYLOAD_READ",
        resource_type="orchestration_reasoning",
        resource_id=orchestration_id,
        payload={
            "orchestration_id": orchestration_id,
            "view": ReasoningView.ADMIN_DEBUG.value if _is_admin(identity) else ReasoningView.USER_SAFE.value,
            "payload_count": len(items),
            "outcome": "SUCCESS",
        },
    )
    return result
