"""思考链策略、脱敏正文和调试载荷的领域模型。"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from .common import _require_text, generate_database_id


class ReasoningView(StrEnum):
    """思考链的服务端展示级别。"""

    USER_SAFE = "USER_SAFE"
    ADMIN_DEBUG = "ADMIN_DEBUG"


class ReasoningPayloadStatus(StrEnum):
    """思考链正文的独立生命周期，不改变 Run 的执行终态。"""

    DISABLED = "DISABLED"
    CAPTURING = "CAPTURING"
    AVAILABLE = "AVAILABLE"
    TRUNCATED = "TRUNCATED"
    UNAVAILABLE = "UNAVAILABLE"
    EXPIRED = "EXPIRED"
    DELETED = "DELETED"


_MAX_RETENTION_DAYS = 30
_MIN_MAX_BYTES = 1024
_MAX_MAX_BYTES = 10 * 1024 * 1024
_SECRET_PATTERNS = (
    re.compile(r'''(?i)\bbearer\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;]+)'''),
    re.compile(r'''(?i)["']?(api[_-]?key|secret|token|password|authorization)["']?\s*[:=]\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;{}]+)'''),
    re.compile(r'''(?i)["']?(secret[_-]?ref)["']?\s*[:=]\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;{}]+)'''),
)
_USER_SAFE_PATTERNS = (
    re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE),
    re.compile(r"(?:/Users/|/home/|/var/|/tmp/|[A-Z]:\\Users\\)[^\s,;]+", re.IGNORECASE),
)
_PRIVATE_MARKERS = (
    "system prompt",
    "hidden prompt",
    "系统指令",
    "隐藏 prompt",
    "secretref",
)


@dataclass(frozen=True, slots=True)
class ReasoningPolicy:
    """租户在创建新 Run 时固化的思考链保存策略。"""

    enabled: bool = False
    retention_days: int = 7
    max_bytes: int = 2 * 1024 * 1024
    redaction_version: str = "USER_SAFE_V1"

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise TypeError("enabled must be bool")
        if not 1 <= self.retention_days <= _MAX_RETENTION_DAYS:
            raise ValueError("retention_days must be between 1 and 30")
        if not _MIN_MAX_BYTES <= self.max_bytes <= _MAX_MAX_BYTES:
            raise ValueError("max_bytes must be between 1024 and 10485760")
        _require_text(self.redaction_version, "redaction_version")
        if self.redaction_version != "USER_SAFE_V1":
            raise ValueError("redaction_version is not supported")

    @classmethod
    def default(cls) -> ReasoningPolicy:
        """默认关闭正文保存，避免未明确启用时扩大敏感数据留存范围。"""

        return cls()

    @classmethod
    def from_mapping(cls, value: object) -> ReasoningPolicy:
        """从持久化 JSON 恢复策略；旧 Run 缺失字段时保持默认关闭。"""

        if not isinstance(value, dict):
            return cls.default()
        return cls(
            enabled=bool(value.get("enabled", False)),
            retention_days=int(value.get("retention_days", 7)),
            max_bytes=int(value.get("max_bytes", 2 * 1024 * 1024)),
            redaction_version=str(value.get("redaction_version", "USER_SAFE_V1")),
        )

    def expires_at(self, *, now: datetime | None = None) -> datetime:
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            raise ValueError("now must include timezone")
        return current + timedelta(days=self.retention_days)


@dataclass(frozen=True, slots=True)
class ReasoningSegment:
    """一个明确来自 Runtime reasoning 通道的文本片段。"""

    sequence: int
    event_type: str
    text: str
    created_at: str | None = None

    def __post_init__(self) -> None:
        if self.sequence < 1:
            raise ValueError("sequence must be positive")
        _require_text(self.event_type, "event_type")
        if not isinstance(self.text, str):
            raise TypeError("text must be str")
        if self.created_at is not None:
            _require_text(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class ReasoningCaptureResult:
    """捕获器完成后的脱敏片段和生命周期状态。"""

    status: ReasoningPayloadStatus
    segments: tuple[ReasoningSegment, ...] = ()
    truncated: bool = False
    error_code: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(segment.text for segment in self.segments)


@dataclass(frozen=True, slots=True)
class ReasoningPayloadIndex:
    """MySQL 中保存的思考链索引；正文始终在加密对象存储。"""

    platform_id: str
    tenant_id: str
    payload_id: str
    run_id: str
    object_ref: str | None
    content_sha256: str | None
    size_bytes: int
    encryption_key_version: str | None
    redaction_version: str
    status: ReasoningPayloadStatus
    retention_expires_at: datetime | None
    created_at: datetime
    orchestration_id: str | None = None
    task_id: str | None = None
    deleted_at: datetime | None = None

    def __post_init__(self) -> None:
        for name in ("platform_id", "tenant_id", "payload_id", "run_id", "redaction_version"):
            _require_text(getattr(self, name), name)
        if self.size_bytes < 0:
            raise ValueError("size_bytes must not be negative")
        if self.object_ref is None and self.status is ReasoningPayloadStatus.AVAILABLE:
            raise ValueError("available reasoning payload requires object_ref")
        if self.retention_expires_at is not None and self.retention_expires_at.tzinfo is None:
            raise ValueError("retention_expires_at must include timezone")
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must include timezone")

    @classmethod
    def unavailable(
        cls,
        *,
        platform_id: str,
        tenant_id: str,
        run_id: str,
        redaction_version: str,
        status: ReasoningPayloadStatus = ReasoningPayloadStatus.UNAVAILABLE,
        now: datetime | None = None,
    ) -> ReasoningPayloadIndex:
        current = now or datetime.now(UTC)
        return cls(
            platform_id=platform_id,
            tenant_id=tenant_id,
            payload_id=generate_database_id(),
            run_id=run_id,
            object_ref=None,
            content_sha256=None,
            size_bytes=0,
            encryption_key_version=None,
            redaction_version=redaction_version,
            status=status,
            retention_expires_at=None,
            created_at=current,
        )


class ReasoningRedactor:
    """只允许展示脱敏后的 reasoning 片段，避免正文携带内部凭据。"""

    @staticmethod
    def redact(
        view: ReasoningView,
        segments: Iterable[ReasoningSegment],
        *,
        forbidden_texts: Iterable[str] = (),
    ) -> tuple[ReasoningSegment, ...]:
        blocked = tuple(text for text in forbidden_texts if isinstance(text, str) and text.strip())
        redacted: list[ReasoningSegment] = []
        for segment in segments:
            text = segment.text
            for forbidden in blocked:
                candidate = forbidden.strip()
                if not candidate:
                    continue
                if len(candidate.encode("utf-8")) >= 16 and candidate in text:
                    text = "[已过滤隐藏指令或内部任务上下文]"
                    break
                if len(candidate) >= 2:
                    pattern = re.compile(rf"(?<!\w){re.escape(candidate)}(?!\w)", re.IGNORECASE)
                    text = pattern.sub("[已过滤隐藏指令]", text)
                elif text.strip() == candidate:
                    text = "[已过滤隐藏指令]"
            if any(marker in text.lower() for marker in _PRIVATE_MARKERS):
                text = "[已过滤内部指令或隐藏 Prompt]"
            for pattern in _SECRET_PATTERNS:
                text = pattern.sub(lambda match: f"{match.group(1) if match.lastindex else '敏感字段'}=[已过滤]", text)
            if view is ReasoningView.USER_SAFE:
                text = _USER_SAFE_PATTERNS[0].sub("[已脱敏邮箱]", text)
                text = _USER_SAFE_PATTERNS[1].sub("[已脱敏内部路径]", text)
            redacted.append(
                ReasoningSegment(
                    sequence=segment.sequence,
                    event_type=segment.event_type,
                    text=text,
                    created_at=segment.created_at,
                )
            )
        return tuple(redacted)


class ReasoningCapture:
    """聚合 allowlist reasoning 事件，并按 UTF-8 字节上限生成安全结果。"""

    _ALLOWLIST = frozenset(
        {
            "reasoning/delta",
            "reasoning/message",
            "assistant/reasoning",
            "reasoning_delta",
            "reasoning_content",
            "reasoning_content_delta",
            "reasoning_text_delta",
            "llm/reasoning_delta",
        }
    )

    def __init__(self, policy: ReasoningPolicy) -> None:
        self.policy = policy
        self._segments: list[ReasoningSegment] = []

    def append(self, segment: ReasoningSegment) -> None:
        if segment.event_type not in self._ALLOWLIST:
            return
        self._segments.append(segment)

    @property
    def segments(self) -> tuple[ReasoningSegment, ...]:
        return tuple(sorted(self._segments, key=lambda item: item.sequence))

    def finish(
        self,
        *,
        view: ReasoningView = ReasoningView.USER_SAFE,
        forbidden_texts: Iterable[str] = (),
    ) -> ReasoningCaptureResult:
        if not self.policy.enabled:
            return ReasoningCaptureResult(ReasoningPayloadStatus.DISABLED)
        if not self._segments:
            return ReasoningCaptureResult(
                ReasoningPayloadStatus.UNAVAILABLE,
                error_code="REASONING_UNAVAILABLE",
            )

        safe_segments = ReasoningRedactor.redact(view, self.segments, forbidden_texts=forbidden_texts)
        output: list[ReasoningSegment] = []
        used = 0
        truncated = False
        for segment in safe_segments:
            encoded = segment.text.encode("utf-8")
            separator = 1 if output else 0
            available = self.policy.max_bytes - used - separator
            if available <= 0:
                truncated = True
                break
            if len(encoded) > available:
                text = encoded[:available].decode("utf-8", errors="ignore")
                output.append(
                    ReasoningSegment(segment.sequence, segment.event_type, text, segment.created_at)
                )
                truncated = True
                break
            output.append(segment)
            used += separator + len(encoded)
        return ReasoningCaptureResult(
            ReasoningPayloadStatus.TRUNCATED if truncated else ReasoningPayloadStatus.AVAILABLE,
            tuple(output),
            truncated=truncated,
        )
