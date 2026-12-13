from typing import Annotated

from fastapi import Header, HTTPException, Request, status

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.application.artifacts import ArtifactService
from agent_platform.application.catalog_service import CatalogService
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversation_turns import ConversationTurnService
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.deployment_runtime import DeploymentRuntimeConfigService
from agent_platform.application.engine_providers import EngineProviderRegistry
from agent_platform.application.model_management import ModelManagementService
from agent_platform.application.model_routes import ModelRouteService
from agent_platform.application.orchestration import OrchestrationService
from agent_platform.application.resource_center import ResourceCenterService
from agent_platform.application.runtime_defaults import RuntimeDefaultsService
from agent_platform.application.skill_files import SkillFilePackageService
from agent_platform.application.team_conversations import TeamConversationService
from agent_platform.application.team_task_execution import TeamTaskExecutionService
from agent_platform.application.team_turns import TeamTurnService
from agent_platform.application.teams import TeamService
from agent_platform.application.tool_approval import ToolApprovalService
from agent_platform.application.worker_pools import WorkerPoolRegistry
from agent_platform.domain.identity import IdentityContext
from agent_platform.ports.artifact_repository import ArtifactRepository

fake_identity_provider = FakeIdentityProvider()


def current_identity(
    fake_user: Annotated[str | None, Header(alias="X-Fake-User")] = None,
) -> IdentityContext:
    """从本地 Fake 用户头解析请求身份，生产环境将替换为 Dadi 适配器。"""

    if not fake_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="identity required")
    try:
        return fake_identity_provider.resolve_identity(fake_user)
    except PermissionError as error:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(error)) from error


def catalog_service(request: Request) -> CatalogService:
    """读取应用启动时注入的目录服务，避免路由自行创建仓储。"""

    return request.app.state.catalog_service


def control_plane_service(request: Request) -> ControlPlaneService:
    """读取应用启动时注入的 Session/Run 编排服务。"""

    return request.app.state.control_plane_service


def conversation_service(request: Request) -> ConversationService:
    """读取应用启动时注入的 Conversation 服务。"""

    return request.app.state.conversation_service


def conversation_turn_service(request: Request) -> ConversationTurnService:
    """读取串联员工快照、消息对象和 Run 联合事务的 turn 服务。"""

    return request.app.state.conversation_turn_service


def conversation_workspace_service(request: Request) -> ConversationWorkspaceService:
    """读取 Conversation 文件工作区的租户授权、租约与清单服务。"""

    return request.app.state.workspace_service


def team_service(request: Request) -> TeamService:
    """读取团队草稿、版本和 Conversation 绑定服务。"""

    return request.app.state.team_service


def team_conversation_service(request: Request) -> TeamConversationService:
    """读取团队 Conversation 创建与继续协作服务。"""

    return request.app.state.team_conversation_service


def team_task_execution_service(request: Request) -> TeamTaskExecutionService:
    """读取并行团队任务执行器。"""

    return request.app.state.team_task_execution_service


def team_turn_service(request: Request) -> TeamTurnService:
    """读取 Router 计划生成与团队消息应用服务。"""

    return request.app.state.team_turn_service


def orchestration_service(request: Request) -> OrchestrationService:
    """读取 Router 计划、任务 DAG 和编排状态服务。"""

    return request.app.state.orchestration_service


def artifact_repository(request: Request) -> ArtifactRepository:
    """读取执行产出物的租户仓储。"""

    return request.app.state.artifact_repository


def artifact_service(request: Request) -> ArtifactService:
    """读取产出物收集、预览、打包和交付服务。"""

    return request.app.state.artifact_service


def worker_pool_registry(request: Request) -> WorkerPoolRegistry:
    """读取按 EngineProvider 隔离的 Worker Pool 状态。"""

    return request.app.state.worker_pool_registry


def deployment_runtime_config_service(request: Request) -> DeploymentRuntimeConfigService:
    """读取应用启动时注入的 Deployment 不可变运行配置服务。"""

    return request.app.state.deployment_runtime_config_service


def engine_provider_registry(request: Request) -> EngineProviderRegistry:
    """读取经过注册的 EngineProvider 清单和能力边界。"""

    return request.app.state.engine_provider_registry


def model_route_service(request: Request) -> ModelRouteService:
    """读取应用启动时注入的模型路由服务。"""

    return request.app.state.model_route_service


def model_management_service(request: Request) -> ModelManagementService:
    """读取租户模型连接、目录、测试任务与可用路由管理服务。"""

    return request.app.state.model_management_service


def runtime_defaults_service(request: Request) -> RuntimeDefaultsService:
    """读取应用启动时注入的作用域化引擎/模型默认管理服务。"""

    return request.app.state.runtime_defaults_service


def resource_center_service(request: Request) -> ResourceCenterService:
    """读取 app factory 显式注入的 Resource Center 服务。"""

    service = request.app.state.resource_center_service
    if service is None:
        from agent_platform.domain.common import DomainError

        raise DomainError("INVALID_STATE", "资源中心需要持久化 Repository 配置")
    return service


def skill_file_package_service(request: Request) -> SkillFilePackageService:
    """读取应用注入的文件包服务；未配置对象仓储时拒绝文件写入。"""

    service = request.app.state.skill_file_package_service
    if service is None:
        from agent_platform.domain.common import DomainError

        raise DomainError("INVALID_STATE", "Skill 文件包需要配置对象存储")
    return service


def tool_approval_service(request: Request) -> ToolApprovalService:
    """读取持久化审批服务；缺失 V006 仓储时 fail closed。"""

    service = request.app.state.tool_approval_service
    if service is None:
        from agent_platform.domain.common import DomainError

        raise DomainError("INVALID_STATE", "Tool Approval 需要 MCP Repository 和对象存储")
    return service
