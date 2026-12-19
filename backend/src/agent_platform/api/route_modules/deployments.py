"""Deployment、审计、Session、Run 和 Trace API。"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from agent_platform.api.schemas import (
    DeploymentCreateRequest,
    DeploymentRollbackRequest,
    DeploymentRuntimeConfigRequest,
    DeploymentWorkspaceProfileRequest,
    PersonalSandboxConcurrencyRequest,
    RunCreateRequest,
    SessionCreateRequest,
)
from agent_platform.domain.catalog import LifecycleStatus

from .common import (
    Catalog,
    ControlPlane,
    DeploymentRuntimeConfigManagement,
    Identity,
    _check_tenant,
)
from .serializers import (
    _deployment_response,
    _deployment_runtime_config_response,
    _run_response,
    _session_response,
    _span_response,
    _timeline_response,
)

router = APIRouter()


@router.get("/runs/sandbox-concurrency")
def get_personal_sandbox_concurrency(identity: Identity, service: ControlPlane) -> dict[str, object]:
    """读取当前认证用户的并发偏好与 Provider 安全上限。"""
    return service.get_personal_sandbox_concurrency(identity)


@router.put("/runs/sandbox-concurrency")
def set_personal_sandbox_concurrency(
    request: PersonalSandboxConcurrencyRequest, identity: Identity, service: ControlPlane
) -> dict[str, object]:
    """更新本人并发偏好；用户、租户身份不可由请求体指定。"""
    return service.set_personal_sandbox_concurrency(identity, request.max_concurrent_runs_per_user)


@router.post("/deployments/{deployment_id}/workspace-profile", status_code=201)
def create_deployment_workspace_profile(
    deployment_id: str,
    request: DeploymentWorkspaceProfileRequest,
    identity: Identity,
    service: DeploymentRuntimeConfigManagement,
) -> dict[str, object]:
    """管理员保存本 Deployment 下一修订使用的文件策略。"""
    _check_tenant(identity, request)
    profile, version = service.create_workspace_profile(
        identity, deployment_id, files=request.files,
        file_operations=request.file_operations,
        allowed_extensions=request.allowed_extensions,
        max_file_bytes=request.max_file_bytes, max_files=request.max_files,
        max_total_bytes=request.max_total_bytes,
        delete_recovery_days=request.delete_recovery_days,
    )
    return {
        "workspace_profile_id": profile.profile_id,
        "workspace_profile_version": version,
        "deployment_id": deployment_id,
    }


@router.get("/workspace-profiles/{profile_id}/versions/{version}")
def get_workspace_profile_version(
    profile_id: str, version: int, identity: Identity,
    service: DeploymentRuntimeConfigManagement,
) -> dict[str, object]:
    """返回当前租户有权读取的不可变文件策略版本。"""
    profile = service.get_workspace_profile(identity, profile_id, version)
    return {
        "workspace_profile_id": profile.profile_id,
        "version": version,
        "mode": str(profile.mode),
        "files": profile.files,
        "file_operations": list(profile.file_operations or ()),
        "allowed_extensions": list(profile.allowed_extensions),
        "max_file_bytes": profile.max_file_bytes,
        "max_files": profile.max_files,
        "max_total_bytes": profile.max_total_bytes,
        "delete_recovery_days": profile.delete_recovery_days,
    }

@router.post("/deployments", status_code=201)
def create_deployment(
    request: DeploymentCreateRequest, identity: Identity, service: Catalog
) -> dict[str, object]:
    _check_tenant(identity, request)
    return _deployment_response(service.deploy(identity, request.employee_id, request.version))


@router.get("/deployments/{deployment_id}/runtime-config")
def get_deployment_runtime_config(
    deployment_id: str,
    identity: Identity,
    service: DeploymentRuntimeConfigManagement,
) -> dict[str, object]:
    deployment, config = service.get(identity, deployment_id)
    policy, tenant_default = service.get_effective_execution_isolation_policy(identity, config)
    return {
        **_deployment_runtime_config_response(deployment, config),
        "effective_execution_isolation_policy": policy.to_mapping(),
        "execution_isolation_policy_source": (
            "DEPLOYMENT_OVERRIDE"
            if config is not None and config.execution_isolation_policy is not None
            else "TENANT_DEFAULT" if tenant_default is not None else "PLATFORM_DEFAULT"
        ),
        "tenant_execution_isolation_policy_version": (
            tenant_default.policy_version if tenant_default is not None else None
        ),
    }


@router.put("/deployments/{deployment_id}/runtime-config")
def save_deployment_runtime_config(
    deployment_id: str,
    request: DeploymentRuntimeConfigRequest,
    identity: Identity,
    service: DeploymentRuntimeConfigManagement,
) -> dict[str, object]:
    _check_tenant(identity, request)
    deployment, config = service.save(
        identity,
        deployment_id,
        expected_config_version=request.expected_config_version,
        mode=request.mode,
        execution_profile_id=request.execution_profile_id,
        execution_profile_version=request.execution_profile_version,
        model_route_id=request.model_route_id,
        workspace_profile_id=request.workspace_profile_id,
        workspace_profile_version=request.workspace_profile_version,
        sandbox_profile_id=request.sandbox_profile_id,
        sandbox_profile_version=request.sandbox_profile_version,
        execution_isolation_policy=request.execution_isolation_policy,
        approval_policy=request.approval_policy,
        runtime_options=request.runtime_options,
    )
    return _deployment_runtime_config_response(deployment, config)


@router.get("/deployments")
def list_deployments(
    identity: Identity,
    service: Catalog,
    employee_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    status: Annotated[LifecycleStatus | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> dict[str, object]:
    """按当前租户和可选员工/状态过滤部署，附带固定员工版本摘要。"""

    page = service.list_deployments_page(
        identity,
        employee_id=employee_id,
        status=status,
        limit=limit,
        cursor=cursor,
    )
    return {"items": [_deployment_response(item) for item in page.items], "next_cursor": page.next_cursor}


@router.get("/audit-events")
def list_audit_events(
    identity: Identity,
    service: Catalog,
    resource_type: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    resource_id: Annotated[str | None, Query(min_length=1, max_length=26)] = None,
    event_type: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> dict[str, object]:
    """租户管理员查询审计事件；资源过滤和分页始终附加当前租户范围。"""

    page = service.list_audit_events_page(
        identity,
        resource_type=resource_type,
        resource_id=resource_id,
        event_type=event_type,
        limit=limit,
        cursor=cursor,
    )
    return {
        "items": [
            {
                "event_id": item.event_id,
                "actor_type": item.actor_type,
                "actor_user_id": item.actor_user_id,
                "event_type": item.event_type,
                "resource_type": item.resource_type,
                "resource_id": item.resource_id,
                "payload": dict(item.payload),
                "created_at": item.created_at.isoformat(),
                "queued_wait_reason": item.queued_wait_reason,
            }
            for item in page.items
        ],
        "next_cursor": page.next_cursor,
    }


@router.post("/deployments/{deployment_id}/rollback")
def rollback_deployment(deployment_id: str, request: DeploymentRollbackRequest, identity: Identity, service: Catalog) -> dict[str, object]:
    _check_tenant(identity, request)
    return _deployment_response(service.rollback(identity, deployment_id, request.employee_id, request.version))


@router.post("/deployments/{deployment_id}/disable")
def disable_deployment(deployment_id: str, identity: Identity, service: Catalog) -> dict[str, object]:
    """租户管理员下线指定部署，停止该入口接收新会话和运行。"""

    return _deployment_response(service.disable_deployment(identity, deployment_id))


@router.post("/deployments/{deployment_id}/enable")
def enable_deployment(deployment_id: str, identity: Identity, service: Catalog) -> dict[str, object]:
    """租户管理员重新上线仍符合准入条件的指定部署。"""

    return _deployment_response(service.enable_deployment(identity, deployment_id))


@router.post("/sessions", status_code=201)
def create_session(
    request: SessionCreateRequest, identity: Identity, service: ControlPlane
) -> dict[str, object]:
    _check_tenant(identity, request)
    return _session_response(service.create_session(identity, request.deployment_id))


@router.post("/sessions/{session_id}/runs", status_code=201)
def create_run(
    session_id: str,
    request: RunCreateRequest,
    identity: Identity,
    service: ControlPlane,
) -> dict[str, object]:
    _check_tenant(identity, request)
    return _run_response(
        service.create_run(identity, session_id, request.prompt, request.idempotency_key)
    )


@router.get("/runs/queued")
def list_queued_runs(
    identity: Identity,
    service: ControlPlane,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
) -> dict[str, object]:
    """返回当前提交者的单员工排队 Run 摘要；不返回消息或执行正文。"""

    page = service.list_queued_runs(identity, limit=limit, cursor=cursor)
    return {
        "items": [
            {
                "run_id": item.run_id,
                "status": "QUEUED",
                "session_id": item.session_id,
                "employee_id": item.employee_id,
                "employee_name": item.employee_name,
                "conversation_id": item.conversation_id,
                "conversation_title": item.conversation_title,
                "created_at": item.created_at.isoformat(),
            }
            for item in page.items
        ],
        "next_cursor": page.next_cursor,
        "total": page.total,
    }


@router.get("/runs/sandbox-usage")
def get_personal_sandbox_usage(
    identity: Identity,
    service: ControlPlane,
    run_id: Annotated[list[str] | None, Query()] = None,
) -> dict[str, object]:
    """只读返回本人空闲沙箱及指定排队任务的个人额度原因。"""
    return service.get_personal_sandbox_usage(identity, tuple(run_id or ()))


@router.post("/runs/sandboxes/{sandbox_instance_id}/stop")
def stop_personal_idle_sandbox(
    sandbox_instance_id: str, identity: Identity, service: ControlPlane
) -> dict[str, str]:
    """仅实例所有者可以停止并销毁其 IDLE 沙箱。"""
    return service.stop_personal_idle_sandbox(identity, sandbox_instance_id)


@router.get("/runs/active")
def list_active_runs(
    identity: Identity,
    service: ControlPlane,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    group: Literal["running", "queued"] | None = None,
) -> dict[str, object]:
    """返回本人单员工活动任务摘要，排除团队编排和已结束任务。"""

    page = service.list_queued_runs(identity, limit=limit, cursor=cursor, active=True, group=group)
    return {
        "items": [
            {
                "run_id": item.run_id,
                "status": item.status,
                "requires_sandbox": item.requires_sandbox,
                "session_id": item.session_id,
                "employee_id": item.employee_id,
                "employee_name": item.employee_name,
                "conversation_id": item.conversation_id,
                "conversation_title": item.conversation_title,
                "created_at": item.created_at.isoformat(),
            }
            for item in page.items
        ],
        "next_cursor": page.next_cursor,
        "total": page.total,
    }


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    """由 Run 提交者请求取消；已领取任务由持有租约的 Worker 执行取消。"""

    return _run_response(service.request_run_cancellation(identity, run_id))


@router.get("/runs/{run_id}")
def get_run(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    return _run_response(service.get_run(identity, run_id))


@router.get("/runs/{run_id}/activity")
def get_personal_run_activity(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, str]:
    """返回本人单员工任务的状态摘要，供停止后查询。"""

    return service.get_personal_run_activity(identity, run_id)


@router.get("/runs/{run_id}/trace")
def get_run_trace(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    return _timeline_response(service.get_trace(identity, run_id))


@router.get("/sessions/{session_id}/trace")
def get_session_trace(session_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    spans = service.get_session_trace(identity, session_id)
    return {"session_id": session_id, "spans": [_span_response(span) for span in spans]}


@router.get("/runs/{run_id}/usage")
def get_run_usage(run_id: str, identity: Identity, service: ControlPlane) -> dict[str, object]:
    timeline = service.get_trace(identity, run_id)
    return {"run_id": run_id, "usage": {"input_tokens": timeline.usage.input_tokens, "output_tokens": timeline.usage.output_tokens, "total_tokens": timeline.usage.total_tokens, "source": timeline.usage.source, "estimated": timeline.usage.estimated, "cost_amount": timeline.usage.cost_amount, "currency": timeline.usage.currency, "pricing_version": timeline.usage.pricing_version, "provider_request_id": timeline.usage.provider_request_id}}
