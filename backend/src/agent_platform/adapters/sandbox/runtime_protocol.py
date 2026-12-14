"""把已授权的 Run RuntimeRequest 编码为沙箱进程间的受限 JSON 消息。"""

from __future__ import annotations

import base64
import json
import os
import re
import selectors
import struct
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from types import UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints
from urllib.parse import urlsplit

from agent_platform.ports.runtime import RuntimeRequest, RuntimeResult
from agent_platform.ports.sandbox_provider import (
    SandboxModelEgressRequest,
    SandboxModelEgressResponse,
)

_MAX_REQUEST_BYTES = 32 * 1024 * 1024
_MAX_RESULT_BYTES = 4 * 1024 * 1024
_MAX_EGRESS_BYTES = 32 * 1024 * 1024
_MAX_EGRESS_BODY_BYTES = 16 * 1024 * 1024
_FRAME_TYPES = frozenset({b"I", b"E", b"R", b"Z", b"X"})


class SandboxRuntimeProtocolError(ValueError):
    """沙箱 Runtime 消息不符合平台固定类型契约。"""


@dataclass(frozen=True, slots=True)
class SandboxRuntimeEnvelope:
    """固定 Run 请求及本地模型代理开关；模型 Secret 与远端 endpoint 不进入沙箱。"""

    request: RuntimeRequest
    timeout_seconds: int = 300
    model_proxy_enabled: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.request, RuntimeRequest):
            raise TypeError("request must be RuntimeRequest")
        if isinstance(self.timeout_seconds, bool) or not 1 <= self.timeout_seconds <= 3600:
            raise ValueError("timeout_seconds must be between 1 and 3600")
        if not isinstance(self.model_proxy_enabled, bool):
            raise TypeError("model_proxy_enabled must be a boolean")
        route = self.request.model_route_snapshot
        if route is not None and route.secret_ref is not None:
            raise ValueError("sandbox Runtime envelope must not contain a model SecretRef")
        if self.model_proxy_enabled:
            if route is None:
                raise ValueError("model egress proxy requires a fixed ModelRoute snapshot")
            endpoint = urlsplit(route.endpoint)
            if (
                endpoint.scheme != "http"
                or endpoint.hostname != "127.0.0.1"
                or endpoint.username is not None
                or endpoint.password is not None
                or endpoint.query
                or endpoint.fragment
            ):
                raise ValueError("sandbox ModelRoute must point to the loopback egress proxy")


