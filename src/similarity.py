"""Generic, deterministic hybrid similarity for normalized crash traces (Phase 3B)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from src.normalizer import NormalizedTrace

HTTP_CODE_EXTRACT_RE = re.compile(
    r"\b(?:HTTP(?:/\d\.\d)?|status(?:\s+code)?[:=]?)\s*([1-5]\d{2})\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class SimilarityConfig:
    """Configurable weights and thresholds for hybrid trace similarity."""

    w_exception: float = 0.15
    w_message: float = 0.25
    w_app_frames: float = 0.40
    w_all_frames: float = 0.10
    w_method: float = 0.10
    match_threshold: float = 0.65


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _sequence_similarity(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _frame_similarity(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    """Combine unordered overlap (Jaccard) and ordered sequence similarity."""
    if not a and not b:
        return 0.0
    jacc = _jaccard(set(a), set(b))
    seq = _sequence_similarity(a, b)
    return 0.5 * jacc + 0.5 * seq


def _extract_class_and_method(frame: str) -> tuple[str, str]:
    """Extract (class_name, method_name) from 'pkg.Class.method(File)'."""
    qual = frame.split("(", 1)[0]
    parts = qual.split(".")
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    return "", qual


def _method_similarity(a: NormalizedTrace, b: NormalizedTrace) -> float:
    """Conservative class/method similarity for moved or renamed code."""
    frames_a = a.app_frames if a.app_frames else a.frames[:5]
    frames_b = b.app_frames if b.app_frames else b.frames[:5]
    if not frames_a or not frames_b:
        return 0.0

    classes_a = {_extract_class_and_method(f)[0] for f in frames_a} - {""}
    classes_b = {_extract_class_and_method(f)[0] for f in frames_b} - {""}
    methods_a = {_extract_class_and_method(f)[1] for f in frames_a} - {""}
    methods_b = {_extract_class_and_method(f)[1] for f in frames_b} - {""}

    return 0.5 * _jaccard(classes_a, classes_b) + 0.5 * _jaccard(methods_a, methods_b)


def _message_similarity(a: NormalizedTrace, b: NormalizedTrace) -> float:
    """Compare normalized outer and root-cause messages, guarding HTTP status codes."""
    msg_a = a.normalized_message
    msg_b = b.normalized_message

    codes_a = set(HTTP_CODE_EXTRACT_RE.findall(msg_a))
    codes_b = set(HTTP_CODE_EXTRACT_RE.findall(msg_b))
    if codes_a and codes_b and codes_a != codes_b:
        return -1.0  # Sentinel for incompatible HTTP status codes

    if not msg_a and not msg_b:
        outer_sim = 1.0
    elif not msg_a or not msg_b:
        outer_sim = 0.0
    else:
        tokens_a = set(msg_a.lower().split())
        tokens_b = set(msg_b.lower().split())
        outer_sim = 0.5 * _jaccard(tokens_a, tokens_b) + 0.5 * SequenceMatcher(
            None, msg_a.lower(), msg_b.lower()
        ).ratio()

    if a.causes and b.causes:
        root_a = a.causes[-1].normalized_message
        root_b = b.causes[-1].normalized_message
        if root_a and root_b:
            root_sim = SequenceMatcher(None, root_a.lower(), root_b.lower()).ratio()
            return 0.5 * outer_sim + 0.5 * root_sim

    return outer_sim


def _exception_similarity(a: NormalizedTrace, b: NormalizedTrace) -> float:
    """Compare root exception compatibility and cause-chain similarity."""
    root_match = 1.0 if a.root_exception == b.root_exception else 0.0
    outer_match = 1.0 if a.outer_exception == b.outer_exception else 0.0
    chain_sim = _sequence_similarity(a.cause_chain, b.cause_chain)
    return 0.5 * root_match + 0.2 * outer_match + 0.3 * chain_sim


def compute_similarity(
    a: NormalizedTrace,
    b: NormalizedTrace,
    config: SimilarityConfig | None = None,
) -> float:
    """Compute a deterministic similarity score in [0.0, 1.0] between two traces."""
    cfg = config or SimilarityConfig()

    # Guardrail 1: incompatible root and outer exceptions
    if a.root_exception != b.root_exception and a.outer_exception != b.outer_exception:
        if not (set(a.cause_chain) & set(b.cause_chain)):
            return 0.0

    msg_sim = _message_similarity(a, b)
    # Guardrail 2: conflicting HTTP status codes
    if msg_sim < 0.0:
        return 0.0

    exc_sim = _exception_similarity(a, b)
    app_sim = _frame_similarity(a.app_frames, b.app_frames)
    all_sim = _frame_similarity(a.frames, b.frames)
    meth_sim = _method_similarity(a, b)

    # Guardrail 3: do not merge solely on exception type + framework frames
    # when both traces have application frames that are completely disjoint.
    if a.app_frames and b.app_frames and app_sim == 0.0:
        if meth_sim < 0.25:
            return min(0.45, cfg.w_exception * exc_sim + cfg.w_message * msg_sim)
        # Conservative fallback for moved packages / renamed classes with strong
        # method, exception, and message agreement.
        if meth_sim >= 0.75 and exc_sim >= 0.8 and msg_sim >= 0.8:
            app_sim = 0.5 * meth_sim

    # If neither trace has app frames, redistribute app_frame weight to all_frames + message
    if not a.app_frames and not b.app_frames:
        score = (
            cfg.w_exception * exc_sim
            + (cfg.w_message + 0.15) * msg_sim
            + (cfg.w_all_frames + 0.25) * all_sim
            + cfg.w_method * meth_sim
        )
    else:
        score = (
            cfg.w_exception * exc_sim
            + cfg.w_message * msg_sim
            + cfg.w_app_frames * app_sim
            + cfg.w_all_frames * all_sim
            + cfg.w_method * meth_sim
        )

    return max(0.0, min(1.0, score))

