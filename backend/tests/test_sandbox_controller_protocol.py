from __future__ import annotations

import io
import tarfile

import pytest

from agent_platform.adapters.sandbox.controller_protocol import (
    ControllerExecutionSlotClaims,
    ControllerHandleClaims,
    ControllerWorkspaceScope,
    SandboxControllerProtocolError,
    decode_controller_frame,
    decode_controller_handle,
    decode_controller_slot,
    decode_workspace_bundle,
    encode_controller_frame,
    encode_controller_handle,
    encode_controller_slot,
    encode_workspace_bundle,
    validate_workspace_archive,
)


def test_controller_handle_is_opaque_signed_and_fenced() -> None:
    key = b"k" * 32
    claims = ControllerHandleClaims(
        "a" * 64,
        "b" * 26,
        "c" * 24,
        "d" * 24,
    )

    reference = encode_controller_handle(claims, key)

    assert len(reference) <= 512
    assert decode_controller_handle(reference, key) == claims
    with pytest.raises(SandboxControllerProtocolError, match="signature"):
        decode_controller_handle(reference[:-1] + ("A" if reference[-1] != "A" else "B"), key)
    with pytest.raises(SandboxControllerProtocolError, match="claims"):
        ControllerHandleClaims("../etc/passwd", "b" * 26, "c" * 24, "d" * 24)


def test_controller_execution_slot_ref_signs_run_and_fencing_claims() -> None:
    key = b"k" * 32
    claims = ControllerExecutionSlotClaims(
        "a" * 64, "b" * 26, "c" * 26, "d" * 24, "e" * 24, 7,
    )

    reference = encode_controller_slot(claims, key)

    assert len(reference) <= 512
    assert decode_controller_slot(reference, key) == claims
    with pytest.raises(SandboxControllerProtocolError, match="signature"):
        decode_controller_slot(reference[:-1] + ("A" if reference[-1] != "A" else "B"), key)
    with pytest.raises(SandboxControllerProtocolError, match="claims"):
        ControllerExecutionSlotClaims("a" * 64, "b" * 26, "../escape", "d" * 24, "e" * 24, 7)


def test_controller_runtime_frames_are_single_bounded_binary_messages() -> None:
    frame = encode_controller_frame(b"I", b"fixed-runtime-request")

    assert decode_controller_frame(frame) == (b"I", b"fixed-runtime-request")
    for invalid in (b"", b"I\x00\x00\x00\x02x", b"Q\x00\x00\x00\x00", frame + b"extra"):
        with pytest.raises(SandboxControllerProtocolError):
            decode_controller_frame(invalid)
    with pytest.raises(SandboxControllerProtocolError, match="exceeds"):
        encode_controller_frame(b"I", b"x" * (32 * 1024 * 1024 + 1))


def _archive(entries: list[tuple[str, bytes | None, str]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as output:
        for name, data, kind in entries:
            member = tarfile.TarInfo(name)
            if kind == "dir":
                member.type = tarfile.DIRTYPE
                output.addfile(member)
            elif kind == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = "/etc/passwd"
                output.addfile(member)
            else:
                content = data or b""
                member.size = len(content)
                output.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


def test_controller_accepts_only_authorized_regular_workspace_files() -> None:
    scope = ControllerWorkspaceScope("a" * 26, (".md",), 16, 2, 24)
    archive = _archive([
        ("a" * 26, None, "dir"),
        ("a" * 26 + "/notes.md", b"safe", "file"),
    ])

    assert validate_workspace_archive(archive, (scope,)) == 1


@pytest.mark.parametrize(
    "entries",
    [
        [("b" * 26 + "/private.md", b"no", "file")],
        [("a" * 26 + "/../private.md", b"no", "file")],
        [("a" * 26 + "/private.txt", b"no", "file")],
        [("a" * 26 + "/link.md", None, "symlink")],
        [("a" * 26 + "/large.md", b"x" * 17, "file")],
    ],
)
def test_controller_rejects_workspace_archive_escape_type_extension_or_quota(entries) -> None:
    scope = ControllerWorkspaceScope("a" * 26, (".md",), 16, 2, 24)
    with pytest.raises(SandboxControllerProtocolError):
        validate_workspace_archive(_archive(entries), (scope,))


def test_controller_workspace_scope_rejects_extra_or_invalid_fields() -> None:
    value = {
        "workspace_id": "a" * 26,
        "allowed_extensions": [".md"],
        "max_file_bytes": 10,
        "max_files": 2,
        "max_total_bytes": 20,
    }
    assert ControllerWorkspaceScope.from_mapping(value).workspace_id == "a" * 26
    with pytest.raises(SandboxControllerProtocolError):
        ControllerWorkspaceScope.from_mapping({**value, "root": "/host/path"})
    with pytest.raises(SandboxControllerProtocolError):
        ControllerWorkspaceScope.from_mapping({**value, "workspace_id": "../host"})


def test_workspace_bundle_keeps_scope_metadata_out_of_headers_and_checks_size():
    scopes = (
        ControllerWorkspaceScope("a" * 26, (".md",), 100, 5, 500),
        ControllerWorkspaceScope("b" * 26, (".txt",), 200, 6, 600),
    )
    archive = _archive([
        ("a" * 26, None, "dir"),
        ("a" * 26 + "/notes.md", b"a", "file"),
        ("b" * 26, None, "dir"),
        ("b" * 26 + "/notes.txt", b"b", "file"),
    ])

    encoded = encode_workspace_bundle(scopes, archive)
    decoded_scopes, decoded_archive = decode_workspace_bundle(encoded)

    assert decoded_scopes == scopes
    assert decoded_archive == archive
    assert validate_workspace_archive(decoded_archive, decoded_scopes) == 2
    with pytest.raises(SandboxControllerProtocolError):
        decode_workspace_bundle(b"\xff\xff\xff\xff")
