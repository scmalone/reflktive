"""Evidence metadata shared by acknowledged panel-send benchmarks."""
from __future__ import annotations

from pathlib import Path

PAYLOAD_CLASSES = (
    "static-studio-png",
    "high-detail-jpeg",
    "video-frame-jpeg",
)


def payload_metadata(frame: Path, payload_class: str, submitted_frame: bytes) -> dict[str, object]:
    """Describe the exact bytes handed to ``FrameSender.send``.

    ``FrameSender`` writes these bytes to a temporary file and waits for the
    helper's ``OK`` response. The helper may re-encode before USB delivery;
    that post-helper byte count is not exposed by this protocol and is not
    reported here.
    """
    if payload_class not in PAYLOAD_CLASSES:
        raise ValueError(f"payload class must be one of: {', '.join(PAYLOAD_CLASSES)}")
    return {
        "payload_class": payload_class,
        "submitted_frame_file": frame.name,
        "submitted_frame_bytes": len(submitted_frame),
    }
