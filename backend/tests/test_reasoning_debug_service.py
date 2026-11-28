from agent_platform.domain.reasoning_debug import ReasoningPayloadStatus, ReasoningPolicy


def test_reasoning_policy_default_is_safe_for_new_tenants() -> None:
    policy = ReasoningPolicy.default()
    assert policy.enabled is False
    assert policy.redaction_version == "USER_SAFE_V1"


def test_unavailable_status_does_not_imply_run_failure() -> None:
    assert ReasoningPayloadStatus.UNAVAILABLE.value == "UNAVAILABLE"