def _encode(value: object) -> object:
    """仅编码 dataclass、映射、序列和枚举，不允许任意对象自定义序列化。"""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: _encode(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise SandboxRuntimeProtocolError("Runtime 消息映射键必须是字符串")
        return {key: _encode(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_encode(item) for item in value]
    raise SandboxRuntimeProtocolError("Runtime 消息包含不支持的数据类型")


def _decode(annotation: object, value: object, *, depth: int = 0) -> object:
    """按 RuntimeRequest 的类型注解逐层构造对象，不接受任意导入路径。"""

    if depth > 32:
        raise SandboxRuntimeProtocolError("Runtime 消息嵌套层级过深")
    if annotation is Any or annotation is object:
        return value
    if value is None:
        origin = get_origin(annotation)
        if origin in {Union, UnionType} and type(None) in get_args(annotation):
            return None
        raise SandboxRuntimeProtocolError("Runtime 消息缺少必填值")

    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin in {Union, UnionType}:
        failures: list[Exception] = []
        for choice in args:
            if choice is type(None):
                continue
            try:
                return _decode(choice, value, depth=depth + 1)
            except (TypeError, ValueError, KeyError) as error:
                failures.append(error)
        raise SandboxRuntimeProtocolError("Runtime 消息值与类型不匹配") from (failures[-1] if failures else None)

    if origin in {tuple, list, Sequence} or annotation in {tuple, list, Sequence}:
        if not isinstance(value, list):
            raise SandboxRuntimeProtocolError("Runtime 消息序列格式无效")
        item_type = args[0] if args else object
        if len(args) > 1 and args[1] is not Ellipsis:
            if len(value) != len(args):
                raise SandboxRuntimeProtocolError("Runtime 消息固定元组长度不匹配")
            return tuple(_decode(item_type, item, depth=depth + 1) for item_type, item in zip(args, value, strict=True))
        decoded = tuple(_decode(item_type, item, depth=depth + 1) for item in value)
        return list(decoded) if origin is list or annotation is list else decoded

    if origin in {dict, Mapping} or annotation in {dict, Mapping}:
        if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
            raise SandboxRuntimeProtocolError("Runtime 消息对象格式无效")
        value_type = args[1] if len(args) == 2 else object
        return {key: _decode(value_type, item, depth=depth + 1) for key, item in value.items()}

    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return annotation(value)
    if annotation is datetime:
        return datetime.fromisoformat(str(value))
    if annotation is date:
        return date.fromisoformat(str(value))
    if isinstance(annotation, type) and is_dataclass(annotation):
        if not isinstance(value, dict):
            raise SandboxRuntimeProtocolError("Runtime 消息结构体格式无效")
        declared = {field.name: field for field in fields(annotation)}
        unknown = set(value).difference(declared)
        if unknown:
            raise SandboxRuntimeProtocolError("Runtime 消息包含未知字段")
        hints = get_type_hints(annotation)
        kwargs = {
            name: _decode(hints.get(name, object), item, depth=depth + 1)
            for name, item in value.items()
        }
        try:
            return annotation(**kwargs)
        except (TypeError, ValueError) as error:
            raise SandboxRuntimeProtocolError("Runtime 消息结构校验失败") from error

    if annotation is bool:
        if not isinstance(value, bool):
            raise SandboxRuntimeProtocolError("Runtime 消息布尔值格式无效")
        return value
    if annotation is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise SandboxRuntimeProtocolError("Runtime 消息整数格式无效")
        return value
    if annotation is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SandboxRuntimeProtocolError("Runtime 消息数值格式无效")
        return float(value)
    if annotation is str:
        if not isinstance(value, str):
            raise SandboxRuntimeProtocolError("Runtime 消息文本格式无效")
        return value
    if annotation is bytes:
        raise SandboxRuntimeProtocolError("沙箱 Runtime 协议不允许内嵌二进制正文")
    raise SandboxRuntimeProtocolError("Runtime 消息使用了未支持的类型标注")


def encode_runtime_request(request: RuntimeRequest) -> bytes:
    """序列化 RunSnapshot 固定请求；消息只返回给执行沙箱的管道，不落盘或记日志。"""

    if not isinstance(request, RuntimeRequest):
        raise TypeError("request must be RuntimeRequest")
    try:
        return json.dumps(_encode(request), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as error:
        if isinstance(error, SandboxRuntimeProtocolError):
            raise
        raise SandboxRuntimeProtocolError("Runtime 请求无法编码") from error


def decode_runtime_request(payload: bytes, *, max_bytes: int = 32 * 1024 * 1024) -> RuntimeRequest:
    """只接受有大小上限的固定 RuntimeRequest JSON，拒绝未知字段和对象类型。"""

    if not isinstance(payload, bytes) or not 0 < len(payload) <= max_bytes:
        raise SandboxRuntimeProtocolError("Runtime 请求为空或超过消息大小限制")
    decoded = _strict_json(payload, maximum=max_bytes)
    result = _decode(RuntimeRequest, decoded)
    if not isinstance(result, RuntimeRequest):
        raise SandboxRuntimeProtocolError("Runtime 请求根类型无效")
    return result


def _strict_json(payload: bytes, *, maximum: int) -> object:
    if not isinstance(payload, bytes) or not 0 < len(payload) <= maximum:
        raise SandboxRuntimeProtocolError("Runtime 消息为空或超过大小限制")

    def pairs(values: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in values:
            if key in result:
                raise SandboxRuntimeProtocolError("Runtime JSON 包含重复字段")
            result[key] = value
        return result

    def reject_constant(_value: str) -> object:
        raise SandboxRuntimeProtocolError("Runtime JSON 包含非有限数值")

    try:
        return json.loads(payload, object_pairs_hook=pairs, parse_constant=reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SandboxRuntimeProtocolError("Runtime 消息不是有效 JSON") from error


def encode_runtime_envelope(envelope: SandboxRuntimeEnvelope) -> bytes:
    """将单次授权输入编码到内存字节，不保存 Secret 或可重放文件。"""

    if not isinstance(envelope, SandboxRuntimeEnvelope):
        raise TypeError("envelope must be SandboxRuntimeEnvelope")
    try:
        payload = json.dumps(
            _encode(envelope), ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise SandboxRuntimeProtocolError("Runtime envelope 无法编码") from error
    if len(payload) > _MAX_REQUEST_BYTES:
        raise SandboxRuntimeProtocolError("Runtime envelope 超过输入大小限制")
    return payload


def decode_runtime_envelope(payload: bytes) -> SandboxRuntimeEnvelope:
    """校验沙箱入口消息和临时环境；拒绝重复字段、额外字段和过大输入。"""

    decoded = _strict_json(payload, maximum=_MAX_REQUEST_BYTES)
    result = _decode(SandboxRuntimeEnvelope, decoded)
    if not isinstance(result, SandboxRuntimeEnvelope):
        raise SandboxRuntimeProtocolError("Runtime envelope 根类型无效")
    return result


def encode_runtime_result(result: RuntimeResult) -> bytes:
    """序列化 Runtime 标准结果，限制输出大小且不写入 provider stderr。"""

    if not isinstance(result, RuntimeResult):
        raise TypeError("result must be RuntimeResult")
    try:
        payload = json.dumps(
            _encode(result), ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise SandboxRuntimeProtocolError("Runtime 结果无法编码") from error
    if len(payload) > _MAX_RESULT_BYTES:
        raise SandboxRuntimeProtocolError("Runtime 结果超过输出大小限制")
    return payload


def decode_runtime_result(payload: bytes) -> RuntimeResult:
    """将沙箱结果恢复为稳定平台 DTO，拒绝未声明的结果字段。"""

    decoded = _strict_json(payload, maximum=_MAX_RESULT_BYTES)
    result = _decode(RuntimeResult, decoded)
    if not isinstance(result, RuntimeResult):
        raise SandboxRuntimeProtocolError("Runtime 结果根类型无效")
    return result


def write_runtime_frame(stream, frame_type: bytes, payload: bytes) -> None:
    """写一个有界二进制帧；帧正文包含 Run 内容时不应记录或打印。"""

    if frame_type not in _FRAME_TYPES or not isinstance(payload, bytes):
        raise SandboxRuntimeProtocolError("Runtime frame header is invalid")
    if len(payload) > _MAX_EGRESS_BYTES:
        raise SandboxRuntimeProtocolError("Runtime frame exceeds size limit")
    buffer = memoryview(frame_type + struct.pack("!I", len(payload)) + payload)
    while buffer:
        written = stream.write(buffer)
        if not written:
            raise EOFError("Runtime pipe closed while writing")
        buffer = buffer[written:]
    stream.flush()


def _read_exact(stream, size: int, deadline: float | None) -> bytes:
    result = bytearray()
    if deadline is None:
        while len(result) < size:
            part = stream.read(size - len(result))
            if not part:
                raise EOFError("Runtime pipe closed")
            result.extend(part)
        return bytes(result)

    descriptor = stream.fileno()
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while len(result) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError("Sandbox Runtime frame timed out")
            part = os.read(descriptor, size - len(result))
            if not part:
                raise EOFError("Runtime pipe closed")
            result.extend(part)
    return bytes(result)


def read_runtime_frame(
    stream,
    *,
    timeout_seconds: float | None = None,
    max_bytes: int = _MAX_EGRESS_BYTES,
) -> tuple[bytes, bytes]:
    """读取一个固定类型、长度受限的二进制帧，可对 Worker→Provider pipe 设超时。"""

    deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
    header = _read_exact(stream, 5, deadline)
    frame_type = header[:1]
    length = struct.unpack("!I", header[1:])[0]
    if frame_type not in _FRAME_TYPES or length > max_bytes:
        raise SandboxRuntimeProtocolError("Runtime frame type or length is invalid")
    return frame_type, _read_exact(stream, length, deadline)


def encode_model_egress_request(request: SandboxModelEgressRequest) -> bytes:
    """序列化无 Secret 的固定 ModelRoute 请求，正文采用 base64 防止帧歧义。"""

    if not isinstance(request, SandboxModelEgressRequest):
        raise TypeError("request must be SandboxModelEgressRequest")
    if len(request.body) > _MAX_EGRESS_BODY_BYTES:
        raise SandboxRuntimeProtocolError("model egress request is too large")
    if (
        re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request.request_id) is None
        or request.method != "POST"
        or not request.path.startswith("/")
        or "?" in request.path
        or "#" in request.path
    ):
        raise SandboxRuntimeProtocolError("model egress request target is invalid")
    if any(
        key.lower() not in {"content-type", "accept", "anthropic-version"}
        or not isinstance(value, str)
        or "\r" in value
        or "\n" in value
        for key, value in request.headers.items()
    ):
        raise SandboxRuntimeProtocolError("model egress request headers are not allowlisted")
    value = {
        "request_id": request.request_id,
        "method": request.method,
        "path": request.path,
        "headers": dict(request.headers),
        "body_b64": base64.b64encode(request.body).decode("ascii"),
    }
    return json.dumps(value, separators=(",", ":")).encode("utf-8")


def decode_model_egress_request(payload: bytes) -> SandboxModelEgressRequest:
    value = _strict_json(payload, maximum=_MAX_EGRESS_BYTES)
    if not isinstance(value, dict) or set(value) != {"request_id", "method", "path", "headers", "body_b64"}:
        raise SandboxRuntimeProtocolError("model egress request fields are invalid")
    try:
        body = base64.b64decode(value["body_b64"], validate=True)
    except (ValueError, TypeError) as error:
        raise SandboxRuntimeProtocolError("model egress request body is invalid") from error
    headers = value["headers"]
    if not isinstance(headers, dict) or any(
        not isinstance(key, str) or not isinstance(item, str) for key, item in headers.items()
    ):
        raise SandboxRuntimeProtocolError("model egress request headers are invalid")
    request_id, method, path = value["request_id"], value["method"], value["path"]
    if (
        not isinstance(request_id, str)
        or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id) is None
        or method != "POST"
        or not isinstance(path, str)
        or not path.startswith("/")
        or "\x00" in path
    ):
        raise SandboxRuntimeProtocolError("model egress request target is invalid")
    return SandboxModelEgressRequest(request_id, method, path, headers, body)


def encode_model_egress_response(response: SandboxModelEgressResponse) -> bytes:
    """序列化固定 ModelRoute HTTP 响应；不携带上游认证头。"""

    if not isinstance(response, SandboxModelEgressResponse):
        raise TypeError("response must be SandboxModelEgressResponse")
    if (
        re.fullmatch(r"[A-Za-z0-9_-]{1,64}", response.request_id) is None
        or not 200 <= response.status_code <= 599
        or len(response.body) > _MAX_EGRESS_BODY_BYTES
    ):
        raise SandboxRuntimeProtocolError("model egress response is invalid")
    headers = {key.lower(): value for key, value in response.headers.items()}
    allowed_headers = {"content-type", "retry-after", "x-request-id"}
    if set(headers).difference(allowed_headers) or any(
        not isinstance(key, str) or not isinstance(value, str) for key, value in headers.items()
    ):
        raise SandboxRuntimeProtocolError("model egress response headers are invalid")
    return json.dumps(
        {
            "request_id": response.request_id,
            "status_code": response.status_code,
            "headers": headers,
            "body_b64": base64.b64encode(response.body).decode("ascii"),
        },
        separators=(",", ":"),
    ).encode("utf-8")


def decode_model_egress_response(payload: bytes) -> SandboxModelEgressResponse:
    value = _strict_json(payload, maximum=_MAX_EGRESS_BYTES)
    if not isinstance(value, dict) or set(value) != {"request_id", "status_code", "headers", "body_b64"}:
        raise SandboxRuntimeProtocolError("model egress response fields are invalid")
    status_code = value["status_code"]
    headers = value["headers"]
    try:
        body = base64.b64decode(value["body_b64"], validate=True)
    except (ValueError, TypeError) as error:
        raise SandboxRuntimeProtocolError("model egress response body is invalid") from error
    if (
        isinstance(status_code, bool)
        or not isinstance(status_code, int)
        or not 200 <= status_code <= 599
        or not isinstance(headers, dict)
        or any(key not in {"content-type", "retry-after", "x-request-id"} for key in headers)
        or any(not isinstance(key, str) or not isinstance(item, str) for key, item in headers.items())
    ):
        raise SandboxRuntimeProtocolError("model egress response metadata is invalid")
    request_id = value["request_id"]
    if not isinstance(request_id, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id) is None:
        raise SandboxRuntimeProtocolError("model egress response request id is invalid")
    return SandboxModelEgressResponse(request_id, status_code, headers, body)
