"""按业务路由组装 `/api/v1` FastAPI 路由，不承载业务 handler。"""

from fastapi import APIRouter

from .route_modules import (
    catalog,
    conversations,
    deployments,
    engine_providers,
    model_management,
    reasoning_debug,
    resource_center,
    runtime_defaults,
    skill_files,
    teams,
    tool_approvals,
    workspaces,
)

router = APIRouter(prefix="/api/v1")
for route_group in (
    model_management.router,
    catalog.router,
    deployments.router,
    engine_providers.router,
    resource_center.router,
    runtime_defaults.router,
    skill_files.router,
    conversations.router,
    teams.router,
    tool_approvals.router,
    reasoning_debug.router,
    workspaces.router,
):
    router.include_router(route_group)
