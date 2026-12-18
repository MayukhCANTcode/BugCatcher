"""Stack trace feature extraction and normalization (Phase 3A)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from src.models import Report

FRAME_RE = re.compile(r"^\s*at\s+([^\s(]+)\(([^)]*)\)\s*$")
CAUSED_BY_RE = re.compile(r"^\s*Caused by:\s*(.+)$")
SUPPRESSED_RE = re.compile(r"^\s*Suppressed:\s*(.+)$")
MORE_RE = re.compile(r"^\s*\.\.\.\s+\d+\s+more\s*$")

# Generic runtime, language, and common third-party framework prefixes.
# No app-specific package names are hardcoded here.
FRAMEWORK_PREFIXES = (
    "java.",
    "javax.",
    "jakarta.",
    "sun.",
    "com.sun.",
    "jdk.",
    "kotlin.",
    "kotlinx.",
    "scala.",
    "android.",
    "androidx.",
    "dalvik.",
    "libcore.",
    "com.android.",
    "com.google.android.",
    "org.apache.",
    "org.json.",
    "org.xml.",
    "org.w3c.",
    "okhttp3.",
    "retrofit2.",
    "com.squareup.",
    "io.reactivex.",
    "io.netty.",
    "org.eclipse.",
    "junit.",
    "org.junit.",
)

UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
TIMESTAMP_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b"
)
HEX_RE = re.compile(r"\b0x[0-9a-fA-F]+\b|@[0-9a-fA-F]{4,}\b")
HTTP_STATUS_RE = re.compile(
    r"\b(HTTP(?:/\d\.\d)?|status(?:\s+code)?[:=]?)\s*([1-5]\d{2})\b",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
MEMORY_SIZE_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:KB|MB|GB|TB|bytes?)\b", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class CauseBlock:
    """Extracted and normalized details for a single exception in a cause chain."""

    exception_type: str
    original_message: str
    normalized_message: str
    frames: tuple[str, ...]
    app_frames: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class NormalizedTrace:
    """Extracted and normalized features from a Report's stack trace."""

    report_id: str
    outer_exception: str
    root_exception: str
    cause_chain: tuple[str, ...]
    original_message: str
    normalized_message: str
    frames: tuple[str, ...]
    app_frames: tuple[str, ...]
    causes: tuple[CauseBlock, ...] = ()


def is_framework_frame(qualified_method: str) -> bool:
    """Return True if the frame belongs to a standard runtime or framework package."""
    return qualified_method.startswith(FRAMEWORK_PREFIXES)


def normalize_frame(qualified_method: str, location: str) -> str:
    """Strip line numbers from a stack frame while preserving file/native/unknown info."""
    if ":" in location:
        file_part = location.split(":", 1)[0]
        return f"{qualified_method}({file_part})"
    return f"{qualified_method}({location})"


def normalize_message(message: str) -> str:
    """Normalize unstable tokens (UUIDs, timestamps, hex, numbers) while keeping HTTP codes."""
    if not message:
        return ""

    # Temporarily protect HTTP status codes so they are not replaced by <NUM>
    protected: list[str] = []

    def _protect_http(match: re.Match[str]) -> str:
        protected.append(f"{match.group(1)} {match.group(2)}")
        return f"__HTTP_STATUS_{len(protected) - 1}__"

    text = HTTP_STATUS_RE.sub(_protect_http, message)
    text = UUID_RE.sub("<UUID>", text)
    text = TIMESTAMP_RE.sub("<TIMESTAMP>", text)
    text = HEX_RE.sub("<HEX>", text)
    text = MEMORY_SIZE_RE.sub("<SIZE>", text)
    text = NUMBER_RE.sub("<NUM>", text)

    for idx, val in enumerate(protected):
        text = text.replace(f"__HTTP_STATUS_{idx}__", val)

    return WHITESPACE_RE.sub(" ", text).strip()


def _split_exception_header(header_line: str) -> tuple[str, str]:
    """Split 'ExceptionClass: message' into (exception_type, message)."""
    if ":" in header_line:
        exc_type, msg = header_line.split(":", 1)
        return exc_type.strip(), msg.strip()
    return header_line.strip(), ""


def normalize_report(report: Report) -> NormalizedTrace:
    """Extract and normalize stack trace features from a parsed Report."""
    lines = report.stack_trace.splitlines()
    cause_chain: list[str] = []
    outer_message_parts: list[str] = []
    frames: list[str] = []
    app_frames: list[str] = []

    causes_acc: list[dict] = []
    current_cause: dict | None = None
    in_message = False
    in_suppressed = False

    def _start_cause(exc_type: str, msg: str) -> None:
        nonlocal current_cause
        current_cause = {
            "exc": exc_type,
            "msg_parts": [msg] if msg else [],
            "frames": [],
            "app_frames": [],
        }
        causes_acc.append(current_cause)

    for idx, raw_line in enumerate(lines):
        line = raw_line.rstrip()
        if not line.strip():
            continue

        if idx == 0 and not FRAME_RE.match(line):
            exc_type, msg = _split_exception_header(line)
            cause_chain.append(exc_type)
            _start_cause(exc_type, msg)
            if msg:
                outer_message_parts.append(msg)
            in_message = True
            continue

        caused_match = CAUSED_BY_RE.match(line)
        if caused_match:
            in_message = True
            in_suppressed = False
            exc_type, msg = _split_exception_header(caused_match.group(1))
            cause_chain.append(exc_type)
            _start_cause(exc_type, msg)
            continue

        if SUPPRESSED_RE.match(line):
            in_message = False
            in_suppressed = True
            continue

        if MORE_RE.match(line):
            in_message = False
            continue

        frame_match = FRAME_RE.match(line)
        if frame_match:
            in_message = False
            if in_suppressed:
                continue
            method, location = frame_match.group(1), frame_match.group(2)
            norm_frame = normalize_frame(method, location)
            frames.append(norm_frame)
            is_app = not is_framework_frame(method)
            if is_app:
                app_frames.append(norm_frame)
            if current_cause is not None:
                current_cause["frames"].append(norm_frame)
                if is_app:
                    current_cause["app_frames"].append(norm_frame)
            continue

        if in_message and current_cause is not None:
            stripped = line.strip()
            current_cause["msg_parts"].append(stripped)
            if len(causes_acc) == 1:
                outer_message_parts.append(stripped)

    cause_blocks = tuple(
        CauseBlock(
            exception_type=c["exc"],
            original_message="\n".join(c["msg_parts"]).strip(),
            normalized_message=normalize_message("\n".join(c["msg_parts"]).strip()),
            frames=tuple(c["frames"]),
            app_frames=tuple(c["app_frames"]),
        )
        for c in causes_acc
    )

    outer_exc = cause_chain[0] if cause_chain else "<UnknownException>"
    root_exc = cause_chain[-1] if cause_chain else "<UnknownException>"
    orig_msg = "\n".join(outer_message_parts).strip()

    return NormalizedTrace(
        report_id=report.report_id,
        outer_exception=outer_exc,
        root_exception=root_exc,
        cause_chain=tuple(cause_chain),
        original_message=orig_msg,
        normalized_message=normalize_message(orig_msg),
        frames=tuple(frames),
        app_frames=tuple(app_frames),
        causes=cause_blocks,
    )

