import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
from agent_platform.application.control_plane import ControlPlaneService
from agent_platform.application.conversations import ConversationService
from agent_platform.application.orchestration import OrchestrationService
from agent_platform.application.reasoning_debug import (
    InMemoryReasoningDebugRepository,
    ReasoningPolicyService,
)
from agent_platform.application.team_conversations import TeamConversationService
from agent_platform.application.team_turns import TeamTurnService
from agent_platform.application.teams import TeamService
from agent_platform.domain.catalog import SkillType
from agent_platform.domain.reasoning_debug import (
    ReasoningPayloadStatus,
    ReasoningPolicy,
    ReasoningRedactor,
    ReasoningSegment,
    ReasoningView,
)
from agent_platform.domain.teams import TeamMember, TeamMemberRole
from agent_platform.infrastructure.orchestration_repository import InMemoryOrchestrationRepository
from agent_platform.ports.runtime import RuntimeEvent
from agent_platform.ports.storage import LocalObjectStore, SecretRef
from agent_platform.ports.workspaces import FakeSecretProvider
from tests._runtime_config_helpers import configure_in_memory_deployment


def test_enabled_policy_persists_encrypted_admin_chain_without_trace_body(tmp_path) -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    skill = catalog.create_skill(identity, "分析技能", SkillType.INSTRUCTION, "分析用户问题", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "分析助手", "分析", "定位运行问题")
    version = catalog.create_employee_version(identity, employee.employee_id, "你是分析助手", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = catalog.deploy(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, deployment)

    key = bytes(range(32))
    object_store = LocalObjectStore(
        tmp_path / "encrypted-reasoning",
        require_encryption=True,
        encryption_secret_ref=SecretRef("secret/reasoning-test"),
        encryption_key_version="v1",
        key_provider=FakeSecretProvider(
            {"secret/reasoning-test@v1": {"key_base64": base64.b64encode(key).decode("ascii")}}
        ),
    )
    repository = InMemoryReasoningDebugRepository()
    policy_service = ReasoningPolicyService(repository, object_store)
    policy_service.update(identity, ReasoningPolicy(enabled=True, retention_days=7, max_bytes=8192))
    class ToolDataRuntime(FakeRuntimeAdapter):
        def run(self, request):
            result = super().run(request)
            tool_argument = "private-customer-query-928374"
            tool_result = "private-customer-result-573920"
            return replace(
                result,
                events=(
                    *result.events,
                    RuntimeEvent("tool/call", "TOOL", {"data": {"arguments": {"customer_id": tool_argument}}}),
                    RuntimeEvent("tool/result", "TOOL", {"data": {"result": tool_result}}),
                    RuntimeEvent(
                        "reasoning/message",
                        "RUNTIME",
                        {"text": f"I used {tool_argument} and received {tool_result}."},
                    ),
                ),
            )

    service = ControlPlaneService(
        catalog,
        ToolDataRuntime(),
        object_store=object_store,
        reasoning_policy_service=policy_service,
        reasoning_payload_repository=repository,
    )
    session = service.create_session(identity, deployment.deployment_id)
    run = service.create_run(identity, session.session_id, "分析 alice@example.com 的请求", "reasoning-run-1")

    payload, document = service.read_reasoning_document(identity, run.run_id)
    assert run.status.value == "succeeded"
    assert payload.status is ReasoningPayloadStatus.AVAILABLE
    assert payload.encryption_key_version == "v1"
    assert document is not None
    admin_text = "\n".join(item["text"] for item in document["admin_debug"]["segments"])
    assert "alice@example.com" in admin_text
    assert "分析 alice@example.com 的请求" in admin_text
    assert "private-customer-query-928374" not in admin_text
    assert "private-customer-result-573920" not in admin_text
    user_safe = ReasoningRedactor.redact(
        ReasoningView.USER_SAFE,
        tuple(ReasoningSegment(**segment) for segment in document["admin_debug"]["segments"]),
    )
    assert "alice@example.com" not in "\n".join(segment.text for segment in user_safe)
    assert "user_safe" not in document
    assert all("正在分析任务：" not in repr(span.attributes) for span in service.get_trace(identity, run.run_id).spans)
    assert service.get_trace(identity, run.run_id).run.status.value == "succeeded"

    private_run = service.create_run(
        identity,
        session.session_id,
        "平台 Router 隐藏任务提示：拆解数据查询和汇总步骤。",
        "reasoning-run-private-prompt",
        reasoning_prompt_private=True,
    )
    _private_payload, private_document = service.read_reasoning_document(identity, private_run.run_id)
    assert private_document is not None
    private_admin_text = "\n".join(item["text"] for item in private_document["admin_debug"]["segments"])
    assert "隐藏任务提示" not in private_admin_text
    assert "已过滤隐藏指令或内部任务上下文" in private_admin_text

    service.update_reasoning_policy(identity, ReasoningPolicy(enabled=False))
    next_run = service.create_run(identity, session.session_id, "下一轮任务", "reasoning-run-2")
    assert service.get_reasoning_payload(identity, run.run_id).status is ReasoningPayloadStatus.AVAILABLE
    assert service.get_reasoning_payload(identity, next_run.run_id).status is ReasoningPayloadStatus.DISABLED


def test_reasoning_store_failure_does_not_change_run_outcome(tmp_path) -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    skill = catalog.create_skill(identity, "分析技能", SkillType.INSTRUCTION, "分析用户问题", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "分析助手", "分析", "定位运行问题")
    version = catalog.create_employee_version(identity, employee.employee_id, "你是分析助手", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, catalog.deploy(identity, employee.employee_id, version.version))

    service = ControlPlaneService(catalog, FakeRuntimeAdapter(), object_store=LocalObjectStore(tmp_path / "unencrypted"))
    service.reasoning_policy_service.repository.update_policy(identity, ReasoningPolicy(enabled=True))
    session = service.create_session(identity, deployment.deployment_id)
    run = service.create_run(identity, session.session_id, "分析任务", "reasoning-store-failure")

    assert run.status.value == "succeeded"
    assert service.get_reasoning_payload(identity, run.run_id).status is ReasoningPayloadStatus.UNAVAILABLE


def test_late_reasoning_upload_is_deleted_if_admin_revokes_capturing_run(tmp_path) -> None:
    from datetime import UTC, datetime

    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    skill = catalog.create_skill(identity, "分析技能", SkillType.INSTRUCTION, "分析用户问题", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "分析助手", "分析", "定位运行问题")
    version = catalog.create_employee_version(identity, employee.employee_id, "你是分析助手", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, catalog.deploy(identity, employee.employee_id, version.version))

    class _DeleteDuringInsertRepository(InMemoryReasoningDebugRepository):
        def insert_payload(self, payload):
            current = self._payloads.get((payload.platform_id, payload.tenant_id, payload.run_id))
            if current is not None and current.status is ReasoningPayloadStatus.CAPTURING:
                self.update_status(
                    identity,
                    payload.run_id,
                    ReasoningPayloadStatus.DELETED,
                    deleted_at=datetime.now(UTC),
                )
            return super().insert_payload(payload)

    class _TrackingObjectStore(LocalObjectStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.deleted_refs: list[str] = []

        def delete(self, object_ref: str, platform_id: str, tenant_id: str) -> None:
            self.deleted_refs.append(object_ref)
            super().delete(object_ref, platform_id, tenant_id)

    key = bytes(range(32))
    object_store = _TrackingObjectStore(
        tmp_path / "late-upload",
        require_encryption=True,
        encryption_secret_ref=SecretRef("secret/late-upload"),
        encryption_key_version="v1",
        key_provider=FakeSecretProvider({
            "secret/late-upload@v1": {"key_base64": base64.b64encode(key).decode("ascii")}
        }),
    )
    repository = _DeleteDuringInsertRepository()
    policy_service = ReasoningPolicyService(repository, object_store)
    policy_service.update(identity, ReasoningPolicy(enabled=True))
    control = ControlPlaneService(
        catalog,
        FakeRuntimeAdapter(),
        object_store=object_store,
        reasoning_policy_service=policy_service,
        reasoning_payload_repository=repository,
    )
    session = control.create_session(identity, deployment.deployment_id)

    run = control.create_run(identity, session.session_id, "删除竞态任务", "late-reasoning-delete")

    payload = control.get_reasoning_payload(identity, run.run_id)
    assert run.status.value == "succeeded"
    assert payload.status is ReasoningPayloadStatus.DELETED
    assert payload.object_ref is None
    assert len(object_store.deleted_refs) == 1


def test_preexisting_delete_tombstone_skips_reasoning_object_upload(tmp_path) -> None:
    from datetime import UTC, datetime

    from agent_platform.domain.usage import RawPayloadRef

    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    skill = catalog.create_skill(identity, "分析技能", SkillType.INSTRUCTION, "分析用户问题", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "分析助手", "分析", "定位运行问题")
    version = catalog.create_employee_version(identity, employee.employee_id, "你是分析助手", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, catalog.deploy(identity, employee.employee_id, version.version))

    class _AlreadyDeletedRepository(InMemoryReasoningDebugRepository):
        def insert_payload(self, payload):
            if payload.status is ReasoningPayloadStatus.CAPTURING:
                payload = replace(payload, status=ReasoningPayloadStatus.DELETED, deleted_at=datetime.now(UTC))
            return super().insert_payload(payload)

    class _TrackingRawStore:
        def __init__(self):
            self.saved = 0

        def save(self, identity, payload, policy):
            self.saved += 1
            return RawPayloadRef("late-reasoning-object", "f" * 64, len(payload), "7d", True, "v1")

        def delete(self, identity, object_ref):
            return None

    key = bytes(range(32))
    object_store = LocalObjectStore(
        tmp_path / "deleted-before-upload",
        require_encryption=True,
        encryption_secret_ref=SecretRef("secret/deleted-before-upload"),
        encryption_key_version="v1",
        key_provider=FakeSecretProvider({
            "secret/deleted-before-upload@v1": {"key_base64": base64.b64encode(key).decode("ascii")}
        }),
    )
    repository = _AlreadyDeletedRepository()
    policy_service = ReasoningPolicyService(repository, object_store)
    policy_service.update(identity, ReasoningPolicy(enabled=True))
    control = ControlPlaneService(
        catalog,
        FakeRuntimeAdapter(),
        object_store=object_store,
        reasoning_policy_service=policy_service,
        reasoning_payload_repository=repository,
    )
    raw_store = _TrackingRawStore()
    control.reasoning_raw_store = raw_store
    session = control.create_session(identity, deployment.deployment_id)

    run = control.create_run(identity, session.session_id, "已撤销任务", "predeleted-reasoning")

    assert run.status.value == "succeeded"
    assert repository.get_payload(identity, run.run_id).status is ReasoningPayloadStatus.DELETED
    assert raw_store.saved == 0


def test_run_exposes_capturing_state_while_runtime_is_active() -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    skill = catalog.create_skill(identity, "分析技能", SkillType.INSTRUCTION, "分析用户问题", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "分析助手", "分析", "定位运行问题")
    version = catalog.create_employee_version(identity, employee.employee_id, "你是分析助手", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, catalog.deploy(identity, employee.employee_id, version.version))

    class BlockingRuntime(FakeRuntimeAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.started = Event()
            self.release = Event()
            self.run_id: str | None = None

        def run(self, request):
            self.run_id = request.run_id
            self.started.set()
            assert self.release.wait(timeout=5)
            return super().run(request)

    repository = InMemoryReasoningDebugRepository()
    policy_service = ReasoningPolicyService(repository, object_store=None)
    repository.update_policy(identity, ReasoningPolicy(enabled=True))
    runtime = BlockingRuntime()
    service = ControlPlaneService(
        catalog,
        runtime,
        reasoning_policy_service=policy_service,
        reasoning_payload_repository=repository,
    )
    session = service.create_session(identity, deployment.deployment_id)
    with ThreadPoolExecutor(max_workers=1) as executor:
        submitted = executor.submit(service.create_run, identity, session.session_id, "运行任务", "capturing-run")
        try:
            assert runtime.started.wait(timeout=3)
            assert runtime.run_id is not None
            assert service.get_reasoning_payload(identity, runtime.run_id).status is ReasoningPayloadStatus.CAPTURING
        finally:
            runtime.release.set()
        finished = submitted.result(timeout=5)
    assert finished.status.value == "succeeded"
    assert service.get_reasoning_payload(identity, finished.run_id).status is ReasoningPayloadStatus.UNAVAILABLE


def test_team_router_hidden_prompt_is_not_returned_in_admin_reasoning(tmp_path) -> None:
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    catalog = CatalogService(InMemoryCatalogRepository())
    skill = catalog.create_skill(identity, "团队技能", SkillType.INSTRUCTION, "完成分析。", [])
    catalog.publish_skill(identity, skill.skill_id)
    employee = catalog.create_employee(identity, "团队员工", "分析", "团队分析成员")
    version = catalog.create_employee_version(identity, employee.employee_id, "内部员工指令。", [skill.skill_id], [])
    catalog.publish_employee_version(identity, employee.employee_id, version.version)
    deployment = configure_in_memory_deployment(catalog, identity, catalog.deploy(identity, employee.employee_id, version.version))

    key = bytes(range(32))
    object_store = LocalObjectStore(
        tmp_path / "team-encrypted-reasoning",
        require_encryption=True,
        encryption_secret_ref=SecretRef("secret/team-reasoning"),
        encryption_key_version="v1",
        key_provider=FakeSecretProvider({
            "secret/team-reasoning@v1": {"key_base64": base64.b64encode(key).decode("ascii")}
        }),
    )
    repository = InMemoryReasoningDebugRepository()
    policy_service = ReasoningPolicyService(repository, object_store)
    policy_service.update(identity, ReasoningPolicy(enabled=True))
    control = ControlPlaneService(
        catalog,
        FakeRuntimeAdapter(),
        object_store=object_store,
        reasoning_policy_service=policy_service,
        reasoning_payload_repository=repository,
    )
    teams = TeamService()
    draft = teams.create_draft(identity, "受控路由团队")
    teams.add_member(identity, draft.team_id, draft.version, TeamMember("router-member", employee.employee_id, 1, deployment.deployment_id, TeamMemberRole.ROUTER, "fake", capabilities=("reasoning",)))
    teams.add_member(identity, draft.team_id, draft.version, TeamMember("finalizer-member", employee.employee_id, 1, deployment.deployment_id, TeamMemberRole.FINALIZER, "fake", capabilities=("reasoning",)))
    teams.update_roles(identity, draft.team_id, draft.version, "router-member", "finalizer-member")
    teams.publish(identity, draft.team_id, draft.version)
    conversations = ConversationService(object_store=object_store)
    team_conversations = TeamConversationService(conversations, teams)
    created = team_conversations.create_team_conversation(
        identity,
        "团队思考脱敏",
        draft.team_id,
        draft.version,
        lambda current_identity, _member: control.create_session(current_identity, deployment.deployment_id).session_id,
    )
    orchestrations = OrchestrationService(InMemoryOrchestrationRepository(), teams)

    class TaskExecutor:
        def start_ready(self, _identity, _orchestration_id):
            return None

    result = TeamTurnService(
        conversations,
        teams,
        orchestrations,
        control,
        TaskExecutor(),
    ).submit(identity, created.conversation.conversation_id, "诊断销售异常", "team-redaction-1")

    _payload, document = control.read_reasoning_document(identity, result.router_run_id)
    assert document is not None
    admin_text = "\n".join(item["text"] for item in document["admin_debug"]["segments"])
    assert "你是 Agent 团队 Router" not in admin_text
    assert "完整执行指令" not in admin_text
    assert "已过滤隐藏指令或内部任务上下文" in admin_text
