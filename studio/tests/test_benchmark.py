from pathlib import Path

import pytest

from studio.benchmark import PAYLOAD_CLASSES, payload_metadata


def test_payload_metadata_records_class_and_exact_submitted_frame_size(tmp_path: Path) -> None:
    frame = tmp_path / "video-frame.jpg"
    frame.write_bytes(b"jpeg-bytes")

    assert payload_metadata(frame, "video-frame-jpeg", b"jpeg-bytes") == {
        "payload_class": "video-frame-jpeg",
        "submitted_frame_file": "video-frame.jpg",
        "submitted_frame_bytes": 10,
    }


def test_payload_metadata_rejects_unknown_class(tmp_path: Path) -> None:
    frame = tmp_path / "frame.png"
    frame.write_bytes(b"png")

    with pytest.raises(ValueError, match="payload class"):
        payload_metadata(frame, "unclassified", b"png")


def test_payload_classes_are_exactly_the_wayfinder_matrix_classes() -> None:
    assert PAYLOAD_CLASSES == (
        "static-studio-png",
        "high-detail-jpeg",
        "video-frame-jpeg",
    )
