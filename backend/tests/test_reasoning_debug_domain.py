from datetime import UTC, datetime

import pytest

from agent_platform.domain.reasoning_debug import (
    ReasoningCapture,
    ReasoningPayloadStatus,
    ReasoningPolicy,
    ReasoningSegment,
    ReasoningView,
)


def test_policy_defaults_to_disabled_and_validates_bounds() -> None:
    policy = ReasoningPolicy.default()
    assert policy.enabled is False
    assert policy.retention_days == 7

    with pytest.raises(ValueError, match="retention_days"):
        ReasoningPolicy(enabled=True, retention_days=31)

    with pytest.raises(ValueError, match="max_bytes"):
        ReasoningPolicy(enabled=True, max_bytes=100)


def test_payload_status_keeps_run_outcome_separate() -> None:
    assert ReasoningPayloadStatus.TRUNCATED.value == "TRUNCATED"
    assert ReasoningPayloadStatus.UNAVAILABLE.value == "UNAVAILABLE"


def test_capture_ignores_non_reasoning_events_and_redacts_private_content() -> None:
    capture = ReasoningCapture(ReasoningPolicy(enabled=True, max_bytes=1024))
    capture.append(ReasoningSegment(1, "assistant/message", "普通答复不作为思考链"))
    capture.append(ReasoningSegment(2, "reasoning/message", "分析 token=secret-value"))
    capture.append(ReasoningSegment(3, "reasoning/delta", "系统指令不可见"))

    result = capture.finish(view=ReasoningView.USER_SAFE)

    assert result.status is ReasoningPayloadStatus.AVAILABLE
    assert "secret-value" not in result.text
    assert "已过滤" in result.text
    assert "普通答复" not in result.text


def test_user_safe_and_admin_debug_views_keep_separate_redaction_levels() -> None:
    segments = (ReasoningSegment(1, "reasoning/message", "联系 alice@example.com 查看 /Users/alice/private.txt api_key=top-secret"),)

    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    safe_text = ReasoningRedactor.redact(ReasoningView.USER_SAFE, segments)[0].text
    admin_text = ReasoningRedactor.redact(ReasoningView.ADMIN_DEBUG, segments)[0].text
    assert "alice@example.com" not in safe_text
    assert "/Users/alice/private.txt" not in safe_text
    assert "alice@example.com" in admin_text
    assert "top-secret" not in safe_text + admin_text


def test_redactor_removes_bearer_token_after_authorization_header() -> None:
    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    segments = (
        ReasoningSegment(1, "reasoning/message", "Authorization: Bearer eyJhbGciOiJzaWduZWQ.signature"),
    )

    for view in (ReasoningView.USER_SAFE, ReasoningView.ADMIN_DEBUG):
        text = ReasoningRedactor.redact(view, segments)[0].text
        assert "eyJhbGciOiJzaWduZWQ.signature" not in text
        assert "Bearer" not in text


def test_redactor_filters_short_hidden_instruction_as_a_whole_word() -> None:
    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    segment = ReasoningSegment(1, "reasoning/message", "The hidden instruction was No. This is separate reasoning.")
    filtered = ReasoningRedactor.redact(
        ReasoningView.ADMIN_DEBUG,
        (segment,),
        forbidden_texts=("No",),
    )[0].text

    assert "instruction was No." not in filtered
    assert "This is separate reasoning." in filtered


def test_redactor_removes_quoted_credentials_with_spaces() -> None:
    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    segment = ReasoningSegment(1, "reasoning/message", 'password="alpha beta gamma"')
    for view in (ReasoningView.USER_SAFE, ReasoningView.ADMIN_DEBUG):
        text = ReasoningRedactor.redact(view, (segment,))[0].text
        assert "alpha beta gamma" not in text
        assert "beta gamma" not in text


def test_redactor_filters_hidden_instruction_even_with_case_changes() -> None:
    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    segment = ReasoningSegment(1, "reasoning/message", "internal instructions: follow secret systems rules")
    filtered = ReasoningRedactor.redact(
        ReasoningView.ADMIN_DEBUG,
        (segment,),
        forbidden_texts=("Internal Instructions: Follow Secret Systems Rules",),
    )[0].text

    assert "follow secret systems rules" not in filtered


def test_redactor_removes_json_credentials_and_secret_ref_aliases() -> None:
    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    segment = ReasoningSegment(
        1,
        "reasoning/message",
        '{"api_key": "json-api-secret-5842", "secret_ref": "vault/team/database-password"}',
    )
    for view in (ReasoningView.USER_SAFE, ReasoningView.ADMIN_DEBUG):
        text = ReasoningRedactor.redact(view, (segment,))[0].text
        assert "json-api-secret-5842" not in text
        assert "vault/team/database-password" not in text


def test_redactor_removes_credential_values_with_json_escaped_quotes() -> None:
    from agent_platform.domain.reasoning_debug import ReasoningRedactor

    segment = ReasoningSegment(1, "reasoning/message", r'{"api_key": "alpha\" beta-gamma"}')
    filtered = ReasoningRedactor.redact(ReasoningView.ADMIN_DEBUG, (segment,))[0].text

    assert "beta-gamma" not in filtered


def test_capture_truncates_on_utf8_boundary() -> None:
    capture = ReasoningCapture(ReasoningPolicy(enabled=True, max_bytes=1024))
    capture.append(ReasoningSegment(1, "reasoning/delta", "中文思考内容" * 200))

    result = capture.finish()

    assert result.status is ReasoningPayloadStatus.TRUNCATED
    assert result.truncated is True
    result.text.encode("utf-8")


def test_unavailable_when_engine_does_not_provide_reasoning() -> None:
    capture = ReasoningCapture(ReasoningPolicy(enabled=True))
    result = capture.finish()
    assert result.status is ReasoningPayloadStatus.UNAVAILABLE
    assert result.error_code == "REASONING_UNAVAILABLE"


def test_policy_expiry_is_timezone_aware() -> None:
    expires_at = ReasoningPolicy(enabled=True, retention_days=1).expires_at(
        now=datetime(2026, 11, 28, tzinfo=UTC)
    )
    assert expires_at.isoformat().startswith("2026-11-29T")
