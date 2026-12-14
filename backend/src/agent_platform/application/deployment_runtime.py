"""管理接收方 Deployment 的不可变运行配置修订。"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping

from agent_platform.application.engine_providers import (
    EngineProviderRegistry,
    validate_profile_worker_policy,
)
from agent_platform.application.model_management import ModelManagementService
from agent_platform.application.sandbox_providers import SandboxProviderRegistry
from agent_platform.domain.catalog import Deployment, LifecycleStatus
from agent_platform.domain.common import DomainError
from agent_platform.domain.deployment_runtime import (
    DeploymentRuntimeConfig,
    DeploymentRuntimeMode,
    RuntimeOptions,
)
from agent_platform.domain.execution_isolation import (
    ExecutionIsolationMode,
    ExecutionIsolationPolicy,
    TenantExecutionIsolationDefault,
)
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.model_routes import ModelRouteSnapshot
from agent_platform.ports.catalog_repository import CatalogRepository, DeploymentRepository
from agent_platform.ports.workspaces import WorkspaceMode, WorkspaceProfile


class DeploymentRuntimeConfigService:
    """按租户权限校验运行资源，并以期望修订写入 Deployment 配置。"""

    _approval_policy_keys = frozenset({"require_approval_for"})
    _approval_requirements = frozenset({"high_risk", "external_write", "destructive", "all"})

    def __init__(
        self,
        repository: CatalogRepository & DeploymentRepository,
        model_management: ModelManagementService,
        engine_providers: EngineProviderRegistry | None = None,
        sandbox_providers: SandboxProviderRegistry | None = None,
    ) -> None:
        self.repository = repository
        self.model_management = model_management
        self.engine_providers = engine_providers
        self.sandbox_providers = sandbox_providers

    @staticmethod
    def _require_member(identity: IdentityContext) -> None:
        if not identity.roles.intersection({"admin", "member"}):
            raise DomainError("AUTHORIZATION_DENIED", "当前用户无权读取 Deployment 运行配置")

    @staticmethod
    def _require_admin(identity: IdentityContext) -> None:
        if "admin" not in identity.roles:
            raise DomainError("AUTHORIZATION_DENIED", "只有租户管理员可以修改 Deployment 运行配置")

    def get(
        self, identity: IdentityContext, deployment_id: str
    ) -> tuple[Deployment, DeploymentRuntimeConfig | None]:
        self._require_member(identity)
        deployment = self.repository.get_deployment(identity, deployment_id)
        return deployment, self.repository.get_deployment_runtime_config(identity, deployment_id)

    def get_effective_execution_isolation_policy(
        self,
        identity: IdentityContext,
        config: DeploymentRuntimeConfig | None,
    ) -> tuple[ExecutionIsolationPolicy, TenantExecutionIsolationDefault | None]:
        """解析 Deployment 覆盖或租户默认；再无租户值时采用强制沙箱平台默认。"""
        self._require_member(identity)
        tenant_default = self.repository.get_tenant_execution_isolation_default(identity)
        policy = ExecutionIsolationPolicy.resolve(
            tenant_default.policy if tenant_default is not None else None,
            config.execution_isolation_policy if config is not None else None,
        )
        return policy, tenant_default

    def set_tenant_execution_isolation_default(
        self,
        identity: IdentityContext,
        *,
        expected_policy_version: int | None,
        policy_mapping: Mapping[str, object],
    ) -> TenantExecutionIsolationDefault:
        self._require_admin(identity)
        try:
            policy = ExecutionIsolationPolicy.from_mapping(policy_mapping)
        except (TypeError, ValueError) as error:
            raise DomainError("INVALID_ARGUMENT", f"执行隔离策略无效：{error}") from error
        return self.repository.set_tenant_execution_isolation_default(
            identity, expected_policy_version, policy
        )

    def get_tenant_execution_isolation_default(
        self, identity: IdentityContext
    ) -> TenantExecutionIsolationDefault | None:
        self._require_member(identity)
        return self.repository.get_tenant_execution_isolation_default(identity)

    def list_sandbox_provider_options(self, identity: IdentityContext):
        self._require_member(identity)
        if self.sandbox_providers is None:
            return ()
        return self.sandbox_providers.options()

    def create_workspace_profile(
        self, identity: IdentityContext, deployment_id: str, *, files: bool,
        file_operations: list[str], allowed_extensions: list[str], max_file_bytes: int,
        max_files: int, max_total_bytes: int, delete_recovery_days: int,
    ) -> tuple[WorkspaceProfile, int]:
        """以 Deployment 下一修订号保存策略，旧 Session 继续引用原版本。"""
        self._require_admin(identity)
        self.repository.get_deployment(identity, deployment_id)
        current = self.repository.get_deployment_runtime_config(identity, deployment_id)
        config_version = (current.config_version if current else 0) + 1
        profile_id = "ws-" + hashlib.sha256(
            f"{identity.platform_id}:{identity.tenant_id}:{deployment_id}".encode()
        ).hexdigest()[:23]
        version = max(
            config_version,
            self.repository.latest_workspace_profile_version(identity, profile_id) + 1,
        )
        try:
            profile = WorkspaceProfile(
                profile_id=profile_id, mode=WorkspaceMode.PERSISTENT,
                files=files, persistent=True, file_operations=tuple(file_operations) if files else (),
                allowed_extensions=tuple(allowed_extensions), max_file_bytes=max_file_bytes,
                max_files=max_files, max_total_bytes=max_total_bytes,
                delete_recovery_days=delete_recovery_days,
            )
        except ValueError as error:
            raise DomainError("INVALID_ARGUMENT", f"工作区文件策略无效：{error}") from error
        self.repository.save_workspace_profile(identity, profile, version=version)
        return profile, version

    def get_workspace_profile(self, identity: IdentityContext, profile_id: str, version: int) -> WorkspaceProfile:
        """按租户读取已固定版本的工作区策略，成员只读。"""
        self._require_member(identity)
        return self.repository.get_workspace_profile(identity, profile_id, version=version)

    def save(
        self,
        identity: IdentityContext,
        deployment_id: str,
        *,
        expected_config_version: int | None,
        mode: str,
        execution_profile_id: str | None = None,
        execution_profile_version: int | None = None,
        model_route_id: str | None = None,
        workspace_profile_id: str | None = None,
        workspace_profile_version: int | None = None,
        sandbox_profile_id: str | None = None,
        sandbox_profile_version: int | None = None,
        execution_isolation_policy: Mapping[str, object] | None = None,
        approval_policy: Mapping[str, object] | None = None,
        runtime_options: Mapping[str, object] | None = None,
    ) -> tuple[Deployment, DeploymentRuntimeConfig]:
        self._require_admin(identity)
        deployment = self.repository.get_deployment(identity, deployment_id)
        if deployment.status is LifecycleStatus.ARCHIVED:
            raise DomainError("INVALID_STATE", "已归档 Deployment 不能修改运行配置")

        try:
            config_mode = DeploymentRuntimeMode(mode)
        except ValueError as error:
            raise DomainError("INVALID_ARGUMENT", "运行配置模式必须为 INHERIT 或 OVERRIDE") from error

        if sandbox_profile_id is not None:
            raise DomainError(
                "ENGINE_CAPABILITY_UNSUPPORTED",
                "当前 Worker 尚未应用 Deployment 级 Sandbox 覆盖；请清除该字段后保存",
            )
        approval = dict(approval_policy or {})
        unknown_approval_keys = set(approval).difference(self._approval_policy_keys)
        if unknown_approval_keys:
            raise DomainError("INVALID_ARGUMENT", "审批策略只能增加受控审批要求")
        requirements = approval.get("require_approval_for", [])
        if not isinstance(requirements, list) or any(
            not isinstance(item, str) or item not in self._approval_requirements
            for item in requirements
        ):
            raise DomainError("INVALID_ARGUMENT", "附加审批要求不在允许列表中")
        if requirements:
            raise DomainError(
                "ENGINE_CAPABILITY_UNSUPPORTED",
                "当前 Worker 尚未把 Deployment 附加审批要求接入工具审批流程",
            )

        if execution_profile_id is not None:
            if execution_profile_version is None:
                raise DomainError("INVALID_ARGUMENT", "Deployment Profile 覆盖需要精确版本号")
            profile = self.repository.get_profile_version(
                identity, execution_profile_id, execution_profile_version
            )
            if profile.status is not LifecycleStatus.PUBLISHED:
                raise DomainError("DEPENDENCY_VALIDATION_ERROR", "Deployment 必须引用已发布 ExecutionProfile")
            validate_profile_worker_policy(profile)
            if self.engine_providers is not None:
                self.engine_providers.resolve(profile.engine_name)
        elif execution_profile_version is not None:
            raise DomainError("INVALID_ARGUMENT", "Deployment Profile 版本不能单独提供")
        if model_route_id is not None:
            available = {
                route.route_id for route in self.model_management.selectable_routes(identity)
            }
            if model_route_id not in available:
                raise DomainError("RESOURCE_NOT_FOUND", "可用模型路由不存在")
        if workspace_profile_id is not None:
            if workspace_profile_version is None:
                workspace_profile_version = 1
            self.repository.get_workspace_profile(
                identity, workspace_profile_id, version=workspace_profile_version
            )
        elif workspace_profile_version is not None:
            raise DomainError("INVALID_ARGUMENT", "Workspace 版本不能单独提供")
        if sandbox_profile_id is not None:
            if sandbox_profile_version is None:
                sandbox_profile_version = 1
            self.repository.get_sandbox_profile(
                identity, sandbox_profile_id, version=sandbox_profile_version
            )
        elif sandbox_profile_version is not None:
            raise DomainError("INVALID_ARGUMENT", "Sandbox 版本不能单独提供")
        try:
            isolation_policy = (
                ExecutionIsolationPolicy.from_mapping(execution_isolation_policy)
                if execution_isolation_policy is not None
                else None
            )
        except (TypeError, ValueError) as error:
            raise DomainError("INVALID_ARGUMENT", f"执行隔离策略无效：{error}") from error
        if isolation_policy is not None:
            tenant_default = self.repository.get_tenant_execution_isolation_default(identity)
            isolation_floor = (
                tenant_default.policy.mode
                if tenant_default is not None
                else ExecutionIsolationMode.SANDBOX_REQUIRED
            )
            try:
                isolation_policy.validate_platform_floor(isolation_floor)
            except ValueError as error:
                raise DomainError("INVALID_ARGUMENT", str(error)) from error
            if (
                isolation_policy.provider_kind.value != "AUTO"
                and self.sandbox_providers is not None
                and self.sandbox_providers.resolve(isolation_policy) is None
            ):
                raise DomainError(
                    "SANDBOX_PROVIDER_UNAVAILABLE",
                    "所选 Sandbox Provider 未部署或尚未完成安全验收",
                    {
                        "provider_kind": isolation_policy.provider_kind.value,
                        "runtime_class": isolation_policy.runtime_class,
                    },
                )

        options = dict(runtime_options or {})
        try:
            RuntimeOptions.from_mapping(options)
        except (TypeError, ValueError) as error:
            raise DomainError("INVALID_ARGUMENT", str(error)) from error

        route_snapshot = self._model_route_snapshot(identity, model_route_id) if model_route_id else None
        current_version = deployment.runtime_config_version or 0
        config = DeploymentRuntimeConfig(
            platform_id=identity.platform_id,
            tenant_id=identity.tenant_id,
            deployment_id=deployment_id,
            config_version=current_version + 1,
            config_mode=config_mode,
            execution_profile_id=execution_profile_id,
            execution_profile_version=execution_profile_version,
            model_route_id=model_route_id,
            model_route_snapshot=route_snapshot,
            workspace_profile_id=workspace_profile_id,
            workspace_profile_version=workspace_profile_version,
            sandbox_profile_id=sandbox_profile_id,
            sandbox_profile_version=sandbox_profile_version,
            execution_isolation_policy=isolation_policy,
            approval_policy=approval,
            runtime_options=options,
            created_by=identity.user_id,
        )
        saved = self.repository.save_deployment_runtime_config(
            identity,
            deployment_id,
            expected_config_version,
            config,
        )
        updated_deployment = self.repository.get_deployment(identity, deployment_id)
        return updated_deployment, saved

    def _model_route_snapshot(
        self, identity: IdentityContext, route_id: str
    ) -> dict[str, object]:
        route = self.repository.get_model_route(identity, route_id)
        if route.profile.connection_id is None:
            raise DomainError("DEPENDENCY_VALIDATION_ERROR", "模型路由尚未绑定租户连接")
        connection = self.repository.get_model_connection(identity, route.profile.connection_id)
        snapshot = ModelRouteSnapshot(
            tenant_id=identity.tenant_id,
            route_id=route.route_id,
            route_version=route.route_version,
            route_alias=route.alias,
            connection_id=connection.connection_id,
            connection_version=connection.version,
            provider_kind=connection.provider_kind,
            model_id=route.profile.catalog_model_id or route.profile.model_name,
            protocol=route.profile.protocol,
            endpoint=route.profile.endpoint,
            secret_ref=route.profile.secret_ref,
            parameters=route.profile.parameters,
            pricing_snapshot_ref=route.profile.pricing_snapshot_ref,
        )
        return snapshot.to_snapshot_dict()
