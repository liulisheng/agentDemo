from agent_platform.domain.reasoning_debug import ReasoningPayloadStatus, ReasoningPolicy


def test_reasoning_policy_default_is_safe_for_new_tenants() -> None:
    policy = ReasoningPolicy.default()
    assert policy.enabled is False
    assert policy.redaction_version == "USER_SAFE_V1"


def test_unavailable_status_does_not_imply_run_failure() -> None:
    assert ReasoningPayloadStatus.UNAVAILABLE.value == "UNAVAILABLE"


def test_admin_delete_persists_tombstone_when_capture_index_has_not_been_created() -> None:
    from agent_platform.adapters.identity.fake import FakeIdentityProvider
    from agent_platform.adapters.runtime.fake import FakeRuntimeAdapter
    from agent_platform.application.catalog_service import CatalogService, InMemoryCatalogRepository
    from agent_platform.application.control_plane import ControlPlaneService
    from agent_platform.application.reasoning_debug import (
        InMemoryReasoningDebugRepository,
        ReasoningPolicyService,
    )
    from agent_platform.domain.common import DomainError
    from agent_platform.domain.execution import RuntimeStatus
    from agent_platform.domain.observability import RunRecord, RunSnapshot

    identity = FakeIdentityProvider().resolve_identity("admin-local")

    class _MissingIndexRepository(InMemoryReasoningDebugRepository):
        def update_status(self, identity, run_id, status, *, deleted_at=None, expected_status=None):
            try:
                return super().update_status(
                    identity,
                    run_id,
                    status,
                    deleted_at=deleted_at,
                    expected_status=expected_status,
                )
            except DomainError as error:
                if error.code == "RESOURCE_NOT_FOUND":
                    return False
                raise

    repository = _MissingIndexRepository()
    service = ControlPlaneService(
        CatalogService(InMemoryCatalogRepository()),
        FakeRuntimeAdapter(),
        reasoning_payload_repository=repository,
        reasoning_policy_service=ReasoningPolicyService(repository, object_store=None),
    )
    run = RunRecord(
        run_id="run-queued-delete",
        session_id="session-queued-delete",
        platform_id=identity.platform_id,
        tenant_id=identity.tenant_id,
        trace_id="trace-queued-delete",
        prompt_digest="a" * 64,
        snapshot=RunSnapshot(
            employee_id="employee-1",
            employee_version=1,
            skill_version_ids=(),
            tool_version_ids=(),
            execution_profile_id="profile-1",
            reasoning_policy=ReasoningPolicy(enabled=True),
        ),
        status=RuntimeStatus.QUEUED,
    )
    service._runs[service._scope(identity, run.run_id)] = run

    service.delete_reasoning_payload(identity, run.run_id)

    tombstone = repository.get_payload(identity, run.run_id)
    assert tombstone.status is ReasoningPayloadStatus.DELETED
    assert tombstone.object_ref is None
