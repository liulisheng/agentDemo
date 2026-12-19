"""本地 Sandbox Controller 的固定身份、归档和 Runtime frame 协议。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from agent_platform.domain.workspaces import normalize_workspace_path

_CONTAINER_ID = re.compile(r"^[0-9a-f]{12,64}$")
_DATABASE_ID = re.compile(r"^[a-z2-7]{26}$")
_SCOPE_HASH = re.compile(r"^[0-9a-f]{24}$")
_FRAME_TYPES = frozenset({b"I", b"E", b"R", b"Z", b"X"})
_MAX_FRAME_BYTES = 32 * 1024 * 1024
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024


class SandboxControllerProtocolError(ValueError):
    """Controller RPC 或二进制 frame 不符合固定协议。"""


@dataclass(frozen=True, slots=True)
class ControllerHandleClaims:
    """由 Controller 签名的 Docker 实例引用；不向 Worker 暴露 Docker API 权限。"""

    container_id: str
    instance_id: str
    platform_hash: str
    tenant_hash: str

    def __post_init__(self) -> None:
        if (
            _CONTAINER_ID.fullmatch(self.container_id) is None
            or _DATABASE_ID.fullmatch(self.instance_id) is None
            or _SCOPE_HASH.fullmatch(self.platform_hash) is None
            or _SCOPE_HASH.fullmatch(self.tenant_hash) is None
        ):
            raise SandboxControllerProtocolError("sandbox controller handle claims are invalid")


@dataclass(frozen=True, slots=True)
class ControllerExecutionSlotClaims:
    """由 Controller 签名的宿主容器内 Run 槽位引用，不向 Worker 暴露 Docker ID。"""

    container_id: str
    instance_id: str
    run_id: str
    platform_hash: str
    tenant_hash: str
    fencing_token: int

    def __post_init__(self) -> None:
        if (
            _CONTAINER_ID.fullmatch(self.container_id) is None
            or _DATABASE_ID.fullmatch(self.instance_id) is None
            or _DATABASE_ID.fullmatch(self.run_id) is None
            or _SCOPE_HASH.fullmatch(self.platform_hash) is None
            or _SCOPE_HASH.fullmatch(self.tenant_hash) is None
            or self.fencing_token < 1
        ):
            raise SandboxControllerProtocolError("sandbox controller slot claims are invalid")


@dataclass(frozen=True, slots=True)
class ControllerWorkspaceScope:
    """一次 RPC 显式携带的 Workspace 策略，不含 Worker 根目录。"""

    workspace_id: str
    allowed_extensions: tuple[str, ...]
    max_file_bytes: int
    max_files: int
    max_total_bytes: int

    def to_mapping(self) -> dict[str, object]:
        return {
            "workspace_id": self.workspace_id,
            "allowed_extensions": list(self.allowed_extensions),
            "max_file_bytes": self.max_file_bytes,
            "max_files": self.max_files,
            "max_total_bytes": self.max_total_bytes,
        }

    @classmethod
    def from_mapping(cls, value: Any) -> ControllerWorkspaceScope:
        if not isinstance(value, dict) or set(value) != {
            "workspace_id",
            "allowed_extensions",
            "max_file_bytes",
            "max_files",
            "max_total_bytes",
        }:
            raise SandboxControllerProtocolError("workspace controller scope fields are invalid")
        workspace_id = value["workspace_id"]
        extensions = value["allowed_extensions"]
        limits = (value["max_file_bytes"], value["max_files"], value["max_total_bytes"])
        if (
            not isinstance(workspace_id, str)
            or _DATABASE_ID.fullmatch(workspace_id) is None
            or not isinstance(extensions, list)
            or any(
                not isinstance(item, str)
                or not item.startswith(".")
                or len(item) > 16
                or "/" in item
                or "\\" in item
                for item in extensions
            )
            or any(isinstance(item, bool) or not isinstance(item, int) or item < 1 for item in limits)
        ):
            raise SandboxControllerProtocolError("workspace controller scope values are invalid")
        return cls(workspace_id, tuple(extensions), *limits)


def encode_controller_handle(claims: ControllerHandleClaims, signing_key: bytes) -> str:
    """签发不可伪造的 opaque ref；控制面无需保存容器 ID 到租户的映射表。"""

    if not isinstance(claims, ControllerHandleClaims) or len(signing_key) < 32:
        raise SandboxControllerProtocolError("sandbox controller signing key is invalid")
    payload = json.dumps(
        {
            "container_id": claims.container_id,
            "instance_id": claims.instance_id,
            "platform_hash": claims.platform_hash,
            "tenant_hash": claims.tenant_hash,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    signature = hmac.new(signing_key, payload, hashlib.sha256).digest()
    reference = (
        base64.urlsafe_b64encode(payload).rstrip(b"=")
        + b"."
        + base64.urlsafe_b64encode(signature).rstrip(b"=")
    ).decode("ascii")
    if len(reference) > 512:
        raise SandboxControllerProtocolError("sandbox controller reference exceeds limit")
    return reference


def decode_controller_handle(reference: str, signing_key: bytes) -> ControllerHandleClaims:
    """验证 opaque ref 签名和字段，拒绝用户构造的容器 ID。"""

    if not isinstance(reference, str) or not 80 <= len(reference) <= 512 or len(signing_key) < 32:
        raise SandboxControllerProtocolError("sandbox controller reference is invalid")
    try:
        payload_part, signature_part = reference.encode("ascii").split(b".", 1)
        payload = base64.urlsafe_b64decode(payload_part + b"=" * (-len(payload_part) % 4))
        signature = base64.urlsafe_b64decode(signature_part + b"=" * (-len(signature_part) % 4))
    except (UnicodeEncodeError, ValueError) as error:
        raise SandboxControllerProtocolError("sandbox controller reference is malformed") from error
    expected = hmac.new(signing_key, payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise SandboxControllerProtocolError("sandbox controller reference signature is invalid")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SandboxControllerProtocolError("sandbox controller reference payload is invalid") from error
    if not isinstance(value, dict) or set(value) != {
        "container_id",
        "instance_id",
        "platform_hash",
        "tenant_hash",
    }:
        raise SandboxControllerProtocolError("sandbox controller reference claims are invalid")
    return ControllerHandleClaims(**value)


def encode_controller_slot(claims: ControllerExecutionSlotClaims, signing_key: bytes) -> str:
    """签发带 Run 和 fencing 的 opaque slot 引用。"""
    if not isinstance(claims, ControllerExecutionSlotClaims) or len(signing_key) < 32:
        raise SandboxControllerProtocolError("sandbox controller signing key is invalid")
    payload = json.dumps(
        {
            "container_id": claims.container_id,
            "instance_id": claims.instance_id,
            "run_id": claims.run_id,
            "platform_hash": claims.platform_hash,
            "tenant_hash": claims.tenant_hash,
            "fencing_token": claims.fencing_token,
        }, separators=(",", ":"), sort_keys=True,
    ).encode("utf-8")
    signature = hmac.new(signing_key, payload, hashlib.sha256).digest()
    reference = (
        base64.urlsafe_b64encode(payload).rstrip(b"=") + b"."
        + base64.urlsafe_b64encode(signature).rstrip(b"=")
    ).decode("ascii")
    if len(reference) > 512:
        raise SandboxControllerProtocolError("sandbox controller slot reference exceeds limit")
    return reference


def decode_controller_slot(reference: str, signing_key: bytes) -> ControllerExecutionSlotClaims:
    """验证 Controller 签名的逐 Run slot 引用。"""
    if not isinstance(reference, str) or not 80 <= len(reference) <= 512 or len(signing_key) < 32:
        raise SandboxControllerProtocolError("sandbox controller slot reference is invalid")
    try:
        payload_part, signature_part = reference.encode("ascii").split(b".", 1)
        payload = base64.urlsafe_b64decode(payload_part + b"=" * (-len(payload_part) % 4))
        signature = base64.urlsafe_b64decode(signature_part + b"=" * (-len(signature_part) % 4))
    except (UnicodeEncodeError, ValueError) as error:
        raise SandboxControllerProtocolError("sandbox controller slot reference is malformed") from error
    expected = hmac.new(signing_key, payload, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        raise SandboxControllerProtocolError("sandbox controller slot signature is invalid")
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SandboxControllerProtocolError("sandbox controller slot payload is invalid") from error
    if not isinstance(value, dict) or set(value) != {
        "container_id", "instance_id", "run_id", "platform_hash", "tenant_hash", "fencing_token",
    }:
        raise SandboxControllerProtocolError("sandbox controller slot claims are invalid")
    return ControllerExecutionSlotClaims(**value)


def encode_controller_frame(frame_type: bytes, payload: bytes) -> bytes:
    """编码一个有界 frame，与 Sandbox Runtime stdin/stdout 协议一致。"""

    if not isinstance(frame_type, bytes) or frame_type not in _FRAME_TYPES:
        raise SandboxControllerProtocolError("sandbox controller frame type is invalid")
    if not isinstance(payload, bytes) or len(payload) > _MAX_FRAME_BYTES:
        raise SandboxControllerProtocolError("sandbox controller frame exceeds limit")
    return frame_type + struct.pack("!I", len(payload)) + payload


def decode_controller_frame(value: bytes) -> tuple[bytes, bytes]:
    """只接受完整的单 frame，拒绝拼包、截断和超限数据。"""

    if not isinstance(value, bytes) or len(value) < 5:
        raise SandboxControllerProtocolError("sandbox controller frame is truncated")
    frame_type = value[:1]
    length = struct.unpack("!I", value[1:5])[0]
    if frame_type not in _FRAME_TYPES or length > _MAX_FRAME_BYTES or len(value) != length + 5:
        raise SandboxControllerProtocolError("sandbox controller frame type or length is invalid")
    return frame_type, value[5:]


def validate_workspace_archive(
    archive_bytes: bytes,
    scopes: tuple[ControllerWorkspaceScope, ...],
) -> int:
    """验证归档只含本次获准的 Conversation 子目录和普通文件。"""

    if not isinstance(archive_bytes, bytes) or len(archive_bytes) > _MAX_ARCHIVE_BYTES:
        raise SandboxControllerProtocolError("workspace archive exceeds controller limit")
    allowed = {scope.workspace_id: scope for scope in scopes}
    if len(allowed) != len(scopes) or not allowed:
        raise SandboxControllerProtocolError("workspace archive scope is empty or duplicated")
    import io
    import tarfile

    counts = {workspace_id: 0 for workspace_id in allowed}
    sizes = {workspace_id: 0 for workspace_id in allowed}
    try:
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:*") as tar:
            for entry in tar.getmembers():
                parts = PurePosixPath(entry.name).parts
                if not parts or parts[0] not in allowed or entry.name.startswith("/"):
                    raise SandboxControllerProtocolError("workspace archive contains unauthorized path")
                if len(parts) == 1 and entry.isdir():
                    continue
                relative = normalize_workspace_path(PurePosixPath(*parts[1:]).as_posix())
                if not entry.isfile() or entry.issym() or entry.islnk() or entry.isdev():
                    raise SandboxControllerProtocolError("workspace archive contains non-regular file")
                scope = allowed[parts[0]]
                if Path(relative).suffix.lower() not in scope.allowed_extensions:
                    raise SandboxControllerProtocolError("workspace archive contains disallowed extension")
                if entry.size > scope.max_file_bytes:
                    raise SandboxControllerProtocolError("workspace archive file exceeds quota")
                counts[parts[0]] += 1
                sizes[parts[0]] += entry.size
                if counts[parts[0]] > scope.max_files or sizes[parts[0]] > scope.max_total_bytes:
                    raise SandboxControllerProtocolError("workspace archive exceeds workspace quota")
    except (tarfile.TarError, OSError, ValueError) as error:
        if isinstance(error, SandboxControllerProtocolError):
            raise
        raise SandboxControllerProtocolError("workspace archive is invalid") from error
    return sum(counts.values())


def encode_workspace_bundle(
    scopes: tuple[ControllerWorkspaceScope, ...], archive_bytes: bytes
) -> bytes:
    """把 scope 元数据和 tar 合成一个有界 body，避免把授权清单塞进 HTTP header。"""

    if not scopes or len(scopes) > 256:
        raise SandboxControllerProtocolError("workspace bundle scopes are invalid")
    if len({item.workspace_id for item in scopes}) != len(scopes):
        raise SandboxControllerProtocolError("workspace bundle scopes are duplicated")
    if not isinstance(archive_bytes, bytes) or len(archive_bytes) > _MAX_ARCHIVE_BYTES:
        raise SandboxControllerProtocolError("workspace archive exceeds controller limit")
    metadata = json.dumps([item.to_mapping() for item in scopes], separators=(",", ":")).encode()
    if len(metadata) > 1024 * 1024:
        raise SandboxControllerProtocolError("workspace bundle scope metadata exceeds limit")
    return struct.pack("!I", len(metadata)) + metadata + archive_bytes


def decode_workspace_bundle(value: bytes) -> tuple[tuple[ControllerWorkspaceScope, ...], bytes]:
    """解析 scope/tar bundle 并再次验证长度边界。"""

    if not isinstance(value, bytes) or len(value) < 4 or len(value) > _MAX_ARCHIVE_BYTES + 1024 * 1024 + 4:
        raise SandboxControllerProtocolError("workspace bundle size is invalid")
    metadata_length = struct.unpack("!I", value[:4])[0]
    if metadata_length > 1024 * 1024 or len(value) < 4 + metadata_length:
        raise SandboxControllerProtocolError("workspace bundle metadata length is invalid")
    try:
        metadata = json.loads(value[4 : 4 + metadata_length])
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SandboxControllerProtocolError("workspace bundle metadata is invalid") from error
    if not isinstance(metadata, list) or not 1 <= len(metadata) <= 256:
        raise SandboxControllerProtocolError("workspace bundle scopes are invalid")
    scopes = tuple(ControllerWorkspaceScope.from_mapping(item) for item in metadata)
    if len({item.workspace_id for item in scopes}) != len(scopes):
        raise SandboxControllerProtocolError("workspace bundle scopes are duplicated")
    archive = value[4 + metadata_length :]
    if len(archive) > _MAX_ARCHIVE_BYTES:
        raise SandboxControllerProtocolError("workspace archive exceeds controller limit")
    return scopes, archive
